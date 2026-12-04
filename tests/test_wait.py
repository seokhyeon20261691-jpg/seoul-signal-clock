import pytest

from seoul_crosswalk_signal import State, expected_wait, pedestrian_green, usable_green, wait_on_arrival


def test_pedestrian_green_is_seven_seconds_plus_one_second_per_metre():
    assert pedestrian_green(20) == 27 and pedestrian_green(0) == 7


def test_usable_green_leaves_out_the_time_to_cross():
    assert usable_green(25, 22, 2.2) == pytest.approx(15)
    assert usable_green(5, 22, 2.2) == 0 and usable_green(25, 0, 2.2) == 25


def test_expected_wait_is_red_squared_over_two_cycles():
    assert expected_wait(100, 20) == pytest.approx(32)
    assert expected_wait(120, 0) == pytest.approx(60) and expected_wait(0, 0) == 0


def _signal(t: float) -> State:
    """주기 100초, 0~30초 초록."""
    pos = t % 100
    return State(pos < 30, (30 - pos) if pos < 30 else (100 - pos), 100, "1")


def test_wait_on_arrival_waits_for_the_next_green_when_the_green_is_too_short():
    assert wait_on_arrival(_signal, 50) == 50                      # 빨강: 남은 만큼
    assert wait_on_arrival(_signal, 5, length_m=12, speed_mps=1.2) == 0    # 초록 25초 남음 ≥ 건너는 10초
    assert wait_on_arrival(_signal, 25, length_m=12, speed_mps=1.2) == pytest.approx(75)   # 5초 남음 → 다음 초록
    assert wait_on_arrival(lambda t: None, 0) is None
