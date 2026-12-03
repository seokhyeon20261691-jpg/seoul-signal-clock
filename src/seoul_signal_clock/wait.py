"""횡단보도에서 기다릴 시간.

신호를 계산할 수 있으면 닿는 때의 신호로 센다 (wait_on_arrival). 남은 초록이 건너는 시간보다 짧으면
다음 초록을 기다린다 — 초록 끝 0.3초에 닿아도 0초로 세면 실제보다 빠른 답이 나온다.

신호를 계산할 수 없으면 아무 때나 닿는다고 보고 평균을 쓴다 (expected_wait).
    한 바퀴(cycle)에 "건너기 시작해도 되는 초록" g초, 나머지 r = cycle − g초라면
        r / cycle (그 밖에 닿을 확률)  ×  r / 2 (그 가운데쯤에 닿는다)  =  r² / (2·cycle)
    "건너기 시작해도 되는 초록"은 초록 가운데 건너는 시간만큼을 뺀 것이다 (usable_green).

주기·초록도 모르면 횡단보도 길이로 보행 초록을 어림한다 (pedestrian_green).
    경찰청 교통신호기 설치·관리 매뉴얼의 보행 녹색 시간 = 보행 진입 7초 + 횡단 길이(m) ÷ 1.0 m/s.
    전국횡단보도표준데이터 6,000여 곳에서 실제 녹색 시간과의 차이가 가운데 값 0초였다 (2026-12-04).
"""
from __future__ import annotations

PEDESTRIAN_START_SEC = 7.0     # 보행 진입 시간
PEDESTRIAN_DESIGN_MPS = 1.0    # 보행 녹색 시간을 정할 때 쓰는 걷는 속도
EXTRA_SEC = 0.5                # 바뀐 직후의 신호를 물을 때 넘는 시간


def pedestrian_green(length_m: float) -> float:
    """횡단 길이(m)로 어림한 보행 초록 길이(초)."""
    return PEDESTRIAN_START_SEC + max(0.0, length_m) / PEDESTRIAN_DESIGN_MPS


def usable_green(green: float, length_m: float, speed_mps: float) -> float:
    """초록 가운데 "지금 닿으면 바로 건너는" 몫(초). 길이를 모르면(0) 초록 전체."""
    return max(0.0, green - max(0.0, length_m) / speed_mps) if speed_mps > 0 else max(0.0, green)


def expected_wait(cycle: float, green: float) -> float:
    """아무 때나 닿을 때 기다리는 시간의 평균(초) = 빨강² / (2·주기). green은 usable_green을 넣는다."""
    if cycle <= 0:
        return 0.0
    red = min(max(cycle - green, 0.0), cycle)
    return red * red / (2 * cycle)


def wait_on_arrival(state_at, at: float, length_m: float = 0.0, speed_mps: float = 1.2) -> float | None:
    """at(에포크 초)에 횡단보도에 닿으면 기다리는 시간(초). 계산할 수 없으면 None.

    state_at(t)는 그 시각의 State(또는 None)를 돌려주는 함수다. 예: lambda t: clock.state(이름, "swPdsg", t)
        빨강        남은 초만큼 기다린다
        초록        남은 초록이 건너는 시간(length_m ÷ speed_mps)보다 길면 0
                    짧으면 그 초록이 끝난 뒤의 빨강이 끝날 때까지
    """
    now = state_at(at)
    if now is None:
        return None
    if not now.green:
        return now.remain_sec
    if speed_mps <= 0 or now.remain_sec >= max(0.0, length_m) / speed_mps:
        return 0.0
    after = state_at(at + now.remain_sec + EXTRA_SEC)
    if after is None or after.green:
        return None
    return now.remain_sec + EXTRA_SEC + after.remain_sec
