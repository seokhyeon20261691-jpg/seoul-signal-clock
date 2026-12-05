"""실시간 신호가 없는 신호등을 "초록이 켜진 순간" 몇 개로 배운다 (2026-12-04).

C-ITS 밖의 신호등(단일로 횡단보도 등)은 실시간도, 지난 날 기록도 없다. 그런데 서울 신호는 시간표대로 돌고
(매일 한국 시각 00:00 기준), 주기는 99%가 10초 단위다. 그래서 초록이 켜진 순간이 몇 개만 있으면
주기와 위상을 고를 수 있다.

    learner = TapLearner()
    learner.add("06-0000019357", 1796344980.4)              # 초록이 켜진 순간(에포크 초). 사람이 보거나 걸음에서 잡은 것
    learner.add("06-0000019357", 1796345110.2, kind="end")  # 꺼진 순간도 있으면 초록 길이를 배운다
    clock = TapClock(learner.fit(length_m={"06-0000019357": 16}))
    clock.state("06-0000019357", at)                         # State(..., source="taps") 또는 None

맞추는 법 (시간대 칸마다, 평일·주말 따로)
    주기 후보 60~200초(10초 간격)마다, 켜진 순간 하나하나를 기준 위상으로 놓아 본다.
    점수 = log 사전 확률(서울 평일 주기 분포, 곁 C-ITS 교차로의 주기를 알면 그쪽에 무게)
           + Σ log((1−ε)·C·N(어긋남; σ) + ε) − log C
        켜진 순간 하나가 들어맞을 가능성은 주기가 길수록 크다(C배): 그래야 120초 신호를 60초로 잘못 고르지 않는다.
        ε(15%)는 엉뚱한 기록(무단횡단, 늦은 출발, 그날만 다르게 돈 날)이 섞일 몫이다.
    가장 높은 주기의 확률이 0.9 이상이고, 들어맞는 기록이 3개 이상이고, 그것이 2일 이상에서 왔을 때만 쓴다.
    곁 C-ITS 교차로의 주기를 사전 확률로 주었고 그 주기를 골랐으면 들어맞는 기록 2개로 된다(min_taps_neighbor).
    (같은 날 기록만으로는 그날만 다르게 돈 날을 가를 수 없다. 사람이 그 자리에서 몇 주기를 지켜본 기록이면
    min_days=1로 둔다.)

검증 (2026-12-04, T Data 신호 이력 50일의 C-ITS 보행 신호를 "모르는 신호"로 놓고 흉내, 평일 1시간 칸):
    다른 날 3번(버튼, ±1초)   확신 67% → 그 안에서 주기 98%, 다른 날 초록 켜짐 ±4초 95%
    다른 날 5번(걸음, σ 3초)  확신 84% → 주기 97%, ±4초 90%
    (진짜 시간표를 그대로 써도 다른 날 ±4초 87~89%: 날마다 다르게 도는 날이 섞여 있다)
    곁 C-ITS 교차로(150 m 안) 주기를 주면 (평일 다른 칸 잣대: 다른 날 켜짐마다 ±4초 안 비율의 평균)
      다른 날 2번  확신 75% → ±4초 90%     다른 날 3번  확신 90% → 87%
      (이웃 주기 = 진짜 주기 76%. 이웃 위상을 그대로 쓰면 ±4초 17~26%뿐이라 위상은 기록에서 정한다)
초록 길이는 꺼진 순간이 있으면 그것으로, 없으면 경찰청 기준 보행 초록(7초 + 길이 m ÷ 1.0 m/s)으로 둔다.

시간대 칸: 평일 주기가 바뀌는 때가 07:00~07:30, 10:00~10:45, 13:00 근처에 몰린다(같은 검증). 그래서 칸 경계를
BANDS(0·7·10·13·17·21시)로 두고 칸을 넘어 섞지 않는다.
"""
from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import asdict, dataclass, field

from .clock import State, to_epoch
from .history import day_type, kst_midnight
from .wait import pedestrian_green

CANDIDATES = tuple(range(60, 201, 10))
# 서울 C-ITS 보행 신호의 평일 주기 분포 (T Data 신호 이력 50일, 10초 단위로 묶음)
CYCLE_PRIOR = {60: 0.0015, 70: 0.0043, 80: 0.0064, 90: 0.0053, 100: 0.0185, 110: 0.0306, 120: 0.0615, 130: 0.1179,
               140: 0.1532, 150: 0.1325, 160: 0.1862, 170: 0.1310, 180: 0.0586, 190: 0.0415, 200: 0.0313}
NEIGHBOR_WEIGHT = 0.9     # 곁 C-ITS 교차로(150 m 안)와 같은 주기일 확률 (같은 검증: 90%)
BANDS = (0, 7, 10, 13, 17, 21)   # 시간대 칸의 시작 시각(시)
SIGMA_SEC = 1.5           # 기록 하나의 흔들림. 사람이 누르면 약 1초, 걸음에서 잡으면 3초 (sigma로 바꾼다)
OUTLIER = 0.15
MIN_PROB = 0.9
MIN_TAPS = 3
MIN_TAPS_NEIGHBOR = 2   # 곁 C-ITS 교차로의 주기를 알면 이만큼으로 된다 (아래 검증)
MIN_DAYS = 2


def band_of(second: float) -> int:
    """자정부터 센 초 → 시간대 칸 번호."""
    hour = second / 3600
    return max(i for i, start in enumerate(BANDS) if hour >= start)


def _err(t: float, phase: float, cycle: float) -> float:
    return (t - phase + cycle / 2) % cycle - cycle / 2


@dataclass
class Fit:
    """한 신호등·요일 종류·시간대 칸의 배운 결과."""

    cycle: float
    phase: float        # 자정부터 센 초 기준, 초록이 켜지는 자리 (0 ≤ phase < cycle)
    green: float        # 초록 길이
    prob: float         # 이 주기일 확률
    taps: int           # 쓴 기록 수
    inliers: int        # 들어맞은 기록 수
    days: int           # 들어맞은 기록이 온 날 수
    usable: bool        # 확신 규칙을 넘었나

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class TapLearner:
    """신호등마다 켜진·꺼진 순간을 모아 시간대 칸마다 주기·위상을 고른다. 신호등 이름(key)은 무엇이든 된다
    (횡단보도관리번호 등)."""

    sigma: float = SIGMA_SEC
    outlier: float = OUTLIER
    min_prob: float = MIN_PROB
    min_taps: int = MIN_TAPS
    min_taps_neighbor: int = MIN_TAPS_NEIGHBOR
    min_days: int = MIN_DAYS
    starts: dict = field(default_factory=lambda: defaultdict(list))   # (key, 요일 종류, 칸) → [(자정부터 센 초, 날)]
    ends: dict = field(default_factory=lambda: defaultdict(list))

    def add(self, key: str, at, kind: str = "start") -> None:
        t = to_epoch(at)
        midnight = kst_midnight(t)
        second = t - midnight
        slot = (str(key), day_type(midnight), band_of(second))
        (self.starts if kind == "start" else self.ends)[slot].append((second, int(midnight)))

    def fit_one(self, starts: list[tuple[float, int]], ends: list[tuple[float, int]] = (),
                prior_cycle: float | None = None, length_m: float | None = None) -> Fit | None:
        """켜진 순간들(자정부터 센 초, 날) → Fit. 기록이 없으면 None."""
        if not starts:
            return None
        prior = dict(CYCLE_PRIOR)
        if prior_cycle is not None:
            near = min(CANDIDATES, key=lambda c: abs(c - prior_cycle))
            rest = 1 - NEIGHBOR_WEIGHT
            prior = {c: NEIGHBOR_WEIGHT if c == near else rest * p for c, p in CYCLE_PRIOR.items()}
        s, eps = self.sigma, self.outlier
        times = [t for t, _ in starts]
        scored = []
        for c in CANDIDATES:
            best = None
            for t0 in times:
                phase = t0 % c
                inl = [x for x in (_err(t, phase, c) for t in times) if abs(x) <= 2.5 * s]
                phase = (phase + sum(inl) / len(inl)) % c
                errs = [_err(t, phase, c) for t in times]
                ll = math.log(prior.get(c, 1e-4)) - math.log(c) + sum(
                    math.log((1 - eps) * c * math.exp(-x * x / (2 * s * s)) / (s * math.sqrt(2 * math.pi)) + eps)
                    for x in errs)
                if best is None or ll > best[0]:
                    best = (ll, c, phase, errs)
            scored.append(best)
        scored.sort(key=lambda r: r[0], reverse=True)
        top = scored[0][0]
        prob = 1 / sum(math.exp(r[0] - top) for r in scored)
        _, cycle, phase, errs = scored[0]
        hit = [i for i, x in enumerate(errs) if abs(x) <= 2.5 * s]
        days = len({starts[i][1] for i in hit})
        # 초록 길이: 꺼진 순간이 켜진 자리에서 얼마나 뒤인가(가운데 값). 없으면 보행 초록 공식
        greens = sorted(((t - phase) % cycle) for t, _ in ends)
        if greens:
            green = greens[len(greens) // 2]
        elif length_m:
            green = pedestrian_green(length_m)
        else:
            green = 0.0
        # 곁 교차로의 주기와 같은 주기를 골랐으면 기록이 적어도 된다: 주기는 곁에서 오고, 기록은 위상만 정하면 된다
        need = self.min_taps_neighbor if prior_cycle is not None and abs(cycle - prior_cycle) < 5 else self.min_taps
        usable = prob >= self.min_prob and len(hit) >= need and days >= self.min_days and 0 < green < cycle
        return Fit(float(cycle), round(phase, 2), round(green, 1), round(prob, 3), len(times), len(hit), days, usable)

    def fit(self, prior_cycles: dict[str, float] | None = None, length_m: dict[str, float] | None = None) -> dict:
        """모은 기록 전부 → {"신호등": {"weekday": {"칸": Fit 사전}, "weekend": {...}}} (TapClock이 읽는 모양)."""
        out: dict = {}
        for (key, kind, band), starts in self.starts.items():
            got = self.fit_one(starts, self.ends.get((key, kind, band), []),
                               (prior_cycles or {}).get(key), (length_m or {}).get(key))
            if got is not None:
                out.setdefault(key, {}).setdefault(kind, {})[str(band)] = got.to_dict()
        return out


class TapClock:
    """TapLearner.fit()의 결과로 지금 신호. 확신 규칙을 넘은 칸만 계산한다."""

    def __init__(self, fits: dict):
        self.fits = fits

    def keys(self) -> list[str]:
        return sorted(self.fits)

    def fit_at(self, key: str, at) -> dict | None:
        t = to_epoch(at)
        midnight = kst_midnight(t)
        got = self.fits.get(str(key), {}).get(day_type(midnight), {}).get(str(band_of(t - midnight)))
        return got if got and got.get("usable") else None

    def span(self, key: str, at) -> tuple[float, float] | None:
        """그 시각에 쓰는 배운 결과의 시간대 칸 (자정부터 센 시작 초, 끝 초). 배운 결과가 없으면 None."""
        if self.fit_at(key, at) is None:
            return None
        t = to_epoch(at)
        b = band_of(t - kst_midnight(t))
        return BANDS[b] * 3600.0, (BANDS[b + 1] * 3600.0 if b + 1 < len(BANDS) else 86400.0)

    def state(self, key: str, at) -> State | None:
        f = self.fit_at(key, at)
        if f is None:
            return None
        t = to_epoch(at)
        pos = (t - kst_midnight(t) - f["phase"]) % f["cycle"]
        green = pos < f["green"]
        remain = (f["green"] if green else f["cycle"]) - pos
        return State(green, round(remain, 1), int(round(f["cycle"])), "taps", "taps")
