# 바뀐 것

## 0.9.0 (2026-12-05)
- `probe`: 실시간 API를 언제 부를지 골라(엔트로피가 가장 큰 때) 구 하나·한 시간대를 많아야 14번으로 잰다. 남은 시간을 주는 신호는 바뀜으로, 색만 주는 신호는 (주기, 초록, 시작점) 격자로 좁히고, 같은 교차로는 주기를 나눈다. 5·10분 뒤 확인 호출에서 어긋난 신호는 내놓지 않는다. 지난 날 값 이어 받기(`earlier`, 오늘 값과 어긋나면 버리고 다시 잰다), 호출 상한(`max_calls`), 확인 호출에서 한 번도 견주지 못한 신호는 내놓지 않음, `rows_from_cits`, `segments`. 페이블(Claude Fable)과 같이 설계했다.

## 0.8.0 (2026-12-05)
- `history.read_changes`: 남은 시간이 "모름"(3600.1초)인 신호는 상태가 바뀐 앞뒤 두 줄(3초 안)의 가운데를 켜짐·꺼짐으로 쓴다. 50일로 다시 만들면 평일 47곳·주말 51곳(680 숭실대입구역 등)이 시간표를 얻는다.
- `Signals.learn`: 남은 시간 없이 색만 오는 보행 신호를 시간표의 색과 견준다(`COLOR_NEED` 5번 같고 초록 1번 이상 → 맞음, `COLOR_FAIL` 2번 다름 → 틀림). `Check.how`("time" | "color").

## 0.7.0 (2026-12-04)
- 이름을 `seoul-signal-clock`에서 `seoul-crosswalk-signal`로 바꿨다. `import seoul_signal_clock`과 `seoul-signal-clock` 명령은 경고와 함께 당분간 그대로 동작한다.
- README 첫머리에 "신호를 어디서 아느냐 → 쓸 모듈" 지도와 설치 줄을 넣었다. 타입 표시(`py.typed`)를 넣었다.

## 0.6.0 (2026-12-04)
- `history._snap_integer`: 맞춘 주기를 정수로 두어 저녁 위상이 틀어지지 않게 했다.
- `fold`: 여러 날의 켜짐을 30분 창마다 접어 하루 단위 시간표의 빈 곳(저녁·밤)을 메운다. 빼 둔 평일 8일 맞힘 51.2% → 60.1%, 22시대 덮음 1% → 55%.
- `mixed.fit_mixed`: 곁 주기와 같고 어긋난 기록이 없으면 적은 기록으로도(`min_events_neighbor`, `min_days_neighbor`), 곁 주기와 다르면 쓰지 않음(`reject_off_prior`). 버스 짐작 흔들림에 곳마다의 어긋남 7초를 더한다.

## 0.5.0 (2026-12-04)
- `buses`: 버스가 신호등을 지나간 순간으로 주기를 어림한다(`passes_through`, `stops_before`, `fold_cycle`, `quiet_window`).
- `mixed.fit_mixed(green_hint=)`: 초록 위치의 약한 짐작을 받는다.

## 0.4.0 (2026-12-04)
- `mixed`: 걷는 사람의 출발·그냥 건넘·서 있던 시간을 함께 쓰는 학습기(`fit_mixed`, `fit_walks`). `walkers.calibrate`: 반응 시간·흔들림 보정. `walks-fit` 명령. 자동 테스트.

## 0.3.0 (2026-12-04)
- `taps`: 초록이 켜진 순간 몇 개로 실시간 없는 신호등을 배운다. `holidays_kr`: 공휴일을 주말로 센다.

## 0.2.0 (2026-12-04)
- `history.HistoryClock`(지난 날 기록 시간표), `sources.Signals`(실시간 확인), `wait`(기다릴 시간).

## 0.1.0 (2026-12-03)
- 경찰청 신호 시간표 + 시계로 지금 신호를 계산한다(`SignalClock`).
