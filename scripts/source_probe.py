"""공식 법령 DB(국가법령정보센터) 연결 진단(TK-286). 모델을 부르지 않고 비용이 들지 않는다.

    python scripts/source_probe.py            # LV_LAW_GO_KR_OC가 있어야 한다
    python scripts/source_probe.py --quick    # 이 실행기에서 닿는지만 빨리 본다. 닿지 않으면 종료 코드 1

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
# 빠른 확인: 짧은 연결 제한으로 몇 번 보내 대부분 닿아야 통과. 실행기 한 대는 출발 주소가 하나라, 닿지 않는 실행기는
# 기다려도 닿지 않았다(2027-01-02 GitHub Actions에서 40건 모두 연결 시간 초과). 그때는 새 실행기에서 다시 돌린다.
QUICK_TRIES = 6
QUICK_NEED = 5
QUICK_CONNECT_TIMEOUT = 5.0
QUERIES = (("law", "민법"), ("prec", "손해배상"), ("law", "상법"), ("prec", "해고"))


def _path(index: int) -> str:
    target, query = QUERIES[index % len(QUERIES)]
    return "/DRF/lawSearch.do?" + urllib.parse.urlencode(
        {"OC": os.getenv("LV_LAW_GO_KR_OC", ""), "target": target, "type": "XML", "query": query, "display": "1"})


class UnsupportedProxy(Exception):
    """프록시가 설정돼 있으나 이 도구가 다루지 않는 주소다. 그 길을 우회해 직접 붙지 않는다."""


def proxy_target() -> tuple[str, int] | None:
    """HTTPS 프록시가 설정된 환경이면 그 주소. 제품의 조회(httpx)는 이 설정을 따르므로 진단도 같은 길로 보낸다.

    세션 안의 로컬 프록시만 다룬다. 붙는 주소는 설정 값을 그대로 쓰지 않고 정해진 두 값 가운데 하나로만 정한다.
    """
    value = os.getenv("HTTPS_PROXY") or os.getenv("https_proxy") or ""
    skip = [item.strip().lstrip(".") for item in (os.getenv("NO_PROXY") or os.getenv("no_proxy") or "").split(",") if item.strip()]
    if not value or any(HOST == item or HOST.endswith("." + item) for item in skip):
        return None
    parsed = urllib.parse.urlsplit(value if "://" in value else "http://" + value)
    try:
        port = int(parsed.port or 8080)
    except ValueError:
        raise UnsupportedProxy() from None
    if parsed.hostname == "127.0.0.1":
        return "127.0.0.1", port
    if parsed.hostname == "localhost":
        return "localhost", port
    raise UnsupportedProxy()


def _connection(connect_timeout: float) -> http.client.HTTPSConnection:
    context = ssl.create_default_context()
    proxy = proxy_target()
    if proxy is None:
        return http.client.HTTPSConnection(HOST, timeout=connect_timeout, context=context)
    connection = http.client.HTTPSConnection(proxy[0], proxy[1], timeout=connect_timeout, context=context)
    connection.set_tunnel(HOST, 443)
    return connection


def attempt(index: int, *, connect_timeout: float, read_timeout: float = 20.0) -> tuple[str, float]:
    """조회 한 번. (결과, 걸린 초). 결과: ok / connect:<오류> / response:<오류> / body(답은 왔으나 조회 결과가 아님)."""
    started = time.monotonic()
    connection = _connection(connect_timeout)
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


def quick() -> int:
    rows = []
    for index in range(QUICK_TRIES):
        rows.append(attempt(index, connect_timeout=QUICK_CONNECT_TIMEOUT))
        time.sleep(1.0)
    good = sum(kind == "ok" for kind, _ in rows)
    verdict = "닿음" if good >= QUICK_NEED else "닿지 않음(새 실행기에서 다시 돌린다)"
    print(f"공식 DB 연결 확인({'프록시 경유' if proxy_target() else '직접 연결'}): {verdict} — {summarize(rows)}")
    return 0 if good >= QUICK_NEED else 1


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if not os.getenv("LV_LAW_GO_KR_OC"):
        print("NOT_MEASURED: LV_LAW_GO_KR_OC 없음")
        return 1 if "--quick" in argv else 0
    try:
        proxy_target()
    except UnsupportedProxy:
        print("NOT_MEASURED: 로컬이 아닌 HTTPS 프록시가 설정돼 있다(이 도구는 그 길로 붙지 못하고, 우회해 직접 붙지도 않는다)")
        return 1 if "--quick" in argv else 0
    if "--quick" in argv:
        return quick()
    try:
        addresses = sorted({item[4][0] for item in socket.getaddrinfo(HOST, 443, proto=socket.IPPROTO_TCP)})
    except OSError:
        addresses = []
    print(f"이름 풀이: 주소 {len(addresses)}개, 연결 길: {'프록시 경유' if proxy_target() else '직접 연결'}")
    index = 0
    for label, count, gap in (("간격 5초", 10, 5.0), ("간격 1초", 15, 1.0), ("간격 0.3초", 15, 0.3)):
        rows = []
        for _ in range(count):
            rows.append(attempt(index, connect_timeout=20.0))
            index += 1
            time.sleep(gap)
        print(f"{label}, 요청마다 새 연결, 제한 20초: {summarize(rows)}", flush=True)
        if index == count and not any(kind == "ok" for kind, _ in rows):
            print("이 실행기에서는 한 번도 닿지 않음 — 나머지 구간은 보내지 않는다", flush=True)
            return 0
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
