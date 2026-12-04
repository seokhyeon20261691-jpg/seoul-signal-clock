"""명령줄.

    python -m seoul_crosswalk_signal fit       --plans police_plan_rows.csv --obs observations.jsonl [--tol 2]
    python -m seoul_crosswalk_signal calibrate --plans police_plan_rows.csv --obs observations.jsonl --out profiles.json
    python -m seoul_crosswalk_signal fetch-plans --out police_plan_rows.csv [--region L01]   (환경 변수 DATA_GO_KR_KEY)
    python -m seoul_crosswalk_signal state    --plans police_plan_rows.csv --profiles profiles.json 신촌현대백화점 swPdsg [--at "2026-12-03 12:30"]

    지난 날 기록(T Data 10382 하루치 zip)으로 교차로마다 시간표를 직접 만들기 (history.py):
    python -m seoul_crosswalk_signal history-extract signalPhaseTimeFusion_20261201.zip changes_20261201.jsonl
    python -m seoul_crosswalk_signal history-fit     changes_20261201.jsonl schedule.json
    python -m seoul_crosswalk_signal history-check   schedule.json changes_20261202.jsonl     (다음 날로 맞혀 보기)
    python -m seoul_crosswalk_signal history-combine combined.json changes_*.jsonl          (여러 날 → 평일·주말 시간표)
    python -m seoul_crosswalk_signal history-state   combined.json 1234 swPdsg [--at "2026-12-04 08:30"]
    python -m seoul_crosswalk_signal history-live    combined.json changes_20261202.jsonl  (한 시간마다 실시간 확인했다면)

    실시간이 없는 신호등을 초록 켜진 순간들로 배우기 (taps.py):
    python -m seoul_crosswalk_signal taps-fit taps.json fits.json [--sigma 1] [--min-days 2]
        taps.json: {"신호등": {"starts": [에포크 초...], "ends": [...], "lengthM": 16, "priorCycle": 130}}

observations.jsonl 한 줄: {"itstNm": "교차로 이름", "rows": [C-ITS 응답 한 줄, ...]}
"""
from __future__ import annotations

import argparse
import json
import sys
import time

from .clock import SignalClock
from .fit import boundary_fit
from .plans import PlanBook


def read_observations(path):
    out = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            rec = json.loads(line)
            for row in rec.get("rows") or []:
                out.append((rec.get("itstNm", ""), row))
    return out


def _history(a) -> int:
    from . import history
    if a.cmd == "history-extract":
        t0 = time.time()
        midnight, ch = history.read_changes(
            history.open_history_csv(a.source), limit_rows=a.limit,
            progress=lambda n: print(f"{n:,}줄 {time.time() - t0:.0f}초", file=sys.stderr, flush=True))
        history.save_changes(a.out, midnight, ch)
        print(f"신호 {len(ch)}개 (교차로 {len({k[0] for k in ch})}곳) → {a.out}")
    elif a.cmd == "history-fit":
        _, ch = history.load_changes(a.changes)
        schedule = history.fit_day(ch)
        with open(a.out, "w", encoding="utf-8") as fo:
            json.dump(schedule, fo)
        print(f"신호 {len(ch)}개 가운데 {len(schedule)}개의 시간표 → {a.out}")
    elif a.cmd == "history-combine":
        by_kind: dict[str, list] = {"weekday": [], "weekend": []}
        for path in a.changes:
            midnight, ch = history.load_changes(path)
            by_kind[history.day_type(midnight)].append(history.fit_day(ch))
        out = {"days": len(a.changes), "schedules": {}}
        for kind, days in by_kind.items():
            if days:
                out["schedules"][kind] = history.combine_days(days, min_days=a.min_days)
                print(f"{kind}: {len(days)}일 → 신호 {len(out['schedules'][kind])}개")
        with open(a.out, "w", encoding="utf-8") as fo:
            json.dump(out, fo, separators=(",", ":"))
    elif a.cmd == "history-state":
        st = history.HistoryClock.load(a.schedule).state(a.itst, a.signal, a.at or time.time())
        if st is None:
            print("예측 불가")
            return 1
        print(f"{'초록' if st.green else '빨강'} {st.remain_sec:g}초 남음 ({st.plan_no}, 주기 {st.cycle}초)")
    elif a.cmd == "history-live":
        with open(a.schedule, encoding="utf-8") as fi:
            data = json.load(fi)
        midnight, ch = history.load_changes(a.changes)
        schedules = data.get("schedules") or {"any": data.get("schedule", data)}
        schedule = schedules.get(history.day_type(midnight), schedules.get("any", {}))
        rep = history.live_check(schedule, ch)
        for key, (ok, n) in rep.items():
            print(f"  {key:12s} {n:>9,}개  ±2초 안 {ok / n if n else 0:.1%}")
    else:
        with open(a.schedule, encoding="utf-8") as fi:
            schedule = json.load(fi)
        _, ch = history.load_changes(a.changes)
        rep = history.check(schedule, ch)
        print(f"바뀌는 순간 {rep['events']}개 가운데 계산할 수 있던 것 {rep['covered']}개")
        for tol, share in (rep["within"].items() if rep["covered"] else ()):
            print(f"  ±{float(tol):g}초 안: {share:.1%} (무작위로 찍으면 {rep['random'][tol]:.1%})")
        print(f"  신호 {rep['signals']}개 가운데 80% 넘게 ±2초 안: {rep['signals_mostly_right']}개")
    return 0


def main(argv=None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(prog="seoul-crosswalk-signal")
    sub = ap.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("fit", help="바뀌는 순간이 시간표의 현시 경계에 맞는 비율")
    f.add_argument("--plans", required=True)
    f.add_argument("--obs", required=True)
    f.add_argument("--tol", type=float, default=2.0)
    c = sub.add_parser("calibrate", help="신호마다 시간표의 어디서 켜지고 꺼지는지 배운다")
    c.add_argument("--plans", required=True)
    c.add_argument("--obs", required=True)
    c.add_argument("--out", required=True)
    s = sub.add_parser("state", help="그 시각의 신호")
    s.add_argument("--plans", required=True)
    s.add_argument("--profiles", required=True)
    s.add_argument("name")
    s.add_argument("signal")
    s.add_argument("--at", default=None)
    g = sub.add_parser("fetch-plans", help="경찰청 시간표를 공공데이터포털에서 받아 CSV로")
    g.add_argument("--out", required=True)
    g.add_argument("--key-env", default="DATA_GO_KR_KEY", help="인증키가 든 환경 변수 이름")
    g.add_argument("--region", default=None, help="지역 코드만 남기기 (서울 L01)")
    he = sub.add_parser("history-extract", help="T Data 신호 이력 zip(또는 CSV) → 신호마다 초록 켜짐·꺼짐 시각 JSONL")
    he.add_argument("source")
    he.add_argument("out")
    he.add_argument("--limit", type=int, default=None, help="앞의 이 줄만 읽기 (시험용)")
    hf = sub.add_parser("history-fit", help="켜짐·꺼짐 시각 → 신호마다 시각대별 주기·위상·초록 (시간표 JSON)")
    hf.add_argument("changes")
    hf.add_argument("out")
    hc = sub.add_parser("history-check", help="시간표로 다른 날의 켜짐·꺼짐 시각을 맞혀 본다")
    hc.add_argument("schedule")
    hc.add_argument("changes")
    hm = sub.add_parser("history-combine", help="여러 날의 켜짐·꺼짐 시각 → 날마다 되풀이되는 것만 남긴 평일·주말 시간표")
    hm.add_argument("out")
    hm.add_argument("changes", nargs="+")
    hm.add_argument("--min-days", type=int, default=2)
    hs = sub.add_parser("history-state", help="합친 시간표로 그 시각의 신호 (교차로 번호로)")
    hs.add_argument("schedule")
    hs.add_argument("itst")
    hs.add_argument("signal")
    hs.add_argument("--at", default=None)
    hl = sub.add_parser("history-live", help="한 시간마다 실시간으로 확인했다면 그 뒤를 얼마나 맞혔을지")
    hl.add_argument("schedule")
    hl.add_argument("changes")
    tf = sub.add_parser("taps-fit", help="초록 켜진 순간들 → 실시간이 없는 신호등의 시간대별 주기·위상")
    tf.add_argument("taps")
    tf.add_argument("out")
    tf.add_argument("--sigma", type=float, default=1.5, help="기록 하나의 흔들림(초): 사람이 누르면 1, 걸음에서 잡으면 3")
    tf.add_argument("--min-days", type=int, default=2, help="들어맞은 기록이 와야 하는 날 수 (그 자리에서 지켜봤으면 1)")
    wf = sub.add_parser("walks-fit", help="걸으며 잡은 출발·건넘·서 있던 시간 → 시간대별 주기·위상·초록 (numpy 필요)")
    wf.add_argument("walks", help='{"신호등": {"starts": [...], "waits": [...], "passes": [...], "lengthM": 18, "priorCycle": 140}}')
    wf.add_argument("out")
    wf.add_argument("--reaction", type=float, default=1.5, help="start에서 뺄 반응 시간(초, walkers.calibrate)")
    wf.add_argument("--sigma", type=float, default=3.0)
    a = ap.parse_args(argv)

    if a.cmd.startswith("history-"):
        return _history(a)
    if a.cmd == "walks-fit":
        from .mixed import fit_walks
        with open(a.walks, encoding="utf-8") as fi:
            walks = json.load(fi)
        fits = fit_walks(walks, prior=lambda key, at: walks[key].get("priorCycle"), reaction=a.reaction, sigma=a.sigma)
        for key, kinds in sorted(fits.items()):
            for kind, bands in kinds.items():
                for band, f in sorted(bands.items()):
                    print(f"{'✅' if f['usable'] else '❌'} {key} {kind} 칸{band}: 주기 {f['cycle']:g}초 (확률 {f['prob']:.2f}) "
                          f"초록 {f['green']:g}초 · 위상 확신 {f['phase_conf']:.2f} · 맞음 {f['inliers']}/{f['taps']} · {f['days']}일")
        with open(a.out, "w", encoding="utf-8") as fo:
            json.dump(fits, fo, ensure_ascii=False)
        return 0
    if a.cmd == "taps-fit":
        from .taps import TapLearner
        with open(a.taps, encoding="utf-8") as fi:
            taps = json.load(fi)
        learner = TapLearner(sigma=a.sigma, min_days=a.min_days)
        for key, v in taps.items():
            for t in v.get("starts", []):
                learner.add(key, t)
            for t in v.get("ends", []):
                learner.add(key, t, kind="end")
        fits = learner.fit({k: v["priorCycle"] for k, v in taps.items() if v.get("priorCycle")},
                           {k: v["lengthM"] for k, v in taps.items() if v.get("lengthM")})
        for key, kinds in sorted(fits.items()):
            for kind, bands in kinds.items():
                for band, f in sorted(bands.items()):
                    print(f"{'✅' if f['usable'] else '❌'} {key} {kind} 칸{band}: 주기 {f['cycle']:g}초 (확률 {f['prob']:.2f}) "
                          f"초록 {f['green']:g}초 · 켜짐 {f['inliers']}/{f['taps']} 맞음 · {f['days']}일")
        with open(a.out, "w", encoding="utf-8") as fo:
            json.dump(fits, fo, ensure_ascii=False)
        return 0

    if a.cmd == "fetch-plans":
        from .fetch import fetch_plans
        n = fetch_plans(a.out, a.key_env, a.region)
        print(f"저장: {n}줄 → {a.out}")
    elif a.cmd == "fit":
        rep = boundary_fit(PlanBook.from_csv(a.plans), read_observations(a.obs), a.tol)
        print("\n".join(rep.lines()))
    elif a.cmd == "calibrate":
        clock = SignalClock.from_police_plans(a.plans)
        learned = clock.calibrate(read_observations(a.obs))
        with open(a.out, "w", encoding="utf-8") as fo:
            json.dump(clock.profiles_to_json(), fo, ensure_ascii=False, indent=1)
        ok = sum(p.usable for p in learned)
        print(f"신호 {len(learned)}개를 맞춰 봄 — 계산 가능 {ok}개, 예측 불가 {len(learned) - ok}개 → {a.out}")
    else:
        clock = SignalClock.from_police_plans(a.plans)
        with open(a.profiles, encoding="utf-8") as fi:
            clock.load_profiles(json.load(fi))
        st = clock.state(a.name, a.signal, a.at or time.time())
        if st is None:
            print("예측 불가")
            return 1
        print(f"{'초록' if st.green else '빨강'} {st.remain_sec:g}초 남음 (계획 {st.plan_no}, 주기 {st.cycle}초)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
