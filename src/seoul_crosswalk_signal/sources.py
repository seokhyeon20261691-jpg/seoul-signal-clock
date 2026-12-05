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

남은 시간을 "모름"(3600.1초)으로 주는 교차로(서울 약 70곳, 680 숭실대입구역 등)는 바뀌는 순간이 없어 위처럼 견줄 수 없다.
그래도 지금 색(빨강·초록)은 온다. 그래서 색으로 견준다 (2026-12-05).
    받을 때마다 시간표가 말하는 그 순간의 색과 실제 색을 견줘 쌓는다. 시간표로 바뀌는 순간에서 COLOR_MARGIN_SEC 안이면
    (찍힌 시각의 1초 오차로 갈릴 수 있어) 세지 않는다.
    FRESH_SEC 안에 쌓인 것이 COLOR_NEED개 이상이고 모두 같으며 그중 초록이 COLOR_NEED_GREEN개 이상이면 맞았다,
    COLOR_FAIL개 이상 다르면 틀렸다(하나는 찍힌 시각의 오차일 수 있다). 초록을 따로 요구하는 까닭: 빨강이 길어
    (초록 40초 / 주기 160초) 빨강끼리 맞는 것은 우연이 많다.
    검증 (2026-12-05, 50일 기록: 앞 평일로 시간표, 빼 둔 평일 6일, 신호 약 4,300번, 받는 간격 1~10분 무작위):
        맞는 시간표      판단이 난 것 가운데 94%가 "맞았다", 6%가 "틀렸다"
        밀린 시간표      (시간표가 바뀐 경우를 흉내: 위상을 10초~주기-10초 밀기) 91%가 "틀렸다", 9%가 "맞았다"
        판단까지 받은 수  가운데 값 4~5번
    색은 몇 초 어긋남을 가려내지 못한다(바뀌는 순간 확인처럼 ±2초를 보증하지 않는다). 시간표가 통째로 바뀐 것을 잡는 용도다.
    남은 시간을 모르는 교차로는 실시간을 불러도 색밖에 오지 않으므로, 색으로 맞았으면 부르지 않는 것이 손해가 아니다.

출처의 순서: 최근 확인에서 맞은 출처, 그다음 확인하지 않은 출처 가운데 지난 날 기록(history), 경찰청 시간표(police).
history는 위 91%, police는 맞춰 본 자리로 몇 시간 뒤를 맞혀 낮에 약 80%였다 (2026-12-03).
"""
from __future__ import annotations

import time
from dataclasses import dataclass

from .cits import GREEN_WORD, RED_WORD, changes
from .clock import State, to_epoch

MATCH_SEC = 2.0             # 실시간이 알려 준 바뀌는 순간과 이 안이면 "맞았다"
FRESH_SEC = 3 * 3600.0      # 확인 결과를 믿는 시간
SOURCES = ("history", "police")
COLOR_MARGIN_SEC = 2.0      # 색으로 견줄 때: 시간표로 바뀌는 순간에서 이 안이면 세지 않는다
COLOR_NEED = 5              # 색으로 견줄 때: 맞았다고 하려면 FRESH_SEC 안에 같은 색이 이만큼
COLOR_NEED_GREEN = 1        # 그중 초록이 이만큼
COLOR_FAIL = 2              # 색으로 견줄 때: FRESH_SEC 안에 다른 색이 이만큼이면 틀렸다 (하나는 찍힌 시각의 오차일 수 있다)
COLOR_KEEP = 12             # 신호마다 기억하는 색 견줌 수


@dataclass(frozen=True)
class Check:
    """한 출처·신호를 실시간으로 견준 결과."""

    at: float        # 견준 때 (에포크 초)
    error: float     # 실시간 − 시간표 (초). 실시간이 늦게 바뀌면 +. 색으로 견줬으면 0
    ok: bool
    how: str = "time"   # "time"(바뀌는 순간으로) · "color"(남은 시간을 몰라 지금 색으로)


class Signals:
    """history(HistoryClock)와 police(SignalClock) 가운데 있는 것으로 계산하고, 실시간 응답으로 확인한다."""

    def __init__(self, history=None, police=None, names: dict[str, str] | None = None,
                 fresh_sec: float = FRESH_SEC, match_sec: float = MATCH_SEC):
        self.history = history
        self.police = police
        self.names = {str(k): v for k, v in (names or {}).items()}   # 교차로 번호 → 경찰청 교차로 이름 (police를 쓸 때)
        self.fresh_sec, self.match_sec = fresh_sec, match_sec
        self.checks: dict[tuple[str, str, str], Check] = {}           # (출처, 교차로, 신호) → 마지막 확인
        self.colors: dict[tuple[str, str, str], list[tuple[float, bool, bool]]] = {}   # → [(때, 같았나, 초록이었나)]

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

    def explain(self, itst: str, signal: str, at=None) -> dict | None:
        """state가 그 시각에 쓰는 출처를 화면에 보여 줄 말로. 계산할 수 없으면 None.
        {"source": "history" | "police", "span": (시작 초, 끝 초) 또는 None (자정부터, history만), "check": Check 또는 None}
        check는 FRESH_SEC 안의 마지막 확인(맞은 것만 — 틀린 출처는 state가 쓰지 않는다). 없으면 아직 확인 전이다."""
        t = time.time() if at is None else to_epoch(at)
        itst = str(itst)
        s = self.state(itst, signal, t)
        if s is None:
            return None
        source = s.source if s.source in SOURCES else "police"
        span = self.history.span(itst, signal, t) if source == "history" and self.history is not None else None
        c = self.last_check(source, itst, signal, t)
        return {"source": source, "span": span, "check": c if c is not None and c.ok else None}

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
        found = changes(row, pedestrian_only=True)
        timed = {ch.signal for ch in found}
        for key, status in row.items():   # 남은 시간을 몰라 바뀌는 순간이 없는 보행 신호는 색으로
            if not key.endswith("PdsgStatNm") or not isinstance(status, str):
                continue
            signal = key[: -len("StatNm")]
            if signal in timed or (GREEN_WORD not in status and status != RED_WORD):
                continue
            for source in SOURCES:
                c = self._color_check(source, itst, signal, stamped, GREEN_WORD in status)
                if c is not None:
                    out.append((source, signal, c))
        for ch in found:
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

    def _color_check(self, source: str, itst: str, signal: str, t: float, live_green: bool) -> Check | None:
        """지금 색 하나를 시간표와 견줘 쌓고, 판단이 서면 확인을 남긴다. 판단이 안 서면(아직 적다·경계 근처) None."""
        s = self._raw(source, itst, signal, t)
        if s is None or s.remain_sec < COLOR_MARGIN_SEC:
            return None
        before = self._raw(source, itst, signal, t - COLOR_MARGIN_SEC)
        if before is None or before.green != s.green:
            return None
        key = (source, itst, signal)
        kept = [x for x in self.colors.get(key, []) if 0 <= t - x[0] <= self.fresh_sec]
        kept = (kept + [(t, s.green == live_green, live_green)])[-COLOR_KEEP:]
        self.colors[key] = kept
        agree = [x for x in kept if x[1]]
        miss = len(kept) - len(agree)
        if miss >= COLOR_FAIL:
            c = Check(t, 0.0, False, "color")
        elif miss < COLOR_FAIL and len(agree) >= COLOR_NEED and sum(x[2] for x in agree) >= COLOR_NEED_GREEN:
            c = Check(t, 0.0, True, "color")
        else:
            return None
        self.checks[key] = c
        return c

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
