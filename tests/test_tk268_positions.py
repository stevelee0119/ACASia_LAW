"""TK-268: 양측이 말하는 사실이 다르면 그 사실 줄 아래에 함께 둔다. 법리 주장은 두지 않는다(사용자 지시 2027-01-01). 자료는 모두 합성이다."""
from __future__ import annotations

import pytest

from packages.claim_engine.contradiction import build_timeline
from packages.claim_engine.extractor import extract_events
from packages.claim_engine.positions import read_disputes
from packages.common.schemas import Block, NormalizedDocument, Page

CHRONICLE = [["일시", "내용"],
             ["2025. 3. 4. 10:00", "박한솔 과장이 이도윤 팀장에게 전화하여 납품 중단을 통지함"],
             ["2025. 3. 4. 15:00", "창고에서 자재 반출"],
             ["2025. 3. 9. 11:00", "박한솔 과장이 김가람 대리와 통화함"]]


def _block(index, part):
    table = isinstance(part, list)
    return Block(block_id=f"b{index}", page=1, block_type="table" if table else "paragraph", attributes={"cells": part} if table else {},
                 text="\n".join(" | ".join(row) for row in part) if table else part)


def _rows(*parts):
    blocks = [_block(i, p) for i, p in enumerate(parts)]
    doc = NormalizedDocument(document_id="d1", sha256="0" * 64, filename="합성.docx", mime_type="text/plain",
                             pages=[Page(page_number=1, blocks=blocks)])
    return build_timeline(extract_events(doc, project_id="p"), read_disputes(doc))


def _said(row):
    return [(p["party"], p["text"]) for d in row["disputes"] for p in d["positions"]]


def _facts(row):
    return [(p["party"], p["summary"]) for d in row["disputes"] for p in d["positions"]]


def _only(rows, time):
    hit = [r for r in rows if r["formatted_time"] == time]
    assert len(hit) == 1
    others = [r for r in rows if r is not hit[0] and r["disputes"]]
    assert not others, "다른 사실에 입장이 붙었다"
    return hit[0]


def test_a_comparison_table_puts_both_sides_under_the_fact():
    rows = _rows(CHRONICLE, [
        ["쟁점", "입장 A", "입장 B"],
        ["3. 4. 자재 반출의 경위", "원고 측 입장: 허락 없이 가져갔다.", "피고 측 입장: 미리 승낙을 받았다."]])
    row = _only(rows, "15:00")
    assert _said(row) == [("원고 측", "허락 없이 가져갔다."), ("피고 측", "미리 승낙을 받았다.")]
    assert row["disputes"][0]["topic"] == "자재 반출의 경위"


def test_column_titles_can_name_the_sides():
    rows = _rows(CHRONICLE, [
        ["다툼 있는 사실", "원고 주장", "피고 주장"],
        ["3. 4. 자재 반출", "허락 없이 가져갔다.", "미리 승낙을 받았다."]])
    assert _said(_only(rows, "15:00")) == [("원고", "허락 없이 가져갔다."), ("피고", "미리 승낙을 받았다.")]


def test_an_undated_issue_is_linked_by_what_and_who():
    rows = _rows(CHRONICLE, [
        ["쟁점", "입장 A", "입장 B"],
        ["과장 통화의 성격", "박한솔 과장 진술: 안부 전화였다.", "김가람 대리 측 입장: 압력이었다."]])
    assert _said(_only(rows, "11:00")) == [("박한솔 과장", "안부 전화였다."), ("김가람 대리 측", "압력이었다.")]


def test_issue_paragraphs_are_read():
    rows = _rows(CHRONICLE, "쟁점 1. 3. 4. 자재 반출의 적법성 공방", "주장(원고 측): 허락 없이 가져갔으므로 위법하다.",
                 "예상 반론(피고 측): 미리 승낙을 받았으므로 문제가 없다. 장부에도 적었다.", "재반론: 승낙서는 없다.")
    row = _only(rows, "15:00")
    assert [p for p, _ in _said(row)] == ["원고 측", "피고 측"]
    assert row["disputes"][0]["positions"][0]["section"] == "쟁점 1"


@pytest.mark.parametrize("ours,theirs", [
    ("허락 없이 가져간 것은 위법하다.", "점유자의 승낙은 법률상 요건이 아니므로 적법하다."),                 # 양쪽 모두 평가
    ("허락 없이 가져갔다.", "대표이사는 자재를 처분할 포괄적 권한이 있다."),                                  # 한쪽만 사실
    ("반출은 재량권을 남용한 것이다.", "반출은 정당한 권한 행사이다."),
    ("담당자의 진술은 일관되어 신빙성이 있다.", "전해 들은 말이므로 증명력이 낮다."),
    ("제3조를 위반하였다.", "대법원 판결에 따르면 위반으로 볼 수 없다."),
])
def test_legal_arguments_are_not_put_in_the_time_table(ours, theirs):
    rows = _rows(CHRONICLE, [["쟁점", "입장 A", "입장 B"], ["3. 4. 자재 반출 공방", f"원고 측 입장: {ours}", f"피고 측 입장: {theirs}"]])
    assert not any(r["disputes"] for r in rows)


@pytest.mark.parametrize("ours,theirs,expected", [
    ("허락 없이 가져갔으므로 위법하다.", "미리 승낙을 받았고, 이는 정당한 권한 행사이다.", ["허락 없이 가져갔음", "미리 승낙을 받았음"]),
    ("반출 사실을 알리지 않았다. 이는 신의칙에 반한다.", "전화로 알렸으며 통지의무도 없다.", ["반출 사실을 알리지 않았음", "전화로 알렸음"]),
    ("두 차례 반환을 요구하였다.", "요구를 받은 적이 없고, 설령 받았더라도 반환할 의무가 없다.",
     ["두 차례 반환을 요구하였음", "요구를 받은 적이 없음"]),
])
def test_only_the_factual_part_of_each_account_is_shown(ours, theirs, expected):
    rows = _rows(CHRONICLE, [["쟁점", "입장 A", "입장 B"], ["3. 4. 자재 반출 공방", f"원고 측 입장: {ours}", f"피고 측 입장: {theirs}"]])
    row = _only(rows, "15:00")
    assert [text for _, text in _facts(row)] == expected
    assert row["disputes"][0]["positions"][0]["text"] == ours       # 원문은 그대로 남긴다


@pytest.mark.parametrize("fact", [
    "책임을 지겠다고 말하였다.", "이사회 결정에 따라 반출하였다.", "담당자와 연락할 수 없었다.", "돌려줄 의무가 있다고 통지하였다.",
    "부당하게 해고되어 현장에 없었다.", "판결이 선고된 뒤 반출하였다."])
def test_what_someone_did_or_said_is_a_fact_even_with_legal_words(fact):
    rows = _rows(CHRONICLE, [["쟁점", "입장 A", "입장 B"], ["3. 4. 자재 반출의 경위", f"원고 측 입장: {fact}", "피고 측 입장: 미리 승낙을 받았다."]])
    assert _said(_only(rows, "15:00"))[0] == ("원고 측", fact)


def test_the_hearing_where_a_denial_was_made_is_not_the_disputed_fact():
    table = CHRONICLE + [["2026. 2. 3.", "제1회 공판기일. 피고인 측은 자재 반출 지시를 부인"]]
    rows = _rows(table, [["쟁점", "입장 A", "입장 B"], ["자재 반출 지시 여부", "검찰 측 입장: 지시가 있었다.", "피고인 측 입장: 지시한 적이 없다."]])
    assert not any(r["disputes"] for r in rows if r["date"] == "2026-02-03")


@pytest.mark.parametrize("said,shown", [("승낙을 받았다고 주장한다", "승낙을 받았음"), ("안부 전화였을 뿐이라고 반박한다", "안부 전화였을 뿐임")])
def test_the_reporting_words_are_dropped(said, shown):
    row = _only(_rows("피고는 2025. 3. 4. 15:00경 창고에서 자재를 반출하였다. 원고는 허락이 없었다고 주장한다. 반면 피고는 " + said + "."), "15:00경")
    assert [text for _, text in _facts(row)] == ["허락이 없었음", shown]


def test_a_legal_argument_reported_in_a_sentence_is_not_a_fact():
    rows = _rows("피고는 2025. 3. 4. 15:00경 창고에서 자재를 반출하였다. 원고는 허락이 없었다고 주장한다. 반면 피고는 정당한 권한 행사라고 주장한다.")
    assert not any(r["disputes"] for r in rows)


def test_a_legal_issue_title_is_not_shown():
    rows = _rows(CHRONICLE, [["쟁점", "입장 A", "입장 B"],
                             ["3. 4. 자재 반출의 적법성 공방", "원고 측 입장: 허락 없이 가져갔다.", "피고 측 입장: 미리 승낙을 받았다."]])
    assert _only(rows, "15:00")["disputes"][0]["topic"] == ""


def test_an_undated_issue_is_found_through_the_paragraph_that_tells_it():
    """사실 줄에는 없는 말이라도 그 줄이 나온 문단이 그 일을 적고 있으면 그 줄에 붙인다."""
    rows = _rows("박한솔 과장은 2025. 3. 9. 11:00경 김가람 대리에게 전화하였다. 박한솔 과장의 진술에 따르면 김가람 대리는 대표의 질책을 전하며 고개를 숙였다고 한다. 그 전달 여부는 진술이 갈린다.",
                 "김가람 대리는 2025. 3. 12. 사직하였다.",
                 [["상충 쟁점", "입장 A", "입장 B"],
                  ["대표 질책의 전달 여부", "박한솔 과장 진술: 김가람 대리가 질책을 전하였다.", "김가람 대리 측 입장: 그런 말을 한 적이 없다."]])
    row = _only(rows, "11:00경")
    assert _facts(row) == [("박한솔 과장", "김가람 대리가 질책을 전하였음"), ("김가람 대리 측", "그런 말을 한 적이 없음")]


def test_sides_written_in_brackets_move_below_the_fact():
    table = [["일시", "내용"], ["2025. 3. 4. 10:00", "박한솔 과장이 이도윤 팀장과 통화함(박한솔: 중단 요구 / 이도윤: 일정 문의)"]]
    row = _only(_rows(table), "10:00")
    assert _said(row) == [("박한솔", "중단 요구"), ("이도윤", "일정 문의")]
    assert "중단 요구" not in row["formatted_content"]


@pytest.mark.parametrize("text", [
    "피고는 2025. 3. 4. 15:00경 창고에서 자재를 반출하였다. 원고는 허락이 없었다고 주장한다. 반면 피고는 승낙을 받았다고 주장한다.",
    "피고는 2025. 3. 4. 15:00경 창고에서 자재를 반출하였다. 원고는 허락이 없었다고 주장한다. 이에 대하여 피고 측은 승낙을 받았다고 반박하였다.",
])
def test_a_rebuttal_after_the_fact_is_attached_to_it(text):
    row = _only(_rows(text), "15:00경")
    assert [p.split()[0] for p, _ in _said(row)] == ["원고", "피고"]


@pytest.mark.parametrize("text,shown", [("그런 반출은 없었다.", True), ("허락 없이 가져갔다.", False)])
def test_one_side_alone_is_shown_only_when_it_denies_the_fact(text, shown):
    """한쪽 말만 있으면 사실 줄을 부인할 때만 차이가 있다. 상대의 말을 지어내지 않는다."""
    rows = _rows(CHRONICLE, [["쟁점", "입장 A", "입장 B"], ["3. 4. 자재 반출의 경위", f"원고 측 입장: {text}", "-"]])
    assert [p for r in rows for p in _said(r)] == ([("원고 측", text)] if shown else [])


def test_the_act_itself_is_chosen_over_talk_about_it():
    table = CHRONICLE + [["2025. 3. 4. 14:00", "자재 반출 의사 통보"]]
    row = _only(_rows(table, [["쟁점", "입장 A"], ["3. 4. 자재 반출의 경위", "원고 측 입장: 반출한 적이 없다."]]), "15:00")
    assert row["disputes"][0]["positions"][0]["summary"] == "반출한 적이 없음"


@pytest.mark.parametrize("issue", [
    ["소멸시효의 기산점", "원고 측 입장: 아직이다.", "피고 측 입장: 지났다."],             # 맞는 사실이 없다
    ["4. 4. 자재 반출의 경위", "원고 측 입장: 몰래 가져갔다.", "피고 측 입장: 승낙했다."],       # 날짜가 다르다
    ["박한솔 과장의 책임", "원고 측 입장: 있었다.", "피고 측 입장: 없었다."],                      # 두 사실에 걸린다
])
def test_an_issue_that_fits_no_single_fact_is_not_attached(issue):
    assert not any(r["disputes"] for r in _rows(CHRONICLE, [["쟁점", "입장 A", "입장 B"], issue]))


@pytest.mark.parametrize("content", [
    "창고에서 자재 반출(근거: 반출증 / 비고: 사본)", "창고에서 자재 반출(2020다12345: 참고 판결)", "창고에서 자재 반출(수량: 3개)"])
def test_bracketed_notes_are_not_positions(content):
    row = _rows([["일시", "내용"], ["2025. 3. 4. 15:00", content]])[0]
    assert row["disputes"] == [] and "(" in row["formatted_content"]


def test_an_ordinary_table_is_not_a_dispute():
    rows = _rows(CHRONICLE, [["항목", "수량", "비고"], ["3. 4. 자재 반출", "3개", "확인함"]])
    assert not any(r["disputes"] for r in rows)


@pytest.mark.parametrize("text", [
    "피고는 2025. 3. 4. 15:00경 창고에서 자재를 반출하였다고 주장한다. 반출 사실은 다투고 있다.",
    "피고는 2025. 3. 4. 15:00경 창고에서 자재를 반출하였다. 대법원은 점유자의 승낙이 필요하다고 설명하였다. 반면 원심은 달리 판단하였다.",
])
def test_things_and_courts_are_not_parties(text):
    assert not any(r["disputes"] for r in _rows(text))


def test_positions_keep_their_document():
    position = _only(_rows(CHRONICLE, [["쟁점", "입장 A"], ["3. 4. 자재 반출", "원고 측 입장: 반출한 적이 없다."]]),
                     "15:00")["disputes"][0]["positions"][0]
    assert position["document_id"] == "d1" and position["page"] == 1
