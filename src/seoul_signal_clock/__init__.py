"""옛 이름 — seoul-crosswalk-signal로 바뀌었다 (0.7.0, 2026-12-04). 이 이름으로도 당분간 그대로 쓸 수 있다.

    import seoul_signal_clock            # → seoul_crosswalk_signal과 같은 것
    from seoul_signal_clock.taps import TapLearner   # 하위 모듈도 그대로

새 코드는 `import seoul_crosswalk_signal`을 쓴다. 이 꾸러미는 다음 큰 판에서 뺀다.
"""
import importlib
import sys
import warnings

import seoul_crosswalk_signal as _new
from seoul_crosswalk_signal import *  # noqa: F401,F403
from seoul_crosswalk_signal import __all__, __version__  # noqa: F401

warnings.warn("seoul_signal_clock는 seoul_crosswalk_signal로 이름이 바뀌었습니다", DeprecationWarning, stacklevel=2)

_SUBMODULES = ("buses", "cits", "clock", "fetch", "fit", "fold", "history", "holidays_kr", "mixed", "plans", "sources",
               "taps", "wait", "walkers")
for _name in _SUBMODULES:
    try:
        sys.modules[f"{__name__}.{_name}"] = importlib.import_module(f"seoul_crosswalk_signal.{_name}")
    except ImportError:   # numpy가 없으면 mixed·fold는 건너뛴다
        pass
