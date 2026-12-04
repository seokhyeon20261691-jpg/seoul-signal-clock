import pytest

from seoul_crosswalk_signal import HistoryClock, Signals, State
from seoul_crosswalk_signal.sources import FRESH_SEC

MIDNIGHT = 1_796_050_800.0           # 2026-12-01(화) 00:00 한국 시각
CYCLE, PHASE, GREEN = 120.0, 30.0, 25.0
SEG = {"begin": 0, "finish": 86400, "cycle": CYCLE, "phase": PHASE, "green": GREEN, "cycles": 0, "rms": 0.0}


def _clock() -> HistoryClock:
    return HistoryClock.from_json({"schedules": {"weekday": {"77|swPdsg": [SEG]}}})


def _row(t: float, live_shift: float = 0.0) -> dict:
    """t에 받은 C-ITS 응답 한 줄. 실제 신호가 시간표보다 live_shift초 늦게 돈다."""
    pos = (t - MIDNIGHT - live_shift - PHASE) % CYCLE
    green = pos < GREEN
    remain = (GREEN if green else CYCLE) - pos
    return {"trsmUtcTime": t * 1000, "swPdsgStatNm": "protected-Movement-Allowed" if green else "stop-And-Remain",
            "swPdsgRmdrCs": round(remain * 10)}


class FakePolice:
    """경찰청 시계 대신: 시간표보다 늘 4초 늦게 도는 계산."""

    def signals(self, name):
        return ["swPdsg"]

    def state(self, name, signal, at):
        pos = (at - MIDNIGHT - 4 - PHASE) % CYCLE
        green = pos < GREEN
        return State(green, round((GREEN if green else CYCLE) - pos, 1), int(CYCLE), "1")


def test_history_clock_state_uses_the_day_type_and_marks_the_source():
    clock = _clock()
    s = clock.state("77", "swPdsg", MIDNIGHT + 9 * 3600 + PHASE + 10)
    assert s.green and s.remain_sec == pytest.approx(GREEN - 10) and s.source == "history" and s.plan_no == "weekday"
    assert clock.state("77", "swPdsg", MIDNIGHT + 4 * 86400 + 9 * 3600) is None    # 토요일: 주말 시간표가 없다
    assert clock.signals("77") == ["swPdsg"] and clock.signals("78") == []
    old = HistoryClock.from_json({"77|swPdsg": [SEG]})                              # fit_day 결과 그대로
    assert old.state("77", "swPdsg", MIDNIGHT + 4 * 86400 + 9 * 3600 + PHASE + 30).green is False


def test_a_matching_live_row_lets_the_clock_answer_without_calling_again():
    signals = Signals(history=_clock())
    t = MIDNIGHT + 9 * 3600 + PHASE + 40          # 빨강, 80초 남음
    assert signals.need_live("77", t)              # 아직 확인하지 않았다
    [(source, signal, check)] = signals.learn("77", _row(t))
    assert (source, signal, check.ok) == ("history", "swPdsg", True) and check.error == pytest.approx(0, abs=0.1)
    assert not signals.need_live("77", t + 3600)
    assert signals.state("77", "swPdsg", t + 3600, checked_only=True).source == "history"
    assert signals.need_live("77", t + FRESH_SEC + 1)   # 확인한 지 오래됐다


def test_a_live_row_of_the_other_color_is_compared_with_the_next_change():
    signals = Signals(history=_clock())
    t = MIDNIGHT + 9 * 3600 + PHASE + GREEN - 1    # 시간표로는 초록 끝 1초 전, 실제는 3초 일찍 돌아 이미 빨강
    [(_, _, check)] = signals.learn("77", _row(t, live_shift=-3))
    assert check.error == pytest.approx(-3, abs=0.6) and not check.ok


def test_a_wrong_source_is_skipped_and_the_other_one_is_used():
    signals = Signals(history=_clock(), police=FakePolice(), names={"77": "어느교차로"})
    t = MIDNIGHT + 9 * 3600 + PHASE + 40
    assert signals.state("77", "swPdsg", t).source == "history"     # 확인 전: history가 먼저
    got = {source: c for source, _, c in signals.learn("77", _row(t, live_shift=4))}   # 실제는 4초 늦다 = police가 맞다
    assert not got["history"].ok and got["police"].ok
    assert signals.state("77", "swPdsg", t + 60).source == "police"
    assert not signals.need_live("77", t + 60)


def test_when_every_source_is_wrong_the_clock_says_nothing():
    signals = Signals(history=_clock())
    t = MIDNIGHT + 9 * 3600 + PHASE + 40
    signals.learn("77", _row(t, live_shift=15))
    assert signals.state("77", "swPdsg", t + 60) is None and signals.need_live("77", t + 60)
