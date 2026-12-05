import io

import pytest

from seoul_crosswalk_signal import history

MIDNIGHT = 1_796_050_800.0           # 2026-12-01 00:00 한국 시각 (에포크 초)
CYCLE, PHASE, GREEN = 120.0, 30.0, 25.0


def _row(t: float, status: str, remain: float) -> str:
    return f"{int((MIDNIGHT + t) * 1000)},77,{status},{round(remain * 10)}\n"


def _history_csv(begin: float, finish: float) -> io.StringIO:
    """교차로 77의 남서 보행 신호가 주기 120초, 위상 30초, 초록 25초로 도는 기록 (3초마다 한 줄)."""
    lines = ["TRSM_UTC_TIME,ITST_ID,SW_PDSG_STAT_NM,SW_PDSG_RMDR_CS\n"]
    t = begin
    while t < finish:
        pos = (t - PHASE) % CYCLE
        if pos < GREEN:
            lines.append(_row(t, "protected-Movement-Allowed", GREEN - pos))
        else:
            lines.append(_row(t, "stop-And-Remain", CYCLE - pos))
        t += 3.0
    return io.StringIO("".join(lines))


def test_read_fit_and_predict_a_fixed_time_signal():
    midnight, changes = history.read_changes(_history_csv(8 * 3600, 10 * 3600))
    assert midnight == MIDNIGHT
    v = changes[("77", "swPdsg")]
    assert len(v["start"]) >= 55 and all(abs((s - PHASE) % CYCLE) < 0.2 or abs((s - PHASE) % CYCLE - CYCLE) < 0.2
                                         for s in v["start"])
    schedule = history.fit_day(changes)
    (seg,) = schedule["77|swPdsg"]
    assert seg["cycle"] == pytest.approx(CYCLE, abs=0.05) and seg["green"] == pytest.approx(GREEN, abs=0.2)
    green, remain = history.predict(schedule, "77", "swPdsg", 9 * 3600 + PHASE + 10)
    assert green and remain == pytest.approx(GREEN - 10, abs=0.5)
    assert history.predict(schedule, "77", "swPdsg", 20 * 3600) is None     # 그 시각대 토막이 없다


def test_check_on_another_day_and_round_trip(tmp_path):
    midnight, day1 = history.read_changes(_history_csv(8 * 3600, 10 * 3600))
    _, day2 = history.read_changes(_history_csv(8 * 3600 + 600, 9 * 3600))
    path = tmp_path / "changes.jsonl"
    history.save_changes(str(path), midnight, day2)
    assert history.load_changes(str(path))[0] == midnight
    rep = history.check(history.fit_day(day1), history.load_changes(str(path))[1])
    assert rep["covered"] == rep["events"] > 0
    assert rep["within"]["2.0"] == 1.0 and rep["random"]["2.0"] == pytest.approx(4 / CYCLE)
    assert rep["signals_mostly_right"] == 1


def test_irregular_signal_has_no_schedule():
    # 켜짐 간격이 들쭉날쭉하면(감응 신호) 토막을 만들지 않는다
    starts = [0, 70, 160, 215, 330, 390, 500, 545, 640]
    assert history.fit_signal(starts, []) == []


def _seg(begin, finish, cycle, phase, green=25.0, rms=0.3):
    return {"begin": begin, "finish": finish, "cycle": cycle, "phase": phase, "green": green, "cycles": 10, "rms": rms}


def test_day_type():
    assert history.day_type(MIDNIGHT) == "weekday"                 # 2026-12-01 화
    assert history.day_type(MIDNIGHT + 4 * 86400) == "weekend"     # 12-05 토
    assert history.day_type(MIDNIGHT + 6 * 86400) == "weekday"     # 12-07 월


def test_combine_days_keeps_what_repeats_and_joins_slots():
    day1 = {"1|swPdsg": [_seg(8 * 3600, 10 * 3600, 120.0, 30.0)], "2|ntPdsg": [_seg(8 * 3600, 9 * 3600, 100.0, 10.0)]}
    day2 = {"1|swPdsg": [_seg(9 * 3600, 11 * 3600, 120.2, 30.8)], "2|ntPdsg": [_seg(8 * 3600, 9 * 3600, 100.0, 60.0)]}
    day3 = {"1|swPdsg": [_seg(8 * 3600, 9 * 3600, 150.0, 5.0)]}
    got = history.combine_days([day1, day2, day3])
    (seg,) = got["1|swPdsg"]                       # 9~10시만 두 날이 같다 (8시는 day1·day3가 다르다)
    assert (seg["begin"], seg["finish"], seg["days"]) == (9 * 3600, 10 * 3600, 2)
    assert seg["cycle"] == pytest.approx(120.1, abs=0.01) and seg["phase"] == pytest.approx(30.4, abs=0.01)
    assert "2|ntPdsg" not in got                   # 위상이 날마다 다르다
    on = seg["phase"] + seg["cycle"] * round(9.5 * 3600 / seg["cycle"])   # 9시 반 무렵 초록이 켜지는 때
    assert history.predict(got, "1", "swPdsg", on + 5) == (True, pytest.approx(20.0))


def test_live_check_splits_later_changes_by_whether_the_hourly_check_was_right():
    segs = [{"begin": 0, "finish": 86400, "cycle": CYCLE, "phase": PHASE, "green": GREEN, "cycles": 0, "rms": 0.0}]
    on_time = [PHASE + CYCLE * n for n in range(240, 300)]           # 08:00~10:00, 시간표대로
    late = [PHASE + 10 + CYCLE * n for n in range(330, 360)]        # 11:00~12:00, 10초 늦게
    changes = {("77", "swPdsg"): {"start": on_time + late, "end": []}}
    rep = history.live_check({"77|swPdsg": segs}, changes)
    assert rep["all"] == [60, 90]
    assert rep["pass<=15m"][0] == rep["pass<=15m"][1] > 0           # 맞았던 확인 뒤는 다 맞다
    assert rep["fail<=15m"][0] == 0 and rep["fail<=15m"][1] > 0     # 틀렸던 확인 뒤는 다 틀리다


def test_holidays_count_as_weekend():
    from seoul_crosswalk_signal.history import day_type, kst_midnight
    from seoul_crosswalk_signal.clock import day_and_second
    from seoul_crosswalk_signal.holidays_kr import add_holidays, is_holiday
    chuseok = kst_midnight(1790262000.0 + 3600)          # 2026-09-25(금) 추석
    friday = chuseok + 7 * 86400                         # 2026-10-02(금) 평일
    assert day_type(chuseok) == "weekend" and day_type(friday) == "weekday"
    assert day_and_second(chuseok + 3600)[0] == "sunday" and day_and_second(friday + 3600)[0] == "weekday"
    assert is_holiday("2026-10-05") and not is_holiday("2030-01-02")
    add_holidays(["2030-01-02"])
    assert is_holiday("2030-01-02")


def test_unknown_remain_uses_status_flips():
    """남은 시간이 "모름"(36001)으로 와도 상태가 바뀐 순간으로 켜짐·꺼짐을 잡아 시간표를 만든다 (1초마다 한 줄)."""
    lines = ["TRSM_UTC_TIME,ITST_ID,SW_PDSG_STAT_NM,SW_PDSG_RMDR_CS\n"]
    t = 8 * 3600 + 0.4
    while t < 10 * 3600:
        pos = (t - PHASE) % CYCLE
        lines.append(_row(t, "protected-Movement-Allowed" if pos < GREEN else "stop-And-Remain", 3600.1))
        t += 1.0
    _, changes = history.read_changes(io.StringIO("".join(lines)))
    v = changes[("77", "swPdsg")]
    assert len(v["start"]) >= 55 and len(v["end"]) >= 55
    assert all(min((s - PHASE) % CYCLE, CYCLE - (s - PHASE) % CYCLE) <= 0.6 for s in v["start"])
    (seg,) = history.fit_day(changes)["77|swPdsg"]
    assert seg["cycle"] == pytest.approx(CYCLE, abs=0.05) and seg["green"] == pytest.approx(GREEN, abs=1.0)


def test_status_flips_do_not_replace_known_remain_or_cross_gaps():
    # 남은 시간을 아는 신호는 그대로, 기록이 끊긴(3초 넘는) 자리는 바뀜으로 치지 않는다
    _, known = history.read_changes(_history_csv(8 * 3600, 10 * 3600))
    assert len(known[("77", "swPdsg")]["start"]) >= 55
    rows = "TRSM_UTC_TIME,ITST_ID,SW_PDSG_STAT_NM,SW_PDSG_RMDR_CS\n" + _row(100, "stop-And-Remain", 3600.1) + \
        _row(110, "protected-Movement-Allowed", 3600.1) + _row(111, "dark", 3600.1) + _row(112, "stop-And-Remain", 3600.1)
    _, gap = history.read_changes(io.StringIO(rows))
    assert ("77", "swPdsg") not in gap
