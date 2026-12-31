#!/usr/bin/env python3
"""조문으로 판례·해석례 찾기(joRltPrec·joRltExpc)를 어느 시행본에서 불러야 하는지, 찾은 판례가 쓸모 있는지 잰다(TK-259).

- 문서가 많이 인용한 조문마다 최근 시행본을 거슬러 판별 판례·해석례 수, 시행 기간, 현행과 같은 문구인지 적는다.
- 쓸모의 대리 지표: 권위 순 상위 3건의 공식 '참조조문'에 그 조문이 적혀 있는지. 기존 본문 검색의 상위 3건과 견준다.
- 문서가 인용한 해석례에 연결된 조문(expcRltJo) 가운데 문서도 인용한 조문이 있는지 센다.
제품 코드를 바꾸지 않는 읽기 전용 실측이다. 결과에 인증키를 남기지 않는다.
"""
from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
from measure_law_linkage import (WORKERS, Client, Laws, collect_documents, jo_article, jo_code, norm_text,  # noqa: E402
                                 rows_with, total_of)
from packages.legal_engine.related_authorities import _calculate_authority_score, article_label  # noqa: E402
from packages.source_adapters.law_go_kr import LawGoKrAdapter, _normalize_case_payload, _same_law_name, mask_oc  # noqa: E402
from packages.source_adapters.legal_history import legal_date, select_provision, today_korea  # noqa: E402
from packages.source_adapters.transport import source_lookup_session  # noqa: E402


def case_of(row: Dict[str, Any]) -> Dict[str, Any]:
    return {"case_number": re.sub(r"\s", "", str(row.get("사건번호") or "")), "court": row.get("법원명"),
            "decision_date": legal_date(row.get("선고일자")), "case_name": row.get("사건명"),
            "case_kind": row.get("판결유형") or "", "source_id": row.get("판례정보일련번호") or row.get("판례일련번호")}


def cites_article(reference: str, law: str, article: str) -> bool:
    """공식 참조조문 글에 그 법령의 그 조가 적혀 있는지. 'A법 제1조, 제2조'처럼 법령명이 생략된 뒤 조문도 읽는다."""
    want, current = re.sub(r"\s", "", article_label(article)), ""
    text = re.sub(r"\([^()]*\)|<[^>]+>", " ", reference or "")
    for part in re.split(r"[,/\[\]]", text):
        compact = re.sub(r"\s", "", part)
        m = re.search(r"제\d+조(?:의\d+)?", compact)
        if not m:
            continue
        name = re.sub(r"^구", "", compact[:m.start()])
        if name:
            current = name
        if m.group(0) == want and _same_law_name(law, current):
            return True
    return False


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", default="linked-authorities.json")
    parser.add_argument("--minutes", type=float, default=20.0)
    parser.add_argument("--statutes", type=int, default=12)
    parser.add_argument("--versions", type=int, default=12)
    args = parser.parse_args(argv)
    documents, adapter = collect_documents(), LawGoKrAdapter()
    if not adapter.api_key:
        print("LV_LAW_GO_KR_OC가 없어 실측하지 못함")
        return 2
    deadline, today = time.monotonic() + args.minutes * 60, today_korea()
    client, laws = Client(adapter.api_key, deadline), Laws(adapter, deadline)
    if client.get("prec", nb="95다38677")[1] != "OK":
        print("측정 불가: 이 환경에서 기존 판례 조회도 되지 않음")
        return 3
    counts = Counter((law, art) for d in documents for law, art in {(s[0], s[1]) for s in d["statutes"]})
    chosen = [key for key, _ in counts.most_common(args.statutes)]

    def graded(cases: List[Dict[str, Any]], law: str, article: str) -> List[Dict[str, Any]]:
        out = []
        for case in sorted(cases, key=lambda c: (_calculate_authority_score(c)[0], c["case_number"]), reverse=True)[:3]:
            with source_lookup_session(60, max_attempts=3, request_timeout=25):
                got = adapter.fetch_case(case)
            raw = (got.records[0].get("raw") or {}) if got.ok and got.records else {}
            reference = str(raw.get("참조조문") or "")
            out.append({**{k: case.get(k) for k in ("case_number", "court", "decision_date", "case_kind")},
                        "detail": bool(raw), "has_reference_field": bool(reference.strip()),
                        "lists_article": cites_article(reference, law, article)})
        return out

    def measure(key: Tuple[str, str]) -> Dict[str, Any]:
        law, article = key
        entry: Dict[str, Any] = {"law": law, "article": article, "documents": counts[key]}
        code, current, versions = jo_code(article), laws.as_of(law, article, today), laws.versions(law)
        if not code or isinstance(current, str) or isinstance(versions, str):
            return {**entry, "status": f"UNRESOLVED: {current if isinstance(current, str) else versions if isinstance(versions, str) else ''}"[:120]}
        want = norm_text(select_provision(current, article).get("text") or "")
        past = sorted((v for v in versions if v["effective_from"] <= today), key=lambda v: (v["effective_from"], int(v["version_id"])))
        rows, cases = [], {}
        for index in range(len(past) - 1, max(-1, len(past) - 1 - args.versions), -1):
            v = past[index]
            until = past[index + 1]["effective_from"] if index + 1 < len(past) else today
            params = {"MST": v["version_id"], "efYd": v["effective_from"].replace("-", ""), "JO": code, "display": 100}
            prec, s1 = client.get("joRltPrec", **params)
            expc, s2 = client.get("joRltExpc", **params)
            body = laws.body(v)
            same = None if isinstance(body, str) else norm_text(select_provision(body, article).get("text") or "") == want
            found = [case_of(r) for r in rows_with(prec, "사건번호")] if prec else []
            rows.append({"effective_from": v["effective_from"], "until": until, "same_text": same,
                         "prec": total_of(prec) if s1 == "OK" else s1, "prec_rows": len(found),
                         "expc": total_of(expc) if s2 == "OK" else s2})
            if same:
                cases.update({c["case_number"]: c for c in found})
            if prec and found and "prec_fields" not in entry:
                entry["prec_fields"] = sorted(rows_with(prec, "사건번호")[0])
            if expc and rows_with(expc, "안건번호") and "expc_sample" not in entry:
                entry["expc_sample"] = {k: str(x)[:80] for k, x in rows_with(expc, "안건번호")[0].items()}
        with source_lookup_session(60, max_attempts=3, request_timeout=25):
            text = adapter.search_cases_by_query(f"{law} {article_label(article)}", org="400201", display=100, page=1)
        text_cases = [dict(r, case_number=re.sub(r"\s", "", str(r["case_number"]))) for r in (text.records or [])]
        print(law, article, len(rows), len(cases), flush=True)
        return {**entry, "status": "OK", "versions_total": len(past), "versions": rows, "linked": len(cases),
                "linked_supreme": sum("대법원" in str(c["court"]) for c in cases.values()),
                "top_linked": graded(list(cases.values()), law, article), "top_text": graded(text_cases, law, article)}

    interpretations = []
    for d in documents:
        for number in d.get("interpretations", []):
            with source_lookup_session(60, max_attempts=3, request_timeout=25):
                got = adapter.search_interpretation(number)
            for r in (got.records if got.ok else [])[:1]:
                payload, status = client.get("expcRltJo", ID=r["source_id"], display=100)
                rows = rows_with(payload, "조번호") if payload else []
                shared = [f"{x.get('법령명')} {jo_article(x.get('조번호'))}@{x.get('시행일자')}" for x in rows
                          if any(_same_law_name(law, x.get("법령명")) and art == jo_article(x.get("조번호")) for law, art, _ in d["statutes"])]
                interpretations.append({"doc": d["doc"], "number": number, "status": status, "rows": len(rows), "shared": shared})
    with ThreadPoolExecutor(WORKERS) as pool:
        list(pool.map(laws.versions, {law: None for law, _ in chosen}))
        statutes = list(pool.map(measure, chosen))
    report = {"measured_on": today, "statutes": statutes, "interpretations": interpretations,
              "latency_ms": {k: {"n": len(v), "median": statistics.median(v), "max": max(v)} for k, v in client.latency.items()},
              "errors": dict(client.errors), "deadline_reached": time.monotonic() > deadline}
    Path(args.out).write_text(json.dumps(mask_oc(report), ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
