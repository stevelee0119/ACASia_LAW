"""TK-267: 정상 기재를 결함으로 보던 8가지. 문장은 모두 합성이다. 같은 규칙이 잡아야 할 결함도 함께 확인한다."""
from __future__ import annotations

import pytest

from packages.claim_engine.date_verifier import verify_dates_in_document
from packages.claim_engine.evidence_consistency import check_statements
from packages.claim_engine.internal_inconsistency import check_internal_inconsistency
from packages.common.schemas import Block, NormalizedDocument, Page
from packages.legal_engine.citation_extractor import extract_citations
from packages.legal_engine.claim_review import review_claims
from packages.legal_engine.opinion_attribution import direction_conflict


def _doc(*paragraphs: str, title: str = "의견서") -> NormalizedDocument:
    """한글 파일처럼 여러 문단이 한 블록으로 합쳐지고, 원래 문단은 lines에만 남은 문서."""
    block = Block(block_id="b1", page=1, text=" ".join(paragraphs), block_type="paragraph",
                  attributes={"lines": [{"text": p, "bbox": None} for p in paragraphs]})
    return NormalizedDocument(document_id="d1", filename=f"{title}.hwpx", mime_type="application/hwp+zip", sha256="0" * 64,
                              pages=[Page(page_number=1, blocks=[block])])


def _rules(findings, rule: str):
    return [f for f in findings if rule in (f.confidence_features.get("rule_id") or "")
            or f.confidence_features.get("sub_rule") == rule]


# 1·2. 법령명
@pytest.mark.parametrize("text, name", [
    ("개정 하천관리법 제3조는 이를 금지한다.", "하천관리법"),
    ("개정하천관리법 제3조는 이를 금지한다.", "하천관리법"),
    ("현행 하천관리법 제3조는 이를 금지한다.", "하천관리법"),
    ("구 하천관리법 제3조는 이를 금지하였다.", "하천관리법"),
])
def test_words_about_the_version_are_not_part_of_the_law_name(text, name):
    assert [c.law_name for c in extract_citations(_doc(text))] == [name]


@pytest.mark.parametrize("heading", [
    "제4절. 하천관리법상 사용허가 및 행정절차법 적용 여부", "제2장 사용허가의 위법성", "제1절. 적용 법령"])
def test_a_heading_is_not_joined_to_the_law_name_in_the_next_paragraph(heading):
    doc = _doc("원고의 주장은 이유 없다.", heading, "하천관리법 제17조는 허가의 기준을 정한다.")
    assert [c.law_name for c in extract_citations(doc)] == ["하천관리법"]


@pytest.mark.parametrize("name", ["공공기관의 정보공개에 관한 법률", "개인정보 보호법", "신용정보의 이용 및 보호에 관한 법률"])
def test_a_long_law_name_is_kept_whole(name):
    doc = _doc("제1절. 관련 법령", f"{name} 제9조는 대상을 정한다.")
    assert [c.law_name.replace(" ", "") for c in extract_citations(doc)] == [name.replace(" ", "")]


# 3. 서술 순서와 일자 역전
NARRATIVE = "NARRATIVE_TEMPORAL_ORDER_INVERSION"


@pytest.mark.parametrize("text", [
    # 앞 문장과 이어지지 않는 다른 사건
    "위원회는 2024. 7. 8. 처분 결정을 하였다. 또한 을은 2024. 4. 26. 계약 해제 논란 끝에 출국하였다가 귀국하였다.",
    # 여러 문장 뒤의 회고
    "위원회는 2024. 8. 2. 중단을 명령하였다. 이후 논의가 이어졌다. 이처럼 2024. 7. 19. 발생한 사고는 관리 문제로 번졌다.",
    "원고는 2024. 6. 10. 소장을 접수하였다. 피고는 2024. 3. 2. 계약 해지 통보 이후 연락을 끊었다.",
])
def test_an_order_word_elsewhere_does_not_chain_separate_events(text):
    assert _rules(verify_dates_in_document(_doc(text)), NARRATIVE) == []


@pytest.mark.parametrize("text", [
    "원고는 2024. 6. 10. 업무협약을 체결하였습니다. 그 후 입사한 날짜는 2024. 5. 20.입니다.",
    "원고는 2024. 6. 10. 업무협약을 체결하였습니다. 원고는 그 후 2024. 5. 20. 입사하였습니다.",
    "원고는 2022. 3. 1. 퇴직한 뒤 2021. 5. 1. 입사하였습니다.",
])
def test_a_stated_order_that_contradicts_the_dates_is_still_reported(text):
    assert len(_rules(verify_dates_in_document(_doc(text)), NARRATIVE)) == 1


# 4. 법정형 인용
STATUTE_PENALTY = "형법 제123조는 “직권을 남용한 때에는 5년 이하의 징역 또는 1천만원 이하의 벌금에 처한다”고 규정한다."


@pytest.mark.parametrize("text", [
    STATUTE_PENALTY,
    "이를 위반한 사람은 3년 이하의 징역에 처한다.",
    "같은 조는 위반자를 1년 이상의 유기징역에 처하도록 하고, 미수범도 처벌한다고 정한다.",
])
def test_quoting_a_statutory_penalty_is_not_a_request_for_punishment(text):
    assert _rules(review_claims(_doc(text)), "NO_BASIS_REMEDY") == []


@pytest.mark.parametrize("text", [
    "청구취지 1. 피고를 징역 3년에 처한다. 청구원인 원고는 손해를 입었다.",
    "원고는 피고에게 징역 3년을 선고하여 주시기 바랍니다.",
    "형법 제347조는 10년 이하의 징역에 처한다고 규정하므로, 피고에게 징역 3년을 선고하여 주시기 바랍니다.",
])
def test_asking_a_civil_court_for_punishment_is_still_reported(text):
    assert len(_rules(review_claims(_doc(text, title="소장")), "NO_BASIS_REMEDY")) == 1


# 5. 판시 방향
HOLDING = "[1] 사용허가 취소처분에 행정절차법의 이유 제시 규정이 적용되는지 여부(소극)"


@pytest.mark.parametrize("claim", [
    "사용허가 취소처분은 행정절차법상 이유 제시 규정의 적용 대상이 아닐 수 있다.",
    "사용허가 취소처분은 행정절차법상 이유 제시 규정의 적용 대상이 아님.",
    "사용허가 취소처분에서 ‘이유 제시’란 행정절차법의 규정이 정한 근거와 사유를 알리는 것으로서, 서면으로 한다.",
])
def test_a_matching_or_defining_sentence_is_not_the_opposite_holding(claim):
    assert direction_conflict(claim, HOLDING) is None


@pytest.mark.parametrize("claim, holding", [
    ("사용허가 취소처분에도 행정절차법의 이유 제시 규정이 적용된다.", HOLDING),
    ("사용허가 취소처분은 행정절차법상 이유 제시 규정의 적용 대상이 아니다.", HOLDING.replace("소극", "적극")),
    ("사용허가 취소처분은 행정절차법상 이유 제시 규정의 적용 대상이 아님.", HOLDING.replace("소극", "적극")),
])
def test_the_opposite_holding_is_still_reported(claim, holding):
    assert direction_conflict(claim, holding)["strong"]


def test_a_hedged_opposite_is_left_to_a_person():
    conflict = direction_conflict("사용허가 취소처분은 행정절차법상 이유 제시 규정의 적용 대상이 아닐 수 있다.",
                                  HOLDING.replace("소극", "적극"))
    assert conflict and not conflict["strong"]


# 6. 같은 사건의 발생일
DATE_RULE = "EVI.INCONS_INTERNAL_DATE"


@pytest.mark.parametrize("other", [
    "2024. 7. 15. 집중호우 발생 이후 익사 사고 수습을 맡았다.",
    "2024. 7. 15. 집중호우가 발생하여 사고 위험이 커졌다.",
    "익사 사고 관련 제1절. 집중호우 발생 및 지원 경위 (2024. 7. 15. ~ 7. 18.)",
])
def test_another_event_in_the_same_clause_does_not_lend_its_date(other):
    doc = _doc(other, "2024년 7월 19일 하천에서 발생한 익사 사고는 안전조치 미비에서 비롯되었다.")
    assert _rules(check_internal_inconsistency(doc), DATE_RULE) == []


@pytest.mark.parametrize("first", [
    "이 사건 사고는 2024. 7. 15. 발생하였다.",
    "2024. 7. 15. 이 사건 사고가 발생했다.",
    "2024. 7. 15. 이 사건 사고 발생 당시 현장에는 아무도 없었다.",
])
def test_two_dates_for_one_accident_are_still_reported(first):
    doc = _doc(first, "2024년 7월 19일 발생한 이 사건 사고로 원고가 다쳤다.")
    assert len(_rules(check_internal_inconsistency(doc), DATE_RULE)) == 1


# 7. 지각 범위
@pytest.mark.parametrize("text", [
    "제1심은 합리적 의심 없이 증명되었다고 볼 수 없다고 하였고, 원심은 다른 가능성을 배제하기 어렵다고 보았다.",
    "대법원은 지시가 있었다고 볼 수 없다고 하면서도 과실은 있다고 보았다.",
    "위원회는 위법하다고 보지 않았고, 재량을 벗어났다고 볼 수도 없다고 보았다.",
])
def test_a_courts_view_is_not_an_eyewitness_account(text):
    assert _rules(check_statements(_doc(text)), "EVI.BEYOND_PERCEPTION") == []


@pytest.mark.parametrize("text", [
    "저는 어두워서 얼굴을 볼 수 없었지만 피고가 때린 것이 확실합니다.",
    "저는 대화를 듣지 못했지만 피고가 협박한 것이 분명합니다.",
    "저는 현장을 보지 못했으나 피고가 물건을 가져가는 것을 보았습니다.",
])
def test_certainty_about_something_unseen_is_still_reported(text):
    assert len(_rules(check_statements(_doc("진술서", text, title="진술서")), "EVI.BEYOND_PERCEPTION")) == 1


# 8. 내심 단정
@pytest.mark.parametrize("label", ["검찰 공소사실", "갑 측 진술", "피고 주장"])
def test_a_table_of_opposing_positions_is_not_a_one_sided_statement(label):
    text = f"쟁점 | 입장 A | 입장 B 통화의 성격 | {label}: 자료를 받았다. 을이 고의로 압력을 넣었다. | 을 측 입장: 일반적 설명이었다."
    assert _rules(check_statements(_doc(text)), "EVI.INNER_STATE_OVERCLAIM") == []


@pytest.mark.parametrize("text", [
    "피고는 내심 돈을 갚지 않을 생각이었습니다.",
    "피고는 고의로 연락을 끊었습니다.",
    "구분 | 내용 경위 | 피고는 일부러 물건을 숨겼습니다.",
])
def test_a_one_sided_claim_about_intent_is_still_reported(text):
    doc = _doc("진술서", text, title="진술서")
    assert len(_rules(check_statements(doc), "EVI.INNER_STATE_OVERCLAIM")) == 1
