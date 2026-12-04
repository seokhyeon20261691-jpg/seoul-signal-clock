"""검증: C-ITS가 알려 준 "바뀌는 순간"이 시간표의 현시 경계에 얼마나 떨어지는가.

맞춰 보기(calibrate) 없이 시간표만으로 본다. 그래서 "시간표 + 자정 기준 오프셋"이라는 가정 자체를 검증한다.
비교 기준은 같은 순간들을 주기 위에서 무작위로 민 것이다. 가정이 틀렸다면 둘이 비슷하게 나온다.
"""
from __future__ import annotations

import random
from collections import defaultdict
from dataclasses import dataclass, field

from .cits import changes
from .clock import DEFAULT_PLAN_NO, _gap, day_and_second
from .plans import PlanBook, normalize_name


@dataclass
class FitReport:
    tol: float
    by_kind: dict[str, list[float]] = field(default_factory=lambda: defaultdict(lambda: [0, 0, 0.0]))
    per_intersection: dict[str, list[bool]] = field(default_factory=dict)

    def lines(self) -> list[str]:
        names = {"green_start": "초록이 켜짐", "green_end": "초록이 꺼짐"}
        out = [f"허용 ±{self.tol:g}초, 계획 {DEFAULT_PLAN_NO} 고정"]
        for key, (n, hit, rnd) in sorted(self.by_kind.items(), key=lambda x: -x[1][0]):
            who, kind = key
            out.append(f"  {who} {names[kind]:6s} {n:5d}개  경계에 맞음 {hit / n:5.0%}  (무작위로 밀면 {rnd / n:4.0%})")
        per = list(self.per_intersection.values())
        if per:
            out.append(f"  교차로 {len(per)}곳: 절반 이상 맞음 {sum(sum(h) >= len(h) / 2 for h in per)}곳, "
                       f"전부 맞음 {sum(all(h) for h in per)}곳, 하나도 안 맞음 {sum(not any(h) for h in per)}곳")
        return out


def boundary_fit(book: PlanBook, observations, tol: float = 2.0, plan_no: str = DEFAULT_PLAN_NO,
                 seed: int = 0) -> FitReport:
    """observations: (교차로 이름, C-ITS 응답 한 줄)들."""
    rng = random.Random(seed)
    rep = FitReport(tol)
    for name, row in observations:
        hits = []
        for c in changes(row):
            sec = day_and_second(c.at)[1]
            plan = book.active(name, plan_no, sec)
            if plan is None:
                continue
            bs = [b for _, _, b in plan.boundaries()]
            pos = plan.position(sec)
            hit = min(abs(_gap(b, pos, plan.cycle)) for b in bs) <= tol
            rnd = sum(min(abs(_gap(b, rng.uniform(0, plan.cycle), plan.cycle)) for b in bs) <= tol
                      for _ in range(50)) / 50
            cell = rep.by_kind[("보행" if c.pedestrian else "차량", c.kind)]
            cell[0] += 1
            cell[1] += hit
            cell[2] += rnd
            hits.append(hit)
        if hits:
            rep.per_intersection[normalize_name(name)] = hits
    return rep
