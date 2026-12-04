"""서울 T Data C-ITS 실시간 신호(v2xSignalPhaseTimingFusionCurrentInfo) 응답 한 줄을 "바뀌는 순간"들로 읽는다.

응답 한 줄의 모양 (2026-11-28~12-03에 실제 응답으로 확인):

    trsmUtcTime            값이 만들어진 시각. UTC 밀리초
    swPdsgStatNm           남서쪽 보행 신호의 상태. 앞 두 글자가 방향(nt ne et se st sw wt nw), 뒤가 종류
    swPdsgRmdrCs           그 상태가 끝날 때까지 남은 시간. 0.1초 단위 (3600.1초 = 모른다는 표시)

종류: Pdsg 보행, Stsg 직진, Ltsg 좌회전, Bssg 버스, Utsg 유턴 …
상태:
    stop-And-Remain                빨강
    protected-Movement-Allowed     초록
    permissive-Movement-Allowed    깜빡이는 초록 (보행) — 남은 시간은 초록 전체가 끝나는 때를 가리킨다
    protected-clearance            노란불 등 정리 시간

그래서 남은 시간 하나가 "바뀌는 순간" 하나를 알려 준다.
    빨강이고 n초 남음     → n초 뒤에 초록이 켜진다    (green_start)
    초록이고 n초 남음     → n초 뒤에 초록이 꺼진다    (green_end)
"""
from __future__ import annotations

import math
from dataclasses import dataclass

GREEN_WORD = "Movement-Allowed"
RED_WORD = "stop-And-Remain"
MIN_REMAIN_SEC = 2.0     # 바뀌는 순간에는 상태가 먼저, 남은 시간이 뒤따라 바뀐다. 이보다 짧은 값은 믿지 않는다
MAX_REMAIN_SEC = 600.0   # 이보다 길면 값이 아니라 "모른다"는 표시다


@dataclass(frozen=True)
class Change:
    """신호 하나가 바뀌는 순간."""

    signal: str   # "swPdsg"처럼 방향 + 종류
    kind: str     # "green_start" 또는 "green_end"
    at: float     # 에포크 초

    @property
    def pedestrian(self) -> bool:
        return self.signal.endswith("Pdsg")


def _number(value) -> float | None:
    try:
        n = float(value)
    except (TypeError, ValueError):
        return None
    return n if math.isfinite(n) else None


def stamped_at(row: dict) -> float | None:
    """값이 만들어진 시각(에포크 초)."""
    ms = _number(row.get("trsmUtcTime")) if isinstance(row, dict) else None
    return None if ms is None else ms / 1000


def changes(row: dict, pedestrian_only: bool = False) -> list[Change]:
    """응답 한 줄 → 신호마다 다음에 바뀌는 순간. 쓸 수 없는 값(모름·너무 짧음·정리 시간)은 뺀다."""
    t = stamped_at(row)
    if t is None:
        return []
    out = []
    for key, status in row.items():
        if not key.endswith("StatNm") or not isinstance(status, str):
            continue
        signal = key[: -len("StatNm")]
        if pedestrian_only and not signal.endswith("Pdsg"):
            continue
        remain = _number(row.get(signal + "RmdrCs"))
        if remain is None:
            continue
        remain /= 10
        if not MIN_REMAIN_SEC <= remain <= MAX_REMAIN_SEC:
            continue
        if GREEN_WORD in status:
            kind = "green_end"
        elif status == RED_WORD:
            kind = "green_start"
        else:
            continue  # 정리 시간이 끝나는 순간은 빨강이 켜지는 때라 초록의 시작·끝이 아니다
        out.append(Change(signal, kind, t + remain))
    return out
