"""시간표 + 시계 = 지금 신호.

신호기는 경찰청이 정한 시간표대로 돈다. 주기 안의 위치는

    위치 = (자정부터 센 초 − 오프셋) mod 주기

이고, 현시가 바뀌는 자리(현시 경계)는 시간표의 현시 초를 더해 가면 나온다. 2026-12-03에 서울 226개
교차로에서 C-ITS 실시간 값과 견주어, 차량 신호가 초록으로 바뀌는 순간의 68%가 이 경계 ±2초 안에 떨어지는
것을 확인했다 (무작위로 밀면 9%). README의 "검증" 참고.

다만 신호 하나가 어느 현시 경계에서 켜지고 꺼지는지, 경계에서 몇 초 밀리는지(노란불, 보행 지연)는 시간표에
없다. 그래서 신호마다 한 번 C-ITS로 맞춰 본다(calibrate). 그 뒤로는 호출 없이 계산한다.
"""
from __future__ import annotations

import datetime as dt
import statistics
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass

from .cits import Change, changes
from .holidays_kr import is_holiday
from .plans import Plan, PlanBook, normalize_name

KST = dt.timezone(dt.timedelta(hours=9))
DAY_TYPES = ("weekday", "saturday", "sunday")
DEFAULT_PLAN_NO = "1"     # 평일 계획으로 보인다 (2026-12-03 목요일 226곳 중 182곳이 계획 1에 가장 잘 맞았다)
MAX_LAG_SEC = 8.0         # 바뀌는 순간이 가장 가까운 경계에서 이보다 멀면 시간표로 설명되지 않는다
MAX_SPREAD_SEC = 2.0      # 같은 신호를 여러 번 맞춰 본 밀림 값이 이만큼 넘게 흩어지면 믿지 않는다
FIT_TOL_SEC = 2.0         # 계획 번호를 고를 때 "경계에 맞았다"로 치는 거리


# ---------------------------------------------------------------- 시각
def to_epoch(at) -> float:
    """에포크 초, datetime, "2026-12-03 12:30[:00]"(한국 시각) 가운데 무엇이든 에포크 초로."""
    if isinstance(at, (int, float)):
        return float(at)
    if isinstance(at, dt.datetime):
        return (at if at.tzinfo else at.replace(tzinfo=KST)).timestamp()
    if isinstance(at, str):
        return to_epoch(dt.datetime.fromisoformat(at.strip()))
    raise TypeError(f"시각으로 읽을 수 없다: {at!r}")


def day_and_second(at) -> tuple[str, float]:
    """(요일 종류, 한국 시각으로 자정부터 센 초). 공휴일(holidays_kr)은 일요일로 센다."""
    d = dt.datetime.fromtimestamp(to_epoch(at), KST)
    kind = "saturday" if d.weekday() == 5 else "sunday" if d.weekday() == 6 or is_holiday(d.date()) else "weekday"
    return kind, d.hour * 3600 + d.minute * 60 + d.second + d.microsecond / 1e6


def _gap(a: float, b: float, cycle: float) -> float:
    """주기 위의 두 자리 사이, b − a를 −cycle/2 ~ cycle/2로."""
    return (b - a + cycle / 2) % cycle - cycle / 2


# ---------------------------------------------------------------- 신호 하나의 모습
@dataclass(frozen=True)
class Anchor:
    """바뀌는 순간 = (링, 번호) 현시 경계 + lag초."""

    ring: str
    index: int
    lag: float


def nearest_anchor(plan: Plan, position: float) -> Anchor:
    """주기 안의 위치 하나를 가장 가까운 현시 경계 + 밀림으로."""
    ring, index, b = min(plan.boundaries(), key=lambda x: abs(_gap(x[2], position, plan.cycle)))
    return Anchor(ring, index, round(_gap(b, position, plan.cycle), 1))


@dataclass
class SignalProfile:
    """한 교차로의 신호 하나가 시간표의 어디서 켜지고 꺼지는가."""

    intersection: str            # 교차로 이름 (normalize_name 한 것)
    signal: str                  # "swPdsg"
    start: Anchor | None = None  # 초록이 켜지는 자리
    end: Anchor | None = None    # 초록이 꺼지는 자리
    samples: int = 0             # 맞춰 본 순간 수
    spread: float = 0.0          # 밀림 값이 흩어진 정도(초)
    plan: str | None = None      # 맞춰 본 시간표의 내용(Plan.key). 다른 시간표가 도는 때는 예측 불가

    @property
    def usable(self) -> bool:
        """시간표로 계산해도 되는가. 아니면 "예측 불가"."""
        return (self.start is not None and self.end is not None
                and abs(self.start.lag) <= MAX_LAG_SEC and abs(self.end.lag) <= MAX_LAG_SEC
                and self.spread <= MAX_SPREAD_SEC)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "SignalProfile":
        a = lambda x: Anchor(**x) if x else None  # noqa: E731
        return cls(d["intersection"], d["signal"], a(d.get("start")), a(d.get("end")),
                   int(d.get("samples", 0)), float(d.get("spread", 0.0)), d.get("plan"))


@dataclass(frozen=True)
class State:
    """지금 신호."""

    green: bool
    remain_sec: float   # 지금 색이 끝날 때까지
    cycle: int
    plan_no: str
    source: str = "police"   # 무엇으로 계산했나: "police"(경찰청 시간표) · "history"(지난 날 기록)


# ---------------------------------------------------------------- 시계
class SignalClock:
    """시간표(PlanBook) + 신호마다의 모습(SignalProfile) → 아무 때나 지금 신호."""

    def __init__(self, book: PlanBook, profiles: list[SignalProfile] | None = None,
                 day_plans: dict[tuple[str, str], str] | None = None):
        self.book = book
        self.profiles = {(p.intersection, p.signal): p for p in (profiles or [])}
        self.day_plans = dict(day_plans or {})  # (교차로, 요일 종류) → 계획 번호

    @classmethod
    def from_police_plans(cls, path, profiles=None, day_plans=None) -> "SignalClock":
        return cls(PlanBook.from_csv(path), profiles, day_plans)

    def plan_no(self, name: str, day_type: str) -> str:
        return self.day_plans.get((normalize_name(name), day_type), DEFAULT_PLAN_NO)

    def plan(self, name: str, at) -> Plan | None:
        kind, sec = day_and_second(at)
        return self.book.active(name, self.plan_no(name, kind), sec)

    def position(self, name: str, at) -> float | None:
        """주기 안의 위치(초). 그 교차로의 시간표가 없으면 None."""
        p = self.plan(name, at)
        return None if p is None else p.position(day_and_second(at)[1])

    def profile(self, name: str, signal: str) -> SignalProfile | None:
        return self.profiles.get((normalize_name(name), signal))

    def signals(self, name: str) -> list[str]:
        """맞춰 본 신호들의 이름."""
        key = normalize_name(name)
        return sorted(s for (n, s) in self.profiles if n == key)

    def state(self, name: str, signal: str, at) -> State | None:
        """그 시각의 신호. 시간표·맞춰 본 모습이 없거나 믿을 수 없으면 None("예측 불가")."""
        prof = self.profile(name, signal)
        plan = self.plan(name, at)
        if prof is None or not prof.usable or plan is None:
            return None
        if prof.plan is not None and plan.key != prof.plan:
            return None  # 맞춰 본 것과 다른 시간표(다른 시간대·요일)가 돌고 있다. 그 시간표에서의 자리는 모른다
        bs, be = plan.boundary_at(prof.start.ring, prof.start.index), plan.boundary_at(prof.end.ring, prof.end.index)
        if bs is None or be is None:
            return None  # 이 시간대 계획은 현시 수가 달라 그 경계가 없다
        c = plan.cycle
        start, end = (bs + prof.start.lag) % c, (be + prof.end.lag) % c
        pos = plan.position(day_and_second(at)[1])
        green = (pos - start) % c < (end - start) % c
        remain = (end - pos) % c if green else (start - pos) % c
        return State(green, round(remain, 1), c, plan.plan_no)

    # ------------------------------------------------------------ 맞춰 보기
    def calibrate(self, observations) -> list[SignalProfile]:
        """C-ITS 응답들로 신호마다의 모습과 요일별 계획 번호를 배운다. 배운 것을 돌려주고 시계에도 넣는다.

        observations: (교차로 이름, 응답 한 줄)들. 한 교차로를 주기 안의 서로 다른 때에 두세 번 받아 두면
        초록이 켜지는 순간과 꺼지는 순간이 둘 다 잡힌다.
        """
        by_name: dict[str, list[Change]] = defaultdict(list)
        for name, row in observations:
            by_name[normalize_name(name)].extend(changes(row))
        learned = []
        for name, chs in by_name.items():
            if not chs or not self.book.has(name):
                continue
            # 요일 종류마다, 바뀌는 순간이 경계에 가장 많이 맞는 계획 번호를 고른다
            for kind in DAY_TYPES:
                part = [c for c in chs if day_and_second(c.at)[0] == kind]
                if part:
                    self.day_plans[(name, kind)] = self._best_plan(name, part)
            # 신호마다 (변화 종류, 시간표 내용, 자리). 시간대마다 시간표가 다르면 자리도 다르므로,
            # 가장 많이 본 시간표 하나에서만 배우고 그 시간표를 기억한다
            seen: dict[str, list[tuple[str, str, Anchor]]] = defaultdict(list)
            for c in chs:
                plan = self.plan(name, c.at)
                if plan is not None:
                    seen[c.signal].append((c.kind, plan.key, nearest_anchor(plan, plan.position(day_and_second(c.at)[1]))))
            for signal in sorted(seen):
                key, _ = Counter(k for _, k, _ in seen[signal]).most_common(1)[0]
                prof = SignalProfile(name, signal, plan=key)
                spreads = []
                for kind in ("green_start", "green_end"):
                    got = [a for k, pk, a in seen[signal] if k == kind and pk == key]
                    if not got:
                        continue
                    (ring, index), _ = Counter((a.ring, a.index) for a in got).most_common(1)[0]
                    lags = [a.lag for a in got if (a.ring, a.index) == (ring, index)]
                    anchor = Anchor(ring, index, round(statistics.median(lags), 1))
                    setattr(prof, "start" if kind == "green_start" else "end", anchor)
                    prof.samples += len(got)
                    spread = max(abs(x - anchor.lag) for x in lags)
                    if len(lags) < 0.75 * len(got):  # 다른 경계에 붙은 순간이 많다 = 시간표대로 돌지 않는다
                        spread = max(spread, MAX_SPREAD_SEC + 1)
                    spreads.append(spread)
                prof.spread = max(spreads, default=0.0)
                self.profiles[(name, signal)] = prof
                learned.append(prof)
        return learned

    def next_probe(self, name: str, after, margin: float = 5.0) -> float | None:
        """두 번째로 C-ITS를 부를 때(에포크 초). 첫 응답으로 "켜지는 자리"만 배운 신호는 초록인 동안에,
        "꺼지는 자리"만 배운 신호는 빨강인 동안에 부르면 나머지 하나가 잡힌다.
        아는 자리에서 margin초 뒤 가운데 after 이후 가장 이른 때. 더 배울 신호가 없거나 시간표가 없으면 None."""
        t0 = to_epoch(after)
        plan = self.plan(name, t0)
        if plan is None:
            return None
        pos = plan.position(day_and_second(t0)[1])
        waits = []
        for (n, _), prof in self.profiles.items():
            if n != normalize_name(name) or (prof.start is None) == (prof.end is None):
                continue
            if prof.plan is not None and prof.plan != plan.key:
                continue
            known = prof.start or prof.end
            b = plan.boundary_at(known.ring, known.index)
            if b is not None:
                waits.append((b + known.lag + margin - pos) % plan.cycle)
        return t0 + min(waits) if waits else None

    def _best_plan(self, name: str, chs: list[Change]) -> str:
        """바뀌는 순간들을 가장 잘 설명하는 계획 번호.

        첫째 기준: 같은 신호의 같은 변화가 매번 같은 경계에, MAX_LAG_SEC 안으로 붙는 순간 수.
        보행 신호는 경계에서 몇 초 늦게 켜지므로 ±2초 맞춤만 세면 엉뚱한 계획이 이길 수 있다.
        둘째 기준: ±FIT_TOL_SEC 안에 떨어진 순간 수. 같으면 기본 계획(1)."""
        best, best_score = DEFAULT_PLAN_NO, (-1, -1)
        for no in self.book.plan_numbers(name):
            groups: dict[tuple[str, str], list[Anchor]] = defaultdict(list)
            for c in chs:
                sec = day_and_second(c.at)[1]
                plan = self.book.active(name, no, sec)
                if plan:
                    groups[(c.signal, c.kind)].append(nearest_anchor(plan, plan.position(sec)))
            steady = close = 0
            for got in groups.values():
                ok = [a for a in got if abs(a.lag) <= MAX_LAG_SEC]
                if ok:
                    steady += Counter((a.ring, a.index) for a in ok).most_common(1)[0][1]
                close += sum(abs(a.lag) <= FIT_TOL_SEC for a in got)
            score = (steady, close)
            if score > best_score or (score == best_score and no == DEFAULT_PLAN_NO):
                best, best_score = no, score
        return best

    # ------------------------------------------------------------ 저장
    def profiles_to_json(self) -> dict:
        return {"profiles": [p.to_dict() for p in self.profiles.values()],
                "day_plans": [[n, k, v] for (n, k), v in sorted(self.day_plans.items())]}

    def load_profiles(self, data: dict) -> None:
        for d in data.get("profiles", []):
            p = SignalProfile.from_dict(d)
            self.profiles[(p.intersection, p.signal)] = p
        for n, k, v in data.get("day_plans", []):
            self.day_plans[(n, k)] = v
