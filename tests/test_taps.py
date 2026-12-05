import pytest

from seoul_crosswalk_signal import TapClock, TapLearner
from seoul_crosswalk_signal.taps import band_of

MIDNIGHT = 1_796_050_800.0           # 2026-12-01(화) 00:00 한국 시각
DAY = 86400.0


def _on(day: int, cycle: float, phase: float, hour: float, k: int = 0) -> float:
    """day날 hour시 다음 k번째 초록 켜짐 (에포크 초)."""
    base = MIDNIGHT + day * DAY
    n = (hour * 3600 - phase) // cycle + 1 + k
    return base + phase + n * cycle


def test_band_of_splits_the_day_where_plans_change():
    assert [band_of(h * 3600) for h in (0, 6.9, 7, 9.9, 10, 13, 17, 21, 23.9)] == [0, 0, 1, 1, 2, 3, 4, 5, 5]


def test_three_taps_on_different_days_find_the_cycle_and_predict_another_day():
    learner = TapLearner()
    for day, hour, jitter in ((0, 8.13, 0.6), (1, 8.41, -0.8), (2, 8.77, 0.3)):   # 날마다 조금씩 다른 때에 닿는다
        learner.add("A", _on(day, 150, 20, hour) + jitter)
    learner.add("A", _on(3, 150, 20, 8.6) + 40)          # 엉뚱한 기록 하나 (무단횡단 등)
    fits = learner.fit(length_m={"A": 18})
    f = fits["A"]["weekday"]["1"]
    assert f["cycle"] == 150 and f["usable"] and f["inliers"] == 3 and f["days"] == 3
    assert f["green"] == pytest.approx(25)               # 꺼짐 기록이 없으면 7초 + 18 m
    clock = TapClock(fits)
    t = _on(7, 150, 20, 9.2) + 5                         # 다음 주 화요일, 초록 켜지고 5초 뒤
    s = clock.state("A", t)
    assert s.green and s.remain_sec == pytest.approx(20, abs=1.5) and s.source == "taps"
    assert clock.state("A", MIDNIGHT + 7 * DAY + 18 * 3600) is None   # 저녁 칸은 배운 적이 없다
    assert clock.state("A", MIDNIGHT + 4 * DAY + 9 * 3600) is None    # 토요일: 주말은 배운 적이 없다


def test_taps_from_one_day_are_not_trusted_unless_someone_watched_on_the_spot():
    taps = [_on(0, 130, 47, 9, k) for k in range(3)]  # 같은 날 세 주기 연달아
    assert not TapLearner().fit_one([(t - MIDNIGHT, 0) for t in taps]).usable
    watched = TapLearner(min_days=1)
    for t in taps:
        watched.add("B", t)
        watched.add("B", t + 23, kind="end")
    f = watched.fit()["B"]["weekday"]["1"]
    assert f["usable"] and f["cycle"] == 130 and f["green"] == pytest.approx(23, abs=0.1)


def test_a_longer_cycle_is_not_mistaken_for_its_half():
    learner = TapLearner()
    for day, hour in enumerate((11.07, 11.31, 11.52, 11.88)):
        learner.add("C", _on(day, 120, 33, hour))
    f = learner.fit(length_m={"C": 15})["C"]["weekday"]["2"]
    assert f["cycle"] == 120 and f["usable"]


def test_taps_at_the_same_second_every_day_cannot_tell_the_cycle():
    """매일 같은 순간에만 기록되면 어느 주기로도 맞는다 — 주기를 정하지 않는다."""
    learner = TapLearner()
    for day in range(4):
        learner.add("D", _on(day, 150, 20, 8.5))
    assert not learner.fit()["D"]["weekday"]["1"]["usable"]


def test_a_nearby_intersection_cycle_helps_with_few_taps():
    one = [(_on(0, 140, 10, 8) - MIDNIGHT, 0), (_on(1, 140, 10, 8.4) - MIDNIGHT - DAY, 1)]
    without = TapLearner().fit_one(one)
    with_prior = TapLearner().fit_one(one, prior_cycle=140)
    assert with_prior.cycle == 140 and with_prior.prob > without.prob


def test_two_taps_are_enough_only_with_a_nearby_cycle():
    two = [(_on(0, 140, 10, 8) - MIDNIGHT + 0.4, MIDNIGHT), (_on(1, 140, 10, 8.4) - MIDNIGHT - DAY - 0.5, MIDNIGHT + DAY)]
    assert TapLearner().fit_one(two, prior_cycle=140, length_m=15).usable
    assert not TapLearner().fit_one(two, length_m=15).usable                 # 곁 주기 없이는 3번이 필요하다


def test_tap_clock_span_is_the_time_band():
    from seoul_crosswalk_signal.taps import TapClock
    midnight = 1_796_050_800.0     # 2026-12-01(화)
    clock = TapClock({"k": {"weekday": {"2": {"cycle": 120.0, "phase": 10.0, "green": 30.0, "usable": True}}}})
    assert clock.span("k", midnight + 11 * 3600) == (10 * 3600.0, 13 * 3600.0)
    assert clock.span("k", midnight + 15 * 3600) is None
