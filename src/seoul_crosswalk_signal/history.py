"""지난 날 신호 기록으로 교차로마다 시간표를 직접 만든다 (경찰청 시간표 없이). 2026-12-03.

자료: 서울 T Data "신호제어기 신호 및 잔여시간 정보" (data_id 10382, CC BY) — 전날 하루치가 날짜별 zip(CSV 한 개)으로 온다.
    교차로마다 약 1초 간격으로 실시간 API와 같은 값(방향·종류별 상태, 남은 시간 0.1초)이 찍혀 있다.
    하루치 CSV는 4 GB가 넘어서 압축을 풀지 않고 흘려 읽는다.

1. 바뀌는 순간 모으기 (read_changes)
    한 줄마다 "빨강, n초 남음" → n초 뒤 초록이 켜진다, "초록, n초 남음" → n초 뒤 초록이 꺼진다 (cits.changes와 같은 읽기).
    같은 순간을 가리키는 연속된 줄들을 하나로 묶어(JOIN_SEC 안) 평균한다. 줄이 MIN_SUPPORT보다 적은 묶음은 버린다.
    → 신호마다 그날의 [초록 켜짐 시각들], [초록 꺼짐 시각들] (그날 한국 시각 자정부터 센 초)
    남은 시간이 "모름"(36001 = 3600.1초)으로 오는 신호도 상태(빨강·초록)는 온다. 그런 신호는 상태가 바뀐 앞뒤 두 줄
    (FLIP_GAP_SEC 안)의 가운데를 바뀐 순간으로 쓴다. 2026-12-02 하루치에서 남은 시간을 아는 신호로 견주니
    48만 번 중 96%가 1초 안, 99%가 2초 안이었다(기록 간격 1초). 그날 69개 교차로 140개 신호가 대부분 "모름"이었다(680 숭실대입구역 포함).

2. 시간표 맞추기 (fit_signal)
    서울 신호기는 자정 기준으로 주기를 되풀이한다(경찰청 시간표 검증, README). 그래서 켜짐 시각 s_i는
        s_i = 위상 + 주기 × n_i   (n_i는 정수)
    로 놓인다. 이웃한 켜짐 사이의 간격으로 주기를 잡고, 같은 주기·위상이 이어지는 동안을 한 토막(Segment)으로 묶은 뒤
    토막마다 최소제곱으로 주기·위상을 다시 맞춘다. 초록 길이는 켜짐 → 다음 꺼짐 간격의 가운데 값.
    토막 안의 어긋남(rms)이 크면 감응 신호이거나 시간표대로 돌지 않는 것이라 쓰지 않는다(predict가 None).

3. 계산 (predict) — 같은 요일 종류의 다른 날, 같은 시각대 토막의 주기·위상으로 지금 신호와 남은 초.

4. 검증 (check) — 하루로 만든 시간표로 다른 날의 실제 켜짐·꺼짐 시각을 맞혀 본다 (±2초·±4초 안, 무작위 기준과 견줌).
"""
from __future__ import annotations

import csv
import datetime as dt
import io
import json
import math
import zipfile
from array import array
from dataclasses import asdict, dataclass
from statistics import median

from .cits import GREEN_WORD, MAX_REMAIN_SEC, MIN_REMAIN_SEC, RED_WORD
from .holidays_kr import is_holiday

DIRECTIONS = ("NT", "ET", "ST", "WT", "NE", "SE", "SW", "NW")
KST_SEC = 9 * 3600
DAY_SEC = 86400

JOIN_SEC = 2.0        # 이 안에서 같은 순간을 가리키는 줄들을 한 묶음으로
MIN_SUPPORT = 3       # 묶음의 줄이 이보다 적으면 버린다 (바뀌는 순간의 튀는 값)
CYCLE_MIN, CYCLE_MAX = 40.0, 300.0   # 서울 신호 주기로 볼 범위(초)
SAME_CYCLE_SEC = 1.5  # 이웃 간격이 지금 주기의 정수배에서 이만큼 안이면 같은 토막
SNAP_SEC = 0.3          # 맞춘 주기가 정수에서 이만큼 안이면 정수로 둔다
SNAP_RMS_SEC = 0.3      # 정수로 두어 rms가 이만큼까지 늘어도 받아들인다
MAX_SKIP = 3          # 켜짐을 놓친 것으로 볼 수 있는 최대 주기 수 (간격이 주기의 2~3배)
MIN_CYCLES = 6        # 이보다 짧은 토막은 버린다
MAX_RMS_SEC = 1.5     # 토막 안 어긋남이 이보다 크면 계산에 쓰지 않는다
SPAN_PHASE_SEC = 1.5  # span: 이웃 토막의 위상이 이만큼 안이면 같은 시간표로 본다
FLIP_GAP_SEC = 3.0    # 남은 시간을 모르는 신호: 상태가 바뀐 앞뒤 두 줄이 이만큼 안이면 그 가운데를 바뀐 순간으로 (오차 ≤ 절반)


def _signal_name(direction: str, kind: str = "PDSG") -> str:
    """"SW", "PDSG" → "swPdsg" (실시간 API의 이름과 같게)."""
    return direction.lower() + kind[0] + kind[1:].lower()


# ---------------------------------------------------------------- 1. 바뀌는 순간 모으기
class _Group:
    __slots__ = ("total", "n", "first")

    def __init__(self, t: float):
        self.total, self.n, self.first = t, 1, t

    @property
    def mean(self) -> float:
        return self.total / self.n


def kst_midnight(epoch: float) -> float:
    """그 순간이 속한 날의 한국 시각 자정 (에포크 초)."""
    return math.floor((epoch + KST_SEC) / DAY_SEC) * DAY_SEC - KST_SEC


def open_history_csv(path: str):
    """10382 zip(또는 풀어 둔 CSV)을 줄 단위로 연다. 압축을 풀어 디스크에 쓰지 않는다."""
    if path.lower().endswith(".zip"):
        z = zipfile.ZipFile(path)
        member = next(i for i in z.infolist() if i.filename.lower().endswith(".csv"))
        return io.TextIOWrapper(z.open(member), encoding="utf-8-sig", newline="")
    return open(path, encoding="utf-8-sig", newline="")


def read_changes(lines, kinds=("PDSG",), limit_rows: int | None = None, progress=None) -> tuple[float, dict]:
    """기록 CSV의 줄들 → (그날 자정(에포크 초), {(교차로 번호, 신호 이름): {"start": array, "end": array}}).

    시각은 그날 자정부터 센 초. 신호 이름은 "swPdsg"처럼 실시간 API와 같다.
    """
    reader = csv.reader(lines)
    head = next(reader)
    at = {name: i for i, name in enumerate(head)}
    i_time, i_itst = at["TRSM_UTC_TIME"], at["ITST_ID"]
    cols = []
    for d in DIRECTIONS:
        for k in kinds:
            r, s = at.get(f"{d}_{k}_RMDR_CS"), at.get(f"{d}_{k}_STAT_NM")
            if r is not None and s is not None:
                cols.append((_signal_name(d, k), r, s))
    open_groups: dict[tuple, _Group] = {}
    out: dict[tuple, dict] = {}
    flips: dict[tuple, dict] = {}       # 남은 시간을 모를 때 상태가 바뀐 순간들
    last: dict[tuple, tuple] = {}       # (교차로, 신호) → (시각, 초록?, 남은 시간 모름?)
    midnight = None

    def close(key, group):
        if group.n >= MIN_SUPPORT:
            itst, sig, kind = key
            out.setdefault((itst, sig), {"start": array("d"), "end": array("d")})[kind].append(group.mean - midnight)

    for n, row in enumerate(reader):
        if limit_rows is not None and n >= limit_rows:
            break
        if progress is not None and n % 2_000_000 == 0:
            progress(n)
        try:
            t = int(row[i_time]) / 1000
        except (ValueError, IndexError):
            continue
        if midnight is None:
            midnight = kst_midnight(t)
        itst = row[i_itst]
        for sig, ir, is_ in cols:
            raw, status = row[ir], row[is_]
            if not status:
                continue
            if GREEN_WORD in status:
                kind, green = "end", True
            elif status == RED_WORD:
                kind, green = "start", False
            else:
                last.pop((itst, sig), None)     # 꺼짐(dark)·정리 시간 등: 이어짐을 끊는다
                continue
            try:
                remain = int(raw) / 10 if raw else None
            except ValueError:
                remain = None
            unknown = remain is None or remain > MAX_REMAIN_SEC
            sk = (itst, sig)
            p = last.get(sk)
            if p is not None and p[1] != green and (unknown or p[2]) and 0 < t - p[0] <= FLIP_GAP_SEC:
                flips.setdefault(sk, {"start": array("d"), "end": array("d")})[
                    "start" if green else "end"].append((p[0] + t) / 2 - midnight)
            last[sk] = (t, green, unknown)
            if remain is None or not MIN_REMAIN_SEC <= remain <= MAX_REMAIN_SEC:
                continue
            when = t + remain
            key = (itst, sig, kind)
            g = open_groups.get(key)
            if g is not None and abs(when - g.mean) <= JOIN_SEC:
                g.total += when
                g.n += 1
            else:
                if g is not None:
                    close(key, g)
                open_groups[key] = _Group(when)
    for key, g in open_groups.items():
        close(key, g)
    for key, v in flips.items():          # 남은 시간으로 잡은 켜짐이 상태로 잡은 것의 절반도 안 되면 상태 쪽을 쓴다
        have = out.get(key)
        if have is None or len(have["start"]) * 2 < len(v["start"]):
            out[key] = v
    for v in out.values():
        for kind in ("start", "end"):
            v[kind] = array("d", sorted(v[kind]))
    return (midnight or 0.0), out


def save_changes(path: str, midnight: float, changes: dict) -> None:
    """바뀌는 순간들을 JSON 줄로 (교차로·신호마다 한 줄, 시각은 0.1초로 줄인다)."""
    with open(path, "w", encoding="utf-8") as f:
        f.write(json.dumps({"midnight": midnight}) + "\n")
        for (itst, sig), v in sorted(changes.items()):
            f.write(json.dumps({"itst": itst, "signal": sig, "start": [round(x, 1) for x in v["start"]],
                                "end": [round(x, 1) for x in v["end"]]}) + "\n")


def load_changes(path: str) -> tuple[float, dict]:
    with open(path, encoding="utf-8") as f:
        midnight = json.loads(f.readline())["midnight"]
        out = {}
        for line in f:
            r = json.loads(line)
            out[(r["itst"], r["signal"])] = {"start": r["start"], "end": r["end"]}
    return midnight, out


# ---------------------------------------------------------------- 2. 시간표 맞추기
@dataclass
class Segment:
    """하루 가운데 한 토막: 이 시각대에는 주기·위상이 일정하다."""

    begin: float     # 자정부터 센 초
    finish: float
    cycle: float     # 주기(초)
    phase: float     # 초록이 켜지는 자리: (켜짐 시각) mod 주기
    green: float     # 초록 길이(초). 모르면 0
    cycles: int      # 토막 안에서 본 켜짐 수
    rms: float       # 켜짐 시각이 맞춘 시간표에서 어긋난 정도(초)


def _fit_line(times: list[float], cycle: float) -> tuple[float, float, float]:
    """켜짐 시각들에 s = a + C n 을 최소제곱으로. (주기, 위상 mod 주기, rms)."""
    t0 = times[0]
    ns = [round((t - t0) / cycle) for t in times]
    k = len(times)
    mn, mt = sum(ns) / k, sum(times) / k
    sxx = sum((n - mn) ** 2 for n in ns)
    c = cycle if sxx == 0 else sum((n - mn) * (t - mt) for n, t in zip(ns, times)) / sxx
    a = mt - c * mn
    rms = math.sqrt(sum((t - (a + c * n)) ** 2 for n, t in zip(ns, times)) / k)
    return c, a % c, rms


def _snap_integer(times: list[float], cycle: float) -> tuple[float, float, float] | None:
    """서울 신호 주기는 정수(초)다(배포 토막의 92%가 정수 ±0.01초, 97%가 10초 배수). 맞춘 주기가 정수에 가까우면
    정수로 두고 위상을 토막의 켜짐들에서 다시 잡는다 → (주기, 위상 mod 주기, rms). 멀면 None.
    까닭: 맞춘 주기의 작은 오차(0.005~0.02초)에 자정부터의 주기 수(저녁이면 약 400)가 곱해져 위상이 몇 초씩 틀어졌다.
    그래서 같은 시간표가 날마다 다른 것으로 보여 저녁 칸이 버려졌다 (2026-12-04 Fable 검토: 저녁 교차로 63~66% → 73~77%)."""
    c = round(cycle)
    if abs(cycle - c) >= SNAP_SEC or c <= 0:
        return None
    t0 = times[0]
    offs = [t - c * round((t - t0) / c) for t in times]
    a = sum(offs) / len(offs)
    rms = math.sqrt(sum((o - a) ** 2 for o in offs) / len(offs))
    return float(c), a % c, rms


def _green_length(starts: list[float], ends, cycle: float) -> float:
    """켜짐마다 그 뒤 첫 꺼짐까지의 간격(주기보다 짧은 것)의 가운데 값."""
    out, j = [], 0
    ends = list(ends)
    for s in starts:
        while j < len(ends) and ends[j] <= s:
            j += 1
        if j < len(ends) and ends[j] - s < cycle:
            out.append(ends[j] - s)
    return median(out) if out else 0.0


def fit_signal(starts, ends) -> list[Segment]:
    """한 신호의 하루 켜짐·꺼짐 시각 → 토막들. 주기가 일정하게 되풀이되지 않는 때는 토막이 없다."""
    s = [float(x) for x in starts]
    segs: list[Segment] = []
    i = 0
    while i + 1 < len(s):
        gap = s[i + 1] - s[i]
        if not CYCLE_MIN <= gap <= CYCLE_MAX:
            i += 1
            continue
        cycle, members = gap, [s[i], s[i + 1]]
        j = i + 2
        while j < len(s):
            d = s[j] - members[-1]
            k = round(d / cycle)
            if 1 <= k <= MAX_SKIP and abs(d - k * cycle) <= SAME_CYCLE_SEC * k:
                members.append(s[j])
                if len(members) >= 4:   # 주기를 조금씩 다듬는다 (짧은 간격 하나로 잡은 값의 오차)
                    cycle = _fit_line(members[-12:], cycle)[0]
                j += 1
            else:
                break
        if len(members) >= MIN_CYCLES:
            c, phase, rms = _fit_line(members, cycle)
            snapped = _snap_integer(members, c)
            if snapped is not None and snapped[2] <= rms + SNAP_RMS_SEC:   # 정수로 둬도 거의 안 나빠지면 정수로
                c, phase, rms = snapped
            segs.append(Segment(begin=members[0], finish=members[-1] + c, cycle=round(c, 3), phase=round(phase, 2),
                                green=round(_green_length(members, ends, c), 1), cycles=len(members),
                                rms=round(rms, 2)))
            i = j
        else:
            i += 1
    return segs


def fit_day(changes: dict) -> dict:
    """하루의 모든 신호 → {"itst|signal": [Segment 사전, ...]} (JSON으로 둘 수 있게)."""
    out = {}
    for (itst, sig), v in changes.items():
        segs = fit_signal(v["start"], v["end"])
        if segs:
            out[f"{itst}|{sig}"] = [asdict(x) for x in segs]
    return out


# ---------------------------------------------------------------- 3. 계산
def segment_at(segs: list[dict], second: float, max_rms: float = MAX_RMS_SEC) -> dict | None:
    for seg in segs:
        if seg["begin"] <= second < seg["finish"]:
            return seg if seg["rms"] <= max_rms else None
    return None


def predict(schedule: dict, itst: str, signal: str, second: float) -> tuple[bool, float] | None:
    """그 시각(자정부터 센 초)의 (초록인가, 바뀌기까지 남은 초). 시간표가 없거나 믿을 수 없으면 None."""
    got = predict_segment(schedule.get(f"{itst}|{signal}") or [], second)
    return None if got is None else got[:2]


# ---------------------------------------------------------------- 4. 검증
def _err(t: float, anchor: float, cycle: float) -> float:
    """t가 anchor + cycle × 정수 에서 얼마나 떨어졌나 (-cycle/2 ~ cycle/2)."""
    return (t - anchor + cycle / 2) % cycle - cycle / 2


def check(schedule: dict, changes: dict, tolerances=(2.0, 4.0)) -> dict:
    """다른 날의 실제 켜짐·꺼짐 시각을 시간표로 맞혀 본다.

    시각마다 그 시각대 토막이 있으면(계산할 수 있으면) 켜짐은 위상, 꺼짐은 위상 + 초록에서 얼마나 떨어졌는지 잰다.
    무작위 기준: 같은 시각을 주기 위의 아무 자리로 옮겼을 때 맞는 비율 = 2 × 허용 / 주기.
    """
    total = covered = 0
    hit = {tol: 0 for tol in tolerances}
    base = {tol: 0.0 for tol in tolerances}
    per_signal = {}
    for (itst, sig), v in changes.items():
        segs = schedule.get(f"{itst}|{sig}") or []
        n_sig = ok_sig = 0
        for kind in ("start", "end"):
            for t in v[kind]:
                total += 1
                seg = segment_at(segs, t)
                if seg is None or (kind == "end" and seg["green"] <= 0):
                    continue
                covered += 1
                n_sig += 1
                anchor = seg["phase"] + (seg["green"] if kind == "end" else 0.0)
                e = abs(_err(t, anchor, seg["cycle"]))
                for tol in tolerances:
                    hit[tol] += e <= tol
                    base[tol] += min(1.0, 2 * tol / seg["cycle"])
                ok_sig += e <= tolerances[0]
        if n_sig:
            per_signal[f"{itst}|{sig}"] = (ok_sig, n_sig)
    return {
        "events": total, "covered": covered,
        "within": {str(t): (hit[t] / covered if covered else None) for t in tolerances},
        "random": {str(t): (base[t] / covered if covered else None) for t in tolerances},
        "signals": len(per_signal),
        "signals_mostly_right": sum(1 for ok, n in per_signal.values() if ok / n >= 0.8),
    }


def live_check(schedule: dict, changes: dict, every_sec: float = 3600.0, windows=(900.0, 3600.0, 10800.0),
               tol: float = 2.0) -> dict:
    """실시간으로 가끔 확인하면 얼마나 믿을 수 있나 (sources.Signals의 근거).

    신호마다 every_sec(1시간)마다 그 칸의 첫 바뀌는 순간을 "실시간 확인"으로 삼는다. 확인에서 tol 안이면 맞음.
    그 뒤 windows초 안에 일어난 바뀌는 순간들을 시간표로 맞혀, 확인이 맞았던 신호와 틀렸던 신호로 나눠 센다.
    돌려주는 것: {"all": [맞은 수, 센 수], "pass<=15m": [...], "fail<=15m": [...], ...}
    """
    out: dict[str, list[int]] = {"all": [0, 0]}
    for w in windows:
        out[f"pass<={w / 60:g}m"] = [0, 0]
        out[f"fail<={w / 60:g}m"] = [0, 0]
    for (itst, sig), v in changes.items():
        segs = schedule.get(f"{itst}|{sig}")
        if not segs:
            continue
        found = []
        for t, kind in sorted([(t, "start") for t in v["start"]] + [(t, "end") for t in v["end"]]):
            seg = segment_at(segs, t)
            if seg is None or (kind == "end" and seg["green"] <= 0):
                continue
            anchor = seg["phase"] + (seg["green"] if kind == "end" else 0.0)
            found.append((t, abs(_err(t, anchor, seg["cycle"])) <= tol))
        checks: dict[int, tuple[float, bool]] = {}
        for t, ok in found:
            checks.setdefault(int(t // every_sec), (t, ok))
        last = None
        for t, ok in found:
            out["all"][0] += ok
            out["all"][1] += 1
            k = int(t // every_sec)
            check = checks.get(k)
            if check is not None and check[0] < t:
                last = check
            if last is None:
                continue
            age = t - last[0]
            for w in windows:
                if age <= w:
                    tally = out[f"{'pass' if last[1] else 'fail'}<={w / 60:g}m"]
                    tally[0] += ok
                    tally[1] += 1
    return out


# ---------------------------------------------------------------- 5. 여러 날 합치기
SLOT_SEC = 900           # 하루를 이 칸(15분)으로 나눠 날마다의 값을 견준다
SAME_PHASE_SEC = 2.0     # 위상이 이 안이면 같은 시간표
MIN_DAYS = 2             # 이만큼의 날이 같은 값을 보여야 쓴다


def day_type(midnight: float) -> str:
    """그날(한국 시각 자정, 에포크 초)이 평일이면 "weekday", 토·일·공휴일이면 "weekend" (공휴일은 holidays_kr)."""
    if int((midnight + KST_SEC) // DAY_SEC + 3) % 7 >= 5:
        return "weekend"
    day = dt.date(1970, 1, 1) + dt.timedelta(days=int((midnight + KST_SEC) // DAY_SEC))
    return "weekend" if is_holiday(day) else "weekday"


def combine_days(schedules: list[dict], slot_sec: float = SLOT_SEC, min_days: int = MIN_DAYS,
                 max_rms: float = MAX_RMS_SEC) -> dict:
    """같은 요일 종류 여러 날의 시간표(fit_day) → 날마다 되풀이되는 것만 남긴 시간표 하나.

    칸(15분)마다 그 칸을 덮는 날들의 (주기, 위상, 초록)을 모아, 주기가 SAME_CYCLE_SEC·위상이 SAME_PHASE_SEC 안인
    무리 가운데 날 수가 가장 많은 것을 고른다. 그 무리의 날이 min_days보다 적거나, 그 칸을 덮는 날의 절반이 안 되면
    그 칸은 비운다(날마다 다르게 돈다 = 감응 신호 등). 이웃한 칸의 값이 같으면 한 토막으로 잇는다.
    토막에는 "days"(같은 값을 보인 날 수)와 "seen"(그 칸을 덮은 날 수)이 붙는다.
    """
    slots = int(DAY_SEC // slot_sec)
    out = {}
    for key in set().union(*schedules):
        picked = []
        for k in range(slots):
            a, b = k * slot_sec, (k + 1) * slot_sec
            votes = []
            for day in schedules:
                for seg in day.get(key, ()):
                    if seg["rms"] <= max_rms and seg["begin"] <= a and seg["finish"] >= b:
                        votes.append(seg)
                        break
            best = None
            for v in votes:
                same = [w for w in votes if abs(w["cycle"] - v["cycle"]) <= SAME_CYCLE_SEC
                        and abs(_err(w["phase"], v["phase"], v["cycle"])) <= SAME_PHASE_SEC]
                if best is None or len(same) > len(best):
                    best = same
            if best and len(best) >= min_days and 2 * len(best) >= len(votes):
                cycle = median(w["cycle"] for w in best)
                ref = best[0]["phase"]
                phase = (ref + median(_err(w["phase"], ref, cycle) for w in best)) % cycle
                greens = [w["green"] for w in best if w["green"] > 0]
                picked.append((k, round(cycle, 3), round(phase, 2), round(median(greens), 1) if greens else 0.0,
                               len(best), len(votes)))
            else:
                picked.append(None)
        segs: list[dict] = []
        for item in picked:
            if item is None:
                continue
            k, cycle, phase, green, days, seen = item
            last = segs[-1] if segs else None
            if (last is not None and last["finish"] == k * slot_sec and abs(last["cycle"] - cycle) <= SAME_CYCLE_SEC
                    and abs(_err(phase, last["phase"], cycle)) <= SAME_PHASE_SEC):
                last["finish"] = (k + 1) * slot_sec
                last["days"], last["seen"] = min(last["days"], days), max(last["seen"], seen)
            else:
                segs.append({"begin": k * slot_sec, "finish": (k + 1) * slot_sec, "cycle": cycle, "phase": phase,
                             "green": green, "cycles": 0, "rms": 0.0, "days": days, "seen": seen})
        if segs:
            out[key] = segs
    return out


# ---------------------------------------------------------------- 6. 시계로 쓰기
class HistoryClock:
    """history-combine이 만든 시간표({"schedules": {"weekday": {...}, "weekend": {...}}})로 지금 신호.

        clock = HistoryClock.load("signal_history.json")
        clock.state("1234", "swPdsg", at="2026-12-04 08:30")   # State(green, remain_sec, cycle, plan_no="weekday", source="history")

    교차로는 이름이 아니라 C-ITS 교차로 번호(itstId)로 찾는다. 하루치 시간표(fit_day) 하나만 있는 예전 모양
    {"dayType": "weekday", "schedule": {...}}이나 fit_day 결과 그대로도 읽는다(그때는 요일 종류를 가리지 않는다).
    """

    def __init__(self, schedules: dict[str, dict], max_rms: float = MAX_RMS_SEC):
        self.schedules = schedules            # {"weekday" | "weekend" | "any": {"교차로|신호": [토막, ...]}}
        self.max_rms = max_rms
        self._signals: dict[str, list[str]] = {}
        for schedule in schedules.values():
            for key in schedule:
                itst, signal = key.split("|", 1)
                names = self._signals.setdefault(itst, [])
                if signal not in names:
                    names.append(signal)

    @classmethod
    def from_json(cls, data: dict) -> "HistoryClock":
        if "schedules" in data:
            return cls(data["schedules"])
        if "schedule" in data:
            return cls({data.get("dayType", "any"): data["schedule"]})
        return cls({"any": data})

    @classmethod
    def load(cls, path: str) -> "HistoryClock":
        with open(path, encoding="utf-8") as f:
            return cls.from_json(json.load(f))

    def signals(self, itst: str) -> list[str]:
        return sorted(self._signals.get(str(itst), []))

    def span(self, itst: str, signal: str, at) -> tuple[float, float] | None:
        """그 시각에 쓰는 시간표가 이어지는 동안 (자정부터 센 시작 초, 끝 초). 화면에 "19:30–21:00 시간표"로 보여 줄 때 쓴다.
        주기가 같고 위상이 SPAN_PHASE_SEC 안인 이웃 토막은 하나로 잇는다(여러 날 합치기가 15분 칸으로 끊어 둔 것). 없으면 None."""
        from .clock import to_epoch
        t = to_epoch(at)
        midnight = kst_midnight(t)
        schedule = self.schedules.get(day_type(midnight), self.schedules.get("any"))
        segs = sorted((schedule or {}).get(f"{itst}|{signal}") or [], key=lambda x: x["begin"])
        second = t - midnight
        i = next((k for k, x in enumerate(segs) if x["begin"] <= second < x["finish"] and x["rms"] <= self.max_rms), None)
        if i is None:
            return None
        same = lambda x, y: (x["finish"] == y["begin"] and abs(x["cycle"] - y["cycle"]) < 0.5
                             and abs(_err(x["phase"], y["phase"], x["cycle"])) <= SPAN_PHASE_SEC)
        lo = hi = i
        while lo > 0 and same(segs[lo - 1], segs[lo]):
            lo -= 1
        while hi + 1 < len(segs) and same(segs[hi], segs[hi + 1]):
            hi += 1
        return float(segs[lo]["begin"]), float(segs[hi]["finish"])

    def state(self, itst: str, signal: str, at):
        """그 시각의 신호(State). 그 요일 종류·시각대의 토막이 없거나 믿을 수 없으면 None."""
        from .clock import State, to_epoch
        t = to_epoch(at)
        midnight = kst_midnight(t)
        kind = day_type(midnight)
        schedule = self.schedules.get(kind, self.schedules.get("any"))
        if schedule is None:
            return None
        got = predict_segment(schedule.get(f"{itst}|{signal}") or [], t - midnight, self.max_rms)
        if got is None:
            return None
        green, remain, cycle = got
        return State(green, round(remain, 1), int(round(cycle)), kind if kind in self.schedules else "any", "history")


def predict_segment(segs: list[dict], second: float, max_rms: float = MAX_RMS_SEC) -> tuple[bool, float, float] | None:
    """토막들로 그 시각(자정부터 센 초)의 (초록인가, 바뀌기까지 남은 초, 주기). predict와 같되 토막 목록을 받는다."""
    seg = segment_at(segs, second, max_rms)
    if seg is None or seg["green"] <= 0:
        return None
    pos = (second - seg["phase"]) % seg["cycle"]
    if pos < seg["green"]:
        return True, seg["green"] - pos, seg["cycle"]
    return False, seg["cycle"] - pos, seg["cycle"]
