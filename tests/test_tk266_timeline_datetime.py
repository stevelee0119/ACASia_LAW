"""TK-266: Time Table에 '일자 + 시각'을 함께 담고 그 순서로 정리한다.

사용자 요구(2027-01-01): "'일자'+'시간'을 모두 포함하여 순서대로 사실관계를 정리할 수 있도록".
모든 자료는 합성 문장이다(가상의 창고 화재 사건).
"""
from __future__ import annotations

from datetime import date
from pathlib import Path
from urllib.parse import urlsplit

import pytest

from packages.claim_engine.contradiction import analyze_timeline, build_timeline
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
    assert timed[0]["formatted_content"].startswith("같은 날 오후 3시 18분경")
    assert [r["formatted_time"] for r in rows if r["date"] == "2025-07-22"] == [""]


def test_several_times_in_one_sentence_become_separate_rows():
    rows = _rows(
        "2024년 3월 5일 오전 원고가 점검을 하였다.",
        "오전 9시 53분경 갑 과장과 을 소장이 통화하였고, 오전 11시 45분경에는 본사 일반전화로 병 이사에게 전화가 걸려 왔다.",
    )
    assert _stamps(rows) == [("2024-03-05", "오전"), ("2024-03-05", "09:53경"), ("2024-03-05", "11:45경")]
    assert "병 이사" not in rows[1]["formatted_content"]
    assert rows[2]["formatted_content"].startswith("오전 11시 45분경에는")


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
    assert rows[0]["formatted_content"].rstrip(".") == "2024년 3월 5일 오전 8시경, 원고는 작업을 개시하였다"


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
    assert rows[0]["formatted_content"] == "창고 — 오전 9시 10분경 보호구 없이 작업 중 화재 발생"
    assert rows[1]["formatted_content"] == "창고 — 밤 11시경 진화 종료"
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


def test_day_level_fact_is_merged_only_between_chronology_table_and_prose():
    prose = dict(minutes=None, label="", precision="", text="갑 법원은 을 소장에 대한 구속영장을 기각하였다")
    table = dict(prose, text="갑 법원 — 을 소장 구속영장 기각", source_kind="TABLE", block_id="t")
    assert len(build_timeline([_call("prose", **prose), _call("table", **table)])) == 1
    assert len(build_timeline([_call("one", **prose), _call("other", block_id="c", **prose)])) == 2


def test_inferred_dates_never_feed_contradiction_findings():
    shared = dict(project_id="P", transaction_id="T1", document_id="d1", stance="ASSERTED")
    contract = Event(event_id="1", date=date(2024, 3, 5), description="계약", event_kind="CONTRACT", **shared)
    payment = Event(event_id="2", date=date(2024, 3, 1), description="지급", event_kind="PAYMENT", **shared)
    assert len(analyze_timeline([contract, payment])) == 1
    payment.date_basis = "YEAR_INFERRED"
    assert analyze_timeline([contract, payment]) == []


# ---------------------------------------------------------------- 화면
STATIC = Path(__file__).resolve().parents[1] / "apps" / "web" / "static"


@pytest.fixture
def timeline_page():
    """실제 추출 결과를 실제 화면 파일에 올린다. 행은 일부러 거꾸로 보낸다."""
    from playwright.sync_api import sync_playwright
    from frontend_helpers import select_first_project

    timeline = _rows("원고는 2024. 3. 6. 창고를 점검하였다(갑 제2호증). 같은 날 오후 3시 18분경 을 소장은 회의를 소집하였다.",
                     "2024년 3월 5일 오전 9시 53분경 갑 과장과 을 소장이 통화하였다.", CALLS)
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
    assert first.nth(2).locator(".timeline-source-link").inner_text() == "창고사건_준비서면.hwpx"   # 한글 파일에는 쪽 번호가 없다
    assert first.nth(2).locator(".evidence-missing").count() == 1
    exhibit = rows.nth(stamps.index(("24.3.6.(수)", "")))
    assert exhibit.locator(".timeline-evidence").inner_text() == "갑 제2호증"
    page.locator("#copyTimelineMarkdown").click()
    assert page.evaluate("window.__md").splitlines()[2].startswith("| 24.3.5.(화) 09:53 |")


def test_screen_folds_restatements_and_fits_a_phone(timeline_page):
    page = timeline_page
    fold = page.locator("#timelineRows .timeline-restated").first
    fold.locator("summary").click()
    assert fold.locator("li").first.is_visible()
    page.set_viewport_size({"width": 390, "height": 844})
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
