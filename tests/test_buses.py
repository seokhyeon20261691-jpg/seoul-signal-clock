import random

from seoul_crosswalk_signal.buses import fold_cycle, passes_through

LAT, LNG = 37.5, 127.0


def _track(t0, speed=10.0, gap=30.0, north=True):
    """교차로 남쪽 300 m에서 북쪽으로 speed m/s로 지나가는 차량, gap초마다 한 점."""
    pts = []
    for i in range(25):
        t = t0 + i * gap
        y = -290 + speed * i * gap
        pts.append((t, LAT + y / 110_540, LNG))
    return pts


def test_passes_through_finds_the_moment_and_skips_slow_or_far():
    ps = passes_through(_track(1000.0), LAT, LNG)
    assert len(ps) == 1 and abs(ps[0][0] - 1029.0) < 1e-6 and ps[0][1] < 1
    assert passes_through(_track(1000.0, speed=2.0, gap=10.0), LAT, LNG) == []      # 느리다(정류장·정체)
    assert passes_through(_track(1000.0), LAT, LNG + 0.001) == []                   # 88 m 옆이다


def test_fold_cycle_recovers_the_cycle_from_green_passes():
    random.seed(3)
    c, green, phase = 170, 60, 25.0
    times = []
    for _ in range(60):                                  # 초록 안에서 아무 때나 지나간다
        k = random.randrange(100, 400)
        times.append(phase + k * c + random.uniform(0, green) + random.gauss(0, 5))
    got, prob = fold_cycle(times)
    assert got == c and prob > 0.9
    noise = [random.uniform(0, 36000) for _ in range(60)]
    assert fold_cycle(noise)[1] < 0.9                    # 무작위 시각이면 확신하지 않는다
    assert fold_cycle([1.0]) is None


def test_quiet_window_is_where_no_bus_passes():
    from seoul_crosswalk_signal.buses import quiet_window
    random.seed(9)
    c, ped_on, ped_green = 150, 40.0, 35.0              # 40~75초는 보행 초록 → 차는 75~190(=40+150)에 지나간다
    times = [ped_on + ped_green + random.uniform(3, c - ped_green - 3) + k * c for k in range(300, 340)]
    center, length = quiet_window(times, c)
    assert abs(center - (ped_on + ped_green / 2)) < 6 and length >= ped_green
    assert quiet_window(times[:5], c) is None


def test_folding_per_day_keeps_cycles_that_do_not_divide_a_day():
    """170초는 86400을 나누지 않아 날마다 에포크 위상이 밀린다: 날마다 따로 접어야 한다 (2차 검토)."""
    random.seed(11)
    c, green, phase = 170, 55, 20.0
    times, days = [], []
    for day in range(4):
        midnight = 1_796_050_800.0 + day * 86400
        for _ in range(15):
            k = random.randrange(150, 200)
            times.append(midnight + phase + k * c + random.uniform(0, green))
            days.append(day)
    per_day = fold_cycle(times, days=days)
    assert per_day[0] == c


def test_stopped_buses_are_found_and_count_against_the_green():
    from seoul_crosswalk_signal.buses import stops_before
    # 교차로 남쪽 40 m에 30초 서 있다가(정류장 아님) 지나간다
    y = lambda m: LAT + m / 110_540
    track = [(0.0, y(-300), LNG, 0), (30.0, y(-40), LNG, 0), (60.0, y(-38), LNG, 0), (90.0, y(-39), LNG, 0),
             (120.0, y(150), LNG, 0)]
    got = stops_before(track, LAT, LNG)
    assert len(got) == 1 and 30 < got[0][0] < 90
    at_stop = [(t, a, b, 1) for t, a, b, _ in track]           # 정류장에 선 것은 빨강이 아니다
    assert stops_before(at_stop, LAT, LNG) == []
