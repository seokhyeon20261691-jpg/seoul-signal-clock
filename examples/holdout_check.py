"""맞춰 본 결과를 배우는 데 안 쓴 응답으로 확인한다.

1) 첫 응답만으로 배운 자리(켜짐 또는 꺼짐)로, 두 번째 응답에 다시 나온 같은 신호·같은 변화의 순간을 맞히는가.
2) 첫 응답 + 두 번째 응답으로 배우면 "계산 가능"이 몇 개인가.

    python examples/holdout_check.py --plans police_plan_rows.csv --first first.jsonl --second second.jsonl [--out profiles.json]
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys

from seoul_crosswalk_signal import SignalClock, changes, day_and_second
from seoul_crosswalk_signal.clock import _gap
from seoul_crosswalk_signal.__main__ import read_observations


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--plans", required=True)
    ap.add_argument("--first", required=True)
    ap.add_argument("--second", required=True)
    ap.add_argument("--out")
    a = ap.parse_args()
    first, second = read_observations(a.first), read_observations(a.second)

    clock = SignalClock.from_police_plans(a.plans)
    clock.calibrate(first)
    errs = {"차량": [], "보행": []}
    for name, row in second:
        for c in changes(row):
            prof = clock.profile(name, c.signal)
            anchor = prof and (prof.start if c.kind == "green_start" else prof.end)
            plan = clock.plan(name, c.at)
            if not anchor or plan is None or abs(anchor.lag) > 8:
                continue
            b = plan.boundary_at(anchor.ring, anchor.index)
            if b is None:
                continue
            want = (b + anchor.lag) % plan.cycle
            got = plan.position(day_and_second(c.at)[1])
            errs["보행" if c.pedestrian else "차량"].append(abs(_gap(want, got, plan.cycle)))
    print("1) 첫 응답으로 배운 자리 → 두 번째 응답의 같은 변화 (배우는 데 안 쓴 자료)")
    for who, e in errs.items():
        if e:
            print(f"   {who} {len(e)}개: 오차 가운데 {statistics.median(e):.1f}초, "
                  f"±1초 {sum(x <= 1 for x in e) / len(e):.0%}, ±2초 {sum(x <= 2 for x in e) / len(e):.0%}, "
                  f"±4초 {sum(x <= 4 for x in e) / len(e):.0%}")

    both = SignalClock.from_police_plans(a.plans)
    learned = both.calibrate(first + second)
    ped = [p for p in learned if p.signal.endswith("Pdsg")]
    print("2) 첫 + 두 번째 응답으로 배움")
    print(f"   신호 {len(learned)}개 중 계산 가능 {sum(p.usable for p in learned)}개 "
          f"(보행 {len(ped)}개 중 {sum(p.usable for p in ped)}개), "
          f"교차로 {len({p.intersection for p in learned if p.usable})}곳에 계산 가능한 신호가 있음")
    if a.out:
        with open(a.out, "w", encoding="utf-8") as f:
            json.dump(both.profiles_to_json(), f, ensure_ascii=False, indent=1)
        print(f"   → {a.out}")


if __name__ == "__main__":
    main()
