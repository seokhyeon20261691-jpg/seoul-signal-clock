"""probe: 정해진 주기로 도는 가짜 신호를 API처럼 불러 보며 (주기, 초록, 시작점)을 되찾는지."""
import random

import pytest

pytest.importorskip("numpy")

from seoul_crosswalk_signal import probe  # noqa: E402

T0 = 8 * 3600.0


class Fake:
    """신호마다 (C, G, φ). skip이 있으면 그 비율만큼 초록을 건너뛴다(버튼식 흉내)."""

    def __init__(self, plans, status_only=(), skip=None, seed=0):
        self.plans = plans
        self.status_only = set(status_only)
        self.skip = skip or {}
        self.rng = random.Random(seed)
        self._skipped = {}

    def _green(self, k, t):
        c, g, phi = self.plans[k]
        n = int((t - phi) // c)
        if k in self.skip:
            key = (k, n)
            if key not in self._skipped:
                self._skipped[key] = self.rng.random() < self.skip[k]
            if self._skipped[key]:
                return False, phi + (n + 1) * c - t
        pos = (t - phi) % c
        return (True, g - pos) if pos < g else (False, c - pos)

    def call(self, t):
        stamp = t - 1.0
        out = {}
        for k in self.plans:
            green, remain = self._green(k, stamp)
            out[k] = (stamp, green, None if k in self.status_only or remain < 2 else remain)
        return out


def run(fake, prior=None, status_only=()):
    keys = sorted(fake.plans)
    pr = probe.Probe(keys, prior or {}, t0=T0, status_only=status_only)
    calls = 0
    while True:
        t = pr.next_call()
        if t is None:
            break
        pr.observe(fake.call(t))
        calls += 1
        assert calls <= probe.MAX_CALLS + 2
    return pr.plans(), calls


def same(plan, want):
    c, g, phi = want
    return plan["cycle"] == c and abs(plan["green"] - g) <= 2 and abs(probe._err(plan["phase"], phi, c)) <= 2


def test_remain_signals_come_back_with_few_calls():
    plans = {"1|a": (130, 30, 10.0), "1|b": (130, 25, 75.0), "2|a": (150, 40, 33.0)}
    got, calls = run(Fake(plans))
    assert calls <= probe.MAX_CALLS
    for k, want in plans.items():
        assert k in got and same(got[k], want), (k, got.get(k))


def test_status_only_signal_rides_on_its_sibling_cycle():
    # 680처럼 색만 주는 신호 — 남은 시간을 주는 형제가 주기를 알려 주면 색만으로도 φ·G가 좁혀진다
    plans = {"1|a": (130, 30, 10.0), "1|b": (130, 25, 75.0), "1|c": (130, 20, 40.0)}
    fake = Fake(plans, status_only={"1|c"})
    got, _ = run(fake, status_only={"1|c"})
    assert "1|a" in got and same(got["1|a"], plans["1|a"])
    if "1|c" in got:          # 채웠다면 맞아야 한다 (못 채우는 것은 괜찮다)
        assert same(got["1|c"], plans["1|c"]), got["1|c"]
        assert got["1|c"]["how"] == "color"


def test_status_only_intersection_fills_over_two_days():
    # 680처럼 교차로 신호가 모두 색만 줄 때: 하루로는 모자라도 둘째 날 첫날 값을 이어 받으면 ±2초로 정해진다
    plans = {"9|a": (160, 41, 41.6), "9|b": (160, 28, 136.6)}
    prior = {k: [{"begin": T0 - 3600, "finish": T0, "cycle": 160, "phase": 0.0, "green": g, "rms": 0.5}]
             for k, (_, g, _) in plans.items()}
    earlier, got = None, {}
    for day, t0 in enumerate((T0, T0 + 700)):
        fake = Fake(plans, status_only=set(plans), seed=day)
        pr = probe.Probe(sorted(plans), prior, t0=t0, status_only=set(plans), earlier=earlier)
        while (t := pr.next_call()) is not None:
            pr.observe(fake.call(t))
        earlier, got = pr.obs, pr.plans()
    for k, want in plans.items():
        assert k in got and same(got[k], want), (k, got.get(k))
        assert got[k]["how"] == "color"


def test_push_button_signal_is_not_published():
    # 초록을 자주 건너뛰는 신호는 확인 호출에서 걸러져 내놓지 않거나, 내놓더라도 켜지는 때는 맞아야 한다
    plans = {"1|a": (130, 30, 10.0), "1|b": (130, 25, 75.0)}
    fake = Fake(plans, skip={"1|b": 0.5}, seed=3)
    got, _ = run(fake)
    assert "1|a" in got and same(got["1|a"], plans["1|a"])
    if "1|b" in got:
        assert got["1|b"]["cycle"] == 130 and abs(probe._err(got["1|b"]["phase"], 75.0, 130)) <= 2


def test_prior_cycle_from_timetable_is_used():
    # 시간표의 이웃 시간대가 같은 주기면 그 주기를 먼저 믿는다 (C/2 같은 헷갈림을 줄인다)
    plans = {"1|a": (130, 30, 10.0), "1|b": (130, 25, 75.0)}
    prior = {k: [{"begin": T0 - 3600, "finish": T0, "cycle": 130, "phase": phi, "green": g, "rms": 0.3}]
             for k, (_, g, phi) in plans.items()}
    got, calls = run(Fake(plans), prior=prior)
    for k, want in plans.items():
        assert k in got and same(got[k], want)


def test_rows_from_cits_and_segments():
    midnight = 1764860400.0   # 아무 날 자정 (에포크 초)
    row = {"itstId": "680", "trsmUtcTime": (midnight + 100.0) * 1000,
           "etPdsgStatNm": "protected-Movement-Allowed", "etPdsgRmdrCs": 3600.1 * 10,
           "sePdsgStatNm": "stop-And-Remain", "sePdsgRmdrCs": 125,
           "nePdsgStatNm": "protected-clearance", "nePdsgRmdrCs": 30,
           "etStsgStatNm": "stop-And-Remain", "etStsgRmdrCs": 50}
    got = probe.rows_from_cits([row], midnight)
    assert got == {"680|etPdsg": (100.0, True, None), "680|sePdsg": (100.0, False, 12.5)}
    segs = probe.segments({"680|etPdsg": {"cycle": 160.0, "green": 41.0, "phase": 41.6, "how": "color"}},
                          75600, 77400, days=2)
    seg = segs["680|etPdsg"][0]
    assert seg["source"] == "probe" and seg["days"] == 2 and seg["cycles"] == 11 and seg["how"] == "color"


def test_status_only_intersection_in_one_day_with_more_calls():
    # 하루에 끝내야 하면(자주 쓰는 680 같은 곳) 호출 상한을 24로 늘린다 — 20번 남짓이면 정해진다
    plans = {"9|a": (160, 41, 41.6), "9|b": (160, 28, 136.6)}
    prior = {k: [{"begin": T0 - 3600, "finish": T0, "cycle": 160, "phase": 0.0, "green": g, "rms": 0.5}]
             for k, (_, g, _) in plans.items()}
    fake = Fake(plans, status_only=set(plans), seed=1)
    pr = probe.Probe(sorted(plans), prior, t0=T0 + 500, status_only=set(plans), max_calls=24)
    while (t := pr.next_call()) is not None:
        pr.observe(fake.call(t))
    assert pr.calls <= 24
    got = pr.plans()
    for k, want in plans.items():
        assert k in got and same(got[k], want), (k, got.get(k))


def test_changed_plan_since_earlier_day_is_measured_again():
    # 지난 날과 시작점이 달라졌으면(계획 변경) 지난 날 값을 버리고 오늘 값으로 다시 잰다 (페이블 검토)
    old = {"1|a": (130, 30, 10.0), "1|b": (130, 25, 75.0)}
    new = {"1|a": (130, 30, 30.0), "1|b": (130, 25, 95.0)}
    first = probe.Probe(sorted(old), {}, t0=T0)
    fake = Fake(old)
    while (t := first.next_call()) is not None:
        first.observe(fake.call(t))
    pr = probe.Probe(sorted(new), {}, t0=T0 + 300, earlier=first.obs)
    fake = Fake(new)
    while (t := pr.next_call()) is not None:
        pr.observe(fake.call(t))
    got = pr.plans()
    for k, want in new.items():
        assert k in got and same(got[k], want), (k, got.get(k))


def test_signal_missing_from_confirm_calls_is_not_published():
    plans = {"1|a": (130, 30, 10.0), "1|b": (130, 25, 75.0)}
    fake = Fake(plans)
    pr = probe.Probe(sorted(plans), {}, t0=T0)
    while (t := pr.next_call()) is not None:
        rows = fake.call(t)
        if pr.locked is not None:
            rows.pop("1|b")          # 확인 호출 응답에 1|b가 빠졌다
        pr.observe(rows)
    got = pr.plans()
    assert "1|a" in got and "1|b" not in got
