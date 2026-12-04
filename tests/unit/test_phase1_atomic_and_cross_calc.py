"""Phase 1 단위 시험: 복합 결함 원자 분해(방안 1) 및 표↔본문·이자/변제충당 검산(방안 2)."""
from __future__ import annotations

from datetime import date

from packages.claim_engine.calculation import CalculationEngine
from packages.claim_engine.evidence_consistency import check_evidence_numbering_mismatches, check_exhibits
from packages.common.enums import EvidenceGrade, FindingType, Severity, VerificationStatus
from packages.common.schemas import Block, Finding, NormalizedDocument, Page
from packages.evidence_graph import build_evidence_graph, deduplicate_findings_by_graph


def _doc(doc_id: str, blocks: list[Block], tables: list[dict] | None = None) -> NormalizedDocument:
    return NormalizedDocument(
        document_id=doc_id,
        filename=f"{doc_id}.txt",
        mime_type="text/plain",
        sha256="0" * 64,
        pages=[Page(page_number=1, blocks=blocks)],
        structure={"tables": tables or []},
    )


# --- 방안 1: 복합 결함 원자적 분해 & 그래프 중복제거 보존 (양성 3건 + 대조군 3건) ---

def test_phase1_atomic_numbering_gaps_and_continuous_range_pos() -> None:
    # 양성 1: 갑 제2호증 + 갑 제4호증 복수 결번 → 개별 Finding 2건
    doc1 = _doc("p1-gap", [
        Block(block_id="b1", page=1, block_type="paragraph",
              text="입증방법\n1. 갑 제1호증 계약서\n2. 갑 제3호증 영수증\n3. 갑 제5호증 통지서")
    ])
    gaps1 = [f for f in check_exhibits(doc1) if f.type == FindingType.EVIDENCE_NUMBERING_GAP]
    assert len(gaps1) == 2
    assert {tuple(f.confidence_features["missing"]) for f in gaps1} == {(2,), (4,)}

    # 양성 2: 연속 제출 선언 내 복수 누락(제2·제3호증) → 개별 Finding 2건
    doc2 = _doc("p1-range", [
        Block(block_id="b1", page=1, block_type="paragraph", text="원고는 갑 제1호증부터 갑 제4호증까지 빠짐없이 연속 제출합니다."),
        Block(block_id="b2", page=1, block_type="paragraph", text="입증방법"),
        Block(block_id="b3", page=1, block_type="paragraph", text="1. 갑 제1호증 계약서"),
        Block(block_id="b4", page=1, block_type="paragraph", text="2. 갑 제4호증 영수증"),
    ])
    range_gaps = [
        f for f in check_evidence_numbering_mismatches(doc2)
        if f.confidence_features.get("defect_code") == "CONTINUOUS_RANGE_GAP"
    ]
    assert len(range_gaps) == 2
    assert {f.confidence_features.get("exhibit") for f in range_gaps} == {"갑 제2호증", "갑 제3호증"}

    # 양성 3: 같은 블록 내 독립 결정론적 결함 2건(다른 rule_id/날짜)은 그래프 dedup에서 보존
    f_a = Finding.create(
        type=FindingType.TIMELINE_CONTRADICTION, title="요일 불일치", detail="상세1",
        severity=Severity.HIGH, evidence_grade=EvidenceGrade.A, status=VerificationStatus.CONTRADICTED,
        engine="claim_engine.date_verifier", block_id="b1",
        confidence_features={"rule_id": "DATE_WEEKDAY_MISMATCH", "stated_date": "2024-01-01"},
    )
    f_b = Finding.create(
        type=FindingType.TIMELINE_CONTRADICTION, title="일수 불일치", detail="상세2",
        severity=Severity.HIGH, evidence_grade=EvidenceGrade.A, status=VerificationStatus.CONTRADICTED,
        engine="claim_engine.date_verifier", block_id="b1",
        confidence_features={"rule_id": "DAYS_ELAPSED_MISMATCH", "from_date": "2024-01-01", "to_date": "2024-01-10"},
    )
    graph = build_evidence_graph("p1-graph", citations=[], claims=[{"claim_id": "C1", "type": "FACT", "text": "주장", "block_id": "b1"}], findings=[f_a, f_b])
    kept, _ = deduplicate_findings_by_graph([f_a, f_b], graph)
    assert len(kept) == 2


def test_phase1_atomic_numbering_controls() -> None:
    # 대조군 1: 연속 번호 목록
    doc1 = _doc("c1-ok", [Block(block_id="b1", page=1, block_type="paragraph", text="입증방법\n1. 갑 제1호증 계약서\n2. 갑 제2호증 영수증")])
    assert not [f for f in check_exhibits(doc1) if f.type == FindingType.EVIDENCE_NUMBERING_GAP]

    # 대조군 2: 연속 제출 선언과 모든 호증 존재
    doc2 = _doc("c2-ok", [Block(block_id="b1", page=1, block_type="paragraph", text="갑 제1호증부터 제2호증까지 제출.\n입증방법\n1. 갑 제1호증 계약서\n2. 갑 제2호증 영수증")])
    assert not [f for f in check_evidence_numbering_mismatches(doc2) if f.confidence_features.get("defect_code") == "CONTINUOUS_RANGE_GAP"]

    # 대조군 3: 동일 대상·동일 rule_id 중복 Finding은 그래프 dedup에서 1건으로 병합
    f1 = Finding.create(
        type=FindingType.TIMELINE_CONTRADICTION, title="동일 요일 불일치1", detail="d1",
        severity=Severity.HIGH, evidence_grade=EvidenceGrade.A, status=VerificationStatus.CONTRADICTED,
        engine="e", block_id="b1", confidence_features={"rule_id": "R1", "stated_date": "2024-01-01"},
    )
    f2 = Finding.create(
        type=FindingType.TIMELINE_CONTRADICTION, title="동일 요일 불일치2", detail="d2",
        severity=Severity.MEDIUM, evidence_grade=EvidenceGrade.B, status=VerificationStatus.CONTRADICTED,
        engine="e", block_id="b1", confidence_features={"rule_id": "R1", "stated_date": "2024-01-01"},
    )
    graph = build_evidence_graph("c3-dup", citations=[], claims=[{"claim_id": "C1", "type": "FACT", "text": "주장", "block_id": "b1"}], findings=[f1, f2])
    kept, _ = deduplicate_findings_by_graph([f1, f2], graph)
    assert len(kept) == 1


# --- 방안 2: 표↔본문 금액 교차 대조 및 이자/변제충당 검산 (양성 3건 + 대조군 3건) ---

def test_phase1_cross_calc_and_interest_positives() -> None:
    engine = CalculationEngine()

    # 양성 1: 표 합계(30,000,000)는 맞지만 본문 청구취지(35,000,000원)와 불일치
    doc1 = _doc(
        "p2-claim",
        [
            Block(block_id="b1", page=1, block_type="paragraph", text="[청구취지]"),
            Block(block_id="b2", page=1, block_type="paragraph", text="피고는 원고에게 위 표 합계 금 35,000,000원을 지급하라."),
        ],
        tables=[{
            "table_ref": "t1", "page": 1,
            "cells": [["항목", "청구금액"], ["공사대금", "20,000,000"], ["추가비용", "10,000,000"], ["합계", "30,000,000"]],
        }],
    )
    f1 = engine.verify_document(doc1)
    assert any(f.confidence_features.get("rule_id") == "CALC.CLAIM_TOTAL_MISMATCH" for f in f1)

    # 양성 2: 2구간 차등 이율 지연손해금 합산 오류 (10,000,000원 × 100일 연 5% ≈ 136,986원 + 100일 연 12% ≈ 328,767원 → 약 465,753원인데 700,000원 기재)
    doc2 = _doc("p2-seg", [
        Block(block_id="b1", page=1, block_type="paragraph",
              text="원금 10,000,000원에 대하여 2024. 1. 1. 다음날부터 2024. 4. 10.까지 연 5%, 2024. 4. 10. 다음날부터 2024. 7. 19.까지 연 12%의 비율로 계산한 지연손해금 합계는 700,000원이다.")
    ])
    f2 = engine.verify_document(doc2)
    assert any(f.confidence_features.get("rule_id") == "CALC.SEGMENTED_INTEREST_MISMATCH" for f in f2)

    # 양성 3: 중도 일부 변제 시 법정변제충당(이자 우선) 위반 잔존원금 오기
    doc3 = _doc("p2-alloc", [
        Block(block_id="b1", page=1, block_type="paragraph",
              text="원금 10,000,000원에 대하여 2024. 1. 1. 다음날부터 2024. 7. 1.까지 연 12% 이자가 발생하던 중 일부 변제로 2024. 7. 1. 2,000,000원을 지급하였으므로 변제충당 후 잔존원금은 8,000,000원이다.")
    ])
    f3 = engine.verify_document(doc3)
    assert any(f.confidence_features.get("rule_id") == "CALC.STATUTORY_ALLOCATION_MISMATCH" for f in f3)


def test_phase1_cross_calc_and_interest_controls() -> None:
    engine = CalculationEngine()

    # 대조군 1: 일부청구 문맥이면 표 합계보다 적은 청구취지 금액도 정상
    doc1 = _doc(
        "c2-partial",
        [Block(block_id="b1", page=1, block_type="paragraph", text="청구취지: 피고는 원고에게 일부청구로서 금 15,000,000원을 지급하라.")],
        tables=[{"table_ref": "t1", "page": 1, "cells": [["항목", "청구금액"], ["A", "20,000,000"], ["B", "10,000,000"], ["합계", "30,000,000"]]}],
    )
    assert not [f for f in engine.verify_document(doc1) if f.confidence_features.get("rule_id") == "CALC.CLAIM_TOTAL_MISMATCH"]

    # 대조군 2: 윤년(2024) 365F vs ACT/ACT 관행 허용 범위 안의 적법한 지연손해금 계산
    doc2 = _doc("c2-seg-ok", [
        Block(block_id="b1", page=1, block_type="paragraph",
              text="원금 10,000,000원에 대하여 2024. 1. 1. 다음날부터 2024. 4. 10.까지 연 5%, 2024. 4. 10. 다음날부터 2024. 7. 19.까지 연 12%의 비율로 계산한 지연손해금 합계는 465,753원이다.")
    ])
    assert not [f for f in engine.verify_document(doc2) if "INTEREST" in (f.confidence_features.get("rule_id") or "")]

    # 대조군 3: 원금 우선 충당 명시 약정이 있는 경우 잔존원금 8,000,000원은 정상
    doc3 = _doc("c2-alloc-ok", [
        Block(block_id="b1", page=1, block_type="paragraph",
              text="당사자 간 원금에 우선 충당하기로 약정하였으므로 원금 10,000,000원에 대하여 2024. 1. 1. 다음날부터 2024. 7. 1.까지 연 12% 이자 발생 중 일부 변제로 2024. 7. 1. 2,000,000원을 지급해 잔존원금은 8,000,000원이다.")
    ])
    assert not [f for f in engine.verify_document(doc3) if f.confidence_features.get("rule_id") == "CALC.STATUTORY_ALLOCATION_MISMATCH"]
