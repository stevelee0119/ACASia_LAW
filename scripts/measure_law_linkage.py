"""법제처 '조문 관계' API 5종(2026-12-30 개방) 도입 전 확인 실측. 제품 코드는 바꾸지 않는다.

재는 것
- 접근: 등록된 인증키로 다섯 대상이 응답하는가.
- 수록: 실존 판례 가운데 연결 조문이 있는 비율, '확인필요여부'가 Y인 비율.
- 효과(묶음 A): 저장소 문서에서 판례와 조문을 함께 인용한 쌍 가운데, 판례에 연결된 시행본과 문서 기준 시행본의
  문구가 다른 건수. 문구 비교는 두 시행본의 공식 본문을 같은 경로(eflaw)로 받아 한다.
- 개정 비율(묶음 A+B): 판례에 연결된 조문의 문구가 현행과 다른 비율.
- 검색: 조문-판례 관계 조회 건수와 기존 본문 검색 건수·겹침.
- 시간: 요청별 응답 시간. GitHub 러너는 국외 IP라 운영 서버의 값으로 쓰지 않는다.

인증키와 요청 주소는 출력하지 않는다. 다른 환경에서 잰 값과 증감으로 비교하지 않는다.
"""
from __future__ import annotations

import argparse
import difflib
import json
import os
import re
import statistics
import sys
import tempfile
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("LV_DATA_DIR", tempfile.mkdtemp(prefix="linkage_"))

import httpx  # noqa: E402

from packages.legal_engine.normalize import canonical_article, canonical_law_name  # noqa: E402
from packages.source_adapters.law_go_kr import (SEARCH_URL, LawGoKrAdapter, _normalize_case_payload,  # noqa: E402
                                                _same_law_name, mask_oc)
from packages.source_adapters.legal_history import legal_date, select_provision, select_version, today_korea  # noqa: E402
from packages.source_adapters.transport import source_lookup_session  # noqa: E402

FIXTURES = ROOT / "tests" / "fixtures"
WORKERS = 4  # 공식 서버 동시 요청 상한
MIMES = {".pdf": "application/pdf", ".txt": "text/plain",
         ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document"}
# 묶음 B: 저장소 설정·점검 자료에 적힌 판례번호. 가공 번호가 섞여 있어도 공식 조회에서 확인된 것만 센다.
EXTRA_CASES = ["95다38677", "2011모1839", "2021두51263", "2015모2524", "2002다53865", "99다63683", "2020도16420",
               "2020다268807", "2000다54536", "2003도7878", "2018도15313", "2017두5555", "2015도6980", "2025다217883",
               "2013두10809", "2023다284109", "2019마6525", "2014다236311", "2017두38560", "2021두62148", "2022도15950"]
# 공식 활용가이드의 샘플 값
SAMPLES = {"precRltJo": {"ID": "182641"}, "precLsStdYdRefrn": {"ID": "182641"}, "expcRltJo": {"ID": "314318"},
           "joRltPrec": {"MST": "61603", "efYd": "19880225", "JO": "000100", "HANG": "000100"},
           "joRltExpc": {"MST": "61603", "efYd": "19880225", "JO": "009700"}}
AMEND_MARK_RE = re.compile(r"<[^<>]*\d{4}[^<>]*>|\[[^\[\]]*\d{4}[^\[\]]*\]")


def norm_text(value: str) -> str:
    """개정 표시·공백·가운뎃점 차이를 없앤 문구."""
    return re.sub(r"[\s·ㆍ‧・]", "", AMEND_MARK_RE.sub("", value or ""))


def jo_code(article: str) -> Optional[str]:
    m = re.fullmatch(r"(\d+)(?:의(\d+))?", canonical_article(article))
    return f"{int(m[1]):04d}{int(m[2] or 0):02d}" if m else None


def jo_article(code: Any) -> Optional[str]:
    digits = re.sub(r"\D", "", str(code or "")).zfill(6)
    if len(digits) != 6 or not int(digits[:4]):
        return None
    return str(int(digits[:4])) + (f"의{int(digits[4:])}" if int(digits[4:]) else "")


def rows_with(payload: Any, key: str) -> List[Dict[str, Any]]:
    """응답의 감싸는 키 이름에 기대지 않고 key를 가진 가장 안쪽 항목을 모은다."""
    found: List[Dict[str, Any]] = []

    def walk(node: Any, inherited: Dict[str, Any]) -> None:
        if isinstance(node, dict):
            own = {**inherited, **{k: v for k, v in node.items() if not isinstance(v, (dict, list))}}
            children = [v for v in node.values() if isinstance(v, (dict, list)) and v]
            before = len(found)
            for child in children:
                walk(child, own)
            if key in node and len(found) == before:
                found.append(own)
        elif isinstance(node, list):
            for item in node:
                walk(item, inherited)

    walk(payload, {})
    return found


class Client:
    def __init__(self, oc: str, deadline: float) -> None:
        self.oc, self.deadline, self.local = oc, deadline, threading.local()
        self.latency: Dict[str, List[int]] = {}
        self.errors: Counter = Counter()
        self.not_json: Dict[str, str] = {}
        self.lock = threading.Lock()

    def readable_head(self, response: httpx.Response) -> str:
        """JSON이 아닌 응답(미신청 안내 등)의 글자만 남긴다. 인증키가 섞이면 지운다."""
        text = re.sub(r"(?is)<(script|style).*?</\1>|<[^>]+>|&nbsp;", " ", response.text)
        text = str(mask_oc(text)).replace(self.oc, "[REDACTED]")
        kind = response.headers.get("content-type", "").split(";")[0]
        return f"{kind}: " + re.sub(r"\s+", " ", text).strip()[:300]

    def get(self, target: str, **params: Any) -> Tuple[Any, str]:
        error = "NOT_RUN"
        for attempt in range(4):
            if time.monotonic() > self.deadline:
                return None, "DEADLINE"
            # 작업자(최대 WORKERS)마다 0.3초 간격을 지켜 공식 서버에 몰리지 않게 한다.
            time.sleep(max(0.0, 0.3 - (time.monotonic() - getattr(self.local, "last", 0.0))) + attempt * 1.5)
            started = time.monotonic()
            try:
                response = httpx.get(SEARCH_URL, params={"OC": self.oc, "target": target, "type": "JSON", **params},
                                     timeout=httpx.Timeout(20, connect=8))
                self.local.last = time.monotonic()
                if response.status_code >= 400:
                    error = f"HTTP_{response.status_code}"
                    continue
                payload = mask_oc(response.json())
                self.latency.setdefault(target, []).append(int((self.local.last - started) * 1000))
                if isinstance(payload, dict) and "msg" in payload and "result" in payload:
                    return None, "REJECTED: " + str(payload["result"])[:80]
                return payload, "OK"
            except ValueError:
                # 접속은 됐으므로 같은 요청을 되풀이하지 않는다. 응답 글을 남겨 원인을 읽는다.
                error = "NOT_JSON"
                self.not_json.setdefault(target, self.readable_head(response))
                break
            except Exception as exc:  # 예외 문구에는 요청 주소가 들어갈 수 있어 이름만 남긴다
                error = type(exc).__name__
                self.local.last = time.monotonic()
        with self.lock:
            self.errors[f"{target}:{error}"] += 1
        return None, error


class Laws:
    """시행본 본문 조회. 법령마다 새 조회 세션을 써서 한 법령의 실패가 다음으로 번지지 않게 한다."""

    def __init__(self, adapter: LawGoKrAdapter, deadline: float) -> None:
        self.adapter, self.deadline = adapter, deadline
        self.history: Dict[str, Any] = {}
        self.bodies: Dict[Tuple[str, str], Any] = {}
        self.resolved: Dict[Tuple[str, str, str], Any] = {}

    def as_of(self, law_name: str, article: str, date: str) -> Any:
        """제품과 같은 경로(resolve_statute)로 기준일 시행본을 고른다. 같은 시행일 판이 여럿이면 조문 문언이 같을 때만 확정한다."""
        versions = self.versions(law_name)
        if isinstance(versions, str):
            return versions
        try:
            chosen = select_version(versions, date)
            body = self.body(chosen)
            return body if isinstance(body, str) else {**body, **{k: chosen[k] for k in ("version_id", "effective_from")}}
        except ValueError as exc:
            if "share the requested" not in str(exc):
                return str(exc)[:80]
        key = (canonical_law_name(law_name).replace(" ", ""), article, date)
        if key not in self.resolved:
            with source_lookup_session(120, max_attempts=3, request_timeout=25):
                found = self.adapter.resolve_statute(law_name, as_of=date, article=article)
            self.resolved[key] = found.records[0] if found.ok and found.records else str(found.message)[:80]
        return self.resolved[key]

    def compare_all(self, jobs: List[Tuple[Dict[str, Any], str]]) -> List[Dict[str, Any]]:
        """법령별로 묶어 한 법령은 한 작업자만 맡는다. 같은 연혁·본문을 겹쳐 받지 않고 결과는 입력 순서대로 돌려준다."""
        groups: Dict[str, List[int]] = {}
        for index, (row, _) in enumerate(jobs):
            groups.setdefault(canonical_law_name(str(row.get("법령명") or "")).replace(" ", ""), []).append(index)
        results: List[Dict[str, Any]] = [{} for _ in jobs]

        def run(indexes: List[int]) -> None:
            for index in indexes:
                results[index] = self.compare(*jobs[index])

        with ThreadPoolExecutor(WORKERS) as pool:
            list(pool.map(run, groups.values()))
        return results

    def versions(self, law_name: str) -> Any:
        key = canonical_law_name(law_name).replace(" ", "")
        if key not in self.history:
            self.history[key] = self._load(law_name)
        return self.history[key]

    def _load(self, law_name: str) -> Any:
        message = "DEADLINE"
        for _ in range(2):
            if time.monotonic() > self.deadline:
                break
            with source_lookup_session(90, max_attempts=3, request_timeout=25):
                listed = self.adapter.search_law_history(law_name)
            if listed.ok and listed.complete and listed.records:
                return listed.records
            message = str(listed.message or listed.status)[:80]
        return message

    def body(self, record: Dict[str, Any]) -> Any:
        key = (str(record["version_id"]), record["effective_from"])
        if key not in self.bodies:
            result: Any = "DEADLINE"
            for _ in range(2):
                if time.monotonic() > self.deadline:
                    break
                with source_lookup_session(90, max_attempts=3, request_timeout=25):
                    detail = self.adapter.fetch_law_version(record)
                result = detail.records[0] if detail.ok and detail.records else str(detail.message)[:80]
                if isinstance(result, dict):
                    break
            self.bodies[key] = result
        return self.bodies[key]

    def compare(self, row: Dict[str, Any], as_of: str) -> Dict[str, Any]:
        """연결 시행본과 as_of 시행본에서 판례가 인용한 단위(조·항·호·목)의 문구를 비교한다."""
        name, article = str(row.get("법령명") or ""), jo_article(row.get("조번호"))
        mst, effective = str(row.get("법령일련번호") or ""), legal_date(row.get("시행일자"))
        if not (name and article and mst and effective):
            return {"result": "UNRESOLVED", "reason": "연결 시행본 없음(공식 안내문 참조)"}
        versions = self.versions(name)
        if isinstance(versions, str):
            return {"result": "UNRESOLVED", "reason": "연혁: " + versions}
        linked = next((v for v in versions if str(v["version_id"]) == mst and v["effective_from"] == effective), None)
        if linked is None:
            return {"result": "UNRESOLVED", "reason": "연결 시행본이 연혁 목록에 없음"}
        other = self.as_of(name, article, as_of)
        if isinstance(other, str):
            return {"result": "UNRESOLVED", "reason": "기준일 시행본: " + other}
        base = {"linked": f"{mst}@{effective}", "other": f"{other['version_id']}@{other['effective_from']}"}
        if base["linked"] == base["other"]:
            return {**base, "result": "SAME_VERSION"}
        law = self.body(linked)
        if isinstance(law, str):
            return {**base, "result": "UNRESOLVED", "reason": "본문: " + law}
        unit = (row.get("항번호") or None, row.get("호번호") or None, str(row.get("목번호") or "").rstrip(".") or None)
        whole = [select_provision(body, article) for body in (law, other)]
        titles = [re.sub(r"[\s·ㆍ]", "", str(found.get("article_title") or "")) for found in whole]
        base.update(linked_title=titles[0], other_title=titles[1])
        if whole[0]["status"] != "VERIFIED":
            return {**base, "result": "UNRESOLVED", "reason": "연결 시행본에서 조문을 찾지 못함"}
        if whole[1]["status"] in ("NOT_FOUND", "DELETED"):
            return {**base, "result": "ARTICLE_GONE", "note": whole[1]["status"]}
        if all(titles) and titles[0] != titles[1] and difflib.SequenceMatcher(None, *titles).ratio() < 0.5:
            return {**base, "result": "ARTICLE_REPLACED"}  # 번호는 같고 제목이 다른 조문: 조 번호가 옮겨진 것으로 본다
        parts = [select_provision(body, article, *unit) for body in (law, other)]
        base["scope"] = "UNIT"
        if any(found["status"] != "VERIFIED" for found in parts):
            parts, base["scope"] = whole, "ARTICLE"  # 인용 단위를 확정하지 못하면 조 전체로 견준다
        if any(found["status"] != "VERIFIED" for found in parts):
            return {**base, "result": "UNRESOLVED", "reason": "조문 단위를 확정하지 못함"}
        texts = [found["text"] for found in parts]
        left, right = map(norm_text, texts)
        if left == right:
            return {**base, "result": "SAME_TEXT"}
        ratio = round(difflib.SequenceMatcher(None, left, right, autojunk=False).ratio(), 3)
        return {**base, "result": "DIFF_TEXT", "similarity": ratio,
                "linked_text": AMEND_MARK_RE.sub("", texts[0])[:300], "other_text": AMEND_MARK_RE.sub("", texts[1])[:300]}


def document_reference_date(text: str) -> Optional[str]:
    """파이프라인 _legal_reviews와 같은 우선순위로 문서에서 기준일을 추정한다."""
    from packages.legal_engine.reference_dates import reference_date_candidates

    usable = [c for c in reference_date_candidates(text) if c.get("candidate_for_reference")]
    for meaning in ("CONTRACT", "CONDUCT", "DISPOSITION", "TORT"):
        hit = next((c for c in usable if c.get("meaning") == meaning), None)
        if hit:
            return hit["date"]
    return usable[0]["date"] if usable else None


def collect_documents() -> List[Dict[str, Any]]:
    from packages.document_engine.registry import parse_document
    from packages.legal_engine.citation_extractor import extract_citations

    out = []
    for path in sorted(FIXTURES.rglob("*")):
        if path.suffix not in MIMES or path.name.startswith("00_"):
            continue
        try:
            doc = parse_document(str(path), document_id="m", filename=path.name, mime_type=MIMES[path.suffix], sha256="x")
            citations = extract_citations(doc)
        except Exception as exc:
            print(f"문서 처리 실패 {path.name}: {type(exc).__name__}")
            continue
        cases = sorted({str(c.canonical_case_number or c.case_number) for c in citations
                        if str(c.type) == "CASE" and (c.canonical_case_number or c.case_number)})
        statutes = sorted({(str(c.law_name), canonical_article(c.article), str(c.paragraph or "")) for c in citations
                           if str(c.type) == "STATUTE" and c.law_name and c.article})
        if cases or statutes:
            out.append({"doc": str(path.relative_to(FIXTURES)), "cases": cases, "statutes": statutes,
                        "interpretations": sorted({str(c.case_number) for c in citations
                                                   if str(c.type) == "INTERPRETATION" and c.case_number}),
                        "reference_date": document_reference_date(doc.visible_text)})
    return out


def find_case(client: Client, adapter: LawGoKrAdapter, number: str) -> Tuple[Optional[Dict[str, Any]], str]:
    from packages.legal_engine.normalize import split_case_number

    payload, status = client.get("prec", nb=number)
    if status != "OK":
        return None, status
    wanted = split_case_number(number)
    hits = [r for r in _normalize_case_payload(payload) if wanted and adapter._record_matches_case_number(r, wanted)]
    return (hits[0], "FOUND") if hits else (None, "NOT_IN_DB")


def link_rows(client: Client, target: str, key: str, **params: Any) -> Tuple[List[Dict[str, Any]], str]:
    rows: List[Dict[str, Any]] = []
    for page in range(1, 6):
        payload, status = client.get(target, display=100, page=page, **params)
        if status != "OK":
            return rows, status
        batch = rows_with(payload, key)
        rows.extend(batch)
        if len(batch) < 100:
            break
    return rows, "OK"


def total_of(payload: Any) -> Optional[int]:
    for row in rows_with(payload, "totalCnt") or [payload if isinstance(payload, dict) else {}]:
        if str(row.get("totalCnt", "")).isdigit():
            return int(row["totalCnt"])
    match = re.search(r"['\"]totalCnt['\"]\s*:\s*['\"]?(\d+)", str(payload))
    return int(match[1]) if match else None


def measure_search(client: Client, laws: Laws, documents: List[Dict[str, Any]], limit: int) -> List[Dict[str, Any]]:
    """조문-판례 관계 조회(시행본·단위 지정)와 기존 본문 검색을 같은 조문으로 견준다."""
    counts = Counter((law, art) for d in documents for law, art in {(s[0], s[1]) for s in d["statutes"]})
    chosen = counts.most_common(limit)

    def sweep(law: str, article: str, code: str, versions: List[Dict[str, Any]], current: Dict[str, Any]) -> Dict[str, Any]:
        """현행과 조문 문구가 같은 이전 시행본까지 거슬러 조회했을 때의 판례 수. 본문은 최근 것부터 최대 10판만 받는다."""
        base = laws.body(current)
        if isinstance(base, str):
            return {"status": base}
        want = norm_text(select_provision(base, article).get("text") or "")
        distinct, used, asked = set(), 0, 0
        for record in sorted(versions, key=lambda v: v["effective_from"], reverse=True):
            if record["effective_from"] > current["effective_from"]:
                continue
            if used >= 10:
                break
            body = laws.body(record)
            if isinstance(body, str) or norm_text(select_provision(body, article).get("text") or "") != want:
                break
            used += 1
            payload, status = client.get("joRltPrec", display=100, MST=record["version_id"],
                                         efYd=record["effective_from"].replace("-", ""), JO=code)
            asked += 1
            distinct |= {re.sub(r"\s", "", str(r.get("사건번호"))) for r in rows_with(payload, "사건번호")} if payload else set()
        return {"versions": used, "requests": asked, "distinct_cases": len(distinct)}

    def measure(item: Tuple[Tuple[str, str], int]) -> Dict[str, Any]:
        (law, article), used = item
        entry: Dict[str, Any] = {"statute": f"{law} 제{article}조", "documents": used}
        versions, code = laws.versions(law), jo_code(article)
        if isinstance(versions, str) or not code:
            return {**entry, "status": f"UNRESOLVED: {versions if isinstance(versions, str) else '조 번호'}"}
        try:
            current = select_version(versions, today_korea())
        except ValueError as exc:
            return {**entry, "status": f"UNRESOLVED: {str(exc)[:60]}"}
        linked, units = set(), {}
        for hang in (None, "000100", "000200"):
            params = {"MST": current["version_id"], "efYd": current["effective_from"].replace("-", ""), "JO": code}
            payload, status = client.get("joRltPrec", display=100, sort="ddes", **params, **({"HANG": hang} if hang else {}))
            units[hang or "조"] = total_of(payload) if status == "OK" else status
            linked |= {re.sub(r"\s", "", str(r.get("사건번호"))) for r in rows_with(payload, "사건번호")} if payload else set()
        payload, status = client.get("prec", search=2, org="400201", display=100, query=f"{canonical_law_name(law)} 제{article}조")
        text_hits = {re.sub(r"\s", "", str(r.get("case_number"))) for r in _normalize_case_payload(payload)} if payload else set()
        return {**entry, "status": "OK", "current_version_links": units, "linked_distinct": len(linked),
                "text_search_total": total_of(payload) if status == "OK" else status,
                "text_search_received": len(text_hits), "overlap": len(linked & text_hits),
                "same_text_versions": sweep(law, article, code, versions, current)}

    with ThreadPoolExecutor(WORKERS) as pool:
        list(pool.map(laws.versions, {law: None for (law, _), _ in chosen}))  # 법령별로 연혁을 먼저 한 번씩 받는다
        return list(pool.map(measure, chosen))


def summarize(report: Dict[str, Any]) -> str:
    cases, pairs, rows = report["cases"], report["pairs"], report["linked_vs_current"]
    found = [c for c in cases if c["lookup"] == "FOUND"]
    linked = [c for c in found if c.get("rows")]
    lines = ["# 조문 관계 API 확인 실측", "", "## 접근", "", "| 대상 | 상태 | 전체 건수 |", "|---|---|---|"]
    lines += [f"| {k} | {v['status']} | {v.get('total')} |" for k, v in report["access"].items()]
    lines += ["", "## 집계", "",
              f"- 조회한 판례번호 {len(cases)}건: {dict(Counter(c['lookup'] for c in cases))}",
              f"- 연결 조문이 있는 판례 {len(linked)}/{len(found)}",
              f"- 연결 행 {sum(c.get('rows', 0) for c in found)}건, 확인필요 Y {sum(c.get('needs_check', 0) for c in found)}건",
              f"- 묶음 A 쌍(같은 법령·같은 조) {len(pairs)}건, 문서 기준일 대조 {dict(Counter(p['vs_document']['result'] for p in pairs))}",
              f"- 묶음 A 현행 대조 {dict(Counter(p['vs_current']['result'] for p in pairs))}",
              f"- 연결 조문 전체의 현행 대조 {dict(Counter(r['result'] for r in rows))}",
              f"- 응답 시간(ms, 중앙값/최대): " + ", ".join(
                  f"{k} {int(statistics.median(v))}/{max(v)} (n={len(v)})" for k, v in report["latency_ms"].items() if v),
              f"- 끝내 실패한 요청 {report['errors']}", "", "## 묶음 A 문구가 다른 쌍", ""]
    for p in pairs:
        if {"DIFF_TEXT", "ARTICLE_REPLACED", "ARTICLE_GONE"} & {p["vs_document"]["result"], p["vs_current"]["result"]}:
            lines.append(f"- {p['doc']} · {p['case']} · {p['statute']} {p['unit']} · 문서 기준일 {p['reference_date']}: "
                         f"{p['vs_document']['result']} / 현행 {p['vs_current']['result']} · 확인필요 {p['needs_check']}")
    lines += ["", "## 조문으로 판례 찾기", ""] + [f"- {json.dumps(s, ensure_ascii=False)}" for s in report["search"]]
    return "\n".join(lines) + "\n"


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", default="law-linkage.json")
    parser.add_argument("--summary-out", default="law-linkage.md")
    parser.add_argument("--minutes", type=float, default=20.0, help="전체 상한(분)")
    parser.add_argument("--documents-only", action="store_true", help="네트워크 없이 문서 인용만 모은다")
    args = parser.parse_args(argv)

    documents = collect_documents()
    if args.documents_only:
        print(json.dumps(documents, ensure_ascii=False, indent=1))
        return 0
    adapter = LawGoKrAdapter()
    if not adapter.api_key:
        print("LV_LAW_GO_KR_OC가 없어 실측하지 못함")
        return 2
    deadline = time.monotonic() + args.minutes * 60
    client, laws = Client(adapter.api_key, deadline), Laws(adapter, deadline)

    # 기존에 쓰던 판례 목록 조회로 접속 여부부터 본다. 접속이 안 되면 신규 API의 결과로 읽지 않도록 멈춘다.
    _, reach = client.get("prec", nb=EXTRA_CASES[0])
    if reach != "OK":
        print(f"측정 불가: 이 환경에서 기존 판례 조회도 되지 않음({reach})")
        return 3
    access = {}
    with ThreadPoolExecutor(WORKERS) as pool:
        probes = list(pool.map(lambda item: (item[0], *client.get(item[0], **item[1])), SAMPLES.items()))
    for target, payload, status in probes:
        sample = rows_with(payload, "조번호") or rows_with(payload, "법령적용기준일자")
        access[target] = {"status": status, "total": total_of(payload) if payload else None,
                          "top_keys": list(payload)[:5] if isinstance(payload, dict) else None,
                          "fields": sorted(sample[0]) if sample else [],
                          "sample": {k: str(v)[:80] for k, v in sample[0].items()} if sample else {}}
        access[target]["message"] = client.not_json.get(target, "")
        print(target, status, access[target]["total"], access[target]["message"], flush=True)
    if access["precRltJo"]["status"] != "OK":
        Path(args.out).write_text(json.dumps({"measured_on": today_korea(), "access": access}, ensure_ascii=False, indent=1),
                                  encoding="utf-8")
        print("측정 불가: 기존 판례 조회는 되지만 판례-조문 관계 조회가 되지 않음")
        return 1

    in_documents = {c for d in documents for c in d["cases"]}
    links: Dict[str, List[Dict[str, Any]]] = {}

    def measure_case(number: str) -> Dict[str, Any]:
        record, status = find_case(client, adapter, number)
        entry: Dict[str, Any] = {"case": number, "group": "A" if number in in_documents else "B", "lookup": status}
        if record:
            entry.update(court=record.get("court"), decision_date=record.get("decision_date"))
            rows, row_status = link_rows(client, "precRltJo", "조번호", ID=record["source_id"])
            flagged = [r for r in rows if str(r.get("확인필요여부")).upper() == "Y"]
            entry.update(link_status=row_status, rows=len(rows), needs_check=len(flagged),
                         sources=dict(Counter(str(r.get("적용기준일자출처")) for r in rows)),
                         article_origin=dict(Counter(str(r.get("참조조문출처코드")) for r in rows)))
            links[number] = rows
            if flagged:
                payload, ref_status = client.get("precLsStdYdRefrn", ID=record["source_id"])
                entry["date_candidates"] = ([{k: str(r.get(k))[:120] for k in ("기준일자유형", "법령적용기준일자", "근거키워드", "대표여부")}
                                            for r in rows_with(payload, "법령적용기준일자")][:6] if payload else ref_status)
        print(number, status, entry.get("rows"), flush=True)
        return entry

    with ThreadPoolExecutor(WORKERS) as pool:
        cases = list(pool.map(measure_case, sorted(in_documents | set(EXTRA_CASES))))

    def unit_of(row: Dict[str, Any]) -> str:
        return " ".join(f"{row[k]}{s}" for k, s in (("항번호", ""), ("호번호", "호"), ("목번호", "목")) if row.get(k))

    today, pairs, pair_jobs = today_korea(), [], []
    for d in documents:
        for number in d["cases"]:
            for row in links.get(number, []):
                article = jo_article(row.get("조번호"))
                if not any(_same_law_name(law, row.get("법령명")) and art == article for law, art, _ in d["statutes"]):
                    continue
                pairs.append({"doc": d["doc"], "case": number, "statute": f"{row.get('법령명')} 제{article}조",
                              "unit": unit_of(row), "reference_date": d["reference_date"],
                              "applied_date": legal_date(row.get("법령적용기준일자")),
                              "date_source": row.get("적용기준일자출처"), "needs_check": row.get("확인필요여부"),
                              "origin": row.get("참조조문출처코드")})
                pair_jobs += [(row, d["reference_date"] or today), (row, today)]
    compared = laws.compare_all(pair_jobs)
    for index, pair in enumerate(pairs):
        pair["vs_document"], pair["vs_current"] = compared[2 * index], compared[2 * index + 1]
    print("쌍", len(pairs), flush=True)
    search = measure_search(client, laws, documents, 8)

    unique, seen = [], set()
    for number, rows in links.items():
        for row in rows:
            key = (row.get("법령명"), row.get("법령일련번호"), row.get("시행일자"), row.get("조번호"), unit_of(row))
            if key in seen:
                continue
            seen.add(key)
            unique.append((number, row))
    linked_vs_current = [
        {"case": number, "statute": f"{row.get('법령명')} 제{jo_article(row.get('조번호'))}조", "unit": unit_of(row),
         "needs_check": row.get("확인필요여부"), **{k: v for k, v in result.items() if k not in ("linked_text", "other_text")}}
        for (number, row), result in zip(unique, laws.compare_all([(row, today) for _, row in unique]))]

    # 시제품을 저장소 밖에서 되돌려 볼 수 있게 연결 행을 남긴다(공개 판례·법령 자료, 인증키는 가린다).
    kept = ("법령명", "법령ID", "법령일련번호", "시행일자", "법령적용기준일자", "적용기준일자출처", "확인필요여부", "참조조문출처코드",
            "안내문", "조번호", "조문제목", "항번호", "호번호", "목번호")
    link_table = {number: [{k: str(row.get(k) or "") for k in kept} for row in rows] for number, rows in links.items()}

    report = {"measured_on": today, "commit": os.getenv("GITHUB_SHA", ""), "environment": "GitHub Actions" if os.getenv("CI") else "local",
              "access": access, "cases": cases, "pairs": pairs, "search": search, "linked_vs_current": linked_vs_current,
              "latency_ms": client.latency, "errors": dict(client.errors), "deadline_reached": time.monotonic() > deadline,
              "documents": len(documents), "links": link_table}
    Path(args.out).write_text(json.dumps(mask_oc(report), ensure_ascii=False, indent=1), encoding="utf-8")
    summary = summarize(report)
    Path(args.summary_out).write_text(summary, encoding="utf-8")
    print(summary)
    return 0 if access["precRltJo"]["status"] == "OK" else 1


if __name__ == "__main__":
    raise SystemExit(main())
