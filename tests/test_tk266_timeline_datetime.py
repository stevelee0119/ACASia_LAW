"""TK-266: Time Table에 '일자 + 시각'을 함께 담고 그 순서로 정리한다.

사용자 요구(2027-01-01): "'일자'+'시간'을 모두 포함하여 순서대로 사실관계를 정리할 수 있도록".
모든 자료는 합성 문장이다(가상의 창고 화재 사건).
"""
from __future__ import annotations

from datetime import date
import re
from pathlib import Path
from urllib.parse import urlsplit

import pytest

from packages.claim_engine.contradiction import analyze_timeline, build_timeline, cross_document_contradictions
from packages.claim_engine.event_time import find_times
from packages.claim_engine.extractor import extract_events
from packages.common.schemas import Block, Event, NormalizedDocument, Page


def _block(block_id: str, text: str, *, rows=None, lines=None) -> Block:
    attributes = {}
    if rows is not None:
        attributes["cells"] = rows
    if lines is not None:
        attributes["lines"] = [{"text": t, "bbox": None} for t in lines]
    return Block(block_id=block_id, text=text, page=1, visible=True, source_layer="visible_text",
                 block_type="table" if rows is not None else "paragraph", attributes=attributes)


def _doc(*items) -> NormalizedDocument:
    """문자열은 문단, 리스트의 리스트는 표, 문자열 튜플은 파서가 한 블록으로 합친 여러 문단."""
    blocks = []
    for i, item in enumerate(items):
        if isinstance(item, str):
            blocks.append(_block(f"b{i}", item))
        elif isinstance(item, tuple):
            blocks.append(_block(f"b{i}", " ".join(item), lines=list(item)))
        else:
            blocks.append(_block(f"b{i}", "\n".join(" | ".join(r) for r in item), rows=item))
    return NormalizedDocument(document_id="d1", filename="synthetic.hwpx", mime_type="application/hwp+zip",
                              sha256="0" * 64, pages=[Page(page_number=1, blocks=blocks, width=595.0, height=842.0)])


def _rows(*items):
    return build_timeline(extract_events(_doc(*items)))


def _stamps(rows):
    return [(r["date"], r["formatted_time"]) for r in rows]


# ---------------------------------------------------------------- 시각 표기
@pytest.mark.parametrize("text, label, minutes", [
    ("오전 9시 10분경", "09:10경", 550),
    ("오후 4시 30분", "16:30", 990),
    ("오후 5시경", "17:00경", 1020),
    ("밤 11시경", "23:00경", 1380),
    ("밤 12시", "24:00", 1440),
    ("새벽 2시 13분", "02:13", 133),
    ("낮 12시 50분경", "12:50경", 770),
    ("낮 1시경", "13:00경", 780),
    ("오전 12시 5분", "00:05", 5),
    ("오후 12시 5분", "12:05", 725),
    ("저녁 7시 반", "19:30", 1170),
    ("오후 3시부터", "15:00부터", 900),
    ("22시 40분", "22:40", 1360),
    ("정오", "정오", 720),
    ("자정", "자정", 1440),
])
def test_time_expressions_are_normalized(text, label, minutes):
    found = find_times(f"원고는 {text} 창고에 도착하였다.")
    assert [(t.label, t.minutes) for t in found] == [(label, minutes)]


def test_bare_hour_inherits_previous_half_of_day():
    assert [t.minutes for t in find_times("오후 3시에 시작하여 점검을 하였고, 5시에 끝났다.")] == [900, 1020]


def test_bare_small_hour_without_context_stays_ambiguous():
    found = find_times("원고는 3시에 창고에 도착하였다.")
    assert [(t.label, t.minutes, t.precision) for t in found] == [("3시(오전·오후 미기재)", None, "AMBIGUOUS")]


@pytest.mark.parametrize("text, label", [
    ("낮 12시 55분경과 오후 1시 3분경 두 차례 통화하였다.", "12:55경 / 13:03경"),
    ("오후 1시부터 오후 3시까지 회의를 하였다.", "13:00~15:00"),
])
def test_joined_times_are_one_mention(text, label):
    found = find_times(text)
    assert [t.label for t in found] == [label]


@pytest.mark.parametrize("text", [
    "결재 이후 48시간 이내에는 철회할 수 없다.",
    "약 14시간 만에 발견되었다.",
    "과실 비율은 3:7로 정한다.",
    "서울특별시와 협의하였다.",
    "제3시설과 2시군의 협의가 있었다.",
    "1:1 면담을 진행하였다.",
    "대화방에서 25:70이라고 적었다.",
])
def test_non_clock_expressions_are_not_times(text):
    assert find_times(text) == []


# ---------------------------------------------------------------- 본문
def test_prose_date_and_time_are_shown_together():
    rows = _rows("원고는 2024년 3월 5일 오후 4시 30분경 피고에게 보고서를 제출하였다.")
    assert _stamps(rows) == [("2024-03-05", "16:30경")]
    assert rows[0]["formatted_date"] == "24.3.5.(화)"
    assert rows[0]["event_time"] == "16:30"
    assert rows[0]["date_basis"] == "EXPLICIT"


def test_vague_time_right_after_date_keeps_original_word():
    rows = _rows("원고는 2024년 3월 5일 저녁 창고를 점검하였다.", "피고는 2024. 3. 6. 오후 늦게 답신을 발송하였다.")
    assert _stamps(rows) == [("2024-03-05", "저녁"), ("2024-03-06", "오후 늦게")]


def test_time_without_date_inherits_narrative_date():
    rows = _rows(
        "2024년 3월 5일 오전 8시경 원고는 작업을 개시하였다.",
        "작업자들은 별다른 안내를 받지 못하였다.",
        "오전 9시 10분경 창고에서 화재가 발생하였다. 같은 날 밤 11시경 진화가 종료되었다.",
        "다음 날 오전 2시 13분경 감식반이 도착하였다.",
    )
    assert _stamps(rows) == [("2024-03-05", "08:00경"), ("2024-03-05", "09:10경"),
                             ("2024-03-05", "23:00경"), ("2024-03-06", "02:13경")]
    assert [r["date_basis"] for r in rows] == ["EXPLICIT", "CARRIED", "CARRIED", "RELATIVE"]


def test_parenthetical_date_does_not_take_over_following_time():
    rows = _rows(
        "2024년 3월 5일 오전 원고와 피고가 회의를 하였다.",
        "(피고는 2025년 7월 22일 심문에서 회의 사실을 인정하였다.) 같은 날 오후 3시 18분경 소외인이 원고에게 전화하였다.",
    )
    timed = [r for r in rows if r["formatted_time"] == "15:18경"]
    assert [r["date"] for r in timed] == ["2024-03-05"]
    assert timed[0]["description"].startswith("같은 날 오후 3시 18분경")
    assert [r["formatted_time"] for r in rows if r["date"] == "2025-07-22"] == [""]


def test_several_times_in_one_sentence_become_separate_rows():
    rows = _rows(
        "2024년 3월 5일 오전 원고가 점검을 하였다.",
        "오전 9시 53분경 갑 과장과 을 소장이 통화하였고, 오전 11시 45분경에는 본사 일반전화로 병 이사에게 전화가 걸려 왔다.",
    )
    assert _stamps(rows) == [("2024-03-05", "오전"), ("2024-03-05", "09:53경"), ("2024-03-05", "11:45경")]
    assert "병 이사" not in rows[1]["description"]
    assert rows[2]["description"].startswith("오전 11시 45분경에는")


def test_partial_date_with_time_gets_year_from_context():
    rows = _rows("원고는 2024년 3월 5일 계약을 체결하였다.",
                 "통신기록에 따르면 3월 7일 낮 12시 50분경 을 소장이 전화하였고, 1분 뒤인 낮 12시 51분경 병 이사가 연락하였다.")
    assert _stamps(rows) == [("2024-03-05", ""), ("2024-03-07", "12:50경"), ("2024-03-07", "12:51경")]
    assert rows[1]["date_basis"] == "YEAR_INFERRED"


def test_time_without_any_date_context_is_not_invented():
    assert _rows("오전 9시 10분경 창고에서 화재가 발생하였다.") == []


def test_heading_stops_date_inheritance():
    rows = _rows("원고는 2024년 3월 5일 계약을 체결하였다.", "제2절. 이후의 경과", "오전 9시경 회의가 개최되었다.")
    assert _stamps(rows) == [("2024-03-05", "")]


def test_heading_with_single_date_gives_context():
    rows = _rows("제2절. 현장 점검 경위 (2024. 3. 5.)", "오전 9시경 회의가 개최되었다.")
    assert _stamps(rows) == [("2024-03-05", "09:00경")]


# ---------------------------------------------------------------- 사실이 아닌 줄
def test_headings_and_contents_merged_into_one_block_are_not_facts():
    rows = _rows((
        "목 차", "제1절. 점검 경위 (2024. 3. 1. ~ 3. 4.)", "제2절. 화재 발생 경위 (2024. 3. 5.)",
        "제2절. 화재 발생 경위 (2024. 3. 5.)",
        "2024년 3월 5일 오전 8시경, 원고는 작업을 개시하였다.",
    ))
    assert _stamps(rows) == [("2024-03-05", "08:00경")]
    assert rows[0]["description"].rstrip(".") == "2024년 3월 5일 오전 8시경, 원고는 작업을 개시하였다"


def test_paragraph_boundaries_survive_character_normalization():
    lines = ("원고는 ① 점검과 ② 보고를 모두 마쳤다.", "제2절. 화재 발생 경위 (2024. 3. 5.)", "2024년 3월 5일 오전 8시경 원고는 작업을 개시하였다.")
    block = _block("b0", "원고는 1 점검과 2 보고를 모두 마쳤다. " + " ".join(lines[1:]), lines=list(lines))
    doc = _doc()
    doc.pages[0].blocks.append(block)
    assert [e.description.rstrip(".") for e in extract_events(doc)] == ["2024년 3월 5일 오전 8시경 원고는 작업을 개시하였다"]


@pytest.mark.parametrize("text", [
    "이미 2024년 3월 5일 결재까지 완료된 결과를 번복하는 지시는 정당한 명령으로 보기 어렵다.",
    "2024년 3월 5일 제출한 기록은 허가 없이 보낸 것이므로 무효여서 반환하여도 위법이 아니다.",
])
def test_legal_evaluation_that_only_mentions_a_date_is_not_a_fact(text):
    assert _rows(text) == []


@pytest.mark.parametrize("text", [
    "원고와 피고 사이에 2024. 3. 5. 계약이 체결된 사실이 있다.",
    "2024. 3. 5. 창고 점검 실시",
    "원고는 2024. 3. 5. 이행을 최고하였으므로 피고는 지체책임이 있다고 보아야 한다.",
])
def test_statements_of_past_fact_are_kept(text):
    assert len(_rows(text)) == 1


@pytest.mark.parametrize("text", [
    "6. 중앙행정심판위원회 2024. 2. 15. 재결 2023-99999",
    "13. 가상지방법원 2025. 1. 9. 선고 창고 화재 등 사건 1심 판결",
    "2022년 7월 1일부터 시행된 개정 가상안전법 제2조는 신고 의무를 정하고, 위반 시 처분하도록 규정하고 있다.",
    "해당 조항은 위반 기준이 불명확하므로 2025년 12월 31일까지만 잠정 적용하는 헌법불합치 결정을 선고한다.",
    "• 증 제2호증: 2024. 3. 5.자 점검 보고서 사본",
    "2027년 1월 1일",
])
def test_authority_evidence_list_and_bare_dates_are_not_facts(text):
    assert _rows(text) == []


# ---------------------------------------------------------------- 표
CALLS = [
    ["일시", "발신 / 수신", "핵심 내용"],
    ["3. 5. 09:53", "갑 과장 ↔ 을 소장", "점검 전후 첫 확인 통화"],
    ["3. 5. 낮", "병 이사 → 을 소장", "작업 보류 지시"],
    ["3. 5. 11:45", "본사 일반전화 → 병 이사", "방침 변경 직전 발신"],
    ["3. 5. 17:00경", "을 소장 ↔ 갑 과장", "상황 공유 통화"],
    ["3. 6. 12:55 / 13:03", "을 소장 ↔ 정 실장", "두 차례 통화"],
    ["3. 6. 오후 늦게", "무 비서 → 정 실장", "처리 협의"],
]


def test_call_log_table_without_year_is_ordered_by_date_and_time():
    rows = _rows("제3절. 2024. 3. 5. ~ 3. 6. 통화 경위", CALLS)
    assert _stamps(rows) == [
        ("2024-03-05", "09:53"), ("2024-03-05", "11:45"), ("2024-03-05", "낮"), ("2024-03-05", "17:00경"),
        ("2024-03-06", "12:55 / 13:03"), ("2024-03-06", "오후 늦게")]
    assert rows[0]["formatted_content"] == "갑 과장 ↔ 을 소장 — 점검 전후 첫 확인 통화"
    assert {r["date_basis"] for r in rows} == {"YEAR_INFERRED"}


def test_table_without_resolvable_year_is_skipped():
    assert _rows(CALLS) == []


def test_table_year_never_comes_from_an_unrelated_preceding_date():
    """HWPX는 표가 본문 뒤로 모이므로 표 바로 앞 날짜의 연도는 근거가 되지 않는다."""
    assert [r["date"] for r in _rows("피고는 2026. 11. 2. 항소를 제기하였다.", CALLS)] == ["2026-11-02"]


def test_table_rows_share_the_year_resolved_for_the_same_table():
    rows = _rows("원고는 2024. 3. 5. 창고를 점검하였다.", "피고는 2026. 11. 2. 항소를 제기하였다.", CALLS)
    assert {r["date"] for r in rows} == {"2024-03-05", "2024-03-06", "2026-11-02"}


def test_vague_time_in_a_later_clause_becomes_its_own_row():
    rows = _rows("2024년 3월 5일 오후 2시 40분경 정 실장은 내부 회의를 소집하였고, 오후 늦게에는 무 비서와 통화하였다.")
    assert _stamps(rows) == [("2024-03-05", "14:40경"), ("2024-03-05", "오후 늦게")]


def test_chronology_row_is_split_by_times_inside_the_cell():
    rows = _rows([
        ["일자", "장소", "사실관계"],
        ["2024. 3. 5.", "창고", "오전 9시 10분경 보호구 없이 작업 중 화재 발생. 밤 11시경 진화 종료."],
        ["2024. 3. 6.", "본사", "감식반 현장 조사 착수."],
        ["2024. 4.", "수사기관", "재조사 개시."],
        ["2024. 5. 2. ~ 5. 9.", "법원", "집중 심리 진행."],
    ])
    assert _stamps(rows) == [("2024-03-05", "09:10경"), ("2024-03-05", "23:00경"), ("2024-03-06", ""),
                             ("2024-04-01", ""), ("2024-05-02", "")]
    assert rows[0]["description"] == "창고 — 오전 9시 10분경 보호구 없이 작업 중 화재 발생"
    assert rows[1]["description"] == "창고 — 밤 11시경 진화 종료"
    assert rows[3]["formatted_date"] == "24.4." and rows[3]["date_precision"] == "MONTH"
    assert rows[4]["formatted_date"] == "24.5.2.(목)~5.9.(목)"


def test_separate_time_column_is_used():
    rows = _rows([["일자", "시각", "내용"], ["2024. 3. 5.", "14:20", "피고 직원이 창고 출입"],
                  ["2024. 3. 5.", "오전 9시", "원고 직원이 창고 개방"]])
    assert _stamps(rows) == [("2024-03-05", "09:00"), ("2024-03-05", "14:20")]


@pytest.mark.parametrize("table", [
    [["증거번호", "작성일", "증거명", "입증취지"], ["갑 제1호증", "2024. 3. 5.", "점검 보고서", "점검 사실"]],
    [["일자", "입금액", "잔액"], ["2024. 3. 5.", "1,000,000", "3,000,000"], ["2024. 3. 6.", "500,000", "2,500,000"]],
    [["기간", "일수", "이율", "이자"], ["2024. 3. 5. ~ 2024. 4. 5.", "31", "5%", "10,000"]],
    [["쟁점", "주장", "반론"], ["보류 지시", "2024. 3. 5. 지시가 위법하다", "재량 범위이다"]],
])
def test_tables_that_are_not_chronologies_are_left_out(table):
    assert _rows(table) == []


# ---------------------------------------------------------------- 정렬·합치기·판정 영향
def _event(event_id, minutes, label, **kw):
    base = dict(document_id="d1", source_document_sha256="s", block_id="b", page=1, span=(len(event_id), 9),
                description=f"{event_id} 사실")
    return Event(event_id=event_id, date=date(2024, 3, 5), time_minutes=minutes, time_text=label,
                 time_precision=kw.pop("precision", "MINUTE"), **{**base, **kw})


def test_rows_are_ordered_by_date_then_time_not_by_document_position():
    rows = build_timeline([_event("C", 1160, "19:20"), _event("A", None, "", precision=""), _event("B", 593, "09:53")])
    assert [r["event_id"] for r in rows] == ["A", "B", "C"]


def _call(event_id, minutes=593, label="09:53", text="갑 과장과 을 소장이 통화하였다", **kw):
    return _event(event_id, minutes, label, description=text, **kw)


def test_same_document_same_time_same_fact_is_one_row_and_keeps_every_statement():
    rows = build_timeline([
        _call("prose", label="09:53경", evidence_references=[{"raw_text": "갑 제3호증"}]),
        _call("table", text="갑 과장 ↔ 을 소장 — 첫 확인 통화", source_kind="TABLE", block_id="t"),
    ])
    assert [r["event_id"] for r in rows] == ["table"]
    assert [x["description"] for x in rows[0]["same_time_statements"]] == ["갑 과장과 을 소장이 통화하였다"]
    assert rows[0]["evidence_summary"] == "갑 제3호증"


@pytest.mark.parametrize("other", [
    dict(document_id="d2", source_document_sha256="s2"),
    dict(minutes=594, label="09:54"),
    dict(text="병 이사가 창고 출입문을 폐쇄하였다"),
])
def test_rows_that_may_differ_are_not_merged(other):
    assert len(build_timeline([_call("one"), _call("two", block_id="c", **other)])) == 2


def test_day_level_fact_told_twice_is_one_row():
    prose = dict(minutes=None, label="", precision="", text="갑 법원은 을 소장에 대한 구속영장을 기각하였다")
    table = dict(prose, text="갑 법원 — 을 소장 구속영장 기각", source_kind="TABLE", block_id="t")
    assert len(build_timeline([_call("prose", **prose), _call("table", **table)])) == 1
    assert len(build_timeline([_call("one", **prose), _call("other", block_id="c", **prose)])) == 1


def test_one_act_told_with_different_precision_becomes_one_row():
    """같은 행위를 시각 없이, '오전'으로, 시각을 밝혀 거듭 적으면 가장 자세한 줄 하나로 모은다."""
    rows = _rows(
        ("제1장 사실관계", "병 본사 점검반장은 2024년 3월 5일 오전 10시 30분경부터 소방서에 창고 사건 점검기록 일체를 정식으로 제출하였다(이견 있음)."),
        [["일자", "장소", "핵심 사실"], ["2024. 3. 5.", "소방서", "오전 본사 점검반 사건기록 제출"]],
        ("제2장 쟁점", "본사 점검반은 2024년 3월 5일 실제로 사건을 제출하였으므로, 제출이 방해되었다고 보기 어렵고 책임이 성립하지 않는다.",
         "검사는 병 반장이 2024년 3월 5일 을 소장의 보류 지시에 따르지 않고 소방서에 사건을 제출하였다는 지시위반 혐의로 기소하였다."))
    same = [r for r in rows if "제출" in r["formatted_content"]]
    assert [r["formatted_time"] for r in same] == ["10:30경부터"]
    assert same[0]["formatted_content"].startswith("병 본사 점검반장은 소방서에")
    assert len(same[0]["same_time_statements"]) == 3
    assert {x["section"] for x in same[0]["same_time_statements"]} >= {"제2장"}


def test_mention_of_the_thing_acted_on_joins_the_act():
    rows = _rows("소방서가 2024년 3월 5일 창고에서 가져간 점검기록은 본사에 전달되었다.",
                 "2024년 3월 5일 오후 7시 20분경 소방서는 창고에서 점검기록 전량을 가져갔다.")
    assert _stamps(rows) == [("2024-03-05", "19:20경")]


def test_the_same_incident_named_twice_is_one_row():
    rows = _rows("2024. 3. 5. 창고에서 발생한 정 주임 부상 사고는 소송으로 이어졌다.", "2024. 3. 5. 창고에서 발생한 직원의 부상 사고는 큰 분쟁으로 발전하였다.")
    assert len(rows) == 1 and len(rows[0]["same_time_statements"]) == 1


@pytest.mark.parametrize("first, second", [
    # 행위·대상·상대방·주체·금액·장소·긍정부정·되풀이 표시가 다르면 다른 사실이다.
    ("원고는 2024. 3. 5. 피고에게 대금을 지급하였다.", "원고는 2024. 3. 5. 피고에게 임금을 지급하였다."),
    ("원고는 2024. 3. 5. 피고에게 대금을 지급하였다.", "원고는 2024. 3. 5. 병 과장에게 대금을 지급하였다."),
    ("원고는 2024. 3. 5. 대금을 지급하였다.", "피고는 2024. 3. 5. 대금을 지급하였다."),
    ("원고는 2024. 3. 5. 대금 1억 원을 지급하였다.", "원고는 2024. 3. 5. 대금 2억 원을 지급하였다."),
    ("2024. 3. 5. 창고에서 발생한 화재 사고는 분쟁으로 이어졌다.", "2024. 3. 5. 본사에서 발생한 화재 사고는 분쟁으로 이어졌다."),
    ("원고는 2024. 3. 5. 대금을 지급하였다.", "원고는 2024. 3. 5. 대금을 지급하지 않았다."),
    ("원고는 2024. 3. 5. 대금을 지급하였다.", "원고는 2024. 3. 5. 대금을 다시 지급하였다."),
    ("원고는 2024. 3. 5. 대금을 지급하였다.", "원고가 2024. 3. 5. 대금을 지급하였다는 주장은 사실이 아니다."),
    ("원고는 2024. 3. 5. 대금을 지급하였다.", "피고는 원고가 2024. 3. 5. 대금을 지급한 사실을 부인하였다."),
    ("원고는 2024. 3. 5. 계약서를 작성하였다.", "원고는 2024. 3. 5. 계약서를 전달하였다."),
    ("원고는 2024. 3. 5. 오전 피고에게 대금을 지급하였다.", "원고는 2024. 3. 5. 오후 3시경 피고에게 대금을 지급하였다."),
])
def test_acts_that_differ_in_any_stated_element_stay_apart(first, second):
    assert len(_rows(first, second)) == 2


@pytest.mark.parametrize("difference", [
    {"event_identity": "b"}, {"action": "CANCELLED"}, {"speaker_id": "b"}, {"stance": "DENIED"}, {"negated": True},
    {"block_id": None, "span": None},
])
def test_rows_the_extractor_already_told_apart_stay_apart(difference):
    shared = dict(minutes=None, label="", precision="", text="원고는 대금을 지급하였다", event_identity="a", action="PAID",
                  speaker_id="a", stance="ASSERTED")
    assert len(build_timeline([_call("one", **shared), _call("two", **{**shared, "block_id": "c", **difference})])) == 2


def test_untimed_act_is_not_assigned_to_one_of_several_times():
    rows = _rows("원고는 2024. 3. 5. 오전 9시경 피고에게 대금을 지급하였다.", "원고는 2024. 3. 5. 오후 3시경 피고에게 대금을 지급하였다.",
                 "원고는 2024. 3. 5. 피고에게 대금을 지급하였다.")
    assert len(rows) == 3


def test_row_with_another_act_is_not_swallowed():
    rows = _rows("원고는 2024. 3. 5. 창고 폐쇄 및 점검기록 제출을 하였다.", "원고는 2024. 3. 5. 오전 9시경 점검기록을 제출하였다.")
    assert len(rows) == 2


def _order_findings(contract_date, payment_date, **payment):
    shared = dict(project_id="P", transaction_id="T1", document_id="d1", stance="ASSERTED")
    return analyze_timeline([
        Event(event_id="1", date=contract_date, description="계약", event_kind="CONTRACT", raw_date_text="", **shared),
        Event(event_id="2", date=payment_date, description="지급", event_kind="PAYMENT", **{**shared, **payment})])


def test_year_supplied_from_context_is_checked_and_reported_as_a_year_question():
    """보충한 연도를 한 해 바꾸면 순서가 맞는다 → 날짜 모순보다 연도 보충이 틀렸을 가능성을 먼저 알린다."""
    [finding] = _order_findings(date(2024, 11, 5), date(2024, 1, 10), date_basis="YEAR_INFERRED", raw_date_text="1월 10일")
    assert finding.severity.value == "LOW"
    assert "1월 10일" in finding.detail and "2025년" in finding.detail
    assert finding.confidence_features["inferred_year"] == "YEAR_LIKELY_WRONG"


def test_contradiction_that_no_year_can_explain_is_reported_as_a_date_conflict():
    [finding] = _order_findings(date(2026, 3, 5), date(2024, 3, 1), date_basis="YEAR_INFERRED", raw_date_text="3월 1일")
    assert finding.severity.value == "MEDIUM"
    assert finding.confidence_features["inferred_year"] == "DATE_CONFLICT"


def test_explicit_dates_are_judged_as_before_and_table_rows_are_not():
    [finding] = _order_findings(date(2024, 3, 5), date(2024, 3, 1))
    assert finding.severity.value == "MEDIUM" and "inferred_year" not in finding.confidence_features
    assert _order_findings(date(2024, 3, 5), date(2024, 3, 1), source_kind="TABLE") == []


def test_documents_differing_only_in_a_supplied_year_do_not_conflict():
    shared = dict(project_id="P", transaction_id="T1", stance="ASSERTED", event_kind="CONTRACT", description="계약")
    first = Event(event_id="1", document_id="d1", date=date(2024, 3, 5), **shared)
    second = Event(event_id="2", document_id="d2", date=date(2025, 3, 5), date_basis="YEAR_INFERRED", **shared)
    assert cross_document_contradictions({"d1": [first], "d2": [second]}) == []
    second.date = date(2025, 3, 6)
    assert len(cross_document_contradictions({"d1": [first], "d2": [second]})) == 1


@pytest.mark.parametrize("text", [
    "피고는 3월 7일 예정된 창고 점검 계획을 승인하였다.",
    "이를 긍정하는 견해는 3월 7일 연락이 집중된 점을 중시한다.",
    "법원은 3월 6일부터 3월 7일까지 지시가 있었다고 보기 어렵다고 판단하였다.",
])
def test_date_without_year_that_is_not_the_day_of_the_act_is_left_out(text):
    assert _stamps(_rows("원고는 2024. 3. 5. 창고를 점검하였다.", text)) == [("2024-03-05", "")]


def test_dated_fact_without_year_or_time_is_kept():
    rows = _rows("원고는 2024. 3. 5. 창고를 점검하였다. 피고는 3월 7일 창고 열쇠를 반환하였다.")
    assert _stamps(rows) == [("2024-03-05", ""), ("2024-03-07", "")]


# ---------------------------------------------------------------- 핵심 사실 요약
@pytest.mark.parametrize("text, summary", [
    ("그럼에도 피고 회사는 2024년 3월 5일 창고 점검 계획을 취소하였다.", "피고 회사는 창고 점검 계획 취소"),
    ("이에 2024년 3월 5일 오전 9시 53분경 갑 과장은 을 소장에게 작업 중지를 요청하였다.", "갑 과장은 을 소장에게 작업 중지 요청"),
    ("원고는 피고에게 2024. 3. 5. 계약금 1억 원을 지급하였다.", "원고는 피고에게 계약금 1억 원 지급"),
    ("병 주임은 즉시 병원으로 이송되었으나, 다음 날인 2024년 3월 6일 오전 2시 13분경 사망 진단을 받았다.",
     "병 주임은 사망 진단을 받음"),
    ("갑 과장은 을 소장에게서 보류 방침을 들은 상태에서(지시였는지는 재판에서 다투어졌다), 자료가 훼손될 우려가 크다고 판단하여 "
     "2024년 3월 5일 오전 10시 30분경 소방서에 점검 기록을 제출하였다.", "갑 과장은 소방서에 점검 기록 제출 (다툼 있음)"),
    ("피고는 2024. 3. 5. 열쇠를 반환하지 않았다.", "피고는 열쇠를 반환하지 않음"),
    ("피고는 2024. 3. 5. 창고 사용 승낙을 거절하였고, 원고는 이를 다투었다.", "피고는 창고 사용 승낙 거절"),
    ("검사는 갑 과장이 2024년 3월 5일 점검 기록을 폐기하였다는 증거인멸 혐의로 2024년 6월 1일 그를 기소하였다.",
     "갑 과장이 점검 기록 폐기 (증거인멸 혐의)"),
    ("2024년 3월 5일 창고에서 발생한 화재 사고는 안전 관리 문제를 드러냈다.", "창고에서 발생한 화재 사고"),
    ("원고는 2024. 3. 5.부터 창고를 점유하였다.", "원고는 이날부터 창고 점유"),
    ("2024. 3. 5. 창고 점검 실시", "창고 점검 실시"),
    ("회사는 2024년 3월 5일경부터는 창고 경비를 늘렸다.", "회사는 이날부터 창고 경비를 늘림"),
    ("2024년 3월 5일 오전, 갑 과장은 보류 방침을 들은 상태에서 자료가 훼손될 우려가 크다고 판단하여 오전 10시 30분경부터 소방서에 "
     "기록을 제출하였다.", "갑 과장은 소방서에 기록 제출"),
    ("2024년 3월 5일 을 소장은 점검 준비를 위한 회의를 소집하였다.", "을 소장은 점검 준비를 위한 회의 소집"),
    ("이후 검사가 갑 과장을 기소하였고, 2024년 3월 5일 1심이 벌금형을 선고하였다.", "1심이 벌금형 선고"),
    ("소방서가 2024년 3월 5일 창고에서 가져간 점검 기록은 본사에 전달되었다.", "소방서가 창고에서 가져간 점검 기록"),
    ("소방서는 감식에 한 달이 걸렸고, 2024년 3월 5일에야 김재은 과장을 불러 조사하였다.", "소방서는 김재은 과장을 불러 조사"),
    ("결과적으로 2024년 3월 5일 밤을 기점으로 본사는 화재 사실을 인지하였다.", "2024년 3월 5일 밤을 기점으로 본사는 화재 사실 인지"),
    ("원고는 2024. 3. 5. 창고 사용을 중단하였습니다.", "원고는 창고 사용 중단"),
    ("피고는 2024. 3. 5. 대금을 받았습니다.", "피고는 대금을 받음"),
    ("최초 신청 2024. 3. 5.에 대한 거부 처분은 위법하여 취소되었습니다.", "최초 신청 2024. 3. 5.에 대한 거부 처분은 위법하여 취소"),
    ("점검 기록에는 2024. 3. 5.에 실시한 기능 점검이 별도로 남아 있습니다.", "점검 기록에는 실시한 기능 점검이 별도로 남아 있음"),
    ("1. 피고가 2024. 3. 5. 원고에 대하여 한 영업정지 1개월 처분을 취소한다.", "피고가 원고에 대하여 한 영업정지 1개월 처분"),
    ("원고는 2024. 3. 5. 창고장으로 임명되어 현재 근무 중인 과장입니다.", "원고는 창고장으로 임명되어 현재 근무 중인 과장임"),
    ("원고는 통지를 2024. 3. 5. 송달받고 2024. 4. 1. 소를 제기하였습니다.", "원고는 통지를 송달받음"),
    ("회사는 2024. 3. 5. 인사위원회의 의결을 거쳐 2024. 4. 1. 갑 과장을 해고하였다.", "회사는 인사위원회의 의결"),
    ("회사는 2024. 3. 5. 갑 과장이 2024. 1. 2. 기록을 폐기하였다는 이유로 취업규칙을 적용하여 해고 처분을 하였다.",
     "갑 과장이 기록 폐기 (사유로 기재)"),
    ("원고는 법이 정한 기간(30일) 내인 2024. 3. 5. 이의를 신청하였다.", "원고는 이의 신청"),
    ('공소사실의 요지는 "피고인이 2024년 3월 5일 19:30경 창고에서 기록을 폐기하였다"는 것입니다.', "피고인이 창고에서 기록 폐기 (공소사실)"),
    ("첫 공판은 2024년 3월 5일로 지정되어 있다.", "첫 공판은 이날로 지정되어 있음"),
])
def test_content_is_a_short_statement_of_the_fact(text, summary):
    row = _rows(text)[0]
    assert row["formatted_content"] == summary
    assert row["description"].rstrip(".") in text          # 원문은 그대로 남긴다


def test_outer_act_and_its_stated_ground_keep_their_own_dates():
    rows = _rows("회사는 2024. 3. 5. 갑 과장이 2024. 1. 2. 기록을 폐기하였다는 이유로 취업규칙을 적용하여 해고 처분을 하였다.")
    assert [(r["date"], r["formatted_content"]) for r in rows] == [
        ("2024-01-02", "갑 과장이 기록 폐기 (사유로 기재)"), ("2024-03-05", "회사는 취업규칙을 적용하여 해고 처분을 함")]


def test_inner_act_never_takes_the_outer_subject_when_the_sentence_is_cut():
    rows = _rows("회사는 2024. 3. 5. 갑 과장이 2024. 1. 2.경 창고 운영비 명목의 예산 350만 원을")
    inner = next(r for r in rows if r["date"] == "2024-01-02")["formatted_content"]
    assert "갑 과장이" in inner


def test_cut_sentence_is_shown_as_written():
    text = "원고는 계약 당시의 옛 규정을 원용하고 있으나, 2024년 3월 5일 기획부령"
    assert _rows(text)[0]["formatted_content"] == text


def test_date_in_parentheses_keeps_its_own_label():
    rows = _rows("원고는 2024년 3월 5일 피고와 납품 계약(대금: 1억 원, 납기일: 2024년 12월 31일)을 체결하였다.")
    due = next(r for r in rows if r["date"] == "2024-12-31")["formatted_content"]
    assert due.startswith("납기일 — ") and "납품 계약" in due


def test_outer_act_after_a_closed_ground_keeps_the_outer_subject():
    rows = _rows("회사는, 갑 과장이 2024. 1. 2. 기록을 폐기하였다는 이유로 규칙에 어긋난다고 보아, 2024. 3. 5. 갑 과장을 해고하였다.")
    assert rows[-1]["formatted_content"] == "회사는 갑 과장 해고"


def test_birth_date_is_not_an_event():
    assert _rows("원고 갑 과장 (생년월일: 1980. 3. 5.)은 창고에서 근무하였다.") == []


@pytest.mark.parametrize("text", [
    "피고는 2024. 3. 5. 대금을 지급하지 못하였다.",
    "피고는 2024. 3. 5. 사고 사실을 부인하였다.",
    "원고는 2024. 3. 5. 해지를 통보한 사실이 없다.",
])
def test_summary_never_drops_negation_or_denial(text):
    assert re.search(r"못함|부인|없음", _rows(text)[0]["formatted_content"])


@pytest.mark.parametrize("text", [
    "본 준비서면은 2024년 3월 5일 창고에서 발생한 화재 사고의 사실관계와 법리를 정리하기 위하여 제출되었다.",
    "주요 자료는 2024년 3월 5일 오전에 집중된 통화 내역입니다.",
    "주요 자료 가운데 하나는 2024년 3월 5일 오전에 집중된 통화 내역이다.",
    "따라서 2024년 3월 5일에 집중된 연쇄 통화가 공모 여부를 가르는 기준이 된다.",
])
def test_sentences_about_the_brief_itself_are_not_facts(text):
    assert _rows(text) == []


def test_table_rows_do_not_repeat_the_time_in_the_content():
    rows = _rows([["일자", "장소", "핵심 사실"], ["2024. 3. 5.", "창고", "오전 9시 10분경 화재 경보 작동 및 직원 대피"],
                  ["2024. 3. 6.", "본사", "낮 12시 50분~오후 본사와 창고의 통화"]])
    assert [(r["formatted_time"], r["formatted_content"]) for r in rows] == [
        ("09:10경", "창고 — 화재 경보 작동 및 직원 대피"), ("12:50", "본사 — 낮 12시 50분~오후 본사와 창고의 통화")]


# ---------------------------------------------------------------- 위치
def test_location_is_the_chapter_and_section_of_the_fact():
    rows = _rows(("제1장. 사실관계", "제2절. 화재 발생", "2024년 3월 5일 화재 경보가 작동하였다.", "제3절. 사후 조치",
                  "2024년 3월 6일 갑 과장은 창고를 폐쇄하였다.", "제2장. 법리", "2024년 3월 7일 을 소장은 사직하였다."))
    assert [r["section"] for r in rows] == ["제1장 제2절", "제1장 제3절", "제2장"]


def test_hwpx_table_keeps_the_section_where_it_was_written(tmp_path):
    """한글 파일은 표를 본문 뒤에 모아 읽으므로, 파서가 표가 놓인 절을 따로 적어 둔다."""
    import zipfile
    from packages.document_engine import parse_document
    ns = 'xmlns:hp="http://www.hancom.co.kr/hwpml/2011/paragraph" xmlns:hs="http://www.hancom.co.kr/hwpml/2011/section"'
    para = lambda t: f"<hp:p><hp:run><hp:t>{t}</hp:t></hp:run></hp:p>"
    cell = lambda r, c, t: (f'<hp:tc><hp:subList>{para(t)}</hp:subList><hp:cellAddr colAddr="{c}" rowAddr="{r}"/>'
                            '<hp:cellSpan colSpan="1" rowSpan="1"/></hp:tc>')
    table = ('<hp:p><hp:run><hp:tbl rowCnt="2" colCnt="2">'
             f'<hp:tr>{cell(0, 0, "일시")}{cell(0, 1, "핵심 사실")}</hp:tr>'
             f'<hp:tr>{cell(1, 0, "2024. 3. 5. 09:53")}{cell(1, 1, "갑 과장과 을 소장의 첫 통화")}</hp:tr>'
             "</hp:tbl></hp:run></hp:p>")
    body = para("제1장. 사실관계") + para("제2절. 통화 내역") + table + para("제2장. 법리") + para("결론을 적는다.")
    path = tmp_path / "a.hwpx"
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("mimetype", "application/hwp+zip")
        zf.writestr("Contents/section0.xml", f"<hs:sec {ns}>{body}</hs:sec>")
    doc = parse_document(str(path), document_id="d", filename="a.hwpx", mime_type="application/hwp+zip", sha256="0" * 64)
    [row] = build_timeline(extract_events(doc))
    assert (row["formatted_time"], row["section"]) == ("09:53", "제1장 제2절")


# ---------------------------------------------------------------- 화면
STATIC = Path(__file__).resolve().parents[1] / "apps" / "web" / "static"


@pytest.fixture
def timeline_page():
    """실제 추출 결과를 실제 화면 파일에 올린다. 행은 일부러 거꾸로 보낸다."""
    from playwright.sync_api import sync_playwright
    from frontend_helpers import select_first_project

    timeline = _rows("제1장. 사실관계", "원고는 2024. 3. 6. 창고를 점검하였다(갑 제2호증). 같은 날 오후 3시 18분경 을 소장은 회의를 소집하였다.",
                     "2024년 3월 5일 오전 9시 53분경 갑 과장과 을 소장이 통화하였다.", CALLS,
                     "제2장. 쟁점", "을 소장은 2024. 3. 6. 실제로 회의를 소집하였다.")
    for row in timeline:
        row["document_id"] = "d1"
    docs = [{"id": "d1", "filename": "창고사건_준비서면.hwpx", "included_in_verification": True}]
    run = {"id": "r", "project_id": "p", "state": "COMPLETED", "progress": 1, "stage_message": "", "document_ids": ["d1"],
           "scores": {}, "summary": {}, "unverified_items": [], "input_snapshot": {"scope_revision": 0},
           "started_at": "2026-11-15T00:00:00", "findings": [], "timeline": timeline[::-1]}
    project = {"id": "p", "name": "창고 사건", "documents": docs, "runs": [run], "scope_revision": 0}
    replies = {"/api/projects": [project], "/api/projects/p": project, "/api/projects/p/documents": docs,
               "/api/projects/p/runs": [run], "/api/runs/r": run, "/api/health": {"status": "ok", "version": "0"},
               "/api/identity/me": {"user_id": "u", "role": "ADMIN", "authentication": "password"},
               "/api/verification-runs": {"active_count": 0, "runs": []},
               "/api/finding-categories": {"names": {}, "code_words": {}, "field_words": {}}}

    def respond(route):
        path = urlsplit(route.request.url).path
        if not route.request.url.startswith("http://tk266.test/"):
            return route.abort()
        if path == "/":
            return route.fulfill(path=str(STATIC.parent / "index.html"))
        if path.startswith("/static/") and (STATIC / path[8:]).is_file():
            return route.fulfill(path=str(STATIC / path[8:]))
        if path.endswith("/case-matrix"):
            return route.fulfill(body="null", content_type="application/json")
        return route.fulfill(json=replies.get(path, []))

    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page(viewport={"width": 1280, "height": 900})
        page.add_init_script("Object.defineProperty(navigator,'clipboard',{value:{writeText:async t=>{window.__md=t}}})")
        page.route("**/*", respond)
        page.goto("http://tk266.test/")
        select_first_project(page)
        page.locator('.tabs button[data-tab="timeline"]').click()
        yield page
        browser.close()


def test_screen_shows_date_and_time_in_order_with_source_under_evidence(timeline_page):
    page = timeline_page
    rows = page.locator("#timelineRows tr")
    stamps = [(rows.nth(i).locator(".timeline-date-text").inner_text(),
               (rows.nth(i).locator(".timeline-time-text").all_inner_texts() or [""])[0]) for i in range(rows.count())]
    assert stamps[0] == ("24.3.5.(화)", "09:53")
    days = [s[0] for s in stamps]
    assert days == sorted(days)
    assert ("24.3.6.(수)", "") in stamps and ("24.3.6.(수)", "15:18경") in stamps
    assert stamps.index(("24.3.6.(수)", "")) < stamps.index(("24.3.6.(수)", "15:18경"))
    first = rows.nth(0).locator("td")
    assert "창고사건_준비서면.hwpx" not in first.nth(0).inner_text()
    assert first.nth(2).locator(".timeline-source-link").inner_text() == "창고사건_준비서면.hwpx 제1장"   # 한글 파일에는 쪽 번호가 없다
    assert first.nth(2).locator(".evidence-missing").count() == 1
    shown = page.locator("#timelineTable").inner_text()
    assert "기재 서면" not in shown and "문맥으로 보충" not in shown and "날짜 기준" not in shown
    exhibit = rows.nth(stamps.index(("24.3.6.(수)", "")))
    assert exhibit.locator(".timeline-evidence").inner_text() == "갑 제2호증"
    page.locator("#copyTimelineMarkdown").click()
    assert page.evaluate("window.__md").splitlines()[2].startswith("| 24.3.5.(화) 09:53 |")


def test_screen_shows_summary_with_the_original_one_click_away(timeline_page):
    page = timeline_page
    row = page.locator("#timelineRows tr").filter(has_text="15:18경")
    assert row.locator(".timeline-content").inner_text() == "을 소장은 회의 소집"
    row.locator("summary").click()
    assert "같은 날 오후 3시 18분경 을 소장은 회의를 소집하였다" in row.locator("li").first.inner_text()


def test_screen_shows_every_place_of_a_merged_row(timeline_page):
    row = timeline_page.locator("#timelineRows tr").filter(has_text="15:18경")
    assert row.count() == 1
    assert row.locator(".timeline-source-link").inner_text() == "창고사건_준비서면.hwpx 제1장, 제2장"
    row.locator("summary").click()
    assert [t[-5:] for t in row.locator("li").all_inner_texts()] == ["(제1장)", "(제2장)"]


def test_screen_folds_originals_and_fits_a_phone(timeline_page):
    page = timeline_page
    fold = page.locator("#timelineRows .timeline-original").first
    fold.locator("summary").click()
    assert fold.locator("li").first.is_visible()
    page.set_viewport_size({"width": 390, "height": 844})
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
