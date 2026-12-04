"""시간표 두 가지 + 실시간 확인 = 하나의 시계 (Signals).

    signals = Signals(history=HistoryClock.load("signal_history.json"),
                      police=SignalClock.from_police_plans("police_plan_rows.csv"), names={"1234": "신촌현대백화점"})
    if signals.need_live("1234", now):                 # 이 교차로를 실시간으로 확인해야 하나
        for row in C-ITS 응답:                          # 구(區) 하나를 부르면 교차로 수십 곳이 한꺼번에 온다
            signals.learn(row["itstId"], row)            # 받은 교차로마다 시간표 계산이 맞는지 견준다
    signals.state("1234", "swPdsg", now)               # State(..., source="history" | "police")

왜 셋을 같이 쓰나. 실시간(C-ITS)은 정확하지만 하루 1,000번까지라 아껴 써야 하고, 시간표는 호출이 없지만
신호마다·날마다 틀릴 때가 있다. 그래서 실시간 값을 받을 때마다 그 교차로의 시간표 계산과 견준다.
    맞았다    그 신호는 FRESH_SEC 동안 실시간 없이 시간표로 계산한다 (need_live가 False) → 호출이 준다
    틀렸다    그 동안 그 출처를 쓰지 않는다. 다른 출처가 있으면 그것을, 없으면 실시간을 쓴다
견주는 일은 이미 받은 응답으로 하므로 호출이 늘지 않는다.

검증 (2026-12-04, T Data 신호 이력 50일: 앞 43일로 합친 history 시간표, 빼 둔 평일 5일로 시험).
신호마다 한 시간에 한 번 실시간으로 확인했다고 치고, 그 뒤에 바뀐 순간들을 맞혀 봤다.
    확인하지 않고 계산                   ±2초 안 91%
    확인에서 맞았던 신호, 그 뒤 15분     98.9%    3시간까지 97.9%     (확인한 신호의 약 91%가 맞았다)
    확인에서 틀렸던 신호, 그 뒤 1시간    18%      → 쓰지 않는다
    틀린 만큼 밀어서 고쳐 계산           25~37%   → 고치지 않는다 (어긋남이 그때그때 다르다: 감응·시간표 바뀜)
그래서 FRESH_SEC를 3시간으로 둔다.

출처의 순서: 최근 확인에서 맞은 출처, 그다음 확인하지 않은 출처 가운데 지난 날 기록(history), 경찰청 시간표(police).
history는 위 91%, police는 맞춰 본 자리로 몇 시간 뒤를 맞혀 낮에 약 80%였다 (2026-12-03).
"""
from __future__ import annotations

import time
from dataclasses import dataclass

from .cits import changes
from .clock import State, to_epoch

MATCH_SEC = 2.0             # 실시간이 알려 준 바뀌는 순간과 이 안이면 "맞았다"
FRESH_SEC = 3 * 3600.0      # 확인 결과를 믿는 시간
SOURCES = ("history", "police")


@dataclass(frozen=True)
class Check:
    """한 출처·신호를 실시간으로 견준 결과."""

    at: float        # 견준 때 (에포크 초)
    error: float     # 실시간 − 시간표 (초). 실시간이 늦게 바뀌면 +
    ok: bool


class Signals:
    """history(HistoryClock)와 police(SignalClock) 가운데 있는 것으로 계산하고, 실시간 응답으로 확인한다."""

    def __init__(self, history=None, police=None, names: dict[str, str] | None = None,
                 fresh_sec: float = FRESH_SEC, match_sec: float = MATCH_SEC):
        self.history = history
        self.police = police
        self.names = {str(k): v for k, v in (names or {}).items()}   # 교차로 번호 → 경찰청 교차로 이름 (police를 쓸 때)
        self.fresh_sec, self.match_sec = fresh_sec, match_sec
        self.checks: dict[tuple[str, str, str], Check] = {}           # (출처, 교차로, 신호) → 마지막 확인

    # ------------------------------------------------------------ 계산
    def _raw(self, source: str, itst: str, signal: str, t: float) -> State | None:
        if source == "history" and self.history is not None:
            return self.history.state(itst, signal, t)
        if source == "police" and self.police is not None and itst in self.names:
            return self.police.state(self.names[itst], signal, t)
        return None

    def last_check(self, source: str, itst: str, signal: str, at=None) -> Check | None:
        """FRESH_SEC 안의 마지막 확인. 없으면 None."""
        t = time.time() if at is None else to_epoch(at)
        c = self.checks.get((source, str(itst), signal))
        return c if c is not None and 0 <= t - c.at <= self.fresh_sec else None

    def state(self, itst: str, signal: str, at=None, checked_only: bool = False) -> State | None:
        """그 시각의 신호. 계산할 출처가 없으면 None.
        최근 확인에서 맞은 출처를 먼저 쓰고 틀린 출처는 건너뛴다. checked_only면 최근에 확인해 맞은 출처만 쓴다."""
        t = time.time() if at is None else to_epoch(at)
        itst = str(itst)
        passed, unchecked = [], []
        for source in SOURCES:
            c = self.last_check(source, itst, signal, t)
            if c is None:
                unchecked.append(source)
            elif c.ok:
                passed.append(source)
        for source in passed + ([] if checked_only else unchecked):
            s = self._raw(source, itst, signal, t)
            if s is not None:
                return s
        return None

    def signals(self, itst: str) -> list[str]:
        """계산할 수 있는 신호들의 이름."""
        out = set(self.history.signals(itst)) if self.history is not None else set()
        if self.police is not None and str(itst) in self.names:
            out.update(self.police.signals(self.names[str(itst)]))
        return sorted(out)

    # ------------------------------------------------------------ 실시간으로 확인
    def need_live(self, itst: str, at=None, signals: list[str] | None = None) -> bool:
        """이 교차로를 실시간으로 불러야 하나. 물을 신호(없으면 그 교차로의 보행 신호 전부)가 모두 최근 확인에서
        맞았고 지금 계산되면 False. 하나라도 확인하지 않았거나 틀렸거나 계산할 수 없으면 True."""
        t = time.time() if at is None else to_epoch(at)
        names = signals if signals is not None else [s for s in self.signals(itst) if s.endswith("Pdsg")]
        return not names or any(self.state(itst, s, t, checked_only=True) is None for s in names)

    def learn(self, itst: str, row: dict) -> list[tuple[str, str, Check]]:
        """C-ITS 응답 한 줄로 그 교차로의 출처마다 계산을 견주고 기억한다. 견준 (출처, 신호, 결과)를 돌려준다.

        실시간이 "n초 뒤에 초록이 켜진다(꺼진다)"고 알려 준 순간마다, 그 줄이 찍힌 때부터 시간표로 센 같은 변화의
        때와 견준다(지금 색이 다르면 그 색이 끝난 뒤의 변화). 앞뒤 주기 가운데 가까운 쪽과의 차이가 match_sec 안이면 맞았다."""
        itst = str(itst)
        out: list[tuple[str, str, Check]] = []
        if row.get("trsmUtcTime") is None:
            return out
        stamped = float(row["trsmUtcTime"]) / 1000
        for ch in changes(row, pedestrian_only=True):
            for source in SOURCES:
                got = self._predicted(source, itst, ch.signal, stamped, ch.kind)
                if got is None:
                    continue
                at, cycle = got
                error = ch.at - at
                if cycle > 0:
                    error = (error + cycle / 2) % cycle - cycle / 2
                c = Check(stamped, round(error, 1), abs(error) <= self.match_sec)
                self.checks[(source, itst, ch.signal)] = c
                out.append((source, ch.signal, c))
        return out

    def _predicted(self, source: str, itst: str, signal: str, t: float, kind: str) -> tuple[float, float] | None:
        """시간표로 t 다음에 kind("green_start" | "green_end")가 일어나는 때와 주기. 계산할 수 없으면 None."""
        s = self._raw(source, itst, signal, t)
        if s is None:
            return None
        if s.green == (kind == "green_end"):
            return t + s.remain_sec, s.cycle
        t2 = t + s.remain_sec + 0.5            # 지금 색이 끝난 뒤
        s2 = self._raw(source, itst, signal, t2)
        if s2 is None or s2.green != (kind == "green_end"):
            return None
        return t2 + s2.remain_sec, s.cycle
