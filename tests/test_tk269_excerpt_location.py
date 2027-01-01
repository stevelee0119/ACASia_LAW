"""TK-269: 의심 문구는 자르지 않고 서면의 문장 그대로, 적힌 위치와 함께 보인다(사용자 지시 2027-01-01). 자료는 합성이다."""
from __future__ import annotations

from packages.common.schemas import BBox, Block, NormalizedDocument, Page
from packages.verification_engine.ai_document_detector import AIDetectorResult, create_ai_detector_findings

LONG = ("이 사건은 단순히 한 건의 물품 대금 다툼에 머물지 않고, 1 계약 해석의 원칙이 무엇인지, 2 통지의 효력이 언제 생기는지, "
        + "3 대리권의 범위를 어디까지 볼 것인지, " * 8 + "4 손해의 범위가 어디까지인지를 함께 묻는 사안이다.")
PARAGRAPHS = ["서론. 사건의 개요", f"본 서면은 물품 대금에 관한 것이다. {LONG} 아래에서 차례로 본다."]


def _findings(snippet: str, bbox=None, reason: str = "[openai] 전형적인 도입 문구이다."):
    block = Block(block_id="b7", page=3, text=" ".join(PARAGRAPHS), block_type="paragraph", bbox=bbox,
                  attributes={} if bbox else {"lines": [{"text": p, "bbox": None} for p in PARAGRAPHS]})
    doc = NormalizedDocument(document_id="d1", filename="합성.hwpx", mime_type="application/hwp+zip", sha256="0" * 64,
                             pages=[Page(page_number=3, blocks=[block])])
    result = AIDetectorResult(verdict="UNCERTAIN", score=0.4, suspicious_excerpts=[{"snippet": snippet, "reason": reason}])
    return [f for f in create_ai_detector_findings(doc, result) if "참고 신호 문구" in f.title], block


def test_a_partial_quote_is_completed_to_the_sentence_in_the_document():
    (finding,), block = _findings("이 사건은 단순히 한 건의 물품 대금 다툼에 머물지 않고,")
    evidence = finding.evidence[0]
    assert evidence.excerpt == LONG and len(LONG) > 150
    assert block.text[slice(*evidence.span)] == LONG
    assert (evidence.block_id, evidence.page, finding.block_id, finding.page) == ("b7", 3, "b7", 3)
    assert "..." not in finding.detail and f'발췌: "{LONG}"' in finding.detail


def test_a_quote_over_two_sentences_keeps_both():
    (finding,), _ = _findings("물품 대금에 관한 것이다. 이 사건은 단순히 한 건의")
    assert finding.evidence[0].excerpt == f"본 서면은 물품 대금에 관한 것이다. {LONG}"


def test_a_quote_not_found_in_the_document_is_kept_as_given():
    (finding,), _ = _findings("가려진 이름이 든 문구라서 찾을 수 없는 문장")
    assert finding.evidence[0].excerpt == "가려진 이름이 든 문구라서 찾을 수 없는 문장"
    assert finding.block_id is None and "..." not in finding.detail


def test_the_reason_does_not_end_with_two_periods():
    (finding,), _ = _findings("이 사건은 단순히 한 건의 물품 대금")
    assert ".." not in finding.detail


def test_the_place_on_a_page_image_is_kept():
    box = BBox(10, 20, 300, 80)
    (finding,), _ = _findings("이 사건은 단순히 한 건의 물품 대금", bbox=box)
    assert finding.bbox == box
