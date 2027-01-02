"""문서 간 지적의 신원 (구조 개편 2B 개념 6, TK-288 원인 1).

같은 자리의 같은 어긋남은 한 건으로 줄이고, 내용이 다른 지적은 자리·값 칸이 비어 있어도 버리지 않는다.
"""
from __future__ import annotations

from packages.common.enums import EvidenceGrade, FindingType, Severity, VerificationStatus
from packages.common.finding_identity import project_finding_identity
from packages.common.schemas import Block, Finding, NormalizedDocument, Page


def _finding(rule_id="XDOC.VALUE", title="문서 간 기재 차이", detail="가 vs 나", document_id="D1", features=None,
             kind=FindingType.CROSS_DOCUMENT_CONTRADICTION):
    return Finding.create(type=kind, status=VerificationStatus.SUSPICIOUS, severity=Severity.MEDIUM,
                          evidence_grade=EvidenceGrade.C, title=title, detail=detail, confidence=0.5,
                          confidence_features=features or {}, document_id=document_id, engine="test", rule_id=rule_id)


PLACES = [{"document_id": "D1", "block_id": "b1", "span": [0, 10]}, {"document_id": "D2", "block_id": "b4", "span": [5, 9]}]


def test_same_places_and_same_difference_are_one_finding_whatever_the_rule():
    first = _finding("CLAIM.DATE", "주장 날짜 상충", features={"sources": PLACES, "differences": {"date": ["a", "b"]}})
    second = _finding("EVENT.DATE", "사건 날짜 상충", features={"sources": list(reversed(PLACES)),
                                                           "differences": {"date": ["a", "b"]}})
    assert project_finding_identity(first) == project_finding_identity(second)


def test_different_difference_at_the_same_places_stays():
    first = _finding(features={"sources": PLACES, "differences": {"date": ["a", "b"]}})
    second = _finding(features={"sources": PLACES, "differences": {"amount": ["1", "2"]}})
    assert project_finding_identity(first) != project_finding_identity(second)


def test_findings_without_places_are_not_all_the_same():
    """옛 열쇠는 자리·값 칸이 없는 지적을 모두 같은 것으로 보아 첫 한 건만 남겼다."""
    copy = _finding("EVI.CROSS_DOC_COPY", "진술 문서에 다른 서면과 같은 문장", kind=FindingType.CROSS_DOC_COPY,
                    features={"other_document_id": "D2"})
    value = _finding("XDOC.UNATTRIBUTED_VALUE_DIFFERENCE", "'판정일' 상이")
    clause = _finding("ICIT.CLAUSE_NOT_FOUND", "계약서에 없는 조항: 제9조", kind=FindingType.INTERNAL_CITATION_ERROR)
    other_clause = _finding("ICIT.CLAUSE_NOT_FOUND", "계약서에 없는 조항: 제12조",
                            kind=FindingType.INTERNAL_CITATION_ERROR)
    keys = {project_finding_identity(f) for f in (copy, value, clause, other_clause)}
    assert len(keys) == 4


def test_target_document_and_other_document_are_part_of_the_identity():
    base = _finding("EVI.COPY_FACT_CONFIRMATION", features={"other_document_id": "D3", "sources": [{"document_id": "D1"}]})
    other_target = _finding("EVI.COPY_FACT_CONFIRMATION", document_id="D2",
                            features={"other_document_id": "D3", "sources": [{"document_id": "D2"}]})
    other_source = _finding("EVI.COPY_FACT_CONFIRMATION", features={"other_document_id": "D4",
                                                                    "sources": [{"document_id": "D1"}]})
    assert len({project_finding_identity(f) for f in (base, other_target, other_source)}) == 3


def test_places_without_a_difference_do_not_merge_different_findings():
    """자리만 밝히고 값을 밝히지 않은 지적 둘(같은 두 문서의 서로 다른 어긋남)은 둘 다 남는다."""
    first = _finding("FACT_TRIPLE.CROSS_DOC_CONFLICT", "통지 단계가 다르다",
                     features={"sources": [{"document_id": "D1"}, {"document_id": "D2"}]})
    second = _finding("FACT_TRIPLE.CROSS_DOC_CONFLICT", "검수 단계가 다르다",
                      features={"sources": [{"document_id": "D1"}, {"document_id": "D2"}]})
    assert project_finding_identity(first) != project_finding_identity(second)


def test_the_very_same_finding_is_one():
    first = _finding(features={"other_document_id": "D2"})
    second = _finding(features={"other_document_id": "D2"})
    assert first.finding_id != second.finding_id
    assert project_finding_identity(first) == project_finding_identity(second)


def test_pipeline_keeps_project_findings_of_different_statements(tmp_path, monkeypatch):
    """진술서 두 통이 저마다 소장의 문장을 옮겼으면 대필 의심 두 건이 모두 남는다(옛 열쇠는 첫 한 건만 남겼다)."""
    from packages.pii_engine import PseudonymStore
    from packages.verification_engine import pipeline as pipeline_module
    from packages.verification_engine.pipeline import DocumentInput, ProjectContext, VerificationPipeline

    shared = ("2023년 5월 10일 피고 회사 공장에서 기계 정비 작업을 수행하던 도중 안전장치가 제대로 작동하지 않아 "
              "작업자의 오른손이 롤러에 끼이는 중대한 사고가 발생하였습니다.")

    def make(document_id, text):
        block = Block(block_id="b1", text=text, page=1, visible=True, source_layer="visible_text",
                      block_type="paragraph")
        return NormalizedDocument(document_id=document_id, filename=f"{document_id}.pdf", mime_type="application/pdf",
                                  sha256="0" * 64, pages=[Page(page_number=1, blocks=[block], width=595.0, height=842.0)])

    docs = {"d_comp": make("d_comp", f"소  장\n원고 홍길동\n\n{shared}"),
            "d_one": make("d_one", f"진 술 서\n성명: 김○○\n\n{shared}"),
            "d_two": make("d_two", f"진 술 서\n성명: 박○○\n\n{shared}")}
    monkeypatch.setattr(pipeline_module, "parse_document", lambda path, **kw: docs[kw["document_id"]])
    monkeypatch.setattr(pipeline_module, "PseudonymStore",
                        lambda project_id, **kw: PseudonymStore(project_id, root=tmp_path))
    result = VerificationPipeline().run(
        "run-two-statements", ProjectContext("proj-two-statements"),
        [DocumentInput(name, f"{name}.pdf", f"{name}.pdf") for name in docs])
    owners = sorted(f.document_id for f in result.project_findings if f.rule_id == "EVI.CROSS_DOC_COPY")
    assert owners == ["d_one", "d_two"]
