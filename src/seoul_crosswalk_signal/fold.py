"""여러 날의 켜짐 시각을 짧은 창(30분)마다 한꺼번에 접어 시간표의 빈 곳을 메운다 (2026-12-04). numpy가 필요하다.

history.fit_signal은 하루 안에서 켜짐이 촘촘히 이어져야(3주기 넘게 건너뛰지 않고 6번 이상) 토막을 만든다.
T Data 신호 이력은 시간대에 따라 듬성하게 찍혀서(촘촘한 시간 신호당 시간당 약 34건, 듬성한 시간 약 4건, 잘 찍힌
시간대가 날마다 옮겨 다닌다) 저녁·밤에는 그 조건을 못 넘는다 — 22시대는 1%만 시간표가 있었다.
서울 신호는 매일 자정 기준으로 같은 시간표를 되풀이하므로, 여러 날의 켜짐 시각(자정부터 센 초)을 창 하나에 모아
주기 후보로 접으면 듬성한 날들이 서로를 메운다.

    segs = fold_days({"1|ntPdsg": [(starts_day1, ends_day1), (starts_day2, ends_day2), ...]})
    merged = fill_gaps(history.combine_days(...), segs)     # 하루 단위 시간표가 없는 창만 메운다

검증 (Fable, 평일 36일 중 마지막 8일을 빼 두고 신호 10% 표본 533개):
    창마다 채택 50~83%(0~22시), 22:00~22:30 65%·22:30~23:00 80%, 빼 둔 날의 켜짐이 ±2초 안 88~96%.
    23시 이후는 원본 기록이 거의 없어 못 메운다.
"""
from __future__ import annotations

import numpy as np

WINDOW_SEC = 1800
CANDIDATES = np.arange(60, 301, 10, dtype=float)   # 서울 주기는 97%가 10초 배수다
MIN_DAYS = 3
MIN_EVENTS = 12
MIN_FRAC = 0.7       # 맞춘 시간표 ±1.5초 안에 드는 켜짐의 몫
HIT_SEC = 1.5


def fold_window(starts: np.ndarray) -> tuple[float, float, float] | None:
    """한 창에 모은 켜짐 시각(자정부터 센 초) → (주기, 위상, ±1.5초 안 몫). 못 맞추면 None.
    주기마다 1초 칸 막대그래프(이웃 칸과 합침)의 가장 높은 곳을 위상 후보로 두고, 높이가 가장 높은 것의 90% 안에서
    가장 긴 주기를 고른다(절반 주기를 고르지 않게)."""
    if len(starts) == 0:
        return None
    best_h, best_ph = np.zeros(len(CANDIDATES)), np.zeros(len(CANDIDATES))
    for j, c in enumerate(CANDIDATES):
        h = np.bincount((starts % c).astype(int), minlength=int(c) + 1)[: int(c)]
        w = h + np.roll(h, 1) + np.roll(h, -1)
        i = int(w.argmax())
        best_h[j], best_ph[j] = w[i], i
    top = best_h.max()
    j = max(k for k in range(len(CANDIDATES)) if best_h[k] >= 0.9 * top)
    c = CANDIDATES[j]
    e = (starts - best_ph[j] - 0.5 + c / 2) % c - c / 2
    m = np.abs(e) <= 2.5
    if not m.any():
        return None
    phase = float((best_ph[j] + 0.5 + np.median(e[m])) % c)
    e = (starts - phase + c / 2) % c - c / 2
    return float(c), phase, float((np.abs(e) <= HIT_SEC).mean())


def fold_days(days_by_signal: dict, window: float = WINDOW_SEC, min_days: int = MIN_DAYS,
              min_events: int = MIN_EVENTS, min_frac: float = MIN_FRAC) -> dict:
    """{"교차로|신호": [(그날 켜짐 초들, 그날 꺼짐 초들), ...]} (자정부터 센 초, 날마다) → {"교차로|신호": [토막 사전]}.
    토막 모양은 combine_days와 같고 "source": "fold"가 붙는다. 창 안 기록이 min_days일·min_events건 이상이고
    ±1.5초 안 몫이 min_frac 이상일 때만."""
    out: dict = {}
    for key, days in days_by_signal.items():
        segs = []
        arrs = [(np.asarray(s, float), np.asarray(e, float)) for s, e in days]
        for k in range(int(86400 // window)):
            a, b = k * window, (k + 1) * window
            per = [s[(s >= a) & (s < b)] for s, _ in arrs]
            per = [x for x in per if len(x)]
            if len(per) < min_days or sum(len(x) for x in per) < min_events:
                continue
            got = fold_window(np.concatenate(per))
            if got is None or got[2] < min_frac:
                continue
            c, phase, frac = got
            ends = np.concatenate([e[(e >= a) & (e < b + c)] for _, e in arrs] or [np.array([])])
            greens = (ends - phase) % c
            greens = greens[(greens > 3) & (greens < c - 3)]
            green = float(np.median(greens)) if len(greens) >= 3 else 0.0
            last = segs[-1] if segs else None
            if (last is not None and last["finish"] == a and last["cycle"] == c
                    and abs((phase - last["phase"] + c / 2) % c - c / 2) <= 2.0):
                last["finish"] = b
                last["days"] = min(last["days"], len(per))
                continue
            segs.append({"begin": a, "finish": b, "cycle": c, "phase": round(phase, 2), "green": round(green, 1),
                         "cycles": int(sum(len(x) for x in per)), "rms": round(1.0 - frac, 3), "days": len(per),
                         "seen": len(per), "source": "fold"})
        if segs:
            out[key] = segs
    return out


def fill_gaps(schedule: dict, folded: dict, min_gap: float = WINDOW_SEC / 2) -> dict:
    """하루 단위로 맞춘 시간표(combine_days)가 비어 있는 곳만 접은 토막으로 메운 새 시간표. 겹치는 곳은 원래 것을 쓴다.
    접은 토막 가운데 원래 토막과 겹치지 않는 부분이 min_gap초 이상일 때만 넣는다."""
    out = {k: [dict(s) for s in v] for k, v in schedule.items()}
    for key, segs in folded.items():
        have = sorted(out.get(key, []), key=lambda s: s["begin"])
        for seg in segs:
            a, b = seg["begin"], seg["finish"]
            for h in have:   # 원래 토막과 겹치는 부분을 잘라 낸다
                if h["finish"] <= a or h["begin"] >= b:
                    continue
                if h["begin"] <= a:
                    a = max(a, h["finish"])
                elif h["finish"] >= b:
                    b = min(b, h["begin"])
                else:   # 원래 토막이 가운데에 있다: 앞쪽만 쓴다
                    b = h["begin"]
            if b - a >= min_gap:
                have.append({**seg, "begin": a, "finish": b})
        out[key] = sorted(have, key=lambda s: s["begin"])
    return out
