#!/usr/bin/env python3
"""TK-259 사전 검증: 같은 문서를 기준 코드와 참고 구현에 실제 네트워크로 통과시켜 견준다.

- `--run DIR`은 그 폴더의 제품 코드로 문서들을 처리해 판정 요약·단계 시간·조문 관계 결과를 JSON으로 남긴다.
- `--compare A B`는 두 결과의 지적·인용 판정이 같은지와 늘어난 시간을 적는다.
문서 문장은 결과에 남기지 않는다(판례번호·법령명·건수만). AI 모델은 부르지 않는다(키 없음).
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"
DOCUMENTS = ["holdout/HO-06.pdf", "legal_verifier_testset/TC-01.pdf", "retired_sealed/sealed_20261008b/SD-03.pdf",
             "retired_sealed/sealed_20261025/SD-02.pdf", "retired_sealed/sealed_20261025/SD-04.pdf"]
# 합성 서면: 해석례 대조 경로와 문구가 다른 판례 조문을 함께 지난다(실재하는 공개 자료 번호만 쓴다).
SYNTHETIC = ("준비서면\n\n원고 주장의 요지\n\n1. 대법원 2013. 12. 18. 선고 2012다89399 전원합의체 판결은 통상임금의 범위를 판시하였다. "
             "근로기준법 제56조에 따른 가산임금은 통상임금을 기준으로 산정한다.\n\n2. 법제처 13-0200 해석례는 저수조의 간격에 관한 것이다. "
             "건축기본법 제3조의 정의 규정을 참고한다.\n\n3. 형법 제20조의 정당행위에 해당하는지는 구체적 사정에 따라 판단한다.\n\n2026. 12. 1.\n")
VOLATILE = re.compile(r"(CIT|F|FND|DOC)_[0-9a-f]{6,}|[0-9a-f]{12,}")


def run(code: Path, out: Path, only: str = "") -> None:
    sys.path.insert(0, str(code))
    from packages.audit_engine import AuditChain
    from packages.common.storage import sha256_file
    from packages.report_engine.exporters import to_payload
    from packages.source_adapters.law_go_kr import mask_oc
    from packages.verification_engine import DocumentInput, ProjectContext, VerificationPipeline
    synthetic = out.with_suffix(".txt")
    synthetic.write_text(SYNTHETIC, encoding="utf-8")
    results, spent = {}, {}
    _timed(spent)
    for path in [*(FIXTURES / d for d in DOCUMENTS if not only or Path(d).name in only.split(",")), synthetic]:
        name = "synthetic" if path == synthetic else str(path.relative_to(FIXTURES))
        mime = "text/plain" if path.suffix == ".txt" else "application/pdf"
        spent.clear()
        started = time.monotonic()
        result = VerificationPipeline(audit=AuditChain()).run("tk259", ProjectContext(project_id="tk259"), [
            DocumentInput(document_id="D", path=str(path), filename=path.name, mime_type=mime, sha256=sha256_file(path))])
        seconds = round(time.monotonic() - started, 1)
        payload = json.loads(json.dumps(to_payload(result), ensure_ascii=False, default=str))
        document = payload["documents"][0]
        engine = document.get("engine_data") or {}
        findings = Counter(f"{f.get('type')}|{f.get('verification_status') or f.get('status')}|{VOLATILE.sub('#', f.get('title') or '')}"
                           for f in document.get("findings") or [])
        verdicts = sorted(f"{(v.get('official_record') or {}).get('case_number') or (v.get('official_record') or {}).get('law_name')}|{v.get('status')}"
                          for v in engine.get("legal_verdicts") or [])
        manifest = json.loads(json.dumps(result.run_manifest, ensure_ascii=False, default=str))
        text = json.dumps(manifest, ensure_ascii=False)
        results[name] = {"seconds": seconds, "findings": findings, "verdicts": verdicts,
                         "stage_seconds": dict(spent),
                         "budget_exhausted": text.count("BUDGET"), "related_status": (engine.get("related_authorities") or {}).get("precedent_status"),
                         "text_search": [p["case_number"] for p in (engine.get("related_authorities") or {}).get("precedents") or []],
                         "precedent_provision": engine.get("precedent_provision"), "linked_authorities": engine.get("linked_authorities"),
                         "lines": engine.get("linkage_lines")}
        print(name, seconds, "초", len(engine.get("linkage_lines") or []), "줄", flush=True)
    synthetic.unlink()
    out.write_text(json.dumps(mask_oc(results), ensure_ascii=False, indent=1), encoding="utf-8")


def _timed(spent):
    """조문 관계 두 단계의 걸린 시간을 잰다. 기준 코드에는 이 모듈이 없다."""
    import importlib
    for module, function in (("precedent_provision", "review_precedent_provisions"), ("linked_authorities", "discover_linked_authorities")):
        try:
            loaded = importlib.import_module(f"packages.legal_engine.{module}")
        except ImportError:
            continue

        def wrapped(*args, _inner=getattr(loaded, function), _name=module, **kwargs):
            started = time.monotonic()
            try:
                return _inner(*args, **kwargs)
            finally:
                spent[_name] = round(time.monotonic() - started, 1)
        setattr(loaded, function, wrapped)


def references(numbers, out: Path) -> None:
    """판례의 공식 참조조문을 남겨 '참조조문에 조문이 있는지' 판별이 맞는지 사람이 확인하게 한다."""
    sys.path.insert(0, str(ROOT))
    from packages.source_adapters.law_go_kr import LawGoKrAdapter
    from packages.source_adapters.transport import source_lookup_session
    adapter, found = LawGoKrAdapter(), {}
    for number in numbers:
        with source_lookup_session(60, max_attempts=3, request_timeout=25):
            listed = adapter.search_case(number)
            record = next((r for r in listed.records or [] if re.sub(r"\s", "", str(r.get("case_number"))) == number), None)
            detail = adapter.fetch_case(record) if record else None
        raw = (detail.records[0].get("raw") or {}) if detail is not None and detail.ok and detail.records else {}
        found[number] = {"참조조문": re.sub(r"<[^>]+>|\s+", " ", str(raw.get("참조조문") or ""))[:700], "조회": bool(raw)}
    out.write_text(json.dumps(found, ensure_ascii=False, indent=1), encoding="utf-8")


def probe_decisions(out: Path) -> None:
    """실재하는 해석례·행정심판례 번호가 기존 확인 경로에서 어떻게 되는지와 공식 응답의 칸 이름을 남긴다."""
    sys.path.insert(0, str(ROOT))
    from packages.source_adapters.law_go_kr import LawGoKrAdapter, mask_oc
    from packages.source_adapters.transport import source_lookup_session
    adapter, report = LawGoKrAdapter(), {}

    def shape(node, depth=0):
        if isinstance(node, dict):
            return {k: shape(v, depth + 1) if depth < 3 else type(v).__name__ for k, v in node.items()}
        if isinstance(node, list):
            return [len(node), shape(node[0], depth + 1) if node else None]
        return str(node)[:60]

    calls = {"해석례 안건번호": ("expc", {"itmno": "130200"}), "해석례 검색어": ("expc", {"query": "저수조"}),
             "행정심판 검색어": ("decc", {"query": "영업정지", "search": 1})}
    first = None
    for name, (target, params) in calls.items():
        with source_lookup_session(60, max_attempts=3, request_timeout=25):
            response, payload = adapter._legal_json("probe", target=target, display=2, page=1, **params)
        report[name] = {"status": str(response.status), "message": response.message, "shape": shape(payload)}
        if target == "decc" and isinstance(payload, dict):
            first = ((payload.get("Decc") or {}).get("decc") or [{}])[0].get("행정심판재결례일련번호")
    if first:
        with source_lookup_session(60, max_attempts=3, request_timeout=25):
            response, payload = adapter._legal_json("probe", detail=True, target="decc", ID=str(first))
        report["행정심판 본문"] = {"status": str(response.status), "message": response.message, "shape": shape(payload)}
    with source_lookup_session(60, max_attempts=3, request_timeout=25):
        response, payload = adapter._legal_json("probe", detail=True, target="expc", ID="314318")
    report["해석례 본문"] = {"status": str(response.status), "message": response.message, "shape": shape(payload)}
    for name, search, number in (("해석례", adapter.search_interpretation, "13-0200"),):
        with source_lookup_session(60, max_attempts=3, request_timeout=25):
            got = search(number)
            detail = adapter.fetch_interpretation(got.records[0]) if got.ok and got.records else None
        report[f"기존 경로 {name}"] = {"status": str(got.status), "message": got.message, "records": len(got.records or []),
                                   "detail": None if detail is None else [str(detail.status), detail.message, detail.complete]}
    out.write_text(json.dumps(mask_oc(report), ensure_ascii=False, indent=1), encoding="utf-8")


def compare(a: Path, b: Path) -> int:
    base, new = (json.loads(p.read_text(encoding="utf-8")) for p in (a, b))
    changed = 0
    for name in base:
        same = base[name]["findings"] == new[name]["findings"] and base[name]["verdicts"] == new[name]["verdicts"]
        changed += not same
        print(f"{name}: 지적·판정 {'같음' if same else '다름'} / {base[name]['seconds']} → {new[name]['seconds']}초")
        for key in ("findings", "verdicts"):
            if base[name][key] != new[name][key]:
                print("  ", key, "기준에만", Counter(base[name][key]) - Counter(new[name][key]), "새로", Counter(new[name][key]) - Counter(base[name][key]))
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--run", type=Path)
    parser.add_argument("--compare", type=Path, nargs=2)
    parser.add_argument("--references")
    parser.add_argument("--documents", default="", help="쉼표로 구분한 파일 이름. 비우면 전부")
    parser.add_argument("--probe-decisions", action="store_true")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    if args.run:
        run(args.run.resolve(), args.out, args.documents)
    if args.references:
        references(args.references.split(","), args.out)
    if args.probe_decisions:
        probe_decisions(args.out)
    if args.compare:
        raise SystemExit(compare(*args.compare))
