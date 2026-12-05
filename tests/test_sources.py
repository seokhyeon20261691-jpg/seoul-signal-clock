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


def _unknown_row(t: float, live_shift: float = 0.0) -> dict:
    """남은 시간을 "모름"(3600.1초)으로 주고 색만 맞는 C-ITS 응답 한 줄."""
    row = _row(t, live_shift)
    row["swPdsgRmdrCs"] = 36001
    return row


def _color_times(start: float, n: int) -> list[float]:
    """주기 위 서로 다른 자리 n곳 (초록 둘 포함, 바뀌는 순간에서 2초 넘게 떨어짐)."""
    offs = [PHASE + 10, PHASE + 60, PHASE + 90, PHASE + 15, PHASE + 100, PHASE + 40, PHASE + 70]
    return [start + i * 7 * CYCLE + offs[i % len(offs)] for i in range(n)]


def test_unknown_remain_is_checked_by_color_and_stops_calling():
    from seoul_crosswalk_signal.sources import COLOR_NEED
    signals = Signals(history=_clock())
    times = _color_times(MIDNIGHT + 9 * 3600, COLOR_NEED)
    for t in times[:-1]:
        assert signals.learn("77", _unknown_row(t)) == []      # 아직 판단하지 않는다
        assert signals.need_live("77", t)
    [(source, signal, check)] = signals.learn("77", _unknown_row(times[-1]))
    assert (source, signal, check.ok, check.how) == ("history", "swPdsg", True, "color")
    assert not signals.need_live("77", times[-1] + 60)
    assert signals.state("77", "swPdsg", times[-1] + 60, checked_only=True).source == "history"


def test_a_shifted_timetable_fails_the_color_check():
    from seoul_crosswalk_signal.sources import COLOR_FAIL
    signals = Signals(history=_clock())
    got, times = [], _color_times(MIDNIGHT + 9 * 3600, 6)
    for t in times:
        got += signals.learn("77", _unknown_row(t, live_shift=60))    # 실제가 반 주기 밀려 돈다
    assert got and not got[-1][2].ok and got[-1][2].how == "color"
    assert signals.state("77", "swPdsg", times[-1] + 60) is None     # 틀린 시간표는 쓰지 않는다
    assert COLOR_FAIL >= 2


def test_color_samples_near_a_change_are_not_counted():
    signals = Signals(history=_clock())
    edge = MIDNIGHT + 9 * 3600 + PHASE + GREEN - 1     # 시간표로 초록이 끝나기 1초 전
    for i in range(8):                                  # 실제는 이미 빨강이어도 경계 근처라 세지 않는다
        assert signals.learn("77", _unknown_row(edge + i * CYCLE, live_shift=-3)) == []


def test_explain_gives_the_timetable_span_and_the_last_good_check():
    segs = [{**SEG, "begin": 0, "finish": 7 * 3600}, {**SEG, "begin": 7 * 3600, "finish": 9 * 3600, "phase": PHASE + 0.5},
            {**SEG, "begin": 9 * 3600, "finish": 86400, "phase": PHASE + 40}]
    clock = HistoryClock.from_json({"schedules": {"weekday": {"77|swPdsg": segs}}})
    signals = Signals(history=clock)
    t = MIDNIGHT + 8 * 3600 + PHASE + 40
    got = signals.explain("77", "swPdsg", t)
    assert got["source"] == "history" and got["span"] == (0.0, 9 * 3600.0) and got["check"] is None   # 위상이 거의 같은 두 토막은 잇는다
    signals.learn("77", _row(t))
    assert signals.explain("77", "swPdsg", t + 60)["check"].ok
    assert clock.span("77", "swPdsg", MIDNIGHT + 10 * 3600) == (9 * 3600.0, 86400.0)
    assert signals.explain("78", "swPdsg", t) is None
