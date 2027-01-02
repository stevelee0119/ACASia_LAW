"""묶음에 두루 나오는 글과 진술서 대필 의심 한 건 (구조 개편 2B 개념 6, TK-288 원인 2).

같은 문장이 묶음의 여러 목소리(진술·확인 문서 / 대리인 서면 / 그 밖의 문서 저마다)에 두루 있으면
특정한 두 문서 사이의 복사 흔적이 아니다. 진술서 한 통의 대필 의심은 한 건이고 상대 문서는 근거로 나열한다.
"""
from __future__ import annotations

from packages.claim_engine.evidence.copies import cross_document_copies
from packages.common.enums import EvidenceGrade, FindingType
from packages.common.schemas import Block, NormalizedDocument, Page
from packages.document_facts.bundle import COMMON_VOICES, common_to_bundle, voices_holding

SHARED = ("당시 저는 현장에서 약 3미터 떨어진 곳에서 자재를 운반하고 있었는데 굉음과 함께 비명 소리가 들려 "
          "즉시 현장으로 달려갔습니다.")
SECOND = "사고 직후 현장 책임자는 안전 난간이 설치되지 않았다는 점을 인정하고 오후 작업을 전면 중단시켰습니다."
REWORDED = ("당시 저도 현장에는 약 3미터쯤 떨어진 곳까지 자재만 운반하고 있었으며 굉음이 함께 비명 소리도 들려서 "
            "즉시 현장에 달려갔다.")
SECOND_REWORDED = "사고 직후에 현장 책임자가 안전 난간은 설치되지 않았다는 점도 인정하며 오후 작업까지 전면 중단시켰다."
HEADS = {
    "진술서": "진 술 서\n성명: 최○○\n\n저는 2021년 3월부터 위 현장에서 자재 운반 업무를 맡아 일해 온 사람입니다.\n\n",
    "진술서2": "진 술 서\n성명: 윤○○\n\n저는 위 현장 인근 식당을 운영하며 작업자들을 매일 보아 온 사람입니다.\n\n",
    "소장": "소  장\n원고 홍길동\n\n원고는 피고에게 치료비와 일실수입 상당의 손해배상을 청구합니다.\n\n",
    "준비서면": "준 비 서 면\n원고 대리인\n\n피고의 과실상계 주장은 아래와 같은 이유로 받아들일 수 없습니다.\n\n",
    "회의록": "회 의 록\n일시: 2026. 3. 2.\n\n참석자들은 다음 분기 자재 발주 일정을 다시 잡기로 하였습니다.\n\n",
    "업무연락": "업 무 연 락\n수신: 현장소장\n\n각 공정 담당자는 금주 작업 인원 현황을 금요일까지 회신하여 주시기 바랍니다.\n\n",
    "점검일지": "현장 점검 일지\n작성: 관리팀\n\n오전 점검에서는 비계 하부 고정 상태와 통로 조명을 확인하였습니다.\n\n",
}


def _doc(kind: str, *sentences: str) -> NormalizedDocument:
    block = Block(block_id="b1", text=HEADS[kind] + "\n\n".join(sentences), page=1, visible=True,
                  source_layer="visible_text", block_type="paragraph")
    return NormalizedDocument(document_id=kind, filename=f"{kind}.pdf", mime_type="application/pdf", sha256="0" * 64,
                              pages=[Page(page_number=1, blocks=[block], width=595.0, height=842.0)])


def _statement_findings(*docs: NormalizedDocument):
    return [f for f in cross_document_copies(list(docs)) if f.rule_id == "EVI.CROSS_DOC_COPY"]


# --- 목소리 세기 ----------------------------------------------------------------------------

def test_voices_count_sides_not_documents():
    side = {"진술서": "진술", "진술서2": "진술", "소장": "대리인", "준비서면": "대리인"}.get
    voice = lambda document_id: side(document_id) or document_id  # noqa: E731
    assert voices_holding(["진술서", "진술서2", "소장", "준비서면"], voice) == 2
    assert voices_holding(["진술서", "소장", "회의록"], voice) == 3
    assert not common_to_bundle(["진술서", "소장", "회의록"], voice)
    assert common_to_bundle(["진술서", "소장", "회의록", "업무연락"], voice)
    assert COMMON_VOICES == 4


# --- 묶음에 두루 나오는 글은 복사로 보지 않는다 ------------------------------------------------

def test_sentence_in_statement_and_pleading_is_a_copy():
    found = _statement_findings(_doc("진술서", SHARED), _doc("소장", SHARED))
    assert len(found) == 1
    assert found[0].evidence_grade == EvidenceGrade.B
    assert found[0].type == FindingType.CROSS_DOC_COPY
    assert found[0].confidence_features["other_document_id"] == "소장"
    assert "other_document_ids" not in found[0].confidence_features


def test_sentence_spread_over_four_voices_is_not_a_copy():
    """진술서·소장과 그 밖의 문서 둘에 모두 있는 문장: 양식 글·공통 안내문이다."""
    docs = [_doc("진술서", SHARED), _doc("소장", SHARED), _doc("회의록", SHARED), _doc("업무연락", SHARED)]
    assert _statement_findings(*docs) == []


def test_sentence_in_three_other_documents_is_not_a_copy():
    docs = [_doc("진술서", SHARED), _doc("회의록", SHARED), _doc("업무연락", SHARED), _doc("점검일지", SHARED)]
    assert _statement_findings(*docs) == []


def test_one_underlying_document_keeps_the_copy():
    """진술 쪽·대리인 쪽·바탕 문서 하나(셋)까지는 옮겨 쓴 관계가 성립한다."""
    found = _statement_findings(_doc("진술서", SHARED), _doc("소장", SHARED), _doc("회의록", SHARED))
    assert len(found) == 1
    assert found[0].confidence_features["other_document_ids"] == ["소장", "회의록"]


def test_filings_of_the_same_side_count_once():
    """소장과 준비서면이 같은 문장을 쓰는 것은 흔하다. 그것으로 진술서의 복사가 가려지지 않는다."""
    docs = [_doc("진술서", SHARED), _doc("소장", SHARED), _doc("준비서면", SHARED), _doc("회의록", SHARED)]
    found = _statement_findings(*docs)
    assert len(found) == 1
    assert found[0].confidence_features["other_document_ids"] == ["소장", "준비서면", "회의록"]


def test_statements_written_alike_are_each_reported():
    """대리인이 진술서 두 통을 같은 문장으로 써 준 경우: 진술서마다 한 건."""
    found = _statement_findings(_doc("진술서", SHARED), _doc("진술서2", SHARED), _doc("소장", SHARED))
    assert sorted(f.document_id for f in found) == ["진술서", "진술서2"]


def test_common_text_is_dropped_but_the_pair_sentence_stays():
    """공통 글과 그 둘만의 문장이 함께 있으면 그 둘만의 문장으로 한 건."""
    docs = [_doc("진술서", SHARED, SECOND), _doc("소장", SHARED, SECOND),
            _doc("회의록", SHARED), _doc("업무연락", SHARED)]
    found = _statement_findings(*docs)
    assert len(found) == 1
    features = found[0].confidence_features
    assert features["other_document_id"] == "소장"
    assert [pair["statement"] for pair in features["pairs"]] == [SECOND]
    assert "1건" in found[0].title


def test_reworded_common_text_is_dropped_too():
    """어미·조사만 바꿔 여러 문서에 두루 실린 글도 공통 글이다."""
    docs = [_doc("진술서", SHARED, SECOND), _doc("소장", REWORDED, SECOND_REWORDED),
            _doc("회의록", REWORDED, SECOND_REWORDED), _doc("업무연락", REWORDED, SECOND_REWORDED)]
    assert _statement_findings(*docs) == []


def test_reworded_pair_is_still_a_copy():
    found = _statement_findings(_doc("진술서", SHARED, SECOND), _doc("소장", REWORDED, SECOND_REWORDED))
    assert len(found) == 1
    assert len(found[0].confidence_features["pairs"]) == 2


# --- 진술서 한 통에 한 건 ---------------------------------------------------------------------

def test_one_finding_per_statement_lists_every_other_document():
    found = _statement_findings(_doc("진술서", SHARED, SECOND), _doc("소장", SHARED, SECOND), _doc("준비서면", SHARED))
    assert len(found) == 1
    finding = found[0]
    assert "소장.pdf" in finding.title and "준비서면.pdf" in finding.title
    assert "2건" in finding.title  # 다른 서면 2건 · 같은 문장 2건
    features = finding.confidence_features
    assert features["other_document_id"] == "소장"
    assert features["other_document_ids"] == ["소장", "준비서면"]
    assert {pair["other_document_id"] for pair in features["pairs"]} == {"소장", "준비서면"}
    assert "sources" not in features and "differences" not in features
