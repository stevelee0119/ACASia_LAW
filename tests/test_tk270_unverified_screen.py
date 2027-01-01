"""TK-268·269·270 화면: 상세 창(본문 가독성·좌우 연결·발췌 중복·검토 입력 삭제), Time-Table에서 양측이 말하는 사실의 차이, 미확인 유형 묶음.

사용자 지시(2026-12-31~2027-01-01). 시험 자료는 모두 합성이다.
"""
import re
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from playwright.sync_api import expect, sync_playwright

from frontend_helpers import select_first_project
from packages.common.unverified import TYPES, group_unverified

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "apps/web/static"
SENTENCE = "이 사건은 단순히 한 건의 대금 분쟁에 머물지 않고, 거래 관행 전반의 신의칙을 함께 묻는 사안이다."
LINES = ["제1장 사건의 개요", "1. 당사자의 지위", "원고는 2024. 3. 2. 피고와 물품공급계약을 체결하였다.", SENTENCE,
         *[f"{n}번째 문단이다. 본문이 길어 아래로 내려가야 보이는 내용이 이어진다." for n in range(2, 40)],
         "피고는 2024. 5. 1. 잔금 지급을 거절하였다."]
BODY = " ".join(LINES)
BLOCKS = [
    {"block_id": "B1", "page": 1, "text": BODY, "block_type": "paragraph", "visible": True, "source_layer": "visible_text",
     "bbox": None, "attributes": {"lines": [{"text": line, "bbox": None} for line in LINES]}},
    {"block_id": "B2", "page": 1, "text": "쟁점 | 원고 | 피고\n대금 | 지급 의무가 있다 | 하자가 있다", "block_type": "table", "visible": True,
     "source_layer": "visible_text", "bbox": None,
     "attributes": {"cells": [["쟁점", "원고", "피고"], ["대금", "지급 의무가 있다", "하자가 있다"]]}},
    {"block_id": "B3", "page": 2, "text": "둘째 쪽에서 피고는 계약 해제를 통지하였다고 적었다.", "block_type": "paragraph", "visible": True,
     "source_layer": "visible_text", "bbox": None, "attributes": {}},
]


def _finding(fid, **kw):
    return {"id": fid, "run_id": "r1", "project_id": "p1", "document_id": "d1", "type": "AI_GENERATED_TEXT_SIGNAL",
            "status": "SUSPICIOUS", "severity": "MEDIUM", "evidence_grade": "C", "confidence": 0.5, "page": 1, "block_id": "B1",
            "title": fid, "detail": "", "engine": "x", "advisory_only": False, "tags": [], "review_status": "NEEDS_REVIEW",
            "review_note": "", "evidence": [], "sources": [], "confidence_features": {}, **kw}


FINDINGS = [
    _finding("옛 결과", detail=f'근거: 전형적인 개관형 도입 문구이다. 발췌: "{SENTENCE[:30]}..."',
             evidence=[{"excerpt": SENTENCE[:30], "page": 1, "description": "의심 문구"},
                       {"excerpt": "피고는 2024. 5. 1. 잔금 지급을 거절하였다.", "block_id": "B1", "page": 1, "description": "대조 문구"}]),
    _finding("다른 쪽", page=None, block_id=None, detail="둘째 쪽을 본다.",
             evidence=[{"excerpt": "피고는 계약 해제를 통지하였다", "description": "문구"},
                       {"excerpt": "공식 판결문에만 있는 문장이다.", "description": "공식 원문"}]),
]
TIMELINE = [{
    "event_id": "E1", "date": "2024-05-01", "time": "", "formatted_content": "피고가 잔금 지급을 거절함",
    "description": "피고는 2024. 5. 1. 잔금 지급을 거절하였다.", "document_id": "d1", "page": 1, "evidence": [],
    "disputes": [{"topic": "하자 통지 여부", "positions": [
        {"party": "원고", "text": "하자를 통지받은 적이 없다.", "summary": "하자를 통지받은 적이 없음", "document_id": "d1", "page": 1, "section": ""},
        {"party": "피고", "text": "전화로 하자를 통지하였으므로 정당하다.", "summary": "전화로 하자를 통지하였음", "document_id": "d1", "page": 2, "section": "제2장 2."}]}],
}, {
    "event_id": "E2", "date": "2024-06-01", "time": "", "formatted_content": "원고가 내용증명을 보냄",
    "description": "원고가 내용증명을 보냄", "document_id": "d1", "page": 1, "evidence": [],
    "disputes": [{"topic": "내용증명 도달", "positions": [
        {"party": "원고", "text": "받은 적이 없다.", "summary": "받은 적이 없음", "document_id": "d1", "page": 1, "section": ""}]}],
}]


def _cite(raw, reason, status="UNVERIFIED", **kw):
    return {"kind": "citation", "raw_text": raw, "document_id": "d1", "status": status, "scope": "incident", "reason": reason, **kw}


STATUTE_OLD = "기준일·조문 시행일 또는 부분 시행 조건 확인이 필요하다; 부칙·경과조치의 사건 적용 여부는 검토자가 확인해야 한다 (부칙 내용: 부칙 <제3호>; 제1조...); 시행 버전·본문 대조는 사건에 대한 법률 적용 결론이 아니다"
REVISED = {"status": "CHANGED", "then_effective_from": "2019-01-01", "now_effective_from": "2024-07-01",
           "then_text": "옛 문언은 3년 이하로 정한다.", "now_text": "새 문언은 5년 이하로 정한다."}
UNVERIFIED = [
    _cite("합성 결정 2030헌마1", "결정례 DB에서 사건번호가 일치하는 결정을 확인하지 못했다 — 공개 DB 조회 범위에 없음(조회 DB detc, 시도: detc:nb=2030헌마1 0건)"),
    _cite("합성 결정 2030헌마2", "결정례 DB에서 사건번호가 일치하는 결정을 확인하지 못했다 — 공개 DB 조회 범위에 없음(조회 DB detc, 시도: detc:nb=2030헌마2 0건)"),
    _cite("합성위원회 재결", "자료 종류에 맞는 공식 어댑터와 정확한 안건·사건번호가 필요하다"),
    *[_cite("합성법 제44조", STATUTE_OLD, "PARTIALLY_VERIFIED") for _ in range(9)],
    {"kind": "applicability", "status": "VERIFIED", "scope": "incident", "raw_text": "대법원 2030다1 판결",
     "reason": "공식 원문과 일치 확인 — 사건 적용성은 사람이 검토"},
    *[_cite("합성형법 제9조", "개정", "VERIFIED", revision=REVISED, kind="applicability") for _ in range(2)],
    _cite("합성 판결", "공식 Source 조회 불가(TIMEOUT)"),
    _cite("「합성 규정」 제3조", "조문 내용은 대조하지 않았다", "PARTIALLY_VERIFIED"),
    _cite("합성 기준일", "법령 적용 기준일이 입력되지 않았다", "PARTIALLY_VERIFIED"),
    {"kind": "reference_library", "reason": "Drive 참고자료 중 미확인·미처리 자료가 있음"},
    {"kind": "page", "page": 3, "document_id": "d1", "status": "UNVERIFIED", "reason": "글자 인식 실패"},
    {"kind": "engine", "reason": "'조문 검사' 검사가 오류로 끝나 결과가 없다."},
]


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as playwright:
        b = playwright.chromium.launch()
        yield b
        b.close()


def _open(browser, width=1440, height=900):
    docs = [{"id": "d1", "filename": "합성 준비서면.hwpx", "included_in_verification": True, "size_bytes": 10, "sha256": "0"}]
    run = {"id": "r1", "project_id": "p1", "state": "PARTIAL_COMPLETED", "progress": 1, "stage_message": "", "document_ids": ["d1"],
           "scores": {}, "summary": {}, "unverified_items": UNVERIFIED, "errors": [], "unavailable_sources": [],
           "input_snapshot": {"scope_revision": 0}, "started_at": "2027-01-01T00:00:00", "timeline": TIMELINE}
    project = {"id": "p1", "name": "합성 사건", "documents": docs, "runs": [run], "scope_revision": 0, "document_count": 1}
    replies = {"/api/projects": [project], "/api/projects/p1": project, "/api/projects/p1/documents": docs,
               "/api/projects/p1/runs": [run], "/api/health": {"status": "ok", "version": "t"},
               "/api/identity/me": {"user_id": "u", "role": "ADMIN", "authentication": "password"},
               "/api/verification-runs": {"active_count": 0, "runs": []}, "/api/projects/p1/findings": FINDINGS,
               "/api/finding-categories": {"names": {}, "code_words": {}, "field_words": {}},
               "/api/documents/d1/blocks": {"pages": [{"page_number": 1}, {"page_number": 2}], "blocks": BLOCKS}}
    asked = []

    def respond(route):
        path = urlsplit(route.request.url).path
        asked.append((route.request.method, path))
        if path == "/":
            return route.fulfill(path=str(ROOT / "apps/web/index.html"))
        if path.startswith("/static/") and (STATIC / path[8:]).is_file():
            return route.fulfill(path=str(STATIC / path[8:]))
        if path.endswith("/case-matrix"):
            return route.fulfill(body="null", content_type="application/json")
        if path.endswith("/result"):
            return route.fulfill(json={"documents": [{"document_id": "d1", "filename": docs[0]["filename"], "findings": []}]})
        return route.fulfill(json=replies.get(path, []))
    page = browser.new_page(viewport={"width": width, "height": height})
    page.errors = []
    page.asked = asked
    page.on("pageerror", lambda e: page.errors.append(str(e)))
    page.route("**/*", respond)
    page.goto("http://screen.test/")
    select_first_project(page)
    page.wait_for_function("state.findings.length > 0")
    return page


def _detail(page, title):
    page.evaluate("t => openFinding(state.findings.find(f => f.title === t))", title)
    expect(page.locator("#detailDialog")).to_be_visible()
    expect(page.locator("#pageArea .source-page")).to_be_visible()
    return page.locator("#detailDialog")


def test_body_is_split_into_paragraphs_headings_and_tables(browser):
    page = _open(browser)
    _detail(page, "옛 결과")
    area = page.locator("#pageArea")
    expect(area.locator("p")).to_have_count(len(LINES) - 2)
    expect(area.locator(".source-heading")).to_have_text(LINES[:2])
    expect(area.locator("table tr")).to_have_count(2)
    expect(area.locator("table tr").nth(1).locator("td").nth(2)).to_have_text("하자가 있다")
    assert page.locator("#pageArea pre").count() == 0
    assert page.errors == []
    page.close()


def test_evidence_is_numbered_marked_and_linked_both_ways(browser):
    page = _open(browser)
    dialog = _detail(page, "옛 결과")
    marks = dialog.locator("#pageArea mark")
    expect(marks).to_have_count(2)
    assert SENTENCE.startswith(marks.nth(0).inner_text().replace("1", "", 1).strip())
    cards = dialog.locator(".evidence")
    expect(cards.nth(0).locator(".evidence-number")).to_have_text("1")
    expect(cards.nth(1).locator(".evidence-number")).to_have_text("2")
    # 두 번째 근거는 처음에는 화면 밖이고, 누르면 왼쪽에서 그 자리로 옮겨 간다.
    inside = "m => { const a = document.getElementById('pageArea').getBoundingClientRect(), r = m.getBoundingClientRect(); return r.top >= a.top - 1 && r.bottom <= a.bottom + 1; }"
    assert marks.nth(0).evaluate(inside) and not marks.nth(1).evaluate(inside)
    cards.nth(1).get_by_role("button", name="본문에서 보기").click()
    page.wait_for_function(f"({inside})(document.querySelectorAll('#pageArea mark')[1])")
    expect(marks.nth(1)).to_have_class(re.compile("current"))
    # 왼쪽 표시를 누르면 오른쪽 근거가 강조된다.
    dialog.locator("#pageArea").evaluate("a => a.scrollTo(0, 0)")
    marks.nth(0).click()
    expect(cards.nth(0)).to_have_class(re.compile("current"))
    assert page.errors == []
    page.close()


def test_location_is_searched_when_the_result_has_no_page(browser):
    page = _open(browser)
    dialog = _detail(page, "다른 쪽")
    expect(dialog.locator("#pageNumber")).to_have_text("2 / 2")
    expect(dialog.locator("#pageArea mark")).to_contain_text("피고는 계약 해제를 통지하였다")
    missing = dialog.locator(".evidence").nth(1)
    expect(missing).to_contain_text("서면 밖 자료")
    expect(missing.get_by_role("button", name="본문에서 보기")).to_have_count(0)
    page.close()


def test_joined_and_cross_paragraph_quotes_are_found(browser):
    page = _open(browser)
    _detail(page, "옛 결과")
    counts = page.evaluate("""s => {
      const find = excerpt => (sourceView.locate({excerpt}, state.blocks) || []).map(p => [p.block.block_id, p.block.text.slice(p.start, p.end)]);
      return [find(s + " ... 피고는 2024. 5. 1. 잔금 지급을 거절하였다."), find("[1쪽] " + s + " ↔ [2쪽] 둘째 쪽에서 피고는 계약 해제를"),
              find("하자가 있다 둘째 쪽에서 피고는"), find("1. 원고는 2024. 3. 2. 피고와"), find("본문에 없는 문장이다")];
    }""", SENTENCE[:20])
    assert [len(c) for c in counts] == [2, 2, 2, 1, 0]
    assert counts[2] == [["B2", "하자가 있다"], ["B3", "둘째 쪽에서 피고는"]]
    page.close()


def test_excerpt_is_shown_once(browser):
    page = _open(browser)
    content = _detail(page, "옛 결과").locator("#detailContent")
    expect(content).to_contain_text("근거: 전형적인 개관형 도입 문구이다.")
    expect(content).not_to_contain_text("발췌:")
    assert content.text_content().count(SENTENCE[:30]) == 1
    page.close()


@pytest.mark.parametrize("width,height", [(1440, 900), (390, 844)])
def test_lawyer_review_inputs_are_gone(browser, width, height):
    page = _open(browser, width, height)
    dialog = _detail(page, "옛 결과")
    for word in ("담당 변호사", "검토 상태", "판단 내용", "우선순위", "담당자", "검토 의견", "검토 이력", "미검토"):
        expect(dialog).not_to_contain_text(word)
    expect(dialog.locator("form, textarea, select")).to_have_count(0)
    assert not [p for _, p in page.asked if p.startswith("/api/") and "workflow" in p or p.endswith(("/issues", "/case-matrix", "/review-draft"))]
    dialog.get_by_role("button", name="다음 항목").click()
    expect(dialog.locator("#detailTitle")).to_have_text("다른 쪽")
    dialog.locator("[data-close]").click()
    expect(page.locator("body")).not_to_contain_text("검토 결정 대기")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert page.errors == []
    page.close()


@pytest.mark.parametrize("width,height", [(1440, 900), (390, 844)])
def test_timeline_shows_positions_under_the_fact(browser, width, height):
    page = _open(browser, width, height)
    page.evaluate("window.__md = ''; Object.defineProperty(navigator, 'clipboard', {value: {writeText: async t => { window.__md = t; }}})")
    page.evaluate("switchTab('timeline')")
    first, second = (page.locator("#timelineRows tr").nth(i) for i in range(2))
    box = first.locator(".timeline-positions")
    expect(box.locator(".timeline-positions-title")).to_have_text("양측이 말하는 사실이 다름")
    expect(box.locator("li")).to_have_text([re.compile("^원고.*하자를 통지받은 적이 없음"), re.compile("^피고.*전화로 하자를 통지하였음")])
    expect(box.locator("li").nth(1)).to_contain_text("제2장")
    expect(second.locator(".timeline-positions-title")).to_have_text("한쪽이 다르게 말함")
    page.locator("#copyTimelineMarkdown").click()
    row = page.evaluate("window.__md").splitlines()[2]
    assert "원고: 하자를 통지받은 적이 없음" in row and "피고: 전화로 하자를 통지하였음" in row
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    # Time-Table에서 원문을 열면 그 문장이 표시된다.
    first.locator(".timeline-source-link").click()
    expect(page.locator("#pageArea mark")).to_contain_text("피고는 2024. 5. 1. 잔금 지급을 거절하였다")
    assert not [p for _, p in page.asked if "undefined" in p]
    assert page.errors == []
    page.close()


@pytest.mark.parametrize("width,height", [(1440, 900), (390, 844)])
def test_unverified_items_are_shown_by_type(browser, width, height):
    page = _open(browser, width, height)
    expected = group_unverified(UNVERIFIED)
    total = sum(g["count"] for g in expected)
    assert total == 9
    page.get_by_role("button", name="사유 보기").click()
    dialog = page.get_by_role("dialog", name="진행 상태: 일부 미확인")
    expect(dialog).to_contain_text(f"확인하지 못한 항목 {total}건")
    rows = dialog.locator(".unverified-cause")
    # 화면과 보고서가 같은 유형 이름·건수를 쓴다.
    expect(rows.locator("h4")).to_have_text([f"{g['title']} {g['count']}건" for g in expected])
    expect(rows.first).to_contain_text("합성 결정 2030헌마1")
    expect(dialog).not_to_contain_text("사람이 검토")
    expect(dialog).not_to_contain_text("합성법 제44조")
    revised = dialog.locator(".revised-provisions")
    expect(revised).to_contain_text("사건 이후 내용이 바뀐 조문 1개")
    expect(revised).to_contain_text("2곳")
    revised.locator("summary").click()
    expect(revised).to_contain_text("옛 문언은 3년 이하로 정한다.")
    expect(revised).to_contain_text("새 문언은 5년 이하로 정한다.")
    # 조회 기록(내부 표기)은 접혀 있다.
    expect(rows.first.get_by_text("detc:nb")).to_be_hidden() if rows.first.get_by_text("detc:nb").count() == 1 else None
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    dialog.get_by_role("button", name="닫기").first.click()
    page.evaluate("switchTab('review')")
    card = page.locator("#unverifiedScopeContainer .unverified-card")
    expect(card.locator("summary strong").first).to_have_text(f"확인하지 못한 범위 {total}건")
    assert page.errors == []
    page.close()


def test_screen_and_server_use_the_same_type_list(browser):
    page = _open(browser)
    assert page.evaluate("UNVERIFIED_CAUSES.map(c => [...c])") == [list(t) for t in TYPES]
    page.close()

