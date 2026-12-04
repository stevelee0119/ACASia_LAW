"""Phase 2 단위 시험: 방안 3(관형절·지시어·EVI-LOGIC·EVI-OVR), 방안 5(OCR 문맥 정규화), TK-256(원용 반박 귀속)."""
from __future__ import annotations

from types import SimpleNamespace

from packages.claim_engine.date_verifier import verify_dates_in_document
from packages.claim_engine.evidence_consistency import check_evidence_overreach, check_reasoning_structure
from packages.claim_engine.fact_triples import extract_fact_triples, verify_fact_triples
from packages.common.enums import CitationType, EvidenceGrade, FindingType, Severity, VerificationStatus
from packages.common.schemas import Block, Citation, NormalizedDocument, Page
from packages.document_engine.ocr import normalize_ocr_legal_tokens
from packages.legal_engine.argument_validity_verifier import verify_argument_validity
from packages.legal_engine.citation_extractor import extract_citations
from packages.legal_engine.provision_form import provision_form_findings


def _doc(doc_id: str, blocks: list[Block], ocr_pages: list[int] | None = None) -> NormalizedDocument:
    return NormalizedDocument(
        document_id=doc_id,
        filename=f"{doc_id}.txt",
        mime_type="text/plain",
        sha256="0" * 64,
        pages=[Page(page_number=1, blocks=blocks)],
        structure={"ocr_pages": ocr_pages or []},
    )


# --- 방안 3: 관형절/지시어 역전, EVI-LOGIC, EVI-OVR (양성 3건 + 대조군 3건) ---

def test_phase2_adnominal_anaphora_evi_logic_ovr_positives() -> None:
    # 양성 1: 피동 관형절('체결된') + '에 기하여' 인과 역전
    doc1 = _doc("p2-adnom", [
        Block(block_id="b1", page=1, block_type="paragraph",
              text="원고는 2024. 5. 10. 체결된 매매계약(이하 '이 사건 계약')에 기하여 2024. 5. 1. 대금을 청구하였다.")
    ])
    assert any(f.type == FindingType.TIMELINE_CONTRADICTION for f in verify_dates_in_document(doc1))

    # 양성 2: 일반 서면 내 감각 차단 지각 불능 (무음 CCTV 대화 직접 청취)
    doc2 = _doc("p2-logic", [
        Block(block_id="b1", page=1, block_type="paragraph",
              text="소리가 전혀 없는 무음 CCTV 영상만을 확인하였으나 당시 대화 내용을 직접 들었다.")
    ])
    assert any(f.type == FindingType.STATEMENT_BEYOND_PERCEPTION for f in check_reasoning_structure(doc2))

    # 양성 3: 내부 품의서/지출결의서만으로 계좌이체 완료 단정 (EVI-OVR)
    doc3 = _doc("p2-ovr", [
        Block(block_id="b1", page=1, block_type="paragraph",
              text="내부 지출 결의서만으로 피고에게 계좌 이체 완료가 입증된다.")
    ])
    assert any(f.type == FindingType.EVIDENCE_PURPOSE_MISMATCH for f in check_evidence_overreach(doc3))


def test_phase2_adnominal_evi_logic_ovr_controls() -> None:
    # 대조군 1: 정상 시간 순서 계약 체결 → 대금 청구
    doc1 = _doc("c2-date-ok", [
        Block(block_id="b1", page=1, block_type="paragraph",
              text="원고는 2024. 5. 1. 체결된 매매계약에 기하여 2024. 5. 10. 대금을 청구하였다.")
    ])
    assert not [f for f in verify_dates_in_document(doc1) if f.type == FindingType.TIMELINE_CONTRADICTION]

    # 대조군 2: 무음 CCTV에서 시각적 동작만 확인한 경우 정상
    doc2 = _doc("c2-logic-ok", [
        Block(block_id="b1", page=1, block_type="paragraph",
              text="소리가 없는 CCTV 영상을 통하여 차량이 주차장을 빠져나가는 장면을 확인하였다.")
    ])
    assert not [f for f in check_reasoning_structure(doc2) if f.type == FindingType.STATEMENT_BEYOND_PERCEPTION]

    # 대조군 3: 반박/부정 문맥에서는 내부 품의서 과장 오탐 없음
    doc3 = _doc("c2-ovr-ok", [
        Block(block_id="b1", page=1, block_type="paragraph",
              text="내부 지출 결의서만으로는 계좌 이체 완료가 입증되지 않는다.")
    ])
    assert not [f for f in check_evidence_overreach(doc3) if f.type == FindingType.EVIDENCE_PURPOSE_MISMATCH]


# --- 방안 5: OCR 레이어 한정 문맥 글리프 정규화 (양성 3건 + 대조군 3건) ---

def test_phase2_ocr_token_normalization_positives() -> None:
    # 양성 1: OCR 조문 제0조 오인식('제O조')이 원문 Block.text 보존 상태에서 provision_form에서 검출
    raw_art = "민법 제O조에 따라 효력이 발생한다."
    doc1 = _doc("p2-ocr-art", [Block(block_id="b1", page=1, block_type="paragraph", text=raw_art, source_layer="ocr_layer")])
    assert doc1.pages[0].blocks[0].text == raw_art
    assert any(f.type == FindingType.LAW_CITATION_ERROR for f in provision_form_findings(doc1))

    # 양성 2: OCR 사건번호('2O23다l2345') 복원 추출
    doc2 = _doc("p2-ocr-case", [
        Block(block_id="b1", page=1, block_type="paragraph", text="대법원 2O23다l2345 판결에 의하면", source_layer="ocr_layer")
    ])
    cits = extract_citations(doc2)
    assert any("2023다12345" in (c.case_number or c.raw_text) for c in cits)

    # 양성 3: OCR 날짜 요일 불일치('2O24. l. l. 화요일' — 실제 월요일) 복원 후 검출
    doc3 = _doc("p2-ocr-date", [
        Block(block_id="b1", page=1, block_type="paragraph", text="2O24. l. l. 화요일에 작성되었다.", source_layer="ocr_layer")
    ])
    assert doc3.pages[0].blocks[0].text.startswith("2O24.")
    assert any(f.type == FindingType.TIMELINE_CONTRADICTION for f in verify_dates_in_document(doc3))


def test_phase2_ocr_token_normalization_controls() -> None:
    # 대조군 1: 일반 영문 식별자·단어(ISO9001, Section l)는 치환하지 않음
    norm, changes = normalize_ocr_legal_tokens("ISO9001 기준 및 Section l. 항목")
    assert norm == "ISO9001 기준 및 Section l. 항목"
    assert changes == []

    # 대조군 2: visible_text 블록의 '제O조'는 OCR 치환 대상이 아님
    doc2 = _doc("c2-visible", [Block(block_id="b1", page=1, block_type="paragraph", text="민법 제O조는 오타이다.", source_layer="visible_text")])
    assert not provision_form_findings(doc2)

    # 대조군 3: 길이 불변(1:1 치환) 확인
    src = "대법원 2O23다l2345 판결 및 민법 제l03조, 2O24. 5. 1O."
    norm3, _ = normalize_ocr_legal_tokens(src)
    assert len(norm3) == len(src)


# --- TK-256: 원용 반박 문맥 LEGAL_ARGUMENT_INVALID HIGH B 억제 (양성 3건 + 대조군 3건) ---

def _run_arg_validity(ctx: str, sem_status: str = "CONTRADICTED", quoted: str = "", status: str = "VERIFIED", case_no: str = "2020다12345"):
    import asyncio
    doc = _doc("tk256", [Block(block_id="b1", page=1, block_type="paragraph", text=ctx)])
    cit = Citation(
        citation_id="C1", type=CitationType.CASE, raw_text=f"대법원 {case_no} 판결",
        case_number=case_no, canonical_case_number=case_no,
        quoted_text=quoted or None, context=ctx, document_id="tk256", page=1, span=(0, len(ctx)),
    )
    verdict = {
        "citation_id": "C1", "status": status,
        "levels": {"level1": "VERIFIED" if status != "NOT_FOUND" else "NOT_FOUND", "level3": "MODIFIED" if quoted else ""},
        "review": {"quote_diff_status": "MODIFIED_QUOTE"} if quoted else {},
        "official_record": {"full_text": "원문"} if status != "NOT_FOUND" else None,
        "findings": [],
    }
    sem = [{"citation_id": "C1", "status": sem_status, "source_quotes_validated": True, "reason": "차이"}] if sem_status else []
    return asyncio.run(verify_argument_validity(doc, [cit], [verdict], [], semantic_reviews=sem))


def test_tk256_opponent_rebuttal_downgraded_positives() -> None:
    # 양성 1: 상대방이 판례를 원용하여 주장하나 취지가 다르다고 반박(직접 인용문 없음) → HIGH B 금지
    r1 = _run_arg_validity("피고는 대법원 2020다12345 판결을 원용하여 책임이 없다고 주장하나, 이는 사안을 오해한 것이다.")
    assert not any(f.type == FindingType.LEGAL_ARGUMENT_INVALID and f.severity == Severity.HIGH and not f.advisory_only for f in r1.findings)
    assert all(f.evidence_grade != EvidenceGrade.B for f in r1.findings if f.type == FindingType.LEGAL_ARGUMENT_INVALID)

    # 양성 2: 상대방 전언 인용문 불일치(MODIFIED_QUOTE) + 반박 → HIGH/MEDIUM B 금지
    r2 = _run_arg_validity("피고는 대법원 2020다12345 판결을 들어 \"면책된다\"고 주장하나 이유 없다.", quoted="면책된다")
    assert all(f.advisory_only and f.evidence_grade == EvidenceGrade.C for f in r2.findings if f.type == FindingType.LEGAL_ARGUMENT_INVALID)

    # 양성 3: 상대방이 성립 불가 사건번호를 인용했다고 반박 → HIGH B 금지
    r3 = _run_arg_validity("원고는 대법원 2099다99999 판결을 원용하나 그러한 판례는 타당하지 않다.", sem_status="", status="NOT_FOUND", case_no="2099다99999")
    assert all(f.advisory_only and f.evidence_grade == EvidenceGrade.C for f in r3.findings if f.type == FindingType.LEGAL_ARGUMENT_INVALID)


def test_tk256_own_argument_preserved_controls() -> None:
    # 대조군 1: 자기 주장(반박·상대방 귀속 아님)의 semantic CONTRADICTED → 기존 B등급 유지
    r1 = _run_arg_validity("대법원 2020다12345 판결에 따르면 원고의 청구는 당연히 인용되어야 한다.")
    assert any(f.type == FindingType.LEGAL_ARGUMENT_INVALID and f.evidence_grade == EvidenceGrade.B for f in r1.findings)

    # 대조군 2: 자기 주장의 성립 불가 사건번호 → HIGH B 유지
    r2 = _run_arg_validity("대법원 2099다99999 판결에 의하여 청구는 정당하다.", sem_status="", status="NOT_FOUND", case_no="2099다99999")
    assert any(f.type == FindingType.LEGAL_ARGUMENT_INVALID and f.severity == Severity.HIGH and f.evidence_grade == EvidenceGrade.B for f in r2.findings)

    # 대조군 3: 상대방 인용을 자기 논거로 채택·회피('원용하더라도', '가정하더라도')하는 경우 기존대로 비자문 유지
    r3 = _run_arg_validity("원고는 대법원 2099다99999 판결을 원용하더라도 피고의 주장은 이유 없다.", sem_status="", status="NOT_FOUND", case_no="2099다99999")
    assert any(f.type == FindingType.LEGAL_ARGUMENT_INVALID and not f.advisory_only for f in r3.findings)
