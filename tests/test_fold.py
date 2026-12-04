import random

import pytest

np = pytest.importorskip("numpy")
from seoul_crosswalk_signal.fold import fill_gaps, fold_days  # noqa: E402


def _sparse_day(c, phase, green, a, b, keep=0.15, rng=random):
    """a~b초 사이 c초 주기의 켜짐 가운데 keep만 찍힌 듬성한 하루 (흔들림 ±0.5초)."""
    starts, ends = [], []
    n0 = int((a - phase) // c) + 1
    t = phase + n0 * c
    while t < b:
        if rng.random() < keep:
            starts.append(t + rng.uniform(-0.5, 0.5))
            ends.append(t + green + rng.uniform(-0.5, 0.5))
        t += c
    return starts, ends


def test_sparse_days_fold_into_a_segment_and_fill_only_the_gap():
    random.seed(2)
    days = [_sparse_day(140, 37.0, 25.0, 79200, 81000) for _ in range(8)]   # 22:00~22:30, 하루에 2~3번뿐
    folded = fold_days({"1|ntPdsg": days})
    seg = folded["1|ntPdsg"][0]
    assert (seg["begin"], seg["finish"], seg["cycle"]) == (79200, 81000, 140)
    assert abs((seg["phase"] - 37.0 + 70) % 140 - 70) < 1.0 and abs(seg["green"] - 25) < 1.5
    base = {"1|ntPdsg": [{"begin": 0, "finish": 80100, "cycle": 140, "phase": 37.0, "green": 25, "rms": 0.2}]}
    merged = fill_gaps(base, folded)["1|ntPdsg"]
    assert len(merged) == 2 and merged[1]["begin"] == 80100 and merged[1]["source"] == "fold"


def test_too_few_days_are_not_folded():
    random.seed(3)
    days = [_sparse_day(140, 37.0, 25.0, 79200, 81000) for _ in range(2)]
    assert fold_days({"1|ntPdsg": days}) == {}
