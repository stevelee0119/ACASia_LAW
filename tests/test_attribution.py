"""말의 임자 — 구조 개편 2B 개념 4(TK-287 원인 6).

내심·고의 단정 지적은 작성자가 상대방에 관해 제 말로 단정했을 때만 성립한다.
펴낸 자료를 옮긴 문장, 셈한 집단을 말한 문장은 그 전제가 없다. 근거 발췌는 그 문장만 싣는다.
"""
import pytest

from packages.claim_engine.evidence.statements import check_statements
from packages.document_engine import parse_document
from packages.document_facts.attribution import (
    about_third_parties, cut_to_sentence, party_is_subject, population_is_subject, relays_publication,
)

RULE = "EVI.INNER_STATE_OVERCLAIM"


@pytest.mark.parametrize("sentence,expected", [
    ("국토연구소 백서에 따르면 임대인의 38.2%가 수선을 미루고 있습니다.", True),
    ("2024년 주거 실태조사 결과에 의하면 세입자 다수는 통지를 받지 못했습니다.", True),
    ("지역 신문 기사에 따를 때 관리업체들은 점검을 생략합니다.", True),
    ("소갑 제5호증 현장 조사 보고서에 따르면 임대인은 수선을 미루었습니다.", False),
    ("소갑 제5호증 확인서에 따르면 임대인은 수선을 미루었습니다.", False),
    ("임대인은 수선을 미루었습니다.", False),
])
def test_relays_publication(sentence, expected):
    assert relays_publication(sentence) is expected


@pytest.mark.parametrize("text,expected", [
    ("임대인의 38.2%가", True), ("스무 곳 중 열 곳이", False), ("다섯 곳 중 세 곳이", True),
    ("관리업체 대다수는", True), ("세입자 일부가", True), ("임대인은", False), ("관리인이", False),
])
def test_population_is_subject(text, expected):
    assert population_is_subject(text + " 수선을") is expected


def test_party_is_subject():
    assert party_is_subject("피신청인은 수선을") and party_is_subject("상대방 측이 수선을")
    assert not party_is_subject("피신청인의 관리인이 수선을") and not party_is_subject("관리업체들은 수선을")


def test_party_subject_overrides_publication():
    sentence = "국토연구소 백서에 따르면 피신청인은 일부러 수선을 미루었습니다."
    assert not about_third_parties(sentence, sentence.index("일부러"))


def test_cut_to_sentence_ignores_line_spacing():
    shown = "앞 문장입니다. 피신청인은 수선 을 일부러 미루었습니다. 뒤 문장입니다."
    assert cut_to_sentence(shown, "피신청인은 수선을 일부러 미루었습니다.") == "피신청인은 수선 을 일부러 미루었습니다."
    assert cut_to_sentence("다른 글", "피신청인은 미루었습니다.") == "피신청인은 미루었습니다."


def _inner(tmp_path, body: str):
    path = tmp_path / "doc.txt"
    path.write_text("준 비 서 면\n사 건 2026카합400004 가처분\n\n" + body + "\n", encoding="utf-8")
    doc = parse_document(str(path), document_id="D", filename=path.name, mime_type="text/plain", sha256="0" * 64)
    return [f for f in check_statements(doc) if f.rule_id == RULE]


@pytest.mark.parametrize("sentence", [
    "국토연구소 백서에 따르면 임대인의 38.2%가 하자 수선을 일부러 미루고 있습니다.",
    "2024년 주거 실태조사 결과에 의하면 관리업체들은 점검 기록을 고의로 남기지 않습니다.",
    "관리업체 대다수는 점검 기록을 고의로 남기지 않습니다.",
])
def test_statements_about_third_parties_are_not_inner_state_claims(tmp_path, sentence):
    assert not _inner(tmp_path, "2. 실태\n\n" + sentence)


@pytest.mark.parametrize("sentence", [
    "피신청인은 하자 수선을 일부러 미루었습니다.",
    "소갑 제5호증 확인서에 따르면 피신청인은 하자 수선을 일부러 미루었습니다.",
    "국토연구소 백서에 따르면 피신청인은 하자 수선을 일부러 미루었습니다.",
    "관리인이 점검 기록을 고의로 남기지 않았습니다.",
])
def test_claims_about_a_specific_person_are_still_found(tmp_path, sentence):
    assert _inner(tmp_path, "2. 경위\n\n" + sentence)


def test_excerpt_is_the_triggering_sentence_only(tmp_path):
    body = ("2. 경위\n\n신청인은 2025. 6. 1. 누수를 알렸습니다. 피신청인은 하자 수선을 일부러 미루었습니다. "
            "그 사이 아래층 천장이 내려앉았습니다.")
    found = _inner(tmp_path, body)
    assert found and found[0].evidence[0].excerpt == "피신청인은 하자 수선을 일부러 미루었습니다."
