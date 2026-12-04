import pytest

np = pytest.importorskip("numpy")
from seoul_crosswalk_signal import TapClock  # noqa: E402
from seoul_crosswalk_signal.mixed import fit_mixed  # noqa: E402

C, PHASE, G = 140.0, 30.0, 25.0


def _onset(day, k):
    return PHASE + k * C, day


def test_starts_and_passes_on_three_days_are_enough_and_work_with_tapclock():
    starts = [_onset(0, 200), _onset(1, 213), _onset(2, 227)]
    passes = [(PHASE + 205 * C + 12, 1)]                  # 초록이 켜지고 12초 뒤 가운데를 지났다
    f = fit_mixed(starts, passes, waits=[30, None, 50], length_m=15)
    assert f.usable and f.cycle == C and abs(f.phase - PHASE) <= 2
    clock = TapClock({"k": {"weekday": {"1": f.to_dict()}}})
    assert clock.fit_at("k", 1_796_050_800 + 8 * 3600) is not None   # 2026-12-01(화) 08:00


def test_three_starts_alone_are_not_enough():
    f = fit_mixed([_onset(0, 200), _onset(1, 213), _onset(2, 227)], length_m=15)
    assert not f.usable                                  # 기본 임계값: 들어맞은 기록 4개 이상


def test_passes_alone_never_decide():
    f = fit_mixed([], [(PHASE + k * C + 10, d) for d, k in ((0, 200), (1, 210), (2, 220), (3, 230), (4, 240))],
                  length_m=15)
    assert f is not None and not f.usable                 # start가 2개 이상 있어야 위상을 정한다


def test_without_length_or_passes_green_is_unknown():
    starts = [_onset(d, k) for d, k in enumerate((200, 217, 231, 246, 262))]   # 날마다 다른 주기 번째
    assert fit_mixed(starts, length_m=15).usable
    assert not fit_mixed(starts).usable                     # 길이·pass 없이 지어낸 초록으로는 쓰지 않는다
    passes = [(PHASE + (205 + d) * C + 12, d) for d in range(3)]
    assert fit_mixed(starts, passes).usable                 # pass가 있으면 초록 길이를 배운다


def test_phase_starts_must_come_from_two_days():
    starts = [_onset(0, 200), _onset(0, 203)]               # 같은 날 두 번
    passes = [(PHASE + 205 * C + 10, 1), (PHASE + 230 * C + 10, 2), (PHASE + 240 * C + 10, 3)]
    assert not fit_mixed(starts, passes, length_m=15).usable


def test_long_waits_shrink_the_formula_green():
    """길이는 알고 pass는 없을 때, 서 있던 시간이 길면(빨강이 그만큼 길다) 공식 초록을 줄인다 (5차 검토 R1)."""
    c, ph = 150.0, 20.0
    starts = [(ph + k * c, d) for d, k in enumerate((200, 217, 231, 246, 262))]
    f = fit_mixed(starts, waits=[105, 108, 112, 100, 110], length_m=40)
    assert f.green == c - 110 + 3                           # 공식 47초가 아니라 둘째로 긴 대기(110초)에 맞춘 43초


def test_fit_walks_slots_by_day_and_band_and_reads_like_tapclock():
    from seoul_crosswalk_signal.mixed import fit_walks
    midnight = 1_796_050_800.0                            # 2026-12-01(화) 00:00 한국 시각
    starts = [midnight + d * 86400 + PHASE + k * C + 1.5 for d, k in enumerate((200, 217, 231, 246))]
    walks = {"k": {"starts": starts, "waits": [30, None, 40, 20], "passes": [], "lengthM": 15}}
    fits = fit_walks(walks, prior=lambda key, at: 140)
    f = fits["k"]["weekday"]["1"]
    assert f["usable"] and f["cycle"] == C and abs(f["phase"] - PHASE) <= 2
    assert TapClock(fits).fit_at("k", midnight + 3 * 86400 + 8 * 3600) is not None


def test_walks_fit_command(tmp_path):
    import json
    from seoul_crosswalk_signal.__main__ import main
    midnight = 1_796_050_800.0
    starts = [midnight + d * 86400 + PHASE + k * C + 1.5 for d, k in enumerate((200, 217, 231, 246))]
    src, out = tmp_path / "w.json", tmp_path / "f.json"
    src.write_text(json.dumps({"k": {"starts": starts, "lengthM": 15, "priorCycle": 140}}), encoding="utf-8")
    assert main(["walks-fit", str(src), str(out)]) == 0
    assert json.loads(out.read_text(encoding="utf-8"))["k"]["weekday"]["1"]["usable"]


def test_a_bus_green_hint_helps_with_few_walks():
    """버스가 안 지나가는 구간(초록 가운데 어림)을 주면 사람 기록이 적어도 위상 확신이 오른다."""
    starts = [_onset(d, k) for d, k in enumerate((200, 217, 231, 246))]
    starts = [(t + (1.5 if i % 2 else -1.5), d) for i, (t, d) in enumerate(starts)]
    plain = fit_mixed(starts, length_m=15, prior_cycle=C, sigma=4.0)
    hinted = fit_mixed(starts, length_m=15, prior_cycle=C, sigma=4.0, green_hint=(C, PHASE + 11.0, 15.0))
    assert hinted.phase_conf >= plain.phase_conf and hinted.cycle == C and abs(hinted.phase - PHASE) <= 2
    wrong = fit_mixed(starts, length_m=15, prior_cycle=C, sigma=4.0, green_hint=(C, PHASE + 80.0, 15.0))
    assert abs(wrong.phase - PHASE) <= 2                 # 엉뚱한 짐작이어도 start가 위상을 정한다


def test_three_clean_walks_on_two_days_are_enough_on_the_neighbor_cycle():
    """곁 주기와 같고 어긋난 기록이 없으면 3개·2일로 된다. 하나라도 어긋나거나 곁 주기와 다르면 안 된다 (Fable 흉내)."""
    starts = [_onset(0, 200), _onset(0, 231), _onset(1, 217)]
    kw = dict(prior_cycle=C, length_m=15, min_events_neighbor=3, min_days_neighbor=2, reject_off_prior=True)
    assert not fit_mixed(starts, length_m=15, prior_cycle=C).usable            # 지금 기준(4개·3일)으로는 안 된다
    assert fit_mixed(starts, **kw).usable
    junk = starts + [(PHASE + 240 * C + 60, 1)]                                # 어긋난 기록 하나
    assert not fit_mixed(junk, **kw).usable
    off = fit_mixed(starts, **{**kw, "prior_cycle": 160})
    assert off.cycle == C and not off.usable                                   # 곁 주기와 다른 주기면 쓰지 않는다
