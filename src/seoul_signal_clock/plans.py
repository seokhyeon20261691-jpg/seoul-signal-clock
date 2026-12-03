"""경찰청 교차로 신호 운영 계획(시간표)을 읽는다.

공공데이터포털 "경찰청_교차로계획정보서비스"(getPlanCROPInfo)가 주는 줄 하나는
"어느 교차로가, 어느 계획 번호로, 몇 시 몇 분부터, 주기 몇 초·오프셋 몇 초·현시마다 몇 초로 돈다"이다.

    INT_NO, INT_NM               교차로 번호·이름
    INT_PLAN_NO                  계획 번호 (요일 종류마다 다르다. 평일은 1로 보인다)
    OPER_PLAN_HH, OPER_PLAN_MI   이 계획이 시작되는 시각
    INT_OPER_CYCLE_VAL           주기(초)
    INT_OPER_OFFSET_VAL          오프셋(초) — 자정부터 센 초에서 빼면 주기 안의 위치가 된다
    A_RING_1..8_PHASE_VAL        A 링 현시마다 초 (0이면 없는 현시)
    B_RING_1..8_PHASE_VAL        B 링 현시마다 초
"""
from __future__ import annotations

import csv
import re
from dataclasses import dataclass
from pathlib import Path

DAY_SEC = 24 * 3600


def normalize_name(name: str) -> str:
    """교차로 이름을 견주기 쉽게: 빈칸·괄호·가운뎃점·마침표를 뺀다. ("숭실대 입구(역)" → "숭실대입구역")"""
    return re.sub(r"[\s()·.]", "", name or "")


def _int(value) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return 0


@dataclass(frozen=True)
class Plan:
    """한 교차로의 한 시간대 계획."""

    int_no: str
    name: str
    plan_no: str
    start_sec: int          # 하루 가운데 이 계획이 시작되는 시각(초)
    cycle: int              # 주기(초)
    offset: int             # 오프셋(초)
    a_ring: tuple[int, ...]  # A 링 현시마다 초 (0 뺀 것)
    b_ring: tuple[int, ...]  # B 링 현시마다 초 (0 뺀 것)

    def position(self, sec_of_day: float) -> float:
        """자정부터 센 초 → 주기 안의 위치(0 이상 cycle 미만)."""
        return (sec_of_day - self.offset) % self.cycle

    @property
    def key(self) -> str:
        """시간표의 내용(주기/오프셋/A 링/B 링). 시간대가 달라도 내용이 같으면 같은 값이다."""
        return f"{self.cycle}/{self.offset}/{'-'.join(map(str, self.a_ring))}/{'-'.join(map(str, self.b_ring))}"

    def boundaries(self) -> list[tuple[str, int, float]]:
        """현시가 바뀌는 자리들. (링, 번호, 주기 안의 위치) — 번호 0은 주기의 시작(위치 0)이다.

        A 링의 번호 k는 "A 링 k번째 현시가 끝나는 자리"다. 링 둘이 같은 자리면 둘 다 나온다.
        """
        out: list[tuple[str, int, float]] = [("A", 0, 0.0)]
        for ring, phases in (("A", self.a_ring), ("B", self.b_ring)):
            acc = 0
            for k, sec in enumerate(phases, start=1):
                acc += sec
                if acc < self.cycle:  # 끝 자리(= 주기)는 0과 같다
                    out.append((ring, k, float(acc)))
        return out

    def boundary_at(self, ring: str, index: int) -> float | None:
        """(링, 번호) 자리의 주기 안 위치. 이 계획에 그 번호가 없으면 None."""
        if index == 0:
            return 0.0
        phases = self.a_ring if ring == "A" else self.b_ring
        if index > len(phases):
            return None
        return float(sum(phases[:index]) % self.cycle)


def _plan_from_row(row: dict) -> Plan | None:
    cycle = _int(row.get("INT_OPER_CYCLE_VAL"))
    hh, mi = row.get("OPER_PLAN_HH"), row.get("OPER_PLAN_MI")
    if cycle <= 0 or hh in (None, "") or mi in (None, ""):
        return None
    a = tuple(v for v in (_int(row.get(f"A_RING_{i}_PHASE_VAL")) for i in range(1, 9)) if v > 0)
    b = tuple(v for v in (_int(row.get(f"B_RING_{i}_PHASE_VAL")) for i in range(1, 9)) if v > 0)
    return Plan(
        int_no=str(row.get("INT_NO", "")),
        name=str(row.get("INT_NM", "")),
        plan_no=str(row.get("INT_PLAN_NO", "")),
        start_sec=_int(hh) * 3600 + _int(mi) * 60,
        cycle=cycle,
        offset=_int(row.get("INT_OPER_OFFSET_VAL")) % cycle,
        a_ring=a,
        b_ring=b,
    )


class PlanBook:
    """교차로마다, 계획 번호마다 하루의 계획들을 시각 순서로 든 책."""

    def __init__(self, plans: list[Plan]):
        self._by_name: dict[str, dict[str, list[Plan]]] = {}
        for p in plans:
            self._by_name.setdefault(normalize_name(p.name), {}).setdefault(p.plan_no, []).append(p)
        for by_no in self._by_name.values():
            for day in by_no.values():
                day.sort(key=lambda p: p.start_sec)

    @classmethod
    def from_rows(cls, rows) -> "PlanBook":
        return cls([p for p in (_plan_from_row(r) for r in rows) if p is not None])

    @classmethod
    def from_csv(cls, path: str | Path) -> "PlanBook":
        with open(path, encoding="utf-8-sig", newline="") as f:
            return cls.from_rows(csv.DictReader(f))

    def names(self) -> list[str]:
        """책에 있는 교차로 이름들 (normalize_name 한 것)."""
        return sorted(self._by_name)

    def has(self, name: str) -> bool:
        return normalize_name(name) in self._by_name

    def plan_numbers(self, name: str) -> list[str]:
        return sorted(self._by_name.get(normalize_name(name), {}))

    def active(self, name: str, plan_no: str, sec_of_day: float) -> Plan | None:
        """그 시각에 돌고 있는 계획. 그날 첫 계획보다 이르면 전날의 마지막 계획이 이어진다."""
        day = self._by_name.get(normalize_name(name), {}).get(plan_no)
        if not day:
            return None
        current = day[-1]
        for p in day:
            if p.start_sec <= sec_of_day:
                current = p
            else:
                break
        return current
