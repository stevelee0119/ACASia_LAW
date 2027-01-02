"""합계 줄의 표지와 내역 줄 — 구조 개편 2B 개념 2(TK-287 원인 1).

'계'라는 글자가 들어 있다는 것만으로 합계 줄로 보면 안 된다. 합계 표지는 낱말로 서 있어야 하고,
합계와 견줄 내역은 '이름 + 금액' 꼴의 줄이어야 한다(금액이 문장 성분인 줄은 내역이 아니다).
"""
import hashlib

import pytest

from packages.claim_engine.calculation import CalculationEngine, parse_amounts
from packages.document_engine import parse_document
from packages.document_facts.totals import amount_closes_line, is_total_label, total_label


@pytest.mark.parametrize("line,label", [
    ("합계 4,000,000원", "합계"),
    ("합 계 금 4,000,000원", "합 계"),
    ("계 4,000,000원", "계"),
    ("(계) 4,000,000원", "계"),
    ("소계(1) 900,000원", "소계"),
    ("3월분 합계: 900,000원", "합계"),
    ("급식비합계 900,000원", "합계"),
    ("합계액은 900,000원", "합계액"),
    ("식대 500,000원 계 900,000원", "계"),
])
def test_total_label_is_found_when_it_stands_as_a_word(line, label):
    found = total_label(line)
    assert found is not None and found.group(0) == label


@pytest.mark.parametrize("line", [
    "도급계약서 4,000,000원",
    "전자세금계산서 900,000원",
    "통계자료 구입비 900,000원",
    "회계법인 수수료 900,000원",
    "설계용역비 900,000원",
    "계좌 입금액 900,000원",
    "전 자 세 금 계 산 서 900,000원",
    "매출처별 세금계산서합계표 900,000원",
    "총액제 약정금 900,000원",
])
def test_letters_inside_another_word_are_not_a_total_label(line):
    assert total_label(line) is None


def test_cell_label_keeps_its_rule():
    assert is_total_label("합 계") and is_total_label("소계(2)") and is_total_label("3월분 합계") and is_total_label("계")
    assert not is_total_label("설계용역비") and not is_total_label("도급계약금") and not is_total_label("회계감사비")


@pytest.mark.parametrize("line,closes", [
    ("식대 500,000원", True),
    ("2. 숙박비: 400,000원 (영수증 첨부)", True),
    ("교통비 금 300,000원정", True),
    ("선급금 500,000원을 먼저 보냈고", False),
    ("보증금은 500,000원, 월세는 따로 정하였고", False),
])
def test_amount_closes_line_only_in_itemised_lines(line, closes):
    amount = parse_amounts(line)[0]
    assert amount_closes_line(line, amount.end) is closes


def _calc_findings(tmp_path, body: str):
    path = tmp_path / "doc.txt"
    path.write_text("준 비 서 면\n사 건 2026가단200002 용역비\n\n" + body + "\n", encoding="utf-8")
    doc = parse_document(str(path), document_id="D", filename=path.name, mime_type="text/plain",
                         sha256=hashlib.sha256(path.read_bytes()).hexdigest())
    return [f for f in CalculationEngine().verify_document(doc) if (f.rule_id or "").startswith("CALC.SUM")]


def test_itemised_lines_with_wrong_total_are_flagged(tmp_path):
    body = "2. 비용 명세\n\n도급계약 선급금 500,000원\n전자세금계산서 발행분 400,000원\n설계용역비 300,000원\n합계 1,500,000원"
    assert _calc_findings(tmp_path, body)


def test_itemised_lines_with_right_total_are_quiet(tmp_path):
    body = "2. 비용 명세\n\n도급계약 선급금 500,000원\n전자세금계산서 발행분 400,000원\n설계용역비 300,000원\n합계 1,200,000원"
    assert not _calc_findings(tmp_path, body)


def test_lines_without_a_total_are_not_summed(tmp_path):
    """합계 줄이 없다. '계약'·'계산서'의 '계' 때문에 어느 줄이 합계 줄이 되어서는 안 된다."""
    body = "2. 비용 명세\n\n식대 500,000원\n숙박비 400,000원\n도급계약 선급금 300,000원\n\n위 돈은 모두 지급되었습니다."
    assert not _calc_findings(tmp_path, body)


def test_amounts_inside_sentences_are_not_line_items(tmp_path):
    body = ("2. 경과\n\n신청인은 2025. 4. 1. 상대방에게 선급금 500,000원을 먼저 보냈습니다.\n\n"
            "상대방은 같은 달 20일 신청인에게 자재비 400,000원을 돌려주었습니다.\n\n"
            "그런데 상대방은 받은 돈의 합계가 2,000,000원이라고 합니다.")
    assert not _calc_findings(tmp_path, body)
