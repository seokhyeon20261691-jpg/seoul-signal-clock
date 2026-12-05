"""서울 횡단보도 신호 (seoul-crosswalk-signal, 옛 이름 seoul-signal-clock) — 서울 횡단보도의 지금 보행 신호를 실시간 없이 계산한다.

    from seoul_crosswalk_signal import SignalClock
    clock = SignalClock.from_police_plans("police_plan_rows.csv")
    clock.calibrate(observations)            # C-ITS 응답 몇 개로 신호마다 한 번 맞춰 본다
    clock.state("신촌현대백화점", "swPdsg", at="2026-12-03 12:30")

    # 경찰청 시간표 없이, 지난 날 기록(T Data 10382)으로 교차로마다 시간표를 직접 만든다
    from seoul_crosswalk_signal import history
    _, changes = history.read_changes(history.open_history_csv("signalPhaseTimeFusion_20261201.zip"))
    schedule = history.fit_day(changes)
    history.predict(schedule, "1", "stPdsg", 9 * 3600)   # 09:00의 (초록인가, 남은 초)

    # 두 시간표 + 실시간 확인을 한 시계로 (실시간은 받을 때마다 견주어 맞은 신호는 한동안 호출 없이 계산)
    signals = Signals(history=HistoryClock.load("signal_history.json"), police=clock, names={"1234": "신촌현대백화점"})
    signals.need_live("1234")            # 실시간으로 확인해야 하나
    signals.learn("1234", cits_row)      # 받은 응답으로 시간표 계산이 맞는지 견준다
    signals.state("1234", "swPdsg")      # State(..., source="history")
    wait_on_arrival(lambda t: signals.state("1234", "swPdsg", t), at, length_m=20)   # 닿으면 기다릴 초

    # 실시간이 없는 신호등: 초록이 켜진 순간 몇 개로 배운다 (taps.py)
    learner = TapLearner(); learner.add("06-0000019357", green_on_epoch)
    TapClock(learner.fit()).state("06-0000019357", at)

    # 걷는 사람의 폰이 저절로 잡은 기록(출발·그냥 건넘·서 있던 시간)으로 배운다 (mixed.py, numpy)
    cal = calibrate(cits_starts, history_clock.schedules)       # C-ITS 곁에서 반응 시간·흔들림을 재고
    fits = fit_walks(walks, reaction=cal.reaction, sigma=cal.sigma)   # 칸마다 주기·위상·초록
    TapClock(fits).state("06-0000019357@37.4947,126.9593", at)
"""
from .cits import Change, changes
from .clock import Anchor, SignalClock, SignalProfile, State, day_and_second, to_epoch
from . import history
from .history import HistoryClock
from .holidays_kr import add_holidays, is_holiday
from .sources import Check, Signals
from .taps import TapClock, TapLearner
from .wait import expected_wait, pedestrian_green, usable_green, wait_on_arrival
from .walkers import Calibration, calibrate
from .buses import fold_cycle, passes_through
try:   # 걸으며 잡은 기록 학습기는 numpy가 필요하다 (pip install seoul-signal-clock[mixed])
    from .mixed import fit_mixed, fit_walks
except ImportError:   # pragma: no cover
    fit_mixed = fit_walks = None
from .fit import boundary_fit
from .plans import Plan, PlanBook, normalize_name

__all__ = ["Anchor", "fold_cycle", "passes_through", "Calibration", "calibrate", "fit_mixed", "fit_walks", "add_holidays", "is_holiday", "Change", "Check", "HistoryClock", "Plan", "PlanBook", "SignalClock", "SignalProfile", "Signals",
           "State", "TapClock", "TapLearner", "boundary_fit", "changes", "day_and_second", "expected_wait", "history", "normalize_name",
           "pedestrian_green", "to_epoch", "usable_green", "wait_on_arrival"]
__version__ = "0.9.0"
