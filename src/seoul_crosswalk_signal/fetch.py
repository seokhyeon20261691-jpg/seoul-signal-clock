"""경찰청 교차로 계획(시간표)을 공공데이터포털에서 받아 CSV로 저장한다.

    공공데이터포털에서 "경찰청_교차로계획정보서비스" 활용 신청 → 일반 인증키(Decoding)를 환경 변수에 둔다.
    DATA_GO_KR_KEY=... python -m seoul_crosswalk_signal fetch-plans --out police_plan_rows.csv

키는 환경 변수에서만 읽고 화면·파일에 남기지 않는다. 한 페이지 100줄, 전체 약 62,000줄 → 약 620번 부른다.
받은 시간표를 다시 나눠 줄 때는 공공데이터포털 이용 조건을 따른다(이 저장소에는 넣지 않는다).
"""
from __future__ import annotations

import csv
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

URL = "https://apis.data.go.kr/1320000/PlanCrossRoadInfoService/getPlanCROPInfo"
PAGE = 100


def _items(data) -> list[dict]:
    """응답 JSON 어디에 있든 INT_NO가 있는 줄들을 모은다 (응답 모양이 페이지마다 조금씩 달랐다)."""
    found = []
    if isinstance(data, dict):
        if "INT_NO" in data:
            found.append(data)
        for v in data.values():
            found.extend(_items(v))
    elif isinstance(data, list):
        for v in data:
            found.extend(_items(v))
    return found


def _get(key: str, page: int, tries: int = 5) -> dict:
    q = urllib.parse.urlencode({"serviceKey": key, "pageNo": page, "numOfRows": PAGE, "type": "json"})
    for attempt in range(tries):
        try:
            with urllib.request.urlopen(f"{URL}?{q}", timeout=60) as r:
                return json.loads(r.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as e:
            if attempt == tries - 1:
                raise RuntimeError(f"{page}페이지를 받지 못함 ({type(e).__name__})") from None
            time.sleep(10)
    return {}


def fetch_plans(out: str, key_env: str = "DATA_GO_KR_KEY", region: str | None = None, pause: float = 0.3,
                say=print) -> int:
    """전체 시간표를 받아 out(CSV)에 저장하고 줄 수를 돌려준다. region을 주면 그 지역 코드(서울 L01)만 남긴다."""
    key = os.environ.get(key_env)
    if not key:
        raise SystemExit(f"환경 변수 {key_env}에 공공데이터포털 인증키가 없다")
    rows, page = [], 1
    while True:
        got = _items(_get(key, page))
        rows.extend(got)
        say(f"{page}페이지 {len(got)}줄 (누적 {len(rows)})")
        if len(got) < PAGE:
            break
        page += 1
        time.sleep(pause)
    if region:
        rows = [r for r in rows if str(r.get("REGION_CD")) == region]
    if not rows:
        return 0
    keys = list(dict.fromkeys(k for r in rows for k in r))
    with open(out, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=keys)
        w.writeheader()
        w.writerows(rows)
    return len(rows)
