"""명령줄.

    python -m seoul_signal_clock fit       --plans police_plan_rows.csv --obs observations.jsonl [--tol 2]
    python -m seoul_signal_clock calibrate --plans police_plan_rows.csv --obs observations.jsonl --out profiles.json
    python -m seoul_signal_clock fetch-plans --out police_plan_rows.csv [--region L01]   (환경 변수 DATA_GO_KR_KEY)
    python -m seoul_signal_clock state    --plans police_plan_rows.csv --profiles profiles.json 신촌현대백화점 swPdsg [--at "2026-12-03 12:30"]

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


def main(argv=None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(prog="seoul_signal_clock")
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
    a = ap.parse_args(argv)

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
