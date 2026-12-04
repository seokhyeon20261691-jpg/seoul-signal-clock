"""한 번씩 부른 C-ITS 응답을 보고, 교차로마다 "두 번째로 부를 때"를 계산해 그때 부른다.

    python examples/second_probe.py --plans police_plan_rows.csv --first first.jsonl --out second.jsonl \
        --env-file path/to/.env [--max-calls 240]

인증키는 환경 변수 TDATA_API_KEY 또는 --env-file의 TDATA_API_KEY= 줄에서 읽는다. 화면·파일에 남기지 않는다.
T Data C-ITS는 하루 1,000번까지라 --max-calls로 상한을 둔다. 429가 오면 바로 멈춘다.

차례: 아직 안 부른 교차로마다 next_probe를 계산해 가장 이른 곳부터 부른다(호출 사이 최소 2초).
응답은 만들어진 시각이 부른 시각보다 3초쯤 늦으므로, 아는 자리에서 margin(기본 8초) 뒤를 노린다.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

from seoul_crosswalk_signal import SignalClock
from seoul_crosswalk_signal.__main__ import read_observations

URL = "https://t-data.seoul.go.kr/apig/apiman-gateway/tapi/v2xSignalPhaseTimingFusionCurrentInfo/1.0"


def read_key(env_file: str | None) -> str:
    key = os.environ.get("TDATA_API_KEY")
    if not key and env_file:
        with open(env_file, encoding="utf-8") as f:
            for line in f:
                if line.startswith("TDATA_API_KEY="):
                    key = line.split("=", 1)[1].strip().strip("\"'")
    if not key:
        raise SystemExit("TDATA_API_KEY 없음")
    return key


def call(key: str, itst_id: str) -> dict:
    q = urllib.parse.urlencode({"apikey": key, "itstId": itst_id, "type": "json", "pageNo": 1, "numOfRows": 10})
    rec: dict = {"itstId": itst_id, "got": time.time()}
    try:
        with urllib.request.urlopen(f"{URL}?{q}", timeout=15) as r:
            data = json.load(r)
        rows = data if isinstance(data, list) else next(
            (v for v in data.values() if isinstance(v, list)), []) if isinstance(data, dict) else []
        rec["rows"] = rows[:3]
    except urllib.error.HTTPError as e:
        rec["error"] = f"HTTP {e.code}"
    except Exception as e:  # noqa: BLE001
        rec["error"] = type(e).__name__
    return rec


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--plans", required=True)
    ap.add_argument("--first", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--env-file")
    ap.add_argument("--max-calls", type=int, default=240)
    ap.add_argument("--margin", type=float, default=8.0)
    a = ap.parse_args()
    key = read_key(a.env_file)

    clock = SignalClock.from_police_plans(a.plans)
    clock.calibrate(read_observations(a.first))
    ids = {}
    with open(a.first, encoding="utf-8") as f:
        for line in f:
            rec = json.loads(line)
            if rec.get("rows"):
                ids[rec["itstNm"]] = rec["itstId"]
    done = set()
    if os.path.exists(a.out):
        with open(a.out, encoding="utf-8") as f:
            done = {r["itstNm"] for r in map(json.loads, filter(str.strip, f)) if "error" not in r}
    pending = {n for n in ids if n not in done and clock.next_probe(n, time.time()) is not None}
    print(f"두 번째 호출 대상 {len(pending)}곳 (이미 {len(done)}곳)", flush=True)

    calls, last = 0, 0.0
    while pending and calls < a.max_calls:
        now = max(time.time(), last + 2.0)
        when = {n: clock.next_probe(n, now, a.margin) for n in pending}
        name = min(pending, key=lambda n: when[n] or float("inf"))
        if when[name] is None:
            pending.discard(name)
            continue
        wait = when[name] - time.time()
        if wait > 0:
            time.sleep(wait)
        rec = call(key, ids[name])
        rec["itstNm"] = name
        rec["aimed"] = when[name]
        last = time.time()
        calls += 1
        pending.discard(name)
        with open(a.out, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        if rec.get("error") == "HTTP 429":
            print("429 — 멈춤", flush=True)
            break
        if calls % 25 == 0:
            print(f"{calls}번", flush=True)
    print(f"끝: {calls}번 불렀음, 남은 곳 {len(pending)}", flush=True)


if __name__ == "__main__":
    main()
