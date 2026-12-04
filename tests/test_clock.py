"""가짜 교차로 하나로 시간표 읽기 → 맞춰 보기 → 지금 신호까지 확인한다.

가짜 교차로 "테스트 사거리": 주기 100초, 오프셋 10초.
    A 링 40·60초 → 경계 A0=0, A1=40
    B 링 30·70초 → 경계 B1=30
보행 신호 swPdsg는 A1에서 3초 늦게(43) 켜지고, A0에서 3초 일찍(97) 꺼진다고 하자.
"""
import json

import pytest

from seoul_crosswalk_signal import PlanBook, SignalClock, boundary_fit, changes, day_and_second, to_epoch
from seoul_crosswalk_signal.__main__ import main

NAME = "테스트 사거리"
E0 = to_epoch("2026-12-03 12:00:00")  # 목요일 한국 시각. 자정부터 43200초 → 위치 (43200-10)%100 = 90


def plan_row(plan_no="1", hh="0", cycle=100, offset=10, a=(40, 60), b=(30, 70)):
    row = {"INT_NO": "9999", "INT_NM": NAME, "INT_PLAN_NO": plan_no, "OPER_PLAN_HH": hh, "OPER_PLAN_MI": "0",
           "INT_OPER_CYCLE_VAL": str(cycle), "INT_OPER_OFFSET_VAL": str(offset)}
    for i in range(1, 9):
        row[f"A_RING_{i}_PHASE_VAL"] = str(a[i - 1]) if i <= len(a) else "0"
        row[f"B_RING_{i}_PHASE_VAL"] = str(b[i - 1]) if i <= len(b) else "0"
    return row


def book():
    return PlanBook.from_rows([plan_row(), plan_row(plan_no="2", offset=55)])


def cits_row(t, status, remain_sec, signal="swPdsg"):
    return {"trsmUtcTime": str(int(t * 1000)), f"{signal}StatNm": status, f"{signal}RmdrCs": str(int(remain_sec * 10))}


def pos(t):
    return (day_and_second(t)[1] - 10) % 100


def observations():
    """E0(위치 90)에 빨강 53초 남음 → 위치 43에 켜짐. E0+50(위치 40)에 초록 57초 남음 → 위치 97에 꺼짐.
    한 주기 뒤에도 똑같이 한 번 더."""
    return [(NAME, cits_row(E0, "stop-And-Remain", 53)),
            (NAME, cits_row(E0 + 50, "protected-Movement-Allowed", 57)),
            (NAME, cits_row(E0 + 100, "stop-And-Remain", 53)),
            (NAME, cits_row(E0 + 150, "permissive-Movement-Allowed", 57))]


# ---------------------------------------------------------------- 시간표
def test_plan_position_and_boundaries():
    p = book().active(NAME, "1", 43200)
    assert p.position(43200) == 90
    assert sorted(b for _, _, b in p.boundaries()) == [0.0, 30.0, 40.0]
    assert p.boundary_at("A", 1) == 40 and p.boundary_at("B", 1) == 30 and p.boundary_at("A", 5) is None


def test_active_falls_back_to_previous_day():
    b = PlanBook.from_rows([plan_row(hh="7", cycle=100), plan_row(hh="22", cycle=80)])
    assert b.active(NAME, "1", 3 * 3600).cycle == 80     # 새벽 3시는 전날 22시 계획
    assert b.active(NAME, "1", 12 * 3600).cycle == 100
    assert b.active("없는 교차로", "1", 0) is None


def test_name_normalize():
    assert book().has("테스트사거리") and book().has(" 테스트 (사거리)")


def test_rows_without_cycle_or_hour_are_skipped():
    bad = plan_row()
    bad["OPER_PLAN_HH"] = ""
    assert PlanBook.from_rows([bad]).names() == []


# ---------------------------------------------------------------- C-ITS 읽기
def test_changes_reads_red_green_and_skips_unknown():
    row = cits_row(E0, "stop-And-Remain", 53)
    row.update({"ntStsgStatNm": "protected-clearance", "ntStsgRmdrCs": "30",
                "etPdsgStatNm": "stop-And-Remain", "etPdsgRmdrCs": "36001",
                "neLtsgStatNm": "protected-Movement-Allowed", "neLtsgRmdrCs": "5"})
    got = changes(row)
    assert [(c.signal, c.kind) for c in got] == [("swPdsg", "green_start")]
    assert got[0].at == pytest.approx(E0 + 53)
    assert changes({"trsmUtcTime": None}) == []


# ---------------------------------------------------------------- 맞춰 보기 → 지금 신호
def test_calibrate_learns_anchor_and_lag():
    clock = SignalClock(book())
    (prof,) = clock.calibrate(observations())
    assert (prof.start.ring, prof.start.index, prof.start.lag) == ("A", 1, 3.0)
    assert (prof.end.ring, prof.end.index, prof.end.lag) == ("A", 0, -3.0)
    assert prof.usable and prof.samples == 4
    assert clock.day_plans[("테스트사거리", "weekday")] == "1"


@pytest.mark.parametrize("position,green,remain", [(43, True, 54), (50, True, 47), (96.5, True, 0.5),
                                                    (97, False, 46), (0, False, 43), (42, False, 1)])
def test_state(position, green, remain):
    clock = SignalClock(book())
    clock.calibrate(observations())
    t = E0 + (position - 90) % 100
    assert pos(t) == pytest.approx(position)
    st = clock.state(NAME, "swPdsg", t)
    assert (st.green, st.remain_sec) == (green, remain)


def test_state_is_none_when_unknown():
    clock = SignalClock(book())
    assert clock.state(NAME, "swPdsg", E0) is None              # 맞춰 보지 않음
    clock.calibrate(observations())
    assert clock.state("없는 교차로", "swPdsg", E0) is None
    assert clock.state(NAME, "ntStsg", E0) is None


def test_scattered_changes_are_not_usable():
    """같은 신호가 매번 다른 경계에 붙으면 시간표대로 돌지 않는다 → 예측 불가."""
    obs = observations() + [(NAME, cits_row(E0 + 200, "stop-And-Remain", 23)),   # 위치 13
                            (NAME, cits_row(E0 + 300, "stop-And-Remain", 63))]   # 위치 53
    clock = SignalClock(book())
    (prof,) = clock.calibrate(obs)
    assert not prof.usable


def test_far_from_any_boundary_is_not_usable():
    obs = [(NAME, cits_row(E0, "stop-And-Remain", 30)),            # 위치 20: 가장 가까운 경계에서 10초
           (NAME, cits_row(E0 + 50, "protected-Movement-Allowed", 57))]
    clock = SignalClock(book())
    (prof,) = clock.calibrate(obs)
    assert abs(prof.start.lag) == 10 and not prof.usable


def test_next_probe_catches_green_end():
    """첫 응답(빨강)만으로는 꺼지는 자리를 모른다 → 켜지고 5초 뒤(위치 48)에 다시 부르면 잡힌다."""
    clock = SignalClock(book())
    (prof,) = clock.calibrate(observations()[:1])
    assert prof.end is None and not prof.usable
    t = clock.next_probe(NAME, E0)
    assert pos(t) == pytest.approx(48) and E0 < t < E0 + 100
    clock.calibrate(observations()[:1] + [(NAME, cits_row(t, "protected-Movement-Allowed", 49))])
    assert clock.profile(NAME, "swPdsg").usable
    assert clock.next_probe(NAME, E0) is None


def test_profiles_round_trip():
    clock = SignalClock(book())
    clock.calibrate(observations())
    data = json.loads(json.dumps(clock.profiles_to_json(), ensure_ascii=False))
    again = SignalClock(book())
    again.load_profiles(data)
    assert again.state(NAME, "swPdsg", E0) == clock.state(NAME, "swPdsg", E0)


# ---------------------------------------------------------------- 검증
def test_boundary_fit_counts_hits():
    rep = boundary_fit(book(), observations(), tol=2)
    n, hit, _ = rep.by_kind[("보행", "green_start")]
    assert (n, hit) == (2, 0)                       # 43은 경계 40에서 3초 → ±2초 밖
    rep = boundary_fit(book(), observations(), tol=4)
    assert rep.by_kind[("보행", "green_start")][1] == 2
    assert any("교차로 1곳" in line for line in rep.lines())


# ---------------------------------------------------------------- 명령줄
def test_cli(tmp_path, capsys):
    import csv
    plans = tmp_path / "plans.csv"
    rows = [plan_row()]
    with open(plans, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    obs = tmp_path / "obs.jsonl"
    rows_by_name = [r for _, r in observations()]
    obs.write_text(json.dumps({"itstNm": NAME, "rows": rows_by_name}, ensure_ascii=False) + "\n", encoding="utf-8")
    prof = tmp_path / "profiles.json"

    assert main(["fit", "--plans", str(plans), "--obs", str(obs), "--tol", "4"]) == 0
    assert main(["calibrate", "--plans", str(plans), "--obs", str(obs), "--out", str(prof)]) == 0
    assert main(["state", "--plans", str(plans), "--profiles", str(prof), NAME, "swPdsg",
                 "--at", "2026-12-03 12:00:53"]) == 0
    out = capsys.readouterr().out
    assert "계산 가능 1개" in out and "초록 54초 남음" in out


# ---------------------------------------------------------------- 시간표 받기 (네트워크 없이)
def test_fetch_plans_pages_and_region(tmp_path, monkeypatch):
    from seoul_crosswalk_signal import fetch
    pages = {1: [dict(plan_row(), REGION_CD="L01")] * 100, 2: [dict(plan_row(), REGION_CD="L02")] * 3}
    monkeypatch.setattr(fetch, "_get", lambda key, page: {"body": {"items": {"item": pages[page]}}})
    monkeypatch.setattr(fetch.time, "sleep", lambda s: None)
    monkeypatch.setenv("DATA_GO_KR_KEY", "test-key")
    out = tmp_path / "plans.csv"
    assert fetch.fetch_plans(str(out), region="L01", say=lambda *_: None) == 100
    assert PlanBook.from_csv(out).has(NAME)
    monkeypatch.delenv("DATA_GO_KR_KEY")
    with pytest.raises(SystemExit):
        fetch.fetch_plans(str(out), say=lambda *_: None)


def test_next_probe_catches_green_start_when_only_end_known():
    """첫 응답이 초록(꺼지는 자리 97만 앎) → 꺼지고 5초 뒤(위치 2)에 다시 부르면 켜지는 자리가 잡힌다."""
    clock = SignalClock(book())
    (prof,) = clock.calibrate(observations()[1:2])
    assert prof.start is None and prof.end is not None
    assert pos(clock.next_probe(NAME, E0)) == pytest.approx(2)


def test_other_plan_time_is_unknown():
    """낮 시간표로 맞춰 봤으면, 밤에 다른 시간표가 돌 때는 예측 불가. 내용이 같은 시간표면 시간대가 달라도 계산한다."""
    two = PlanBook.from_rows([plan_row(), plan_row(hh="20", cycle=120, a=(50, 70), b=(40, 80))])
    clock = SignalClock(two)
    (prof,) = clock.calibrate(observations())
    assert prof.plan == "100/10/40-60/30-70" and prof.usable
    assert clock.state(NAME, "swPdsg", E0) is not None
    assert clock.state(NAME, "swPdsg", to_epoch("2026-12-03 21:00:00")) is None
    same = SignalClock(PlanBook.from_rows([plan_row(), plan_row(hh="20")]))
    same.calibrate(observations())
    assert same.state(NAME, "swPdsg", to_epoch("2026-12-03 21:00:00")) is not None


def test_calibrate_learns_only_from_the_most_seen_plan():
    two = PlanBook.from_rows([plan_row(), plan_row(hh="20", cycle=120, a=(50, 70), b=(40, 80))])
    night = to_epoch("2026-12-03 21:00:00")
    obs = observations() + [(NAME, cits_row(night, "stop-And-Remain", 17))]
    (prof,) = SignalClock(two).calibrate(obs)
    assert prof.plan == "100/10/40-60/30-70" and prof.usable and prof.samples == 4
