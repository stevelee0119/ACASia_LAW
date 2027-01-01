"""TK-264: 화면 구조는 그대로 두고 문구와 모양만 다듬는다(2027-01-01 사용자 선택 '시안 3 · 조밀').

사용자 원문의 지적 7가지를 실제 화면에서 확인한다.
① 낱말 중간 줄넘김 ② 배지 글자 어긋남 ③ 장황한 기술 설명 ④ 모델명 중복
⑤ 자료별 처리 기록(내부 코드·쪽 번호 나열·연결 점검) ⑥ 사건 적용성은 '미확인 범위'가 아님 ⑦ 탭 안내 문구
"""
import os
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

from frontend_helpers import select_first_project

ROOT = Path(__file__).resolve().parents[1]

DETECTOR = {
    "verdict": "UNCERTAIN", "score": 0.10, "used_llm": True,
    "reasons": ["객관적 작성 흔적을 찾지 못해 판단을 유보함"],
    "signals": {
        "verdict_distribution": {"UNCERTAIN": 2},
        "score_definition": "응답한 모델 점수의 중앙값이다.", "confidence_definition": "판정 근거의 신뢰도이다.",
        "coverage": {"total_chars": 512, "inspected_chars": 512, "rule_inspected_chars": 512,
                     "sampling_mode": "full", "is_full_coverage": True, "model_executed": True},
        "llm_failures": {},
        "llm_opinions": [
            {"provider": "openai", "model": "gpt-6-luna", "verdict": "UNCERTAIN", "score": 0.10, "reasons": ["정형적 문체"]},
            {"provider": "anthropic", "model": "claude-sonnet-5-6", "verdict": "UNCERTAIN", "score": 0.15, "reasons": ["잔재 문구 없음"]}]},
}
SAMPLED = {**DETECTOR, "signals": {**DETECTOR["signals"], "coverage": {
    "total_chars": 9000, "inspected_chars": 3000, "rule_inspected_chars": 9000,
    "sampling_mode": "sample", "is_full_coverage": False, "model_executed": True}}}

LIBRARY = {
    "status": "READY", "read_completeness": "READY_WITH_UNREADABLE", "checked_at": "2026-11-26T20:51:00Z",
    "files_seen": 3, "files_indexed": 3, "issues": [], "duplicates": [],
    "inventory": [
        {"file_id": "f1", "folder_path": "판례", "name": "평석집.pdf", "status": "READY", "reason": "", "pages": 180, "read_pages": 180},
        {"file_id": "f2", "folder_path": "판례", "name": "분석보고서.pdf", "status": "READY", "reason": "VERIFIED_BLANK_PAGES",
         "pages": 197, "read_pages": 190, "no_text_pages": [3, 13, 15, 22, 41, 57, 120]},
        {"file_id": "f3", "folder_path": "실무서", "name": "편람.pdf", "status": "READY", "reason": "", "pages": 282, "read_pages": 282}],
    "unreadable_summary": {"files": 1, "pages": 7, "by_cause": {"OCR_LOW_QUALITY": 7}},
    "health": {"enabled": True, "credential_mode": "service_account", "listing_succeeded": True,
               "http_calls": 8, "http_errors": 0, "sync_ms": 41200},
}

LONG_VERDICT = "공식 DB 미확인 (원문 확인 필요)"
STANDARD_REASON = ("공식 DB에서 찾지 못한 재결례·결정례를 근거로 삼고 있어, 원문을 확인하기 전까지 그 주장의 근거가 확정되지 않습니다. "
                   "재결례·결정례가 실재하지 않는다는 의미는 아닙니다.")
REVIEW_ITEMS = [
    {"item_id": "i1", "tier": 2, "kind": "CITATION", "document_id": "d1", "location": {"page": 1, "display": "1쪽"},
     "cited_authority": "조심 2019서9999, 2020. 3. 4. 결정", "claim_text": "조심 2019서9999 결정에 따르더라도 원고의 주장은 타당하다.",
     "severity": "MEDIUM", "verdict_label": LONG_VERDICT, "basis": "UNCONFIRMED", "reference_status": "NOT_CHECKED",
     "finding_ids": ["f1"], "ai_generation_basis": "b", "legal_reasoning": STANDARD_REASON},
    {"item_id": "i2", "tier": 2, "kind": "CITATION", "document_id": "d1", "location": {"page": 1, "display": "1쪽"},
     "cited_authority": "중앙행정심판위원회 2020. 2. 3. 2020-12345 재결", "claim_text": "같은 재결에 기반한 주장",
     "severity": "INFO", "verdict_label": "공식 목록과 번호 일치 (내용·사건 적용은 직접 검토)", "basis": "OFFICIAL_CONFIRMED",
     "official_status": "OFFICIAL_CONFIRMED", "reference_status": "NOT_CHECKED", "finding_ids": []},
    {"item_id": "i3", "tier": 3, "kind": "FACT", "document_id": "d1", "location": {"page": 1, "display": "1쪽"},
     "claim_text": "이 재결은 원고와 같은 사정이 있는 사업자에게 처분을 감경하여야 한다고 판단하였다.",
     "severity": "MEDIUM", "verdict_label": "복합 요건·예외·재량 검토 없이 절대 단정", "reference_status": "NOT_CHECKED",
     "counteraction": "서면 주장을 뒷받침하는 구체적 법령 조문을 확인해야 합니다.", "finding_ids": []},
]
FINDINGS = [{"id": "f1", "finding_id": "f1", "document_id": "d1", "type": "UNVERIFIED_CITATION", "severity": "MEDIUM",
             "title": "조회 범위 내에서 찾지 못한 재결례·해석례 인용: 조심 2019서9999, 2020. 3. 4. 결정", "detail": "원문 확인 필요",
             "page": 1, "confidence_features": {}}]

APPLICABILITY = {"kind": "applicability", "status": "VERIFIED", "scope": "incident", "raw_text": "대법원 2020두1 판결",
                 "reason": "공식 원문과 일치 확인 — 사건 적용성은 사람이 검토"}
PARTIAL_APPLICABILITY = {"kind": "citation", "status": "PARTIALLY_VERIFIED", "scope": "incident", "raw_text": "중앙행정심판위원회 2020-12345 재결",
                         "reason": "해석례·재결례의 존재·전문 확인과 사건 적용 가능성 판단은 별도이다"}
PARTIAL_CONTENT = {"kind": "citation", "status": "PARTIALLY_VERIFIED", "scope": "incident", "raw_text": "「시험 규정」 제3조",
                   "reason": "법령이 아니라 행정규칙 목록에서 확인했다. 조문 내용은 대조하지 않았다"}
LOOKUP_FAILED = {"kind": "citation", "status": "UNVERIFIED", "scope": "incident", "raw_text": "대법원 2019다9 판결",
                 "reason": "공식 Source 조회 불가(TIMEOUT)"}


def _open(playwright, *, detector=DETECTOR, unverified=(), library=LIBRARY, doc_findings=(), quarantined=False, width=1280):
    static = ROOT / "apps/web/static"
    files = {f"/static/{p.relative_to(static).as_posix()}": p for p in static.rglob("*") if p.is_file()}
    files["/"] = ROOT / "apps/web/index.html"
    unverified = list(unverified)
    run = {"id": "r1", "project_id": "p1", "state": "PARTIAL_COMPLETED" if unverified else "COMPLETED", "progress": 1,
           "stage_message": "", "document_ids": ["d1"], "scores": {}, "unverified_items": unverified,
           "input_snapshot": {"scope_revision": 0}, "started_at": "2026-12-31T00:00:00"}
    project = {"id": "p1", "name": "시험 사건", "can_delete": True, "document_count": 1,
               "external_ai_policy": "MASKED", "scope_revision": 0}
    result = {"run_manifest": {"reference_library": library} if library else {}, "documents": [{
        "document_id": "d1", "filename": "준비서면.txt", "ai_detector_result": detector, "quarantined": quarantined,
        "engine_data": {"adversarial": {"scanned_layers": ["visible_text", "metadata"], "adversarial_risk": "HIGH" if quarantined else "NONE"}},
        "findings": list(doc_findings), "review_items": REVIEW_ITEMS,
        "ai_hallucination_table": [{"location": "1쪽", "cited_authority": REVIEW_ITEMS[0]["cited_authority"], "basis": "UNCONFIRMED",
                                    "claim_text": REVIEW_ITEMS[0]["claim_text"], "validity_verdict": LONG_VERDICT}]}]}

    def respond(route):
        path = urlsplit(route.request.url).path
        if path in files:
            return route.fulfill(path=str(files[path]))
        replies = {"/api/health": {"status": "ok", "version": "0.5.0"},
                   "/api/identity/me": {"user_id": "u", "role": "ADMIN", "authentication": "password"},
                   "/api/verification-runs": {"active_count": 0, "runs": []},
                   "/api/projects": [project], "/api/projects/p1": project, "/api/projects/p1/runs": [run],
                   "/api/projects/p1/findings": FINDINGS}
        if path in replies:
            return route.fulfill(json=replies[path])
        if path.endswith("/result"):
            return route.fulfill(json=result)
        if path.endswith("/case-matrix"):
            return route.fulfill(body="null", content_type="application/json")
        if path == "/api/finding-categories":
            from packages.common.finding_category_map import CATEGORY_TO_TAB, FINDING_CATEGORY_MAP, get_category_counts
            return route.fulfill(json={
                "categories": {ft.value: cat.value for ft, cat in FINDING_CATEGORY_MAP.items()},
                "tabs": {ft.value: CATEGORY_TO_TAB[cat].value for ft, cat in FINDING_CATEGORY_MAP.items()},
                "counts": get_category_counts()})
        return route.fulfill(json=[])

    options = {"headless": True}
    if os.getenv("LV_TEST_BROWSER_CHANNEL"):
        options["channel"] = os.environ["LV_TEST_BROWSER_CHANNEL"]
    browser = playwright.chromium.launch(**options)
    page = browser.new_page(viewport={"width": width, "height": 1200})
    page.errors = []
    page.on("pageerror", lambda e: page.errors.append(str(e)))
    page.route("**/*", respond)
    page.goto("http://tk264.test/")
    select_first_project(page)
    page.wait_for_function("state.result && state.result.documents && state.result.documents.length === 1")
    return browser, page


def _measure(page, selector):
    """화면에 붙어 있는 요소를 찾는 일과 재는 일을 브라우저 안에서 한 번에 끝낸다.

    결과 적재와 탭 전환이 표를 비동기로 다시 그린다. 요소를 먼저 잡고 나중에 재면 그 사이 떨어져 나간 요소의
    빈 스타일('')과 높이 0을 읽는다(2027-01-01 CI 실패 2건의 원인)."""
    expect(page.locator(selector).first).to_be_visible()
    boxes = page.evaluate("""selector => [...document.querySelectorAll(selector)].map(e => {
        const s = getComputedStyle(e);
        return {text: e.textContent, justify: s.justifyContent, align: s.textAlign, space: s.whiteSpace,
                wordBreak: s.wordBreak, overflowWrap: s.overflowWrap, height: e.getBoundingClientRect().height}; })""", selector)
    assert boxes, selector
    return boxes


def test_ai_card_shows_conclusion_and_folds_technical_detail():
    """③④: 판정은 한 줄, 분포·정의·검토 범위는 접어 두고, 모델명은 한 번만 적는다."""
    with sync_playwright() as playwright:
        browser, page = _open(playwright)
        try:
            page.evaluate("switchTab('ai-verification')")
            item = page.locator("#aiSummaryCards .card-item").first
            expect(item.locator(".item-head")).to_have_text("준비서면.txt판단 보류")
            detail = item.locator("details.score-details")
            assert not detail.evaluate("e => e.open")
            for folded in ("모델별 판단 분포", "추정치:", "작성 주체 검토 범위"):
                expect(detail).to_contain_text(folded)
                expect(page.get_by_text(folded, exact=False).first).to_be_hidden()
            heads = item.locator(".model-opinion-head")
            expect(heads.nth(0).locator("strong")).to_have_text("OpenAI · GPT-6 Luna")
            expect(heads.nth(0).locator("small")).to_have_text("10%")
            expect(item.locator(".model-opinions")).not_to_contain_text("gpt-6-luna")
            expect(item.locator(".model-opinions h4")).to_have_text("모델별 판정")
            # 지시문 검사: 이상이 없으면 근거는 접혀 있다
            basis = page.locator("details.injection-basis")
            assert not basis.evaluate("e => e.open")
            expect(basis.locator("summary")).to_have_text("무엇을 검사했나요")
            expect(basis).to_contain_text("검사한 층: 본문, 문서 속성(메타데이터)")
            assert page.errors == []
        finally:
            browser.close()


def test_limits_that_change_how_to_read_the_result_stay_visible():
    """③의 한계: 표본만 검토했거나 지시문이 탐지되면 접지 않고 바로 보인다."""
    hidden = {"engine": "adversarial_engine", "type": "HIDDEN_INSTRUCTION", "severity": "HIGH", "page": 1,
              "title": "숨김 지시문 후보", "detail": "흰 글씨 문장"}
    with sync_playwright() as playwright:
        browser, page = _open(playwright, detector=SAMPLED, doc_findings=[hidden], quarantined=True)
        try:
            page.evaluate("switchTab('ai-verification')")
            expect(page.locator("#aiSummaryCards .scope-limited")).to_be_visible()
            expect(page.locator("#aiSummaryCards .scope-limited")).to_contain_text("일부 표본")
            basis = page.locator("details.injection-basis")
            expect(basis).to_have_attribute("open", "")
            expect(basis.get_by_text("흰 글씨 문장", exact=False)).to_be_visible()
        finally:
            browser.close()


def test_review_table_badges_and_wrapping():
    """①②: 배지는 한 줄·가운데, 글은 낱말 단위로만 줄을 바꾸고, 머리글·버튼은 짧게 적는다."""
    with sync_playwright() as playwright:
        browser, page = _open(playwright)
        try:
            page.locator('.tabs [data-tab="review"]').click()
            table = page.locator("#reviewTable")
            expect(table.locator("thead th").nth(2)).to_have_text("검토 결과")
            row = table.locator("#row_i1")
            skipped = row.locator(".loc-chips .badge", has_text="대조 안 함")
            expect(skipped).to_be_visible()
            badges = _measure(page, "#row_i1 .badge")
            for badge in badges:
                assert badge["justify"] == "center" and badge["align"] == "center", badge
                assert 0 < badge["height"] < 30, f"배지가 두 줄로 넘어감: {badge}"
            assert [b["space"] for b in badges if b["text"] == "대조 안 함"] == ["nowrap"]
            views = [b for b in _measure(page, "#row_i1 .loc-chips button") if b["text"] == "1쪽 보기"]
            assert len(views) == 1 and 0 < views[0]["height"] < 40, views
            verdict = row.locator(".validity-verdict")
            expect(verdict).to_have_text("공식 DB 미확인")
            assert verdict.get_attribute("title") == LONG_VERDICT
            detail = row.get_by_role("button", name="상세 보기: 조회 범위 내에서 찾지 못한 재결례·해석례 인용: 조심 2019서9999, 2020. 3. 4. 결정")
            expect(detail).to_have_text("상세 보기")
            cell = _measure(page, "#row_i1 td:nth-child(2)")[0]
            assert cell["wordBreak"] == "keep-all" and cell["overflowWrap"] == "break-word", cell
            # 2열에 이미 있는 인용을 4열 '확인 대상'으로 되풀이하지 않는다. 일치 확인 행은 '확인 결과'로 적는다.
            expect(row.locator(".summary-target")).to_have_count(0)
            reason = row.locator(".summary-reason")
            expect(reason).to_have_text("의심 사유: 공식 DB에서 찾지 못했습니다. 원문으로 확인해 주세요.")
            assert reason.get_attribute("title") == STANDARD_REASON
            expect(row.locator(".summary-details")).to_contain_text(STANDARD_REASON)  # 전문은 상세 법리 의견에 남는다
            expect(table.locator("#row_i2 .summary-reason")).to_have_text("확인 결과: 공식 목록과 번호 일치")
            expect(table.locator("#row_i2 .validity-verdict")).to_have_text("공식 목록과 번호 일치")
            assert page.errors == []
        finally:
            browser.close()


def test_reference_section_is_plain_and_short():
    """⑤: 내부 코드·연결 점검·쪽 번호 나열 대신 읽은 범위와 읽지 못한 자료만 적는다."""
    with sync_playwright() as playwright:
        browser, page = _open(playwright)
        try:
            page.locator('.tabs [data-tab="review"]').click()
            outer = page.locator("#referenceStatus > details")
            expect(outer.locator("> summary")).to_have_text("주요 참고문헌 3건 대조 · 1건의 7쪽은 읽지 못함")
            outer.locator("> summary").click()
            section = outer.locator(".reference-section")
            expect(section.locator("h3")).to_have_text("주요 참고문헌 검토 결과")
            expect(section.locator(".reference-read-line")).to_contain_text("3건을 모두 읽었습니다")
            expect(section.locator(".warning-text")).to_have_text("1건의 7쪽은 읽지 못했습니다 (스캔 품질 낮음 7쪽)")
            for noise in ("VERIFIED_BLANK_PAGES", "연결 점검", "READY", "(RAG)", "색인은 검색 가능한"):
                expect(section).not_to_contain_text(noise)
            inventory = section.locator('details[data-ref-detail-key="inventory"]')
            expect(inventory.locator("> summary")).to_have_text("읽지 못한 쪽이 있는 자료 1건")
            inventory.locator("> summary").click()
            row = inventory.locator(".ref-list li")
            expect(row).to_have_count(1)
            expect(row.locator(".ref-name")).to_have_text("판례/분석보고서.pdf")
            expect(row.locator(".ref-count")).to_have_text("197쪽 중 7쪽")
            expect(row.locator(".ref-pages")).to_have_text("읽지 못한 쪽: 3, 13, 15쪽 외 4쪽")
            assert "120" in row.get_attribute("title")  # 쪽 번호 전체는 풍선말에 남긴다
            clean = section.locator('details[data-ref-detail-key="inventory-clean"]')
            expect(clean.locator("summary")).to_have_text("문제없이 읽은 자료 2건")
            expect(clean.locator(".ref-clean")).to_have_text("판례/평석집.pdf · 실무서/편람.pdf")
            expect(clean.locator(".ref-clean")).to_be_hidden()
        finally:
            browser.close()


def test_connection_record_is_shown_only_when_something_failed():
    """⑤의 한계: 목록 조회 실패나 호출 오류가 있으면 연결 기록을 보인다."""
    broken = {**LIBRARY, "status": "PARTIAL", "files_indexed": 2,
              "health": {**LIBRARY["health"], "listing_succeeded": True, "http_errors": 3}}
    with sync_playwright() as playwright:
        browser, page = _open(playwright, library=broken)
        try:
            page.locator('.tabs [data-tab="review"]').click()
            outer = page.locator("#referenceStatus > details")
            outer.locator("> summary").click()
            section = outer.locator(".reference-section")
            expect(section).to_contain_text("연결 점검")
            expect(section).to_contain_text("오류 3건")
            expect(section.locator(".reference-read-line")).to_contain_text("3건 중 2건을 읽었습니다")
            expect(section.locator(".reference-read-line")).to_contain_text("부분 처리")
        finally:
            browser.close()


def test_applicability_is_not_listed_as_unverified_scope():
    """⑥: 사건 적용 여부는 모든 사안에서 사람이 정하는 전제이므로 '확인하지 못한 범위'로 세지 않는다."""
    with sync_playwright() as playwright:
        browser, page = _open(playwright, unverified=[APPLICABILITY, PARTIAL_APPLICABILITY, PARTIAL_CONTENT, LOOKUP_FAILED])
        try:
            expect(page.locator(".run-status-line")).to_contain_text("2건을 확인하지 못했습니다")
            page.locator('.tabs [data-tab="review"]').click()
            card = page.locator("#unverifiedScopeContainer .unverified-card")
            expect(card.locator("summary strong")).to_have_text("확인하지 못한 범위 2건")
            card.locator("summary").click()
            expect(card.locator("li")).to_have_count(2)
            expect(card).to_contain_text("인용 내용을 원문과 대조하지 못함")
            expect(card).to_contain_text("대법원 2019다9 판결")
            expect(card).not_to_contain_text("사건 적용")
            # '사유 보기' 창도 같은 기준으로 센다.
            page.locator(".run-status-line").get_by_role("button", name="사유 보기").click()
            dialog = page.get_by_role("dialog", name="진행 상태: 일부 미확인")
            expect(dialog).to_contain_text("확인하지 못한 항목 2건")
            expect(dialog).not_to_contain_text("대법원 2020두1 판결")  # 원문이 확인된 인용은 미확인 목록에 올리지 않는다
        finally:
            browser.close()


def test_no_unverified_card_when_only_applicability_remains():
    """⑥: 적용성 판단만 남았으면 카드를 만들지 않는다."""
    with sync_playwright() as playwright:
        browser, page = _open(playwright, unverified=[APPLICABILITY, PARTIAL_APPLICABILITY])
        try:
            page.locator('.tabs [data-tab="review"]').click()
            expect(page.locator("#unverifiedScopeContainer .unverified-card")).to_have_count(0)
            expect(page.locator(".run-status-line")).to_contain_text("0건을 확인하지 못했습니다")
        finally:
            browser.close()


def test_tab_guides_are_one_sentence():
    """⑦: 탭 안내는 한 문장이고, 참고문헌 요약을 두 탭에 되풀이하지 않는다."""
    with sync_playwright() as playwright:
        browser, page = _open(playwright)
        try:
            page.locator('.tabs [data-tab="legal-claims"]').click()
            panel = page.locator('section[data-panel="legal-claims"]')
            expect(panel.locator("#tier3Title")).to_have_text("출처는 확인되지만 판례·법령의 취지나 참고자료와 어긋나는 주장입니다.")
            expect(panel.locator(".reference-status-brief")).to_have_count(0)
            expect(panel.locator(".reference-legend")).to_have_text("참고문헌은 판례·법령과 달리 법적 구속력은 없습니다.")
            row = panel.locator("#row_i3")
            assert [b["align"] for b in _measure(page, "#row_i3 .validity-verdict")] == ["center"]
            expect(row.locator(".summary-target")).to_have_count(0)
            expect(row.locator(".summary-verification")).to_contain_text("확인 필요 사항:")
            page.locator('.tabs [data-tab="review"]').click()
            expect(page.locator("#hallucinationTitle")).to_have_text("인용 오류·미확인 검토")
            expect(page.locator("#hallucinationSummary")).to_have_text(
                "검토할 인용·주장은 총 1건입니다(공식 DB 미확인 1건). 공식 DB 미확인은 없는 판례·결정이라는 뜻이 아니므로 원문으로 확인해 주세요.")
        finally:
            browser.close()
