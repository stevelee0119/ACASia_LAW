"""공식 법령 DB(국가법령정보센터) 연결 진단(TK-286). 모델을 부르지 않고 비용이 들지 않는다.

    python scripts/source_probe.py            # LV_LAW_GO_KR_OC가 있어야 한다

같은 짧은 조회를 호출 간격과 연결 방식을 바꿔 가며 보내, 실패가 어느 단계(연결·응답)에서 나는지와 호출 간격에
따라 달라지는지를 집계로만 찍는다. 주소·인증값·응답 본문은 찍지 않는다.
"""
from __future__ import annotations

import collections
import http.client
import os
import socket
import ssl
import sys
import time
import urllib.parse
from typing import Any, Callable

HOST = "www.law.go.kr"
QUERIES = (("law", "민법"), ("prec", "손해배상"), ("law", "상법"), ("prec", "해고"))


def _path(index: int) -> str:
    target, query = QUERIES[index % len(QUERIES)]
    return "/DRF/lawSearch.do?" + urllib.parse.urlencode(
        {"OC": os.getenv("LV_LAW_GO_KR_OC", ""), "target": target, "type": "XML", "query": query, "display": "1"})


def attempt(index: int, *, connect_timeout: float, read_timeout: float = 20.0) -> tuple[str, float]:
    """조회 한 번. (결과, 걸린 초). 결과: ok / connect:<오류> / response:<오류> / body(답은 왔으나 조회 결과가 아님)."""
    started = time.monotonic()
    connection = http.client.HTTPSConnection(HOST, timeout=connect_timeout, context=ssl.create_default_context())
    stage = "connect"
    try:
        connection.connect()
        stage = "response"
        connection.sock.settimeout(read_timeout)
        connection.request("GET", _path(index), headers={"Connection": "close"})
        response = connection.getresponse()
        body = response.read(4000)
        kind = "ok" if response.status == 200 and b"<totalCnt>" in body else f"body:{response.status}"
    except (OSError, http.client.HTTPException) as error:      # 연결 거부·끊김·시간 초과·TLS 오류
        kind = f"{stage}:{type(error).__name__}"
    finally:
        connection.close()
    return kind, time.monotonic() - started


def summarize(rows: list[tuple[str, float]]) -> dict[str, Any]:
    """집계만 남긴다: 건수, 성공 수, 결과별 건수, 성공·실패 지연(최소·중앙·최대)."""
    def spread(values: list[float]) -> list[float] | None:
        ordered = sorted(values)
        return [round(ordered[0], 2), round(ordered[len(ordered) // 2], 2), round(ordered[-1], 2)] if ordered else None
    good = [seconds for kind, seconds in rows if kind == "ok"]
    bad = [seconds for kind, seconds in rows if kind != "ok"]
    return {"n": len(rows), "ok": len(good), "kinds": dict(collections.Counter(kind for kind, _ in rows)),
            "ok_seconds": spread(good), "fail_seconds": spread(bad)}


def until_ok(index: int, *, tries: int, connect_timeout: float, call: Callable[..., tuple[str, float]] = attempt) -> tuple[str, float, int]:
    """연결 제한을 짧게 두고 실패하면 바로 다시 건다. (마지막 결과, 합계 초, 시도 수)."""
    total = 0.0
    kind = "none"
    for used in range(1, tries + 1):
        kind, seconds = call(index, connect_timeout=connect_timeout)
        total += seconds
        if kind == "ok":
            return kind, total, used
    return kind, total, tries


def main() -> int:
    if not os.getenv("LV_LAW_GO_KR_OC"):
        print("NOT_MEASURED: LV_LAW_GO_KR_OC 없음")
        return 0
    try:
        addresses = sorted({item[4][0] for item in socket.getaddrinfo(HOST, 443, proto=socket.IPPROTO_TCP)})
    except OSError:
        addresses = []
    print(f"이름 풀이: 주소 {len(addresses)}개")
    index = 0
    for label, count, gap in (("간격 5초", 10, 5.0), ("간격 1초", 15, 1.0), ("간격 0.3초", 15, 0.3)):
        rows = []
        for _ in range(count):
            rows.append(attempt(index, connect_timeout=20.0))
            index += 1
            time.sleep(gap)
        print(f"{label}, 요청마다 새 연결, 제한 20초: {summarize(rows)}", flush=True)
    rows, tries = [], []
    for _ in range(15):
        kind, seconds, used = until_ok(index, tries=8, connect_timeout=4.0)
        rows.append((kind, seconds))
        tries.append(used)
        index += 1
        time.sleep(0.3)
    print(f"연결 제한 4초 + 바로 다시(최대 8회): {summarize(rows)}, 평균 시도 {sum(tries) / len(tries):.2f}, 최대 시도 {max(tries)}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
