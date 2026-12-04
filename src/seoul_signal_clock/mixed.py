"""걸으며 잡은 세 가지 기록(start·pass·waitSec)을 함께 쓰는 학습기 (2026-12-04). numpy가 필요하다.

taps.TapLearner는 "초록이 켜진 순간"(start)만 쓴다. 걸으며 저절로 잡은 기록에는 그 밖에
    pass     서지 않고 건넌 순간 — 그때는 초록이었다
    waitSec  start 앞에 서 있던 시간 — 빨강이 적어도 그만큼은 길다
가 있다. 이 모듈은 셋을 한 우도(likelihood)에 넣고, 위상·초록 길이를 더해 없앤(marginal) 주기의 사후 확률과
위상 확신(phase_conf)으로 "쓸 수 있나"를 정한다. 결과 사전은 TapLearner.fit_one과 같은 칸을 가져 TapClock이 그대로 읽는다.

검증 (T Data 신호 이력의 C-ITS 보행 신호 500개 × 평일 칸, 걷는 사람 흉내: start 75%·pass 25%·엉뚱한 기록 16%,
"틀린 확신" = 확신했는데 주기가 틀렸거나 다른 날 켜짐 ±4초가 절반 미만):
    기록 수      start만(지금)            이 학습기(기본 임계값)
    4            확신 30% · 틀린 확신 9~10%     확신 22~26% · 틀린 확신 4.4~5.9%
    6            확신 61% · 7.2~7.6%            확신 53~59% · 5.2~5.6%
    10           확신 88% · 5.3%                확신 85~88% · 4.6~4.8%
    "지금 초록인가" 맞힘 92% → 94%, 초록 놓침 25% → 21%. 곁 C-ITS 주기를 주면 기록 6개에 확신 52~61%·틀린 확신 4.5~4.8%.
    (진짜 시간표로도 다른 날 ±4초 91%가 천장이라 틀린 확신 2~2.5%p는 줄일 수 없다.) 40개 맞추는 데 약 24 ms.


모델 (주기 C, 위상 φ, 초록 길이 G):
  start  t_i (반응 시간은 부르는 쪽에서 뺀다)  : (1−ε)·C·N(err(t_i, φ, C); σ)·H(w_i) + ε
         H(w) = sigmoid((C − G − w + 3)/2)   — 서 있던 시간 w만큼은 빨강이었다 (빨강 길이 C−G ≥ w)
  pass   t_j (횡단보도 가운데를 지난 때)       : (1−ε)·(C/폭)·W(pos_j) + ε,  pos = (t_j − φ) mod C
         W = 초록 창 [lo, G]의 부드러운 지시 함수 (가장자리 1.5초 로지스틱, ±2초 여유), 폭 = G − lo + 4
         lo = 길이의 절반을 걷는 시간(length_m/2/1.5) — 켜지고 나서야 들어서므로 가운데에는 그만큼 뒤에 닿는다
  φ(1초 격자)와 G(공식 값의 0.85~2배 격자)를 모두 더해 없애고(marginal) 주기의 사후 확률을 낸다.
  φ는 사후 최댓값(들어맞은 start가 있으면 그 평균으로 다듬음), G는 pass가 있으면 사후 평균, 없으면 공식 값.
쓸 수 있나(usable): 주기 확률 ≥ min_prob, φ 사후 확률 가운데 φ̂±4초 안의 몫 ≥ min_phase_conf,
  들어맞은 기록 ≥ min_events, 위상에서 1.5σ 안의 start ≥ min_starts(그것이 min_start_days 이상의 날에서),
  들어맞은 기록이 온 날 ≥ min_days. 길이(length_m)도 pass도 없으면 초록 길이를 모르므로 쓰지 않는다.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, asdict

import numpy as np

from .taps import CANDIDATES, CYCLE_PRIOR, NEIGHBOR_WEIGHT
G_MULT = np.array([0.85, 1.0, 1.15, 1.3, 1.5, 1.75, 2.0])     # 공식 초록(7 + 길이)의 몇 배인가
G_NOLEN = np.arange(15.0, 71.0, 5.0)                           # 길이를 모를 때의 초록 격자


@dataclass
class MixedFit:
    cycle: float
    phase: float
    green: float
    prob: float
    taps: int           # 쓴 기록 수 (start + pass)
    inliers: int        # 들어맞은 기록 수 (start + pass)
    days: int           # 들어맞은 기록이 온 날 수
    usable: bool
    phase_conf: float = 0.0   # φ̂ ±4초 안의 사후 확률
    start_in: int = 0
    pass_in: int = 0
    start_core: int = 0   # 위상에서 1.5σ 안의 start 수
    start_days: int = 0   # 그 start들이 온 날 수

    def to_dict(self) -> dict:
        return asdict(self)


def _sig(x):
    return 1.0 / (1.0 + np.exp(-np.clip(x, -40, 40)))


def fit_mixed(starts, passes=(), waits=None, prior_cycle=None, length_m=None, *, sigma=3.0, outlier=0.15,
              min_prob=0.9, min_phase_conf=0.97, min_events=4, min_starts=2, min_days=3,
              min_events_neighbor=None, refine_k=1.5, min_start_days=2,
              green_hint=None, min_days_neighbor=None, reject_off_prior=False) -> MixedFit | None:
    """starts·passes: [(자정부터 센 초, 날)], waits: starts와 같은 순서의 서 있던 초(None이면 모름).

    green_hint: (주기, 보행 초록 가운데(자정부터 센 초 mod 주기), 흔들림 초) — 버스가 지나가지 않는 구간 등에서 얻은
    약한 짐작 (buses.quiet_window). 그 주기 후보에서만, 초록 가운데가 φ + G/2인 자리에 무게를 둔다.
    엉뚱할 수 있어 30%는 아무 데나로 둔다. 위상을 정하는 것은 여전히 start다 (start 2개·2일 조건은 그대로)."""
    starts, passes = list(starts), list(passes)
    if not starts and not passes:
        return None
    ts = np.array([t for t, _ in starts], float)
    tp = np.array([t for t, _ in passes], float)
    w = np.array([np.nan if x is None else float(x) for x in (waits or [None] * len(starts))], float)
    has_w = ~np.isnan(w)
    w0 = np.where(has_w, w, 0.0)
    prior = dict(CYCLE_PRIOR)
    if prior_cycle is not None:
        near = min(CANDIDATES, key=lambda c: abs(c - prior_cycle))
        prior = {c: NEIGHBOR_WEIGHT if c == near else (1 - NEIGHBOR_WEIGHT) * p for c, p in CYCLE_PRIOR.items()}
    if length_m:
        g0 = 7.0 + float(length_m)
        g_grid = g0 * G_MULT
        g_logp = -np.maximum(G_MULT - 1.0, 0.0) / 0.6
        lo = float(length_m) / 2 / 1.5
    else:
        g0, g_grid, g_logp, lo = 0.0, G_NOLEN, np.zeros(len(G_NOLEN)), 0.0
    eps, norm = outlier, 1.0 / (sigma * math.sqrt(2 * math.pi))
    ev, keep = [], {}
    for c in CANDIDATES:
        ok = g_grid < c - 15
        gg, glp = g_grid[ok], g_logp[ok]
        phi = np.arange(0.0, c, 1.0)
        tot = np.tile(glp - np.log(np.exp(glp).sum()), (len(phi), 1))            # (P, Gn)
        if green_hint is not None and abs(float(green_hint[0]) - c) < 5:
            # 버스 기준점은 곳마다 고정 어긋남(약 7초)이 있어 sd에 더한다 (Fable: sd 3으로 넘기면 오히려 나빠졌다)
            hc, hs = float(green_hint[1]), math.hypot(float(green_hint[2]), 7.0)
            d = (phi[:, None] + gg[None, :] / 2 - hc + c / 2) % c - c / 2           # (P, Gn) 초록 가운데의 어긋남
            dens = c * np.exp(-d * d / (2 * hs * hs)) / (hs * math.sqrt(2 * math.pi))
            tot += np.log(0.7 * dens + 0.3)
        if len(ts):
            e = (ts[None, :] - phi[:, None] + c / 2) % c - c / 2                    # (P, S)
            dens = c * norm * np.exp(-e * e / (2 * sigma * sigma))
            h = np.where(has_w[None, :], _sig((c - gg[:, None] - w0[None, :] + 3) / 2), 1.0)   # (Gn, S)
            tot += np.log((1 - eps) * dens[:, None, :] * h[None] + eps).sum(-1)
        if len(tp):
            pos = (tp[None, :] - phi[:, None]) % c
            pos = np.where(pos > c - 10, pos - c, pos)                              # 켜지기 직전은 음수로
            win = _sig((pos[:, None, :] - lo + 2) / 1.5) * _sig((gg[None, :, None] + 2 - pos[:, None, :]) / 1.5)
            width = np.maximum(gg - lo + 4, 5.0)
            tot += np.log((1 - eps) * (c / width)[None, :, None] * win + eps).sum(-1)
        top = tot.max()
        ev.append(math.log(prior.get(c, 1e-4)) + top + math.log(np.exp(tot - top).sum()) - math.log(len(phi)))
        keep[c] = (tot, gg, phi)
    ev = np.array(ev)
    post = np.exp(ev - ev.max()); post /= post.sum()
    bi = int(post.argmax()); c = CANDIDATES[bi]; prob = float(post[bi])
    tot, gg, phi = keep[c]
    joint = np.exp(tot - tot.max()); joint /= joint.sum()
    pphi = joint.sum(1)
    phase = float(phi[int(pphi.argmax())])
    err = lambda t, ph: (t - ph + c / 2) % c - c / 2
    green_post = float((joint.sum(0) * gg).sum())
    # 들어맞은 start로 위상을 다듬는다
    s_in = np.zeros(len(ts), bool); core_n = 0; core_days = 0
    if len(ts):
        e = err(ts, phase)
        core = np.abs(e) <= refine_k * sigma          # 다듬을 때는 좁게: 늦게 출발한 기록이 위상을 끌지 않게
        if core.any():
            phase = float((phase + e[core].mean()) % c)
        e = err(ts, phase)
        s_in = (np.abs(e) <= 2.5 * sigma) & (~has_w | (w0 <= c - gg.min() + 6))
        core_mask = np.abs(e) <= refine_k * sigma
        core_n = int(core_mask.sum())
        # 위상을 정하는 start가 서로 다른 날에서 와야 한다: 같은 날 두 번 + 다른 날 pass로는 정하지 않는다 (4차 검토 M4)
        core_days = len({starts[i][1] for i in np.flatnonzero(core_mask)})
    phase_conf = float(pphi[np.abs(err(phi, phase)) <= 4.0].sum())
    if len(tp):
        green = green_post
    elif g0:
        green = g0
        wi = w0[s_in & has_w]
        if len(wi) >= 2:                      # 서 있던 시간이 공식 초록과 맞지 않으면 줄인다 (둘째로 긴 것 기준)
            green = min(green, c - float(np.sort(wi)[-2]) + 3)
    else:
        # 길이도 모르고 pass도 없으면 초록 길이를 알 근거가 없다(격자 평균은 지어낸 값이다 — 4차 검토 M1): 쓰지 않는다
        green = 0.0
    p_in = np.zeros(len(tp), bool)
    if len(tp):
        pos = (tp - phase) % c
        pos = np.where(pos > c - 10, pos - c, pos)
        p_in = (pos >= lo - 4) & (pos <= green + 4)
    days = len({starts[i][1] for i in np.flatnonzero(s_in)} | {passes[i][1] for i in np.flatnonzero(p_in)})
    n_in = int(s_in.sum() + p_in.sum())
    on_prior = prior_cycle is not None and abs(c - prior_cycle) < 5
    base = bool(prob >= min_prob and phase_conf >= min_phase_conf and core_n >= min_starts
                and core_days >= min_start_days and 0 < green < c)
    usable = base and n_in >= min_events and days >= min_days
    # 곁 주기(prior)와 같은 주기로 맞췄고 어긋난 기록이 하나도 없으면 적게도 된다 (Fable 흉내: 기록 3개에서 확신 0% → 17%,
    # 틀린 확신 3.9%). 하나라도 어긋나면 지금 기준 그대로 — 그때 3개·2일을 받으면 틀린 확신이 약 9%였다.
    if (not usable and base and on_prior and min_events_neighbor is not None
            and n_in >= min_events_neighbor and days >= (min_days_neighbor or min_days) and n_in == len(ts) + len(tp)):
        usable = True
    # 곁 주기와 다른 주기로 맞춘 것은 틀린 확신이 약 12%라 쓰지 않는다 (reject_off_prior)
    if reject_off_prior and prior_cycle is not None and not on_prior:
        usable = False
    return MixedFit(float(c), round(phase, 2), round(green, 1), round(prob, 3), len(ts) + len(tp), n_in, days, usable,
                    round(phase_conf, 3), int(s_in.sum()), int(p_in.sum()), core_n, core_days)


def fit_walks(walks: dict, prior=None, reaction: float = 1.5, sigma: float = 3.0, per_slot: int = 40,
              hint=None, **thresholds) -> dict:
    """걸으며 잡은 기록 전부 → {"신호등": {"weekday"|"weekend": {"칸": MixedFit 사전}}} (TapClock이 읽는 모양).

        walks   {"신호등": {"starts": [에포크 초], "waits": [서 있던 초 또는 None (starts와 같은 순서)],
                             "passes": [에포크 초], "lengthM": 횡단보도 길이(m) 또는 None}}
        prior   prior(신호등, 그 칸 가운데 start의 에포크 초) → 곁 C-ITS 교차로의 주기(초) 또는 None
        reaction start에서 뺄 반응 시간 (walkers.calibrate로 잰 값)
        hint    hint(신호등, 에포크 초) → (주기, 보행 초록 가운데, 흔들림) 또는 None — fit_mixed의 green_hint (버스 등)

    평일·주말 × 시간대 칸(taps.BANDS)마다 따로 맞춘다. 칸은 반응 시간을 뺀 시각(초록이 켜진 때)으로 정한다.
    칸마다 최근 per_slot개만 쓴다 (붐비는 칸이 다른 칸을 밀어내지 않게). thresholds는 fit_mixed의 임계값."""
    from .history import day_type, kst_midnight
    from .taps import band_of
    out: dict = {}
    for key, w in walks.items():
        starts = list(w.get("starts") or [])
        waits = list(w.get("waits") or [None] * len(starts))
        slots: dict = {}
        events = [(float(t) - reaction, "s", waits[i] if i < len(waits) else None) for i, t in enumerate(starts)]
        events += [(float(t), "p", None) for t in w.get("passes") or []]
        for t, kind, wait in sorted(events, key=lambda e: e[0]):
            midnight = kst_midnight(t)
            slot = slots.setdefault((day_type(midnight), band_of(t - midnight)), {"s": [], "w": [], "p": []})
            if kind == "s":
                slot["s"].append((t - midnight, int(midnight)))
                slot["w"].append(wait)
            else:
                slot["p"].append((t - midnight, int(midnight)))
        for (kind, band), slot in slots.items():
            if not slot["s"]:
                continue
            s, ws, p = slot["s"][-per_slot:], slot["w"][-per_slot:], slot["p"][-per_slot:]
            mid = sorted(day + sec for sec, day in s)[len(s) // 2]
            f = fit_mixed(s, p, ws, prior(key, mid) if prior else None, w.get("lengthM") or None, sigma=sigma,
                          green_hint=hint(key, mid) if hint else None, **thresholds)
            if f is not None:
                out.setdefault(key, {}).setdefault(kind, {})[str(band)] = f.to_dict()
    return out
