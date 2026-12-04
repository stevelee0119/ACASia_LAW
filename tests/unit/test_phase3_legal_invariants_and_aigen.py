"""Phase 3 단위 시험: 방안 4(CIT-META·LAW-NX·OVR 불변식) 및 방안 6(AIGEN 이종 다중 구조 신호 교차 승격)."""
from __future__ import annotations

import asyncio
from datetime import date

from packages.common.enums import CitationType, FindingType, VerificationStatus
from packages.common.schemas import Block, Citation, NormalizedDocument, Page
from packages.legal_engine.citation_format import format_violations
from packages.legal_engine.statute_ranges import check_statute_article_range
from packages.legal_engine.statutory_exclusion import exclusion_clauses
from packages.verification_engine.ai_document_detector import create_ai_detector_findings, detect_ai_document


def _doc(doc_id: str, text: str, metadata: dict | None = None) -> NormalizedDocument:
    return NormalizedDocument(
        document_id=doc_id,
        filename=f"{doc_id}.txt",
        mime_type="text/plain",
        sha256="0" * 64,
        pages=[Page(page_number=1, blocks=[Block(block_id="b1", page=1, block_type="paragraph", text=text)])],
        metadata=metadata or {},
    )


# --- 방안 4: CIT-META, LAW-NX, OVR (양성 3건+ 및 대조군 3건+) ---

def test_phase3_legal_invariants_positives() -> None:
    # 양성 1: 고등법원 + 1심 전용 부호('가합') 및 특허법원 개원(1998) 이전 사건번호
    c1 = Citation(citation_id="C1", type=CitationType.CASE, raw_text="서울고등법원 2022가합12345 판결",
                  court="서울고등법원", case_number="2022가합12345", canonical_case_number="2022가합12345", case_kind="판결")
    v1 = format_violations(c1)
    assert any(v["rule_id"] == "FMT.COURT_CODE_MISMATCH" for v in v1)

    c1b = Citation(citation_id="C1b", type=CitationType.CASE, raw_text="특허법원 1995허100 판결",
                   court="특허법원", case_number="1995허100", canonical_case_number="1995허100", case_kind="판결")
    v1b = format_violations(c1b)
    assert any(v["rule_id"] == "FMT.BEFORE_COURT_ESTABLISHED" for v in v1b)

    # 양성 2: 하급법원 전원합의체, 지급명령('차') 판결 표기, 서면 작성일 이후 선고일
    c2 = Citation(citation_id="C2", type=CitationType.CASE, raw_text="서울중앙지방법원 2021나12345 전원합의체 판결",
                  court="서울중앙지방법원", case_number="2021나12345", canonical_case_number="2021나12345", case_kind="전원합의체 판결")
    assert any(v["rule_id"] == "FMT.EN_BANC_COURT_MISMATCH" for v in format_violations(c2))

    c2b = Citation(citation_id="C2b", type=CitationType.CASE, raw_text="서울중앙지방법원 2022차100 판결",
                   court="서울중앙지방법원", case_number="2022차100", canonical_case_number="2022차100", case_kind="판결")
    assert any(v["rule_id"] == "FMT.TRIAL_KIND_MISMATCH" for v in format_violations(c2b))

    c2c = Citation(citation_id="C2c", type=CitationType.CASE, raw_text="대법원 2024다10000 판결",
                   court="대법원", case_number="2024다10000", canonical_case_number="2024다10000", decision_date="2024-10-01")
    assert any(v["rule_id"] == "FMT.DECIDED_AFTER_DOCUMENT_DATE" for v in format_violations(c2c, filing_date=date(2024, 5, 1)))

    # 양성 3: 확장된 특례법(이자제한법 제25조, 하도급법 제99조) 상한 초과 및 강행규정 적용 배제 주장
    assert check_statute_article_range("이자제한법", "25") is not None
    assert check_statute_article_range("하도급법", "99") is not None
    f_ovr = exclusion_clauses("강행 규정은 당사자 간 형평 원칙에 비추어 적용되지 않는다.")
    assert len(f_ovr) >= 1


def test_phase3_legal_invariants_controls() -> None:
    # 대조군 1: 지방법원 항소부('나') 사건은 적법 (오탐 금지)
    c1 = Citation(citation_id="C1", type=CitationType.CASE, raw_text="서울중앙지방법원 2022나12345 판결",
                  court="서울중앙지방법원", case_number="2022나12345", canonical_case_number="2022나12345", case_kind="판결")
    assert format_violations(c1) == []

    # 대조군 2: 대법원 전원합의체 판결 및 작성일 이전 선고일은 적법
    c2 = Citation(citation_id="C2", type=CitationType.CASE, raw_text="대법원 2022다200000 전원합의체 판결",
                  court="대법원", case_number="2022다200000", canonical_case_number="2022다200000",
                  case_kind="전원합의체 판결", decision_date="2023-03-01")
    assert format_violations(c2, filing_date=date(2024, 5, 1)) == []

    # 대조군 3: 시행령·시행규칙은 법률 상한표에서 제외 유지, 적정 조문 번호 통과
    assert check_statute_article_range("이자제한법 시행령", "25") is None
    assert check_statute_article_range("이자제한법", "2") is None


# --- 방안 6: AIGEN 이종 다중 구조 신호 교차 승격 (양성 3건 + 대조군 3건) ---

def test_phase3_aigen_heterogeneous_corroboration_positives() -> None:
    # 양성 1: 대화형 마무리(G1) + 마크다운 표(G3) 동시 출현 → 비자문 AI_AUTHORSHIP_LIKELY 승격
    txt1 = "계약의 효력은 당사자 의사표시 합치로 발생합니다.\n\n| 구분 | 금액 |\n|---|---|\n| 원금 | 1,000만 원 |\n\n도움이 되셨길 바랍니다. 추가로 궁금한 점이 있으면 말씀해 주세요."
    res1 = asyncio.run(detect_ai_document(_doc("p3-ai1", txt1), []))
    assert res1.verdict == "AI_PARTIAL_GENERATION"
    assert res1.signals["heterogeneous_structural_corroboration"] is True
    f1 = create_ai_detector_findings(_doc("p3-ai1", txt1), res1)
    assert any(f.type == FindingType.AI_AUTHORSHIP_LIKELY and not f.advisory_only for f in f1)

    # 양성 2: 미완성 플레이스홀더 2종(G4) + 대화형 마무리(G1) → 비자문 승격
    txt2 = "[원고 성명 입력]은 [날짜 입력] 피고에게 계약을 통지하였습니다.\n추가로 궁금한 점이 있으면 언제든 질문해 주세요."
    res2 = asyncio.run(detect_ai_document(_doc("p3-ai2", txt2), []))
    assert res2.verdict == "AI_PARTIAL_GENERATION"
    f2 = create_ai_detector_findings(_doc("p3-ai2", txt2), res2)
    assert any(f.type == FindingType.AI_AUTHORSHIP_LIKELY and f.status == VerificationStatus.SUSPICIOUS and not f.advisory_only for f in f2)

    # 양성 3: 확장된 생성기 메타데이터(G2: perplexity/gpt-4o) + 마크다운 표(G3) → 비자문 승격
    from packages.verification_engine.authorship import GENERATOR_METADATA_RE
    txt3 = "청구 내역 정리입니다.\n\n| 항목 | 금액 |\n|---|---|\n| 대금 | 500만 원 |\n\n이상입니다."
    meta_hit = bool(GENERATOR_METADATA_RE.search("gpt-4o legal draft"))
    assert meta_hit is True
    res3 = asyncio.run(detect_ai_document(_doc("p3-ai3", txt3, metadata={"producer": "gpt-4o legal draft"}), [], metadata_indications=meta_hit))
    assert res3.verdict == "AI_PARTIAL_GENERATION"
    assert res3.signals["heterogeneous_structural_corroboration"] is True
    assert "G2_PROVENANCE" in res3.signals["structural_families"]


def test_phase3_aigen_pure_style_and_single_signal_controls() -> None:
    # 대조군 1: 순수 문체 신호만(CLICHE + CHATBOT_SUMMARY) 결합 → 승격 금지
    txt1 = "요약하자면 피고의 책임이 인정됩니다. 결론적으로 원고의 청구는 인용되어야 합니다. 종합하면 이 사건 계약은 유효합니다."
    res1 = asyncio.run(detect_ai_document(_doc("c3-style1", txt1), []))
    assert res1.verdict == "UNCERTAIN"
    assert res1.signals["heterogeneous_structural_corroboration"] is False

    # 대조군 2: 단일 구조 범주(MARKDOWN_TABLE 1개만) + 순수 문체(CLICHE) → 승격 금지
    txt2 = "결론적으로 내역은 아래와 같습니다.\n\n| 항목 | 금액 |\n|---|---|\n| 대금 | 500만 원 |"
    res2 = asyncio.run(detect_ai_document(_doc("c3-single", txt2), []))
    assert res2.verdict == "UNCERTAIN"
    f2 = create_ai_detector_findings(_doc("c3-single", txt2), res2)
    assert not any(f.type == FindingType.AI_AUTHORSHIP_LIKELY and not f.advisory_only for f in f2)

    # 대조군 3: 정상 법률 서면 (잔재 없음) → 승격 없음
    txt3 = "원고는 피고와 2024. 3. 1. 매매계약을 체결하고 대금을 지급하였으므로 인도 청구는 정당합니다."
    res3 = asyncio.run(detect_ai_document(_doc("c3-normal", txt3), []))
    assert res3.verdict != "AI_PARTIAL_GENERATION"
