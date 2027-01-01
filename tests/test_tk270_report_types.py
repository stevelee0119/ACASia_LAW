"""TK-270 보고서: 확인하지 못한 항목을 유형별로 묶고, 적용성 표기·검토자 기록 절을 싣지 않는다(합성 자료)."""
from __future__ import annotations

import io
from datetime import datetime
from types import SimpleNamespace

import pytest

from packages.common.display_text import readable
from packages.report_engine import build_report_docx, build_report_pdf, to_xlsx

NOTFOUND = "공식 목록에서 일치하는 기록을 찾지 못했다"
CHANGED = {"status": "CHANGED", "then_text": "① 당시 조문 내용", "now_text": "① 현행 조문 내용",
           "then_effective_from": "2020-01-01", "now_effective_from": "2024-01-01"}
ITEMS = [
    {"kind": "citation", "type": "CASE", "raw_text": "대법원 2099다11111", "status": "UNVERIFIED", "reason": NOTFOUND},
    {"kind": "citation", "type": "CASE", "raw_text": "대법원 2099다11111", "status": "UNVERIFIED", "reason": NOTFOUND},
    {"kind": "citation", "type": "CASE", "raw_text": "대법원 2099다22222", "status": "UNVERIFIED", "reason": NOTFOUND + "(2)"},
    {"kind": "citation", "type": "CASE", "raw_text": "대법원 2099다33333", "status": "UNVERIFIED", "reason": "분류하지 못한 사유"},
    {"kind": "applicability", "type": "STATUTE", "raw_text": "합성법 제3조", "status": "VERIFIED", "scope": "PARTIAL",
     "applicability": "APPLICABILITY_UNREVIEWED", "verification_label": "VERIFIED_PROVISION",
     "reason": "공식 원문과 일치 확인 — 사건 적용성은 사람이 검토", "revision": CHANGED},
]
SNAPSHOT = {"workflow": [{"finding_id": "f1", "title": "검토한 항목", "workflow_state": "COMPLETED", "decision": "AGREED",
                          "updated_by": "검토자갑", "note": "내부메모"}],
            "matrix": {"issues": [{"id": "i1", "title": "쟁점제목하나"}],
                       "claims": [{"claim": {"claim_id": "c1", "text": "주장문장하나"}, "review_status": "PARTIAL",
                                   "assessment": {"position": "DENIED"}}]}}


def _view(detail):
    doc = SimpleNamespace(
        document_id="d1", filename="합성.pdf", normalized=SimpleNamespace(sha256="0", parser_name="p", pages=[]), quarantined=False,
        rag_indexable=True, warnings=[], authorship={}, ai_detector_result={}, ai_hallucination_table=[], argument_validity_summary="",
        masked_preview={}, citations=[], claims=[], entities=[], events=[], engine_data={}, source_records=[], pages=[], findings=[],
        review_items=[], unverified_items=ITEMS)
    return SimpleNamespace(
        run_id="r", project_id="p", state="PARTIAL_COMPLETED", verification_key="k", started_at=datetime(2026, 1, 1),
        finished_at=datetime(2026, 1, 1), scores={}, timeline=[], unavailable_sources=[], unverified_items=ITEMS, errors=[],
        input_snapshot={}, model_executions=[], run_manifest={}, source_objects={}, documents=[doc], project_findings=[],
        all_findings=[], review_snapshot=SNAPSHOT, report_metadata={"detail_level": detail, "label": "초안"})


def _docx(view):
    from docx import Document
    doc = Document(io.BytesIO(build_report_docx(view, project={"name": "합성"}, manifest={})))
    return "\n".join([p.text for p in doc.paragraphs] + [c.text for t in doc.tables for r in t.rows for c in r.cells])


def _pdf(view):
    from pypdf import PdfReader
    return "\n".join(p.extract_text() for p in PdfReader(io.BytesIO(build_report_pdf(view, project={"name": "합성"}, manifest={}))).pages)


@pytest.mark.parametrize("detail", ["SUMMARY", "FULL"])
@pytest.mark.parametrize("render", [_docx, _pdf])
def test_body_groups_by_type_and_has_no_reviewer_sections(render, detail):
    text = render(_view(detail))
    # 전체본 뒤에 붙는 기술 기록(실행 당시 자료 그대로)은 본문이 아니다.
    body = text.split("전체 기술 기록")[0] if render is _pdf else text
    flat = body.replace("\n", "").replace(" ", "")
    assert "공개DB조회범위에없음3건" in flat
    assert "대법원2099다11111(2곳)" in flat and "대법원2099다22222" in flat
    assert "사건이후내용이바뀐조문" in flat and "①당시조문내용" in flat and "①현행조문내용" in flat
    assert "분류하지못한사유" in flat  # 유형을 정하지 못한 항목은 요약본에서도 사유를 잃지 않는다
    if detail == "FULL" and render is _docx:
        return
    for gone in ("적용성", "사람의 검토", "검토자갑", "내부메모", "쟁점제목하나", "주장문장하나", "담당자"):
        assert gone.replace(" ", "") not in flat, gone


def test_xlsx_lists_types_and_drops_reviewer_sheets():
    from openpyxl import load_workbook
    book = load_workbook(io.BytesIO(to_xlsx(_view("SUMMARY"))))
    assert not {"검토기록", "쟁점증거표", "쟁점"} & set(book.sheetnames)
    rows = [[c.value for c in r] for r in book["미검증항목"].iter_rows()]
    assert rows[0][0] == "유형" and len(rows) == 5
    assert {r[0] for r in rows[1:]} == {"공개 DB 조회 범위에 없음", "그 밖의 사유"}


@pytest.mark.parametrize("old, shown", [
    ("공식 원문 일치 (사건 적용성 직접 검토 필요)", "공식 원문 일치"),
    ("공식DB 확인 완료 (판례 실재 및 원문 일치 — 사건 적용성은 직접 검토 필요)", "공식DB 확인 완료 (판례 실재 및 원문 일치)"),
    ("공식 DB 확인 완료(사건 적용성 직접 검토 필요) 판례 2건", "공식 DB 확인 완료 판례 2건"),
    ("공식 원문과 일치 확인 — 사건 적용성은 사람이 검토", "공식 원문과 일치 확인"),
    # 판례와 사실관계가 다르다는 판정에 붙는 말은 그 항목에 필요한 안내이므로 지우지 않는다.
    ("적용 차이 (사실관계 상이 / 전문가 검토 필요)", "적용 차이 (사실관계 상이 / 전문가 검토 필요)"),
])
def test_applicability_wording_of_old_and_new_results_is_not_shown(old, shown):
    assert readable(old) == shown and readable(shown) == shown


def test_confirmed_case_reason_keeps_only_what_was_confirmed():
    """확인된 판례에 붙던 상투 문장(다른 사건의 계약 특약 예시)은 옛 결과에서도 보이지 않는다."""
    reason = ("대법원 공식 판례 DB에서 대법원 2099다1의 판결 요지 및 원문 일치가 확인되었습니다. "
              "다만, 본 판례의 법리가 당해 사건의 계약 조건(예: 감액 청구 배제 특약의 유효성, 위약벌 인정 여부 등) 및 "
              "구체적 사실관계에 타당하게 적용되는지(사건 적용성)는 AI 작성 여부 판단과 별개로 검토자가 직접 검토해야 합니다.")
    assert readable(reason) == "대법원 공식 판례 DB에서 대법원 2099다1의 판결 요지 및 원문 일치가 확인되었습니다."


@pytest.mark.parametrize("detail", ["SUMMARY", "FULL"])
def test_pdf_does_not_repeat_the_same_applicability_line_on_every_citation(detail):
    """모든 인용에 똑같이 붙는 '사건 적용 가능성' 줄은 싣지 않는다. 그 인용을 따로 살핀 결과가 있으면 싣는다."""
    from packages.legal_engine.components import citation_components
    levels = {"existence": "VERIFIED", "metadata": "VERIFIED", "content": "VERIFIED"}

    def body(applicability):
        view = _view(detail)
        view.documents[0].citations = [{"citation_id": "c1", "type": "CASE", "raw_text": "대법원 2099다11111 판결", "page": 1}]
        view.documents[0].engine_data = {"legal_verdicts": [{
            "citation_id": "c1", "status": "VERIFIED", "levels": {**levels, "applicability": applicability},
            "components": citation_components("CASE", {**levels, "applicability": applicability})}]}
        return _pdf(view).split("전체 기술 기록")[0].replace("\n", "").replace(" ", "")

    for constant in ("REVIEW_NEEDED", "APPLICABILITY_UNREVIEWED"):
        assert "사건적용가능성" not in body(constant)
    assert "사건적용가능성" in body("CONTRADICTED") or detail == "SUMMARY"
