"""걷는 사람에게서 잡은 기록을 진짜 신호와 견줘 감지기를 맞춘다 (2026-12-04).

폰이 걸음에서 잡은 "서 있다가 출발한 순간"(start)은 초록이 켜진 순간보다 사람이 반응하는 만큼 늦고,
위치(GPS)가 흔들리는 만큼 퍼진다. 실시간이 없는 신호등을 배울 때(taps·mixed) 그 늦음을 빼고 그 퍼짐을 σ로 쓴다.
그 값은 진짜 신호를 아는 곳 — C-ITS 교차로 곁 횡단보도 — 에서 잰다:

    cal = calibrate({"1234": [출발 순간(에포크 초), ...]}, history.schedules, passes={"1234": [그냥 건넌 순간, ...]})
    cal.reaction   # 늦음의 가운데 값 (초)
    cal.sigma      # 퍼짐 (MAD × 1.4826, 엉뚱한 기록에 덜 흔들린다)
    cal.pass_green # 그냥 건넌 순간이 정말 초록이었던 비율

어느 횡단보도(어느 방향 보행 신호)인지 모르는 기록도 쓸 수 있게, 교차로의 보행 신호 가운데 그 교차로의 기록과
가장 잘 맞는(어긋남의 가운데 값이 가장 작은) 것을 고른다. 그래서 늦음은 0 쪽으로 조금(흉내: 1.5초 → 1.3초) 치우친다.
어느 신호와도 max_median_sec 넘게 어긋나는 교차로는 뺀다(그 교차로의 신호가 아닌 기록이 섞인 것이다).
"""
from __future__ import annotations

from dataclasses import asdict, dataclass

from .history import day_type, kst_midnight


@dataclass
class Calibration:
    reaction: float       # 초록 켜짐 → 걷기 시작까지 (초, 가운데 값)
    sigma: float          # 퍼짐 (초)
    outliers: float       # 가운데 값에서 8초 넘게 어긋난 몫
    n: int                # 쓴 start 수
    keys: int             # 쓴 교차로 수
    passes: int = 0       # 견준 pass 수
    pass_green: float | None = None

    def to_dict(self) -> dict:
        return asdict(self)


def _segment(schedules: dict, signal_key: str, at: float):
    midnight = kst_midnight(at)
    for seg in schedules.get(day_type(midnight), {}).get(signal_key, []):
        if seg["begin"] <= at - midnight < seg["finish"]:
            return midnight, seg
    return midnight, None


def onset_error(schedules: dict, signal_key: str, at: float) -> float | None:
    """at이 그 신호의 가장 가까운 초록 켜짐에서 몇 초 뒤인가(앞이면 음수). 그 시각 시간표가 없으면 None.
    signal_key는 "교차로|신호" (history-combine 시간표의 키)."""
    midnight, seg = _segment(schedules, signal_key, at)
    if seg is None:
        return None
    c = float(seg["cycle"])
    return (at - midnight - float(seg["phase"]) + c / 2) % c - c / 2


def was_green(schedules: dict, signal_key: str, at: float) -> bool | None:
    """at에 그 신호가 초록이었나. 그 시각 시간표가 없으면 None."""
    midnight, seg = _segment(schedules, signal_key, at)
    if seg is None:
        return None
    return (at - midnight - float(seg["phase"])) % float(seg["cycle"]) < float(seg["green"])


def calibrate(starts: dict[str, list[float]], schedules: dict, passes: dict[str, list[float]] | None = None,
              min_per_key: int = 5, min_events: int = 30, max_median_sec: float = 8.0,
              itst_of=None) -> Calibration | None:
    """묶음 → 그 묶음에서 잡은 start 시각들(에포크 초). schedules: HistoryClock.schedules. 모자라면 None.

    묶음은 기본으로 교차로 번호다. 횡단보도마다 따로 묶으면 더 좋다(횡단보도 하나 = 보행 신호 하나라 고르기가 맞다):
    그때는 itst_of(묶음) → 교차로 번호(없으면 None)를 준다."""
    residuals: list[float] = []
    used, seen, green = 0, 0, 0
    for group, times in starts.items():
        itst = itst_of(group) if itst_of else group
        if itst is None or len(times) < min_per_key:
            continue
        names = {k for kind in schedules.values() for k in kind
                 if k.startswith(f"{itst}|") and k.endswith("Pdsg")}
        best = None
        for name in sorted(names):
            res = [r for r in (onset_error(schedules, name, t) for t in times) if r is not None]
            if len(res) >= min_per_key:
                med = sorted(abs(r) for r in res)[len(res) // 2]
                if best is None or med < best[0]:
                    best = (med, res, name)
        if best is None or best[0] > max_median_sec:
            continue
        residuals += best[1]
        used += 1
        for t in (passes or {}).get(group, []):
            g = was_green(schedules, best[2], t)
            if g is not None:
                seen += 1
                green += g
    if len(residuals) < min_events:
        return None
    rs = sorted(residuals)
    med = rs[len(rs) // 2]
    mad = sorted(abs(r - med) for r in rs)[len(rs) // 2]
    return Calibration(round(med, 2), round(1.4826 * mad, 2), round(sum(abs(r - med) > 8 for r in rs) / len(rs), 3),
                       len(rs), used, seen, round(green / seen, 3) if seen else None)
