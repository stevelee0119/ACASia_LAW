"""증거 목록 구역과 줄의 역할 — 구조 개편 계획 2B 개념 1 (TK-287 원인 5).

호증 번호로 시작하는 줄을 목록 줄 / 본문 문장 / 본문 소제목으로 가르는 공용 부품과,
그 역할을 쓰는 '같은 호증 번호가 두 번' 판정을 본다. 글은 모두 지어낸 것이다.
"""
import tempfile
from pathlib import Path

import pytest

from packages.claim_engine.evidence_consistency import check_document
from packages.document_engine import parse_document
from packages.document_facts import exhibit_zone as zone

DUPLICATE = "EVI.EVIDENCE_NUMBER_DUPLICATE"


def _doc(lines):
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "d.txt"
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return parse_document(str(path), document_id="D", filename=path.name, mime_type="text/plain", sha256="0" * 64)


def _duplicates(lines):
    return [f for f in check_document(_doc(lines)) if f.rule_id == DUPLICATE]


@pytest.mark.parametrize("line", [
    "입 증 방 법", "증거목록", "서증 목록", "제출 서증 명세", "소 명 자 료", "증빙서류", "3. 제출 증거 목록",
    "[증거자료]", "【 증 거 목 록 】", "첨부서류 및 입증방법", "입증방법 (추가 제출)", "다. 입증방법", "첨부 서증",
])
def test_list_headings_are_recognised_by_word_combination(line):
    assert zone.is_exhibit_list_heading(line)


@pytest.mark.parametrize("line", [
    "증거", "서증", "증 거 설 명 서", "입증방법에 관하여 본다.", "3. 내부 기준과 입증방법", "가. 입증방법의 신빙성",
    "원고는 증거자료를 제출하였습니다.", "증거 목록에 관한 의견",
])
def test_lines_that_only_contain_the_words_are_not_headings(line):
    assert not zone.is_exhibit_list_heading(line)


def test_roles_separate_items_mentions_and_subheadings():
    lines = [
        "나. 갑 제4호증(임대차계약서) 및 갑 제5호증(영수증)",
        "원고는 이 서증들로 보증금을 건넨 사실을 밝힙니다.",
        "갑 제4호증 임대차계약서에는 보증금 액수가 적혀 있습니다.",
        "갑 제5호증 영수증 2025. 4. 1. 기재에 따르면 잔금이 지급되었습니다.",
        "증빙 일람",
        "- 갑 제4호증 임대차계약서",
        "- 갑 제5호증 영수증",
        "- 갑 제6호증 내용증명 우편",
    ]
    assert zone.exhibit_line_roles(lines) == [
        zone.SUBHEADING, zone.OTHER, zone.MENTION, zone.DATED_MENTION, zone.HEADING, zone.ITEM, zone.ITEM, zone.ITEM]


def test_three_consecutive_list_lines_form_a_zone_without_any_heading():
    lines = ["원고는 아래 서류를 냅니다.", "1. 갑 제1호증 등기사항증명서", "2. 갑 제2호증 임대차계약서", "3. 갑 제3호증 통장 사본"]
    assert zone.exhibit_line_roles(lines)[1:] == [zone.ITEM] * 3
    assert zone.list_zone_start("\n".join(lines)) == len(lines[0]) + 1


def test_heading_glued_to_the_end_of_a_paragraph_opens_the_zone():
    lines = ["원고는 위와 같이 주장합니다. 입 증 방 법", "갑 제1호증 임대차계약서", "갑 제2호증 영수증"]
    assert zone.exhibit_line_roles(lines) == [zone.HEADING_TAIL, zone.ITEM, zone.ITEM]
    assert zone.list_zone_start("\n".join(lines)) == lines[0].index("입")


def test_mention_name_is_the_first_noun_phrase():
    assert zone.mention_name("임대차계약서에는 보증금 액수가 적혀 있습니다.") == "임대차계약서"
    assert zone.mention_name("통장 사본을 보면 입금일이 나옵니다.") == "통장사본"
    assert zone.same_exhibit_name(["계약서", "임대차계약서"])
    assert not zone.same_exhibit_name(["영수증", "임대차계약서"])
    assert not zone.same_exhibit_name(["", "임대차계약서"])


@pytest.mark.parametrize("heading", ["제 출 서 증 명 세", "증빙서류", "증거자료", ""])
def test_body_mentions_are_not_counted_against_the_list(heading):
    """목록 머리글이 낯설거나 없어도, 목록에 실린 번호를 본문이 다시 말한 것은 중복이 아니다."""
    lines = [
        "준 비 서 면",
        "나. 갑 제4호증(임대차계약서) 및 갑 제5호증(영수증)",
        "원고는 이 서증들로 보증금을 건넨 사실을 밝힙니다.",
        "갑 제4호증 임대차계약서에는 보증금 액수가 적혀 있습니다.",
        "갑 제5호증 영수증을 보면 잔금을 치른 날이 나옵니다.",
    ] + ([heading] if heading else []) + [
        "- 갑 제4호증 임대차계약서",
        "- 갑 제5호증 영수증",
    ]
    assert _duplicates(lines) == []


def test_two_narrative_mentions_of_one_exhibit_are_not_a_duplicate():
    lines = ["준 비 서 면", "갑 제4호증 계약서에는 보증금 액수가 적혀 있습니다.", "원고의 주장은 이렇습니다.",
             "갑 제4호증 임대차계약서 제3조를 보면 반환 기한도 정해져 있습니다."]
    assert _duplicates(lines) == []


@pytest.mark.parametrize("heading", ["입 증 방 법", "제출 서증 명세", ""])
def test_a_number_given_to_two_different_exhibits_in_the_list_is_still_found(heading):
    lines = ["준 비 서 면", "원고는 보증금을 건넸습니다(갑 제1호증)."] + ([heading] if heading else []) + [
        "1. 갑 제1호증 임대차계약서", "2. 갑 제2호증 영수증", "3. 갑 제2호증 내용증명 우편"]
    found = _duplicates(lines)
    assert len(found) == 1 and "갑 제2호증" in found[0].title


def test_two_different_exhibits_described_in_prose_under_one_number_are_still_found():
    lines = ["준 비 서 면", "갑 제3호증 견적서는 공사비를 적은 문서입니다.", "원고의 주장은 이렇습니다.",
             "갑 제3호증 준공확인서는 공사가 끝났음을 적은 문서입니다."]
    assert len(_duplicates(lines)) == 1
