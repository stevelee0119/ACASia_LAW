"""TK-272: 긴 문서의 AI 작성 판정은 표본이 아니라 본문 전체를 나누어 검토한다.

사용자 지적(2027-01-01): "외부 AI 모델 표본 24000/45933자 … 전부 검사를 하지 않으면 탐지에 한계가 발생하는것 아니야?"
"""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from urllib.parse import urlsplit

import pytest
from playwright.sync_api import expect

from packages.common.schemas import Block, NormalizedDocument, Page
from packages.llm_router.input_contracts import valid_input_contract
from packages.verification_engine import ai_document_detector as module
from packages.verification_engine.ai_document_detector import create_ai_detector_findings, detect_ai_document
from test_tk171_overview_real_data import _handler, browser  # noqa: F401

LIMIT = 600
LINE = "원고는 {n}번째 공급분의 수량과 단가를 거래명세서에 따라 적었고 피고는 이를 확인하였습니다."


def _doc(lines, pages=4):
    size = -(-len(lines) // pages)
    made = [Page(page_number=i + 1, blocks=[Block(f"b{i}_{j}", t, i + 1) for j, t in enumerate(lines[i * size:(i + 1) * size])])
            for i in range(pages)]
    return NormalizedDocument("tk272", "긴 서면.txt", "text/plain", "synthetic", pages=made)


def _answer(provider, verdict, score, snippet=""):
    return SimpleNamespace(used=True, text="", parsed={
        "verdict": verdict, "ai_score": score, "reasons": [{"kind": "style", "text": f"{provider} 근거"}],
        "suspicious_excerpts": [{"snippet": snippet, "reason": "상투구"}] if snippet else []},
        executions=[SimpleNamespace(provider=provider, model=f"{provider}-m", error=None)])


class Router:
    """받은 구간에 표식이 있는지 보고 답하는 가짜 모델. flags: 공급자별로 의심하는 표식."""

    def __init__(self, flags, *, whole=False, fail_when=None):
        self.flags, self.whole, self.fail_when, self.seen = flags, whole, fail_when, []

    def has_available_provider(self, **kwargs):
        return True

    async def consult_all(self, role, request, **kwargs):
        assert valid_input_contract(request)
        text = json.loads(request.user)["document_sample_text"]
        self.seen.append((text, request))
        if self.fail_when and self.fail_when in text:
            return []
        out = []
        for provider, marks in self.flags.items():
            hit = next((m for m in marks if m in text), None)
            if self.whole:
                out.append(_answer(provider, "AI_FULL_GENERATION_LIKELY", 0.9))
            elif hit:
                out.append(_answer(provider, "AI_PARTIAL_GENERATION", 0.8, hit))
            else:
                out.append(_answer(provider, "UNCERTAIN", 0.2))
        return out


@pytest.fixture(autouse=True)
def small_segments(monkeypatch):
    monkeypatch.setattr(module, "get_settings", lambda: SimpleNamespace(authorship_max_chars=LIMIT))


def _lines(marks=None, count=60):
    lines = [LINE.format(n=i) for i in range(count)]
    for at, text in (marks or {}).items():
        lines[at] = text
    return lines


def test_every_line_reaches_the_models_once_and_segments_end_at_line_breaks():
    lines = _lines()
    router = Router({"a": [], "b": []})
    result = asyncio.run(detect_ai_document(_doc(lines), [], router=router))
    for line in lines:
        assert sum(line in text for text, _ in router.seen) == 1, line
    assert all(len(text) <= LIMIT for text, _ in router.seen)
    coverage = result.signals["coverage"]
    assert coverage["is_full_coverage"] and coverage["model_executed"]
    assert coverage["inspected_chars"] == coverage["total_chars"] and coverage["omitted_chars"] == 0
    assert coverage["sampling_mode"] == "segmented" and coverage["segment_count"] == len(router.seen) > 2


@pytest.mark.parametrize("at", [3, 17, 24, 38, 45, 57])
def test_ai_passage_is_found_wherever_it_is(at):
    mark = "본 사안을 다각적으로 조명해 보면 다음과 같이 세 가지 차원으로 정리할 수 있습니다."
    result = asyncio.run(detect_ai_document(_doc(_lines({at: mark})), [], router=Router({"a": [mark], "b": [mark]})))
    assert result.verdict == "AI_PARTIAL_GENERATION"
    assert [e["snippet"] for e in result.suspicious_excerpts] == [mark]
    flagged = [s for s in result.signals["segments"] if s["verdict"].startswith("AI_")]
    assert len(flagged) == 1
    page = at // 15 + 1
    assert flagged[0]["pages"][0] <= page <= flagged[0]["pages"][1]
    assert any("구간" in r and f"{flagged[0]['pages'][0]}" in r for r in result.reasons[:1])


def test_models_pointing_at_different_segments_do_not_make_a_verdict():
    result = asyncio.run(detect_ai_document(
        _doc(_lines({2: "가나다 표식 하나", 50: "라마바 표식 둘"})), [],
        router=Router({"a": ["가나다 표식 하나"], "b": ["라마바 표식 둘"]})))
    assert result.verdict == "UNCERTAIN"
    assert result.signals["decision_rule"] == "HELD_SEGMENT_DISAGREEMENT"


def test_whole_document_verdict_needs_every_segment():
    whole = asyncio.run(detect_ai_document(_doc(_lines()), [], router=Router({"a": [], "b": []}, whole=True)))
    assert whole.verdict == "AI_FULL_GENERATION_LIKELY" and whole.signals["coverage"]["is_full_coverage"]

    missing = asyncio.run(detect_ai_document(
        _doc(_lines({50: "응답하지 않는 구간"})), [],
        router=Router({"a": [], "b": []}, whole=True, fail_when="응답하지 않는 구간")))
    assert missing.verdict == "AI_PARTIAL_GENERATION"
    coverage = missing.signals["coverage"]
    assert not coverage["is_full_coverage"] and 0 < coverage["inspected_chars"] < coverage["total_chars"]
    assert coverage["inspected_chars"] + coverage["omitted_chars"] == coverage["total_chars"]
    assert coverage["reviewed_segments"] == coverage["segment_count"] - 1


def test_each_model_is_listed_once_and_findings_carry_the_segments():
    mark = "종합적으로 판단하건대 위와 같은 결론에 이르게 됩니다."
    doc = _doc(_lines({30: mark}))
    result = asyncio.run(detect_ai_document(doc, [], router=Router({"a": [mark], "b": [mark], "c": []})))
    assert [o["provider"] for o in result.signals["llm_opinions"]] == ["a", "b", "c"]
    assert result.signals["llm_verdicts"] == {"a": "AI_PARTIAL_GENERATION", "b": "AI_PARTIAL_GENERATION", "c": "UNCERTAIN"}
    main = next(f for f in create_ai_detector_findings(doc, result) if not f.advisory_only)
    assert "일부" in main.title and main.evidence[0].excerpt and mark in main.evidence[0].excerpt


def test_names_are_masked_before_the_document_is_cut():
    """이름표와 이름이 구간 경계에서 갈라져도 이름이 그대로 나가지 않는다: 자르기 전에 전문을 가린다."""
    calls = []

    def mask(text):
        calls.append(len(text))
        return text.replace("홍가상", "[성명_001]")

    lines = [LINE.format(n=i) + " 작성자 홍가상" for i in range(40)]
    router = Router({"a": [], "b": []})
    asyncio.run(detect_ai_document(_doc(lines), [], router=router, mask=mask))
    assert len(router.seen) > 2 and max(calls) > LIMIT * 2
    assert not any("홍가상" in text for text, _ in router.seen)
    assert all(text.count("[") == text.count("]") for text, _ in router.seen)


def test_text_without_any_break_is_still_fully_reviewed():
    doc = NormalizedDocument("x", "x.txt", "text/plain", "h", pages=[Page(1, blocks=[Block("b", "가" * (LIMIT * 3 + 5), 1)])])
    router = Router({"a": [], "b": []})
    result = asyncio.run(detect_ai_document(doc, [], router=router))
    assert sum(len(t) for t, _ in router.seen) == LIMIT * 3 + 5
    assert result.signals["coverage"]["is_full_coverage"]


def test_short_document_still_uses_one_request():
    router = Router({"a": [], "b": []})
    result = asyncio.run(detect_ai_document(_doc(_lines(count=5), pages=1), [], router=router))
    assert len(router.seen) == 1 and result.signals["coverage"]["sampling_mode"] == "full_text"
    assert "segments" not in result.signals


def test_screen_says_how_much_was_reviewed(browser):  # noqa: F811
    def doc(number, **coverage):
        return {"id": f"d{number}", "filename": f"긴서면{number}.pdf", "quarantined": False, "findings": [], "review_items": [],
                "claims": [], "engine_data": {}, "ai_detector_result": {
                    "verdict": "UNCERTAIN", "score": 0.2, "used_llm": True, "reasons": [], "signals": {
                        "coverage": {"total_chars": 45933, "rule_inspected_chars": 45933, "model_executed": True,
                                     "sampling_mode": "segmented", "segment_count": 2, **coverage}}}}

    result = {"status": "COMPLETED", "run_manifest": {}, "documents": [
        doc(1, inspected_chars=45933, omitted_chars=0, is_full_coverage=True, reviewed_segments=2),
        doc(2, inspected_chars=22900, omitted_chars=23033, is_full_coverage=False, reviewed_segments=1)]}
    base = _handler(True)
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    page.route("**/*", lambda route: route.fulfill(json=result)
               if urlsplit(route.request.url).path.endswith(("/result", "/results")) else base(route))
    page.goto("http://tk272.test/")
    page.keyboard.press("Escape")
    page.locator("#projectList button").first.click()
    page.locator('.tabs button[data-tab="ai-verification"]').click()
    cards = page.locator("#aiSummaryCards .card-item")
    expect(cards).to_have_count(2)
    cards.nth(0).locator("summary", has_text="점수와 검토 범위").click()
    expect(cards.nth(0)).to_contain_text("45933/45933자 · 대상 본문 전체, 2개 구간으로 나누어 모두 검토")
    expect(cards.nth(1).locator(".scope-limited")).to_be_visible()
    expect(cards.nth(1)).to_contain_text("2개 구간 중 1개만 답을 받았습니다")
    expect(page.locator("#aiSummaryCards")).not_to_contain_text("표본")


def test_place_is_told_by_order_when_the_document_has_no_pages():
    """DOCX처럼 쪽 정보가 없어 모두 1쪽으로 읽히는 서면은 '1쪽'이 아니라 몇 번째 구간인지로 적는다."""
    mark = "본 사안을 다각적으로 조명해 보면 다음과 같이 세 가지 차원으로 정리할 수 있습니다."
    result = asyncio.run(detect_ai_document(_doc(_lines({57: mark}), pages=1), [], router=Router({"a": [mark], "b": [mark]})))
    count = result.signals["coverage"]["segment_count"]
    assert f"({count}번째 구간)" in result.reasons[0] and "1쪽" not in " ".join(result.reasons)


def test_nothing_left_to_review_is_not_reported_as_full_coverage():
    doc = _doc(_lines(count=3), pages=1)
    result = asyncio.run(detect_ai_document(doc, [], router=Router({}),
                                            exclude_block_ids=[b.block_id for b in doc.body_blocks()]))
    assert not result.used_llm and not result.signals["coverage"]["is_full_coverage"]


def test_every_segment_passes_the_real_privacy_inspection(tmp_path, monkeypatch):
    """실제 가명 저장소와 입력 검사를 거쳐도 모든 구간이 공급자에게 간다. 이름은 어느 구간에도 그대로 나가지 않는다."""
    from packages.common.source_trace import model_input_renderer
    from packages.llm_router.privacy import inspect_request
    from packages.llm_router.token_attestation import has_token_attestation, valid_token_attestation
    from packages.pii_engine.engine import PIIEngine
    from packages.pii_engine.pseudonym import PseudonymStore

    engine = PIIEngine(PseudonymStore("tk272", root=tmp_path))
    lines = [f"{i}. 원고 홍길동은 010-1234-{5000 + i} 번호로 피고에게 연락하여 대금 지급을 요청하였습니다." for i in range(40)]
    router = Router({"a": [], "b": []})
    result = asyncio.run(detect_ai_document(_doc(lines), [], router=router, mask=model_input_renderer(engine, [])))
    assert len(router.seen) > 2 and result.signals["coverage"]["is_full_coverage"]
    for text, request in router.seen:
        assert "홍길동" not in text and "010-1234" not in text
        assert has_token_attestation(request) and valid_token_attestation(request)
        assert inspect_request(request)["status"] != "BLOCKED"
