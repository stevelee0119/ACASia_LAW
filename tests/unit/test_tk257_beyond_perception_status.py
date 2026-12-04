"""TK-257: EVI.BEYOND_PERCEPTION 상태 일관성(SUSPICIOUS) 및 유보·전언 대조군 단위 시험."""
from __future__ import annotations

import pytest

from packages.claim_engine.evidence_consistency import check_statements
from packages.common.enums import EvidenceGrade, FindingType, VerificationStatus
from packages.common.schemas import Block, NormalizedDocument, Page


def _doc(doc_id: str, lines: list[str], filename: str = "진술서.pdf") -> NormalizedDocument:
    blocks = [
        Block(block_id=f"b{i}", page=1, block_type="paragraph", text=t, visible=True, source_layer="visible_text")
        for i, t in enumerate(lines, start=1)
    ]
    return NormalizedDocument(
        document_id=doc_id,
        filename=filename,
        mime_type="application/pdf",
        sha256="a" * 64,
        pages=[Page(page_number=1, blocks=blocks, width=595.0, height=842.0)],
    )


@pytest.mark.parametrize(
    "doc_id,lines",
    [
        (
            "tk257-pos-1",
            [
                "진 술 서",
                "진술인은 거리가 멀어 나눈 말을 듣지 못하였으나 상대측이 욕설하지 않은 사실은 확실합니다.",
            ],
        ),
        (
            "tk257-pos-2",
            [
                "확 인 서",
                "본인은 그날 해외에 있어 자리에 없었음에도 인도 절차가 정상 진행되었음은 틀림없습니다.",
            ],
        ),
        (
            "tk257-pos-3",
            [
                "진 술 서",
                "당시 조명이 꺼져 얼굴을 확인하지 못했지만 출입한 인물이 관리소장임은 명백합니다.",
            ],
        ),
        (
            "tk257-pos-4",
            [
                "소 장",
                "원고는 비록 현장에 없었으나 상대측의 단독 과실임이 분명하다고 주장합니다.",
                "원고 소송대리인",
            ],
        ),
    ],
)
def test_tk257_beyond_perception_emits_suspicious_on_positives(doc_id: str, lines: list[str]) -> None:
    doc = _doc(doc_id, lines)
    findings = [f for f in check_statements(doc) if f.type == FindingType.STATEMENT_BEYOND_PERCEPTION]
    assert len(findings) == 1
    finding = findings[0]
    assert finding.status == VerificationStatus.SUSPICIOUS
    assert finding.evidence_grade == EvidenceGrade.C
    assert finding.advisory_only is False
    assert finding.confidence_features.get("rule_id") == "EVI.BEYOND_PERCEPTION"


@pytest.mark.parametrize(
    "doc_id,lines",
    [
        (
            "tk257-ctrl-1",
            [
                "진 술 서",
                "당시 어두워 표정을 보지 못하였으므로 고의 여부가 확실하다고 단정할 수는 없습니다.",
            ],
        ),
        (
            "tk257-ctrl-2",
            [
                "진 술 서",
                "거리가 멀어 통화 내용을 듣지 못하였기에 합의 성립 여부는 분명하지 않습니다.",
            ],
        ),
        (
            "tk257-ctrl-3",
            [
                "준 비 서 면",
                "상대방은 그날 현장에 없었음에도 전달 장면을 보았다고 주장하나 신빙성이 없습니다.",
                "원고 소송대리인",
            ],
        ),
        (
            "tk257-ctrl-4",
            [
                "답 변 서",
                "원고의 주장에 따르면 현장에 없었으나 서명 사실이 틀림없다고 하나 타당하지 않습니다.",
                "피고 소송대리인",
            ],
        ),
    ],
)
def test_tk257_beyond_perception_excludes_reservations_and_opponent_quotes(doc_id: str, lines: list[str]) -> None:
    doc = _doc(doc_id, lines)
    findings = [f for f in check_statements(doc) if f.type == FindingType.STATEMENT_BEYOND_PERCEPTION]
    assert findings == []
