"""TK-271: 개요에서 요약 카드와 같은 숫자를 되풀이하던 안내 패널을 없앤다.

사용자 지적(2027-01-01): "프런트엔드의 이 부분을 삭제하는게 어떤지 검토해줘. 어차피 아래 탭에서 선택해서 볼수 있는데
중복 표시인것 같아." 숫자와 그 탭으로 가는 길은 요약 카드와 '사유 보기' 줄에 그대로 남아야 한다.
"""
from __future__ import annotations

from urllib.parse import urlsplit

import pytest
from playwright.sync_api import expect

from test_tk171_overview_real_data import RUN, _handler, browser  # noqa: F401

PARTIAL = {**RUN, "state": "PARTIAL_COMPLETED",
           "unverified_items": [{"kind": "citation", "label": "대법원 2099다1 판결", "reason": "조회 실패", "status": "UNVERIFIED"}]}


def _open(browser, width, run):  # noqa: F811
    page = browser.new_page(viewport={"width": width, "height": 900})
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    base = _handler(run is not None)

    def handler(route):
        if run is not None and urlsplit(route.request.url).path in ("/api/projects/p1/runs", "/api/verification-runs/r1"):
            return route.fulfill(json=[run] if route.request.url.split("?")[0].endswith("/runs") else run)
        return base(route)

    page.route("**/*", handler)
    page.goto("http://tk271.test/")
    page.keyboard.press("Escape")
    if width <= 700:
        page.locator("#menuButton").click()
    page.locator("#projectList button").first.click()
    expect(page.locator("#projectView")).to_be_visible()
    return page, errors


@pytest.mark.parametrize("width", [1440, 390])
@pytest.mark.parametrize("run", [None, RUN, PARTIAL], ids=["before", "completed", "partial"])
def test_tabs_follow_the_summary_cards_directly(browser, width, run):  # noqa: F811
    page, errors = _open(browser, width, run)
    expect(page.locator("#summary .metric").first).to_be_visible()
    expect(page.locator("#projectView")).not_to_contain_text("확인이 필요한 사항")
    expect(page.locator("#projectView")).not_to_contain_text("검토 안내")
    page.wait_for_function("""() => { const row = document.querySelector('.kpi-overview-row'), tabs = document.querySelector('.tabs');
        if (!row || !tabs || !tabs.getBoundingClientRect().width) return false;
        const gap = tabs.getBoundingClientRect().top - row.getBoundingClientRect().bottom;
        return gap >= 0 && gap < 40; }""")
    assert not errors


def test_unconfirmed_items_and_their_reasons_stay_reachable(browser):  # noqa: F811
    page, errors = _open(browser, 1440, PARTIAL)
    line = page.locator(".run-status-line")
    expect(line).to_contain_text("1건을 확인하지 못했습니다")
    expect(line.locator("button")).to_have_text("사유 보기")
    # 자료 카드부터 마지막 요약 카드까지의 폭을 다 쓴다(왼쪽에 빈 칸을 남기지 않는다).
    page.wait_for_function("""() => { const a = document.querySelector('.run-status-line'), b = document.querySelector('.kpi-overview-row');
        return a && Math.abs(a.getBoundingClientRect().width - b.getBoundingClientRect().width) < 2; }""")
    for title, tab in (("출처 미확인 인용", "review"), ("법률적으로 무리한 주장", "legal-claims")):
        page.locator("#summary .metric", has_text=title).click()
        expect(page.locator(f'.tabs button[data-tab="{tab}"]')).to_have_class("active")
    assert not errors


def test_overview_button_returns_to_the_documents_tab(browser):  # noqa: F811
    page, errors = _open(browser, 1440, RUN)
    page.evaluate("switchTab('review')")
    page.locator("#overviewToggleBtn").click()
    expect(page.locator('.tabs button[data-tab="documents"]')).to_have_class("active")
    assert not errors
