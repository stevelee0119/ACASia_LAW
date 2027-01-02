"""규범의 종류 — 공식 원문이 있을 규범과 회사·당사자가 정한 규범을 가른다(구조 개편 2B, TK-287 원인 4)."""
import pytest

from packages.legal_engine.citation_extractor import extract_from_text
from packages.legal_engine.norm_kind import (OWNED_BY_BODY, OWNED_BY_PARTY, generic_rule_name,
                                             official_source_expected, rule_owner, rule_stem)


def _only(text):
    citations = extract_from_text(text)
    assert len(citations) == 1, [c.raw_text for c in citations]
    return citations[0]


@pytest.mark.parametrize("text", [
    "민사집행법 제23조가 이를 정하고 있습니다.",
    "민사집행법 시행령 제4조가 이를 정하고 있습니다.",
    "수질오염물질 배출시설 관리에 관한 규칙 제11조가 이를 정하고 있습니다.",
    "지방공무원 임용령 제7조가 이를 정하고 있습니다.",
    "국가연구개발사업 연구노트 관리지침 제6조가 이를 정하고 있습니다.",
])
def test_statutes_and_public_rules_expect_an_official_source(text):
    assert official_source_expected(_only(text))


@pytest.mark.parametrize("text,owner", [
    ("신청인 회사의 여비지급규정 제9조가 이를 정하고 있습니다.", OWNED_BY_BODY),
    ("채무자 병원의 당직근무운영규칙 제3조가 이를 정하고 있습니다.", OWNED_BY_BODY),
    ("피신청인의 성과급지급관리지침 제5조가 이를 정하고 있습니다.", OWNED_BY_PARTY),
    ("채권자 차량운행관리규정 제12조가 이를 정하고 있습니다.", OWNED_BY_PARTY),
])
def test_rule_with_an_owner_is_not_checked_against_official_sources(text, owner):
    citation = _only(text)
    assert rule_owner(citation) == owner
    assert not official_source_expected(citation)


@pytest.mark.parametrize("text", ["복무규정 제14조가 이를 정하고 있습니다.", "여비규정 제9조가 이를 정하고 있습니다."])
def test_name_found_in_any_organization_is_not_checked(text):
    citation = _only(text)
    assert generic_rule_name(citation.law_name)
    assert not official_source_expected(citation)


def test_short_name_with_a_modifier_before_it_is_a_longer_name():
    """'○○의 심사기준'처럼 앞말이 이어진 이름은 뽑힌 이름만 보고 흔한 이름으로 치지 않는다."""
    citation = _only("과징금 부과처분의 감경지침 제4조가 이를 정하고 있습니다.")
    assert not rule_owner(citation)
    assert official_source_expected(citation)


def test_rule_stem():
    assert rule_stem("「여비지급규정」") == "여비지급"
    assert rule_stem("민사집행법") == "민사집행법"
