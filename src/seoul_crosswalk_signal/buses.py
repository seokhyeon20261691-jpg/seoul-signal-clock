"""버스 위치로 신호 주기를 어림한다 (2026-12-04). 위상(초록이 켜지는 때)은 거칠게만 나온다.

서울 버스 위치 API는 차량마다 약 20~40초에 한 번 좌표를 준다. 버스가 신호등을 지나가는 순간은 그 방향 차량 신호가
초록일 때라서, 같은 시간대의 통과 시각들을 주기 후보로 접으면 맞는 주기에서 한쪽으로 몰린다.

    ps = passes_through(track, lat, lng)        # track: 한 차량의 [(에포크 초, 위도, 경도), ...] 시각순
    cycle, prob = fold_cycle([t for t, heading in ps], [h for t, h in ps])

검증 (2026-12-04 하루 3.7시간, 버스 5개 노선, C-ITS 교차로 237곳의 지난 날 기록 주기를 정답으로, Fable 검토):
    칸(교차로 × 시간대)당 통과 40개 이상이면 주기 82% (가장 흔한 160초로 찍으면 8%), 6~40개는 50~60%.
    통과 시각을 무작위로 흔들면 18% 이하 — 신호는 진짜다. 느린 통과(정류장·정체, 5 m/s 미만)는 보간 시각이 틀려 뺀다.
    빠른 통과만 쓰면 40개 이상 칸에서 확신(≥0.9) 정확도 87% → 95%. 우도는 0.5배로 눌러야 확률이 정직하다.
조심할 것:
    - 곁(150 m 안) C-ITS 교차로가 있으면 그 주기(맞음 89~95%)가 버스보다 낫다. 섞으면 오히려 나빠진다(95% → 85%).
      버스는 곁에 C-ITS가 없는 곳에서만 쓴다.
    - 확신했는데 틀린 것의 주원인은 상류 신호다: 버스가 앞 교차로에서 무리 지어 풀려 와 그 주기를 집는다.
    - 출퇴근 간선은 주기가 200초를 넘는 곳이 10%라 후보를 240초까지 둔다.
    - 위상은 ±10~20초 수준이다(좌표 간격의 한계). 켜지는 순간으로는 쓰지 못한다.
"""
from __future__ import annotations

import math

CANDIDATES = tuple(range(60, 241, 10))
_PRIOR = {60: 0.0015, 70: 0.0043, 80: 0.0064, 90: 0.0053, 100: 0.0185, 110: 0.0306, 120: 0.0615, 130: 0.1179,
          140: 0.1532, 150: 0.1325, 160: 0.1862, 170: 0.1310, 180: 0.0586, 190: 0.0415, 200: 0.0313}
PRIOR = {c: _PRIOR.get(c, 0.01) for c in CANDIDATES}   # 200초 넘는 것은 출퇴근 간선에서 드물게 (전체 1.8%)
MAX_GAP_SEC = 45.0
SIDE_M = 25.0
MIN_SPEED_MPS = 5.0
SIGMA_SEC = 8.0
TEMPER = 0.5


def _xy(lat: float, lng: float, lat0: float) -> tuple[float, float]:
    return lng * 111_320 * math.cos(math.radians(lat0)), lat * 110_540


def passes_through(track, lat: float, lng: float, max_gap: float = MAX_GAP_SEC, side_m: float = SIDE_M,
                   min_speed: float = MIN_SPEED_MPS) -> list[tuple[float, float]]:
    """한 차량의 좌표들(시각순 [(에포크 초, 위도, 경도)])에서 (lat, lng)을 지나간 순간들 [(시각, 방위 0~180°)].
    이어진 두 점이 그 자리를 사이에 두고(선분 위, 선에서 side_m 안) max_gap초 안에 찍혔고 min_speed 이상일 때만.
    같은 시각의 겹친 좌표는 한 번만 본다."""
    out = []
    pts = sorted(set((float(t), float(a), float(b)) for t, a, b in track))
    px, py = _xy(lat, lng, lat)
    for (ta, la, na), (tb, lb, nb) in zip(pts, pts[1:]):
        dt = tb - ta
        if not 0 < dt <= max_gap:
            continue
        ax, ay = _xy(la, na, lat)
        bx, by = _xy(lb, nb, lat)
        dx, dy = bx - ax, by - ay
        length2 = dx * dx + dy * dy
        if length2 < 25 or math.sqrt(length2) / dt < min_speed:
            continue
        u = ((px - ax) * dx + (py - ay) * dy) / length2
        side = abs((px - ax) * dy - (py - ay) * dx) / math.sqrt(length2)
        if 0 < u < 1 and side <= side_m:
            out.append((ta + u * dt, math.degrees(math.atan2(dx, dy)) % 180))
    return sorted(out)


def fold_cycle(times, headings=None, prior: dict | None = None, sigma: float = SIGMA_SEC,
               temper: float = TEMPER, days=None, stops=None, stop_headings=None,
               stop_days=None) -> tuple[int, float] | None:
    """통과 시각들 → (가장 그럴듯한 주기, 그 사후 확률). 통과가 2개 미만이면 None.

    (날, 방위 묶음)마다 n·R²(접었을 때 몰린 정도, 무작위면 평균 1)를 더한다.
        방위   남북·동서 두 묶음은 반 주기 어긋나 있어 따로 본다.
        날     days(통과마다 그날 이름)를 주면 날마다 따로 접는다. 86400이 주기로 나누어떨어지지 않으면(70·110·130·
               140·170초 …) 날이 바뀔 때 에포크 초의 위상이 밀리기 때문이다 (2차 검토).
    stops: 그 방향이 빨강이라 서 있던 버스의 시각(stops_before) — 같은 묶음에서 반대 위상의 증거로 뺀다
           (검토: 통과 10~20개 칸 57% → 70%).
    시각 흔들림 sigma초만큼 R이 깎이는 몫을 보정하고, 우도는 temper배로 눌러 확률을 정직하게 한다(검토: 0.5)."""
    times = [float(t) for t in times]
    if len(times) < 2:
        return None

    def group(h, d):
        a = float(h) % 180
        return (d, 0 if a < 45 or a >= 135 else 1)
    heads = list(headings) if headings is not None else [0.0] * len(times)
    dlist = list(days) if days is not None else [None] * len(times)
    groups: dict = {}
    for t, h, d in zip(times, heads, dlist):
        groups.setdefault(group(h, d), ([], []))[0].append(t)
    if stops:
        sh = list(stop_headings) if stop_headings is not None else [0.0] * len(stops)
        sd = list(stop_days) if stop_days is not None else [None] * len(stops)
        for t, h, d in zip(stops, sh, sd):
            if group(h, d) in groups:
                groups[group(h, d)][1].append(float(t))
    prior = prior or PRIOR
    scores = []
    for c in CANDIDATES:
        z = 0.0
        for ps, ss in groups.values():
            n = len(ps) + len(ss)
            if n < 2:
                continue
            s = sum(math.cos(2 * math.pi * t / c) for t in ps) - sum(math.cos(2 * math.pi * t / c) for t in ss)
            k = sum(math.sin(2 * math.pi * t / c) for t in ps) - sum(math.sin(2 * math.pi * t / c) for t in ss)
            z += (s * s + k * k) / n
        damp = math.exp(-(2 * math.pi * sigma / c) ** 2)
        scores.append((math.log(prior.get(c, 1e-4)) + temper * z * damp, c))
    top = max(v for v, _ in scores)
    total = sum(math.exp(v - top) for v, _ in scores)
    v, c = max(scores)
    return c, math.exp(v - top) / total


def stops_before(track, lat: float, lng: float, max_gap: float = MAX_GAP_SEC, still_m: float = 10.0,
                 near_m: tuple[float, float] = (10.0, 80.0), pass_within: float = 150.0) -> list[tuple[float, float]]:
    """한 차량의 좌표들(시각순 [(에포크 초, 위도, 경도, 정류장인가)])에서 (lat, lng) 앞에 서 있던 때 [(시각, 방위)].
    이어진 두 점이 still_m 안이고 둘 다 정류장이 아니며(stopFlag 0) 교차로에서 near_m 거리이고, 그 뒤 pass_within초
    안에 같은 차량이 교차로를 지나갔으면, 그 방향이 빨강이라 서 있던 것이다. 한 번 기다린 것은 하나(평균 시각)로 센다.
    방위는 그 뒤 지나간 방향이다."""
    pts = sorted(set((float(t), float(a), float(b), bool(s)) for t, a, b, s in track))
    crossings = passes_through([(t, a, b) for t, a, b, _ in pts], lat, lng, max_gap=max_gap, min_speed=0.0)
    out, waiting = [], []
    for (ta, la, na, sa), (tb, lb, nb, sb) in zip(pts, pts[1:]):
        if 0 < tb - ta <= max_gap and not sa and not sb:
            ax, ay = _xy(la, na, lat)
            bx, by = _xy(lb, nb, lat)
            px, py = _xy(lat, lng, lat)
            d = math.hypot((ax + bx) / 2 - px, (ay + by) / 2 - py)
            if math.hypot(bx - ax, by - ay) <= still_m and near_m[0] <= d <= near_m[1]:
                waiting.append((ta + tb) / 2)
                continue
        if waiting:
            nxt = next(((t, h) for t, h in crossings if waiting[-1] < t <= waiting[-1] + pass_within), None)
            if nxt is not None:
                out.append((sum(waiting) / len(waiting), nxt[1]))
            waiting = []
    return out


def quiet_window(times, cycle: float, headings=None, crossing_heading: float | None = None,
                 min_passes: int = 12) -> tuple[float, float] | None:
    """주기로 접었을 때 버스가 한 번도 지나가지 않은 가장 긴 구간 → (그 구간 가운데, 길이), 자정부터 센 초 mod cycle.

    횡단보도를 가로질러 달리는 버스(큰길 가운데의 단일로 횡단보도가 그렇다)가 멈춰 있는 동안이 보행 초록이다.
    crossing_heading(횡단보도가 가로지르는 길의 방위, 0~180°)을 주면 그 방위 ±45° 버스만 쓴다.
    검증(Fable, C-ITS 정답 주기로 접음): 직각 축 버스의 가장 큰 빈 구간 가운데 = 보행 초록 가운데, 오차 중앙 15초,
    20초 안 63%(통과 20개 이상이면 72%). 그래서 켜지는 순간이 아니라 ±20초 폭의 약한 짐작으로만 쓴다.
    통과가 min_passes개보다 적으면 None."""
    sel = []
    heads = list(headings) if headings is not None else [None] * len(list(times))
    for t, h in zip(times, heads):
        if crossing_heading is not None and h is not None:
            d = abs((float(h) - crossing_heading + 90) % 180 - 90)
            if d > 45:
                continue
        sel.append(float(t) % cycle)
    if len(sel) < min_passes:
        return None
    sel.sort()
    gaps = [(sel[i + 1] - sel[i], sel[i]) for i in range(len(sel) - 1)] + [(sel[0] + cycle - sel[-1], sel[-1])]
    length, start = max(gaps)
    return (start + length / 2) % cycle, length
