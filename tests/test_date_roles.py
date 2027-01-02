"""날짜의 역할 — 구조 개편 2B 개념 3(TK-287 원인 2·3).

괄호 속 날짜는 바로 앞 말을 풀이하고, 전달 낱말이 붙은 날짜는 문서를 보내거나 받은 날이다.
'첫 날짜'를 행위일·작성일로 집어 쓰면 이 둘을 잘못 읽는다.
"""
import pytest

from packages.claim_engine.evidence_consistency import check_exhibits
from packages.claim_engine.fact_triples import extract_fact_triples, verify_fact_triples
from packages.document_engine import parse_document
from packages.document_facts.dates import dated_mentions, delivery_role

BEFORE_EVENT = "EVI.EVIDENCE_TIMELINE_INVERSION.BEFORE_EVENT"
STAGE = "FACT_TRIPLE.STAGE_INVERSION"


def _doc(tmp_path, body: str):
    path = tmp_path / "doc.txt"
    path.write_text("준 비 서 면\n사 건 2026가단300003 보증금반환\n\n" + body + "\n", encoding="utf-8")
    return parse_document(str(path), document_id="D", filename=path.name, mime_type="text/plain", sha256="0" * 64)


def test_mentions_carry_bracket_head_and_role():
    text = "2025. 7. 1. 반환기한(2025. 7. 31.)을 적은 독촉장을 보냈다(2025. 7. 2. 발송, 2025. 7. 4.에 도달)"
    found = dated_mentions(text)
    assert [(m.iso, m.bracketed, m.head, m.role) for m in found] == [
        ("2025-07-01", False, "", ""),
        ("2025-07-31", True, "반환기한", ""),
        ("2025-07-02", True, "보냈다", "발송"),
        ("2025-07-04", True, "보냈다", "도달"),
    ]


def test_bracket_split_by_commas_is_followed():
    found = dated_mentions("거치기간(2025. 7. 1.부터, 늦어도 2025. 7. 9.까지), 2025. 7. 10. 상환")
    assert [m.bracketed for m in found] == [True, True, False]


def test_invalid_calendar_date_has_no_iso():
    assert dated_mentions("2025. 2. 30. 접수")[0].iso is None


@pytest.mark.parametrize("text,role", [
    ("2025. 7. 2. 발송", "발송"), ("2025. 7. 2.자 송달", "송달"), ("2025. 7. 2.에 수령", "수령"),
    ("2025. 7. 2. 작성", ""), ("2025. 7. 2.", ""), ("2025. 7. 2. 체결", ""),
])
def test_delivery_role(text, role):
    assert delivery_role(text, dated_mentions(text)[0].end) == role


def _stage_findings(tmp_path, sentence: str):
    doc = _doc(tmp_path, "2. 경위\n\n" + sentence)
    return [f for f in verify_fact_triples(doc, extract_fact_triples(doc)) if f.rule_id == STAGE]


def test_glossing_bracket_date_is_not_the_action_date(tmp_path):
    """괄호 속 날짜(반환기한)가 발송일이 되면 '도달이 발송보다 앞선다'가 된다."""
    sentence = ("2025. 7. 2. 거치기간(2025. 7. 3.부터 2025. 7. 9.까지), 근거(특약 제4조), 반환기한(2025. 7. 31.)을 "
                "적은 독촉장을 발송하였고, 2025. 7. 4. 이를 수령하였습니다.")
    assert not _stage_findings(tmp_path, sentence)


def test_real_inversion_is_still_found_when_a_gloss_date_is_present(tmp_path):
    sentence = "2025. 7. 8. 반환기한(2025. 7. 1.)을 적은 독촉장을 발송하였고, 2025. 7. 4. 이를 수령하였습니다."
    assert _stage_findings(tmp_path, sentence)


def test_bracket_after_the_predicate_is_the_action_date(tmp_path):
    sentence = "독촉장을 발송하였고(2025. 7. 8.), 2025. 7. 4. 이를 수령하였습니다."
    assert _stage_findings(tmp_path, sentence)


def _before_event(tmp_path, line: str):
    doc = _doc(tmp_path, "신청인은 위 사실을 알렸습니다(소갑 제1호증).\n\n소 명 방 법\n"
                         f"1. 소갑 제1호증 {line}\n2. 소갑 제2호증 임대차 특약서(2024. 12. 1.)")
    return [f for f in check_exhibits(doc) if f.rule_id == BEFORE_EVENT]


@pytest.mark.parametrize("line", [
    "독촉장 및 우편물 배달증명서(2025. 7. 2. 발송, 2025. 7. 4. 수령)",
    "독촉장 및 우편물 배달증명서 2025. 7. 2. 송달, 2025. 7. 4. 수령",
    "수령 확인서(2025. 7. 2.자 발송, 2025. 7. 4.자 도달)",
])
def test_delivery_dates_in_a_list_line_are_not_the_written_date(tmp_path, line):
    assert not _before_event(tmp_path, line)


def test_written_date_before_the_recorded_event_is_still_found(tmp_path):
    assert _before_event(tmp_path, "침수 경위 확인서 2025. 7. 2. 2025. 7. 9. 일어난 침수 사고의 경위")
