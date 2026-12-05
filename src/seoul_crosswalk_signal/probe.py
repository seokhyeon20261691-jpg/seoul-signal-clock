"""적게 불러 시간표 빈칸 채우기 (probe) — 2026-12-05, 페이블(Claude Fable)과 같이 설계.

T Data C-ITS 실시간 API는 구(sggCd) 하나를 부르면 그 구의 모든 신호 교차로를 한꺼번에 준다. 그래서 "언제 부를지"만
잘 고르면 한 번 부를 때마다 수십~수백 개 신호를 동시에 잰다. 이 모듈은 그 "언제"를 고르고, 받은 값으로
신호마다 (주기 C, 초록 길이 G, 시작점 φ)를 정한다. 시작점은 시간표(history)와 같이 "초록이 켜지는 시각 mod 주기"다.

신호는 두 가지다.

    남은 시간을 주는 신호   한 번 부르면 바뀜 하나를 정확히 안다: 빨강이면 다음 초록 켜짐 S = 받은 때 + 남은 초,
                           초록이면 다음 초록 꺼짐 E. 주기 후보 C(정수 50~250초)마다 φ·G가 바로 나온다(격자가 필요 없다).
                           같은 종류 바뀜 두 개가 D초 떨어져 있으면 C는 D/k 가운데 하나다. 색·남은 초와 어긋나는 C를 지운다.
    색만 주는 신호 (680)    한 번 부르면 1비트(초록인가)뿐. (C, G, φ) 격자를 두고 받은 색과 어긋나는 칸을 지운다.
                           다른 신호를 위해 부른 값에도 얹혀 같이 좁혀지고, 여러 날의 값을 그대로 합칠 수 있다
                           (φ가 자정부터의 초라서 날이 달라도 접힌다).

같은 교차로의 보행 신호는 주기가 같다(시간표의 15분 칸 98.6%). 그래서 한 신호의 주기가 정해지면 형제 신호의 후보를
그 주기로 줄인다 — 남은 시간을 주는 형제가 색만 주는 형제에게 주기를 알려 준다.

다음에 부를 때는 앞으로 250초 안의 1초 간격 후보 시각마다, 아직 못 정한 신호들에서 "그때 부르면 받을 값"
(색과, 남은 시간을 주면 다음 바뀜 시각을 2초 칸으로)이 가설들 사이에서 얼마나 갈리는지(엔트로피)를 더해
가장 큰 때를 고른다. 값은 2초마다 새로 만들어지므로 받은 때를 1초 앞으로 잡아 본다.
다 정했거나 더 불러도 얻을 것이 없으면 그만 부르고, 10분 뒤 한 번 더 불러 맞는지 본다(확인 호출).
확인에서 어긋난 신호는 내놓지 않는다 — 감응식(차·버튼에 따라 바뀜)이거나 그새 계획이 바뀐 것이다.

모의 시험(50일 기록, 빼 둔 평일 6일): README "적게 불러 빈칸 채우기" 참고.
numpy가 필요하다 (pip install seoul-crosswalk-signal[mixed]).
"""
from __future__ import annotations

import math
from statistics import median

MIN_C, MAX_C = 50, 250      # 주기 후보 (정수 초)
EVENT_TOL = 1.5             # 바뀜 시각이 이만큼 안에서 맞으면 같은 바뀜
COLOR_MARGIN = 1.0          # 바뀜 앞뒤 이 안에서 받은 색은 어느 쪽이어도 된다 (값이 2초마다 만들어진다)
MIN_GAP_SEC = 3.0           # 앞 호출과 이만큼은 떨어져 부른다
LOOK_SEC = 250              # 다음 호출을 고를 때 앞으로 볼 시간
MAX_CALLS = 14              # 한 번(구 하나·시간대 하나)에 부르는 최대 수 (확인 호출 포함)
CONFIRM_AFTER = (290.0, 610.0)   # 다 정한 뒤 확인 호출 두 번 (약 5분·10분 뒤 — 300의 약수 주기가 같은 자리를 보지 않게 어긋나게)
MIN_GAIN = 0.15             # 이보다 얻을 것이 적으면 그만 부른다 (비트, 신호 전체 합)
NEAR_SEC = 2 * 3600         # 이 안의 옆 시간표 조각 주기는 가장 그럴듯한 후보로 본다
COLOR_SPAN = 4.0            # 색만 주는 신호: 남은 칸의 켜짐·꺼짐 범위가 이 안이면 가운데로 정한다 (±2초)
PHASE_STEP = 0.5           # 색만 주는 신호의 φ 격자
SURE = 0.9                  # 가장 무거운 주기가 이만큼 차지하면 정한 것으로 본다
DEFAULT_GREENS = (15.0, 25.0, 35.0, 45.0)   # 시간표에 초록 길이가 없을 때 쓰는 거친 후보
SKIP_SHARE = 0.15          # 받은 값 가운데 이만큼까지는 어긋나도 된다 (초록 건너뜀·기록 튐)
MISS_WEIGHT = 0.08          # 어긋남 하나마다 그 가설의 무게를 이만큼 곱한다


def _err(a: float, b: float, c: float) -> float:
    """a - b를 주기 c 위에서 -c/2~c/2로."""
    d = (a - b) % c
    return d - c if d > c / 2 else d


def _circ_mean(values, c: float) -> float:
    ref = values[0]
    return (ref + sum(_err(v, ref, c) for v in values) / len(values)) % c


class _Prior:
    """시간표에서 온 앞선 짐작: 주기마다 무게, 초록 길이 후보."""

    def __init__(self, segs: list, sibling_segs: list, t0: float):
        self.weight: dict[int, float] = {}
        for g in sibling_segs:
            self._bump(g["cycle"], 2.0)
        for g in segs:
            near = g["begin"] - NEAR_SEC <= t0 < g["finish"] + NEAR_SEC
            self._bump(g["cycle"], 6.0 if near else 3.0)
        greens = sorted({round(g["green"] * 2) / 2 for g in segs if g.get("green")})
        if greens and greens[-1] - greens[0] <= 2.0:
            self.greens = [median(greens)]
        else:
            self.greens = greens
        self.green_sure = len(self.greens) == 1

    def _bump(self, cycle, w):
        c = int(round(cycle))
        if MIN_C <= c <= MAX_C:
            self.weight[c] = max(self.weight.get(c, 0.0), w)

    def w(self, c: int) -> float:
        return self.weight.get(c, 1.5 if c % 10 == 0 else 1.0)


class Probe:
    """구 하나·시간대 하나를 채우는 한 번의 측정.

        keys         잴 신호들 "교차로|방향" (보행 신호만)
        prior        {key: 시간표 조각 목록} — 빈칸을 뺀 지금 시간표 (옆 시간대·다른 요일 종류도 넣어도 된다)
        t0           시작 시각 (자정부터 초)
        status_only  남은 시간을 주지 않는 신호들 (없으면 받은 값에서 저절로 안다)
        earlier      {key: [(stamp, green, remain|None), ...]} 같은 요일 종류·같은 시간대의 지난 날 값 (자정부터 초)
        max_calls    한 번에 부르는 최대 수 (확인 호출 포함, 기본 14). 색만 주는 교차로를 하루에 끝내려면 24쯤으로

    next_call() → 다음에 부를 시각(자정부터 초) 또는 None, observe(rows) → 받은 값 넣기, plans() → 정한 신호들.
    rows는 {key: (stamp, green, remain|None)}: stamp는 값이 만들어진 시각(trsmUtcTime을 자정부터 초로),
    remain은 남은 초(모르면 None — 36001·2초 아래·250초 넘음은 None으로 넘긴다).
    """

    def __init__(self, keys, prior: dict, t0: float, status_only=(), earlier: dict | None = None,
                 max_calls: int = MAX_CALLS):
        import numpy as np   # noqa: F401  (없으면 여기서 알린다)

        self.keys = list(keys)
        self.t0 = float(t0)
        self.max_calls = int(max_calls)   # 색만 주는 신호를 하루에 끝내려면 늘린다 (680: 약 20)
        self.now = None
        self.calls = 0
        self.confirm_left: list[float] | None = None   # 남은 확인 호출 시각
        self.locked: dict | None = None                # 확인에 들어갈 때 정한 것
        self.status_only = set(status_only)
        self.obs: dict[str, list] = {k: list((earlier or {}).get(k, [])) for k in self.keys}
        self.itst = {k: k.split("|")[0] for k in self.keys}
        by_itst: dict[str, list] = {}
        for k in self.keys:
            by_itst.setdefault(self.itst[k], []).append(k)
        self.siblings = by_itst
        self.prior = {}
        for k in self.keys:
            sib = [g for s in by_itst[self.itst[k]] if s != k for g in prior.get(s, [])]
            self.prior[k] = _Prior(prior.get(k, []), sib, self.t0)
        self.grid: dict[str, tuple] = {}       # 색만 주는 신호의 살아 있는 (C, G, φ) 칸
        self.grid_cycles: dict[str, tuple] = {}
        self.failed: set[str] = set()
        self.checked: dict[str, int] = {}      # 확인 호출에서 실제로 견준 수
        self.n_earlier = {k: len(self.obs[k]) for k in self.keys}   # obs 앞쪽의 지난 날 값 수
        self._cache: dict[str, list] | None = None

    def _drop_earlier(self, k) -> bool:
        """지난 날 값이 오늘 값과 맞지 않을 때(그새 계획이 바뀜) 오늘 값만 남긴다. 버린 것이 있으면 True."""
        n = self.n_earlier.get(k, 0)
        if not n:
            return False
        self.obs[k] = self.obs[k][n:]
        self.n_earlier[k] = 0
        self.grid.pop(k, None)
        self.grid_cycles.pop(k, None)
        return True

    # ------------------------------------------------------------ 값 넣기
    def observe(self, rows: dict):
        self.calls += 1
        stamps = [v[0] for v in rows.values()]
        asked = getattr(self, "_asked", self.t0)
        self.now = max(self.now or 0.0, asked, max(stamps) + 2.0 if stamps else asked)
        if self.locked is not None:
            self._check(rows)
        for k, (stamp, green, remain) in rows.items():
            if k not in self.obs:
                continue
            self.obs[k].append((float(stamp), bool(green), None if remain is None else float(remain)))
        for k in self.keys:
            o = self.obs[k]
            if len(o) >= 3 and not any(r is not None for _, _, r in o):
                self.status_only.add(k)
        self._cache = None

    # ------------------------------------------------------------ 남은 시간을 주는 신호
    def _events(self, k):
        starts, ends = [], []
        for stamp, green, remain in self.obs[k]:
            if remain is not None:
                (ends if green else starts).append(stamp + remain)
        return starts, ends

    def _color_cost(self, k, c, g, phi):
        """받은 색과 어긋난 값어치. 초록이어야 할 때 빨강은 1(버튼 신호가 초록을 건너뛸 수 있다),
        빨강이어야 할 때 초록은 3(거의 없는 일)."""
        cost = 0.0
        for stamp, green, _ in self.obs[k]:
            pos = (stamp - phi) % c
            pred = pos < g
            if pred != green and min(pos, abs(pos - g), c - pos) > COLOR_MARGIN:
                cost += 1.0 if pred else 3.0
        return cost

    def _allowed(self, k) -> float:
        """어긋남을 이만큼까지는 봐준다 (값 15%, 적어도 1)."""
        return max(1.0, SKIP_SHARE * len(self.obs[k]))

    def _remain_hyps(self, k, cycles=None):
        """[(C, G, φ, 무게)] — 받은 값과 거의 어긋나지 않는 것만. 어긋남 하나마다 무게를 MISS_WEIGHT배로 줄인다."""
        starts, ends = self._events(k)
        if not starts and not ends:
            return []
        pr = self.prior[k]
        allowed = self._allowed(k)
        # 시간표에 초록 길이가 없으면 거친 후보로 (주기를 좁히고 다음 호출을 고르는 데만 쓴다 — 정하려면 초록 끝을 직접 봐야 한다)
        greens, gw0 = (pr.greens, 0.6 if pr.green_sure else 0.3) if pr.greens else (DEFAULT_GREENS, 0.1)
        out = []
        for c in cycles or range(MIN_C, MAX_C + 1):
            if starts:
                phi, miss_s = _support([s % c for s in starts], c)
                if ends:
                    g0, miss_e = _support([(e - phi) % c for e in ends], c)
                    options = [(g0, 1.0, miss_s + miss_e)]
                else:
                    options = [(g, gw0, miss_s) for g in greens]
            else:
                options = []
                for g in greens:
                    _, miss_e = _support([(e - g) % c for e in ends], c)
                    options.append((g, gw0, miss_e))
            for g, gw, miss in options:
                if not 5.0 <= g <= c - 5.0:
                    continue
                phi_g = phi if starts else _support([(e - g) % c for e in ends], c)[0]
                cost = miss + self._color_cost(k, c, g, phi_g)
                if cost <= allowed:
                    out.append((c, g, phi_g, pr.w(c) * gw * MISS_WEIGHT ** cost))
        return out

    # ------------------------------------------------------------ 색만 주는 신호
    def _grid(self, k, cycles):
        import numpy as np

        allowed = self._allowed(k)
        if self.grid_cycles.get(k) == tuple(cycles) and k in self.grid:
            # 같은 주기 후보면 새로 받은 값만 더한다 (처음부터 다시 세지 않는다)
            full = self.grid[k]
            if full is None:
                return None
            C, G, P, W, cost, used = full
            for stamp, green, _ in self.obs[k][used:]:
                cost = cost + self._miss(stamp, green, C, G, P)
            keep = cost <= allowed + 1.0      # 봐주는 폭이 늘 수 있어 하나 더 남겨 둔다
            C, G, P, W, cost = C[keep], G[keep], P[keep], W[keep], cost[keep]
            self.grid[k] = (C, G, P, W, cost, len(self.obs[k]))
            ok = cost <= allowed
            return C[ok], G[ok], P[ok], W[ok] * MISS_WEIGHT ** cost[ok]
        pr = self.prior[k]
        greens = sorted({g + d for g in pr.greens for d in (-2, -1, 0, 1, 2)}) if pr.greens else list(range(10, 62, 2))
        cs, gs, ps, ws = [], [], [], []
        for c in cycles:
            ph = np.arange(0.0, c, PHASE_STEP)
            for g in greens:
                if not 5 <= g <= c - 5:
                    continue
                cs.append(np.full(ph.size, c, dtype=float))
                gs.append(np.full(ph.size, g, dtype=float))
                ps.append(ph)
                ws.append(np.full(ph.size, pr.w(c)))
        self.grid_cycles[k] = tuple(cycles)
        if not cs:
            self.grid[k] = None
            return None
        C, G, P, W = (np.concatenate(x) for x in (cs, gs, ps, ws))
        self.grid[k] = (C, G, P, W, np.zeros(C.size), 0)
        return self._grid(k, cycles)

    @staticmethod
    def _miss(stamp, green, C, G, P):
        """받은 색 하나가 각 칸과 어긋난 값어치 (_color_cost와 같은 규칙)."""
        import numpy as np

        pos = (stamp - P) % C
        pred = pos < G
        near = np.minimum(np.minimum(pos, np.abs(pos - G)), C - pos) <= COLOR_MARGIN
        return np.where((pred != green) & ~near, np.where(pred, 1.0, 3.0), 0.0)

    def _status_cycles(self, k, known):
        if known is not None:
            return [known]
        pr = self.prior[k]
        cs = set(pr.weight) | set(range(60, 201, 10))
        return sorted(cs)

    # ------------------------------------------------------------ 정하기
    def _state(self):
        """{key: ("remain", hyps) | ("status", grid)} — 교차로 안 주기 맞추기까지."""
        if self._cache is not None:
            return self._cache
        state = {}
        known_c: dict[str, int] = {}
        # 1. 남은 시간을 주는 신호들
        for itst, ks in self.siblings.items():
            hyps = {k: self._remain_hyps(k) for k in ks if k not in self.status_only}
            for k in hyps:   # 지난 날 값과 어긋나 가설이 없으면 오늘 값만으로 다시 (페이블 검토, 12-06)
                if not hyps[k] and self._drop_earlier(k):
                    hyps[k] = self._remain_hyps(k)
            sets = [{h[0] for h in v} for v in hyps.values() if v]
            common = set.intersection(*sets) if sets else set()
            if common:   # 형제가 같이 지지하는 주기만 남긴다
                hyps = {k: [h for h in v if h[0] in common] if v else v for k, v in hyps.items()}
            for k, v in hyps.items():
                state[k] = ("remain", v)
            c = self._sure_cycle([h for v in hyps.values() for h in v])
            if c is not None:
                known_c[itst] = c
        # 2. 색만 주는 신호들 (형제가 정한 주기가 있으면 그것만). 색만 주는 형제끼리도 한 쪽이 주기를 정하면 나눈다
        for _ in range(2):
            for k in self.keys:
                if k in self.status_only:
                    cycles = self._status_cycles(k, known_c.get(self.itst[k]))
                    g = self._grid(k, cycles)
                    if (g is None or g[0].size == 0) and self._drop_earlier(k):   # 지난 날 값과 어긋남
                        g = self._grid(k, cycles)
                    state[k] = ("status", g)
            again = False
            for k in self.keys:
                itst = self.itst[k]
                if k in self.status_only and itst not in known_c:
                    c = self._grid_cycle(state[k][1])
                    if c is not None:
                        known_c[itst] = c
                        again = True
            if not again:
                break
        self._cache = state
        return state

    @staticmethod
    def _sure_cycle(hyps):
        if not hyps:
            return None
        by: dict[int, float] = {}
        for c, _, _, w in hyps:
            by[c] = by.get(c, 0.0) + w
        c, w = max(by.items(), key=lambda x: x[1])
        return c if w >= SURE * sum(by.values()) else None

    def _resolved(self, k, st):
        kind, data = st
        if kind == "remain":
            c = self._sure_cycle(data)
            if c is None:
                return None
            hs = [h for h in data if h[0] == c]
            gs = [h[1] for h in hs]
            if max(gs) - min(gs) > 2.0:
                return None
            best = max(hs, key=lambda h: h[3])
            starts, ends = self._events(k)
            g_measured = bool(starts and ends)
            if not g_measured and not self.prior[k].green_sure:
                return None
            return {"cycle": float(c), "green": round(best[1], 1), "phase": round(best[2], 2),
                    "how": "remain", "events": len(starts) + len(ends)}
        if data is None or data[0].size == 0:
            return None
        import numpy as np

        c = self._grid_cycle(data)
        if c is None:
            return None
        C, G, P, W = data
        on = C == c
        on &= W >= 0.5 * W[on].max()          # 가장 덜 어긋나는 칸들만
        P, G = P[on], G[on]
        ref = float(P[0])
        d = (P - ref + c / 2) % c - c / 2      # 켜짐 (ref 기준)
        e = d + G                              # 꺼짐
        # 켜짐·꺼짐 범위가 각각 COLOR_SPAN 안이면 가운데를 쓴다 (가운데에서 양 끝까지 ±2초)
        if d.max() - d.min() > COLOR_SPAN or e.max() - e.min() > COLOR_SPAN:
            return None
        start = (d.max() + d.min()) / 2
        end = (e.max() + e.min()) / 2
        return {"cycle": float(c), "green": round(float(end - start), 1),
                "phase": round((ref + float(start)) % c, 2), "how": "color", "events": 0}

    @staticmethod
    def _grid_cycle(data):
        """색만 주는 신호의 칸들에서 무게의 SURE 이상을 차지하는 주기, 없으면 None."""
        if data is None or data[0].size == 0:
            return None
        import numpy as np

        C, _, _, W = data
        cs, inv = np.unique(C, return_inverse=True)
        w = np.bincount(inv, weights=W)
        i = int(np.argmax(w))
        return int(cs[i]) if w[i] >= SURE * w.sum() else None

    @property
    def confirmed(self) -> bool:
        """확인 호출까지 다 끝났나."""
        return self.locked is not None and not self.confirm_left

    def _check(self, rows):
        """확인 호출: 정한 신호마다 받은 값이 예측과 맞는지 엄격하게 본다 (봐주지 않는다). 어긋나면 내놓지 않는다."""
        for k, plan in self.locked.items():
            got = rows.get(k)
            if got is None:
                continue
            self.checked[k] = self.checked.get(k, 0) + 1
            stamp, green, remain = got
            c, g, phi = plan["cycle"], plan["green"], plan["phase"]
            pos = (stamp - phi) % c
            pred = pos < g
            near = min(pos, abs(pos - g), c - pos) <= COLOR_MARGIN
            if pred != green and not near:
                self.failed.add(k)
            elif remain is not None and pred == green:
                nxt = (g - pos) if pred else (c - pos)
                if abs(remain - nxt) > EVENT_TOL + 0.5:
                    self.failed.add(k)

    def plans(self) -> dict:
        """정한 신호들 {key: {"cycle", "green", "phase", "how", "events"}}. 확인 호출에서 어긋난 것은 뺀다."""
        if self.locked is not None:
            # 확인이 끝났으면 확인 호출에서 한 번도 견주지 못한 신호(응답에 빠짐)도 뺀다
            return {k: v for k, v in self.locked.items()
                    if k not in self.failed and (not self.confirmed or self.checked.get(k, 0) >= 1)}
        st = self._state()
        out = {}
        for k in self.keys:
            if k in self.failed:
                continue
            got = self._resolved(k, st[k])
            if got is not None:
                out[k] = got
        return out

    # ------------------------------------------------------------ 언제 부를까
    def _gain(self, times):
        """후보 시각마다 아직 못 정한 신호들에서 얻을 정보(비트)의 합."""
        import numpy as np

        st = self._state()
        total = np.zeros(times.size)
        stamp = times - 1.0
        for k in self.keys:
            kind, data = st[k]
            if self._resolved(k, st[k]) is not None or k in self.failed:
                continue
            if kind == "remain":
                if not data:
                    if not self.obs[k] or self.calls == 0:
                        continue   # 아직 바뀜을 하나도 모른다 — 어느 때 불러도 하나는 얻는다
                    continue
                C = np.array([h[0] for h in data], dtype=float)[:, None]
                G = np.array([h[1] for h in data])[:, None]
                P = np.array([h[2] for h in data])[:, None]
                W = np.array([h[3] for h in data])
                pos = (stamp[None, :] - P) % C
                green = pos < G
                nxt = np.where(green, G - pos, C - pos)
                code = np.round((stamp[None, :] + nxt) / 2.0) * 2 + green
                total += _entropy_cols(code, W)
            elif data is not None and data[0].size:
                C, G, P, W = data
                pos = (stamp[None, :] - P[:, None]) % C[:, None]
                green = (pos < G[:, None]).astype(float)
                near = np.minimum(np.minimum(pos, np.abs(pos - G[:, None])), C[:, None] - pos) <= COLOR_MARGIN
                green = np.where(near, 0.5, green)
                p = (W[:, None] * green).sum(0) / W.sum()
                p = np.clip(p, 1e-9, 1 - 1e-9)
                total += -(p * np.log2(p) + (1 - p) * np.log2(1 - p))
        return total

    def next_call(self):
        """다음에 부를 시각 (자정부터 초). 더 부를 필요가 없으면 None."""
        import numpy as np

        t = self._next()
        if t is not None:
            self._asked = t
        return t

    def _next(self):
        import numpy as np

        if self.calls == 0:
            return self.t0
        if self.locked is not None:
            return self.confirm_left.pop(0) if self.confirm_left else None
        times = self.now + MIN_GAP_SEC + np.arange(0, LOOK_SEC, 1.0)
        gain = self._gain(times)
        if gain.size and gain.max() >= MIN_GAIN and self.calls < self.max_calls - len(CONFIRM_AFTER):
            # 가장 큰 것의 95% 안에서 가장 이른 때
            i = int(np.argmax(gain >= 0.95 * gain.max()))
            return float(times[i])
        got = self.plans()
        if not got:
            return None
        self.locked = got
        base = self.now
        self.confirm_left = [base + d for d in CONFIRM_AFTER]
        return self.confirm_left.pop(0)

    def finish_confirm(self):
        """예전 이름 (확인은 observe가 한다)."""


def rows_from_cits(rows, midnight: float) -> dict:
    """구(sggCd) 응답의 줄들 → Probe.observe에 넣을 {"교차로|swPdsg": (stamp, green, remain|None)}.
    stamp는 trsmUtcTime을 그날 자정(에포크 초)부터 센 초. 정리 시간(노란불)·모르는 상태는 뺀다.
    남은 시간이 모름(3600.1초)·2초 아래·600초 넘음이면 remain=None (색만 쓴다)."""
    from .cits import GREEN_WORD, MAX_REMAIN_SEC, MIN_REMAIN_SEC, RED_WORD, _number, stamped_at

    out = {}
    for row in rows:
        t = stamped_at(row)
        itst = row.get("itstId") if isinstance(row, dict) else None
        if t is None or itst is None:
            continue
        for name, status in row.items():
            if not name.endswith("PdsgStatNm") or not isinstance(status, str):
                continue
            if GREEN_WORD in status:
                green = True
            elif status == RED_WORD:
                green = False
            else:
                continue
            signal = name[: -len("StatNm")]
            remain = _number(row.get(signal + "RmdrCs"))
            remain = None if remain is None else remain / 10
            if remain is not None and not MIN_REMAIN_SEC <= remain <= MAX_REMAIN_SEC:
                remain = None
            out[f"{itst}|{signal}"] = (t - midnight, green, remain)
    return out


def segments(plans: dict, begin: float, finish: float, days: int = 1) -> dict:
    """plans() 결과 → 시간표(history v2) 토막 {key: [토막]}. 토막은 [begin, finish) (자정부터 초) 하나.
    source="probe", days는 같은 값을 보인 날 수(색만 주는 신호는 이어 받은 날 수). fold.fill_gaps로 빈칸에만 넣는다."""
    out = {}
    for k, p in plans.items():
        out[k] = [{"begin": float(begin), "finish": float(finish), "cycle": float(p["cycle"]),
                   "phase": float(p["phase"]), "green": float(p["green"]),
                   "cycles": int((finish - begin) // p["cycle"]), "rms": 1.0 if p["how"] == "color" else 0.5,
                   "days": int(days), "seen": int(p.get("events", 0)), "source": "probe", "how": p["how"]}]
    return out


def _support(values, c: float):
    """주기 c 위의 점들에서 가장 많은 점이 EVENT_TOL 안에 모이는 자리와, 거기서 벗어난 점의 수."""
    best, best_n = None, -1
    for v in values:
        n = sum(1 for u in values if abs(_err(u, v, c)) <= EVENT_TOL)
        if n > best_n:
            best, best_n = v, n
    near = [u for u in values if abs(_err(u, best, c)) <= EVENT_TOL]
    return _circ_mean(near, c), len(values) - len(near)


def _entropy_cols(code, w):
    """code: (가설 수, 시각 수) 결과 칸, w: 가설 무게 → 시각마다 결과 분포의 엔트로피(비트)."""
    import numpy as np

    out = np.zeros(code.shape[1])
    tot = w.sum()
    if tot <= 0:
        return out
    for j in range(code.shape[1]):
        _, inv = np.unique(code[:, j], return_inverse=True)
        p = np.bincount(inv, weights=w) / tot
        p = p[p > 0]
        out[j] = -(p * np.log2(p)).sum()
    return out
