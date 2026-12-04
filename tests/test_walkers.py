import random

from seoul_crosswalk_signal.walkers import calibrate, onset_error, was_green

MIDNIGHT = 1_796_050_800.0     # 2026-12-01(화) 00:00 한국 시각
DAY = 86400.0
SEG = [{"begin": 0, "finish": 86400, "cycle": 140, "phase": 30.0, "green": 25}]
OTHER = [{"begin": 0, "finish": 86400, "cycle": 140, "phase": 100.0, "green": 25}]
SCHED = {"weekday": {"9|ntPdsg": SEG, "9|etPdsg": OTHER}, "weekend": {}}


def test_onset_error_and_was_green():
    on = MIDNIGHT + 30.0 + 200 * 140
    assert onset_error(SCHED, "9|ntPdsg", on + 2) == 2
    assert onset_error(SCHED, "9|ntPdsg", on - 3) == -3
    assert was_green(SCHED, "9|ntPdsg", on + 10) and not was_green(SCHED, "9|ntPdsg", on + 40)
    assert onset_error(SCHED, "9|xxPdsg", on) is None


def test_calibrate_picks_the_matching_signal_and_measures_reaction():
    random.seed(4)
    starts = [MIDNIGHT + (i % 3) * DAY + 30.0 + (150 + 3 * i) * 140 + 2.5 + random.gauss(0, 2.0) for i in range(40)]
    passes = [MIDNIGHT + 30.0 + (300 + i) * 140 + (10 if i else 60) for i in range(10)]
    cal = calibrate({"9": starts}, SCHED, passes={"9": passes})
    assert cal.keys == 1 and cal.n == 40 and abs(cal.reaction - 2.5) < 0.8 and 1.0 < cal.sigma < 3.0
    assert cal.passes == 10 and cal.pass_green == 0.9
    assert calibrate({"9": starts[:20]}, SCHED) is None                      # 30개가 안 된다
    junk = [MIDNIGHT + 30.0 + (150 + i) * 140 + 60 for i in range(40)]      # 어느 신호와도 안 맞는다
    assert calibrate({"9": junk}, SCHED) is None


def test_calibrate_by_crosswalk_groups():
    random.seed(5)
    starts = [MIDNIGHT + (i % 3) * DAY + 30.0 + (150 + 3 * i) * 140 + 2.0 + random.gauss(0, 1.5) for i in range(35)]
    cal = calibrate({"cw-a": starts, "cw-far": starts}, SCHED, itst_of=lambda g: "9" if g == "cw-a" else None)
    assert cal.keys == 1 and cal.n == 35 and abs(cal.reaction - 2.0) < 0.8
