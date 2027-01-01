"""TK-285: 이름표·직함이 겹치거나 이름이 나열되는 서명란·당사자 표시의 가명 처리.

지어낸 이름만 쓴다. 확인하는 것은 세 가지다.
1. 이름은 모두 가려진다(나열된 둘째 이후 이름 포함).
2. 직함·이름표·일반 낱말은 가려지지 않는다.
3. 가린 글을 보내기 전 검사가 다시 훑어도 남는 이름 검출이 없다(남으면 모델 호출 전체가 막힌다).
"""
import pytest

from packages.pii_engine.detector import detect
from packages.pii_engine.engine import PIIEngine
from packages.pii_engine.pseudonym import PseudonymStore

NAMES = ("김철수", "이영희", "박민수")


def _mask(tmp_path, text):
    return PIIEngine(PseudonymStore("tk285", root=tmp_path)).mask_text(text)


def _residual(result):
    found = detect(result.masked_text, _trusted_spans=frozenset(result.token_spans))
    return [m.text for m in found if m.kind == "PERSON" and m.confidence >= 0.6]


def _check(tmp_path, text, kept):
    result = _mask(tmp_path, text)
    masked = result.masked_text
    for name in NAMES:
        assert name not in masked, f"이름이 남았다: {masked!r}"
    for word in kept:
        assert word in masked, f"가리면 안 되는 낱말이 가려졌다({word}): {masked!r}"
    assert _residual(result) == [], f"가린 글에서 다시 잡힌다: {masked!r}"
    return masked


# 1. 직함이 겹치는 서명란: 이름만 가려지고, 가린 글을 다시 훑어도 직함이 이름으로 잡히지 않는다.
@pytest.mark.parametrize("text, kept", [
    ("원고 소송대리인 변호사 김철수 담당변호사 이영희 (인)", ("소송대리인", "변호사", "담당변호사")),
    ("소송대리인 변호사 김철수, 이영희", ("소송대리인", "변호사")),
    ("변호인 변호사 김철수", ("변호인", "변호사")),
    ("피고 대리인 변호사 김철수 (인)", ("대리인", "변호사")),
    ("원고 대표 이사 김철수", ("대표", "이사")),
    ("원고 대표 김철수", ("대표",)),
    ("원고 대표이사 김철수 대리인 변호사 이영희", ("대표이사", "대리인", "변호사")),
    ("법무법인 가나 담당 변호사 김철수", ("변호사",)),
])
def test_stacked_titles_mask_only_the_names(tmp_path, text, kept):
    _check(tmp_path, text, kept)


# 2. 이름 나열: 둘째 이후 이름도 가려진다.
@pytest.mark.parametrize("text, kept", [
    ("담당변호사 김철수 이영희", ("담당변호사",)),
    ("담당변호사 김철수, 이영희", ("담당변호사",)),
    ("담당변호사 김철수 이영희 박민수", ("담당변호사",)),
    ("담당변호사 김철수 이영희 (인)", ("담당변호사", "(인)")),
    ("담당변호사 김철수\n이영희", ("담당변호사",)),
    ("담당변호사 김철수·이영희", ("담당변호사",)),
    ("법무법인 가나 담당변호사 김철수, 이영희, 박민수 (인)", ("담당변호사", "(인)")),
    ("원고 김철수, 이영희, 박민수", ("원고",)),
    ("원고 김철수 및 이영희", ("원고", "및")),
    ("증인 김철수·이영희", ("증인",)),
    ("피고 김철수 외 2", ("피고", "외 2")),
])
def test_listed_names_are_all_masked(tmp_path, text, kept):
    _check(tmp_path, text, kept)


# 3. 이름 뒤의 일반 낱말은 이름으로 삼키지 않는다.
@pytest.mark.parametrize("text, kept", [
    ("담당변호사 김철수 귀하", ("귀하",)),
    ("담당변호사 김철수\n서울중앙지방법원 귀중", ("서울중앙지방법원", "귀중")),
    ("담당변호사 김철수 (인)\n첨부서류", ("첨부서류",)),
    ("담당변호사 김철수\n입증방법", ("입증방법",)),
    ("담당변호사 김철수\n소명자료", ("소명자료",)),
    ("원고 김철수 주장 요지", ("주장", "요지")),
    ("피고 김철수, 소유 부동산", ("소유", "부동산")),
    ("원고 김철수, 피고 이영희", ("원고", "피고")),
    ("증인 김철수, 참고인 이영희", ("증인", "참고인")),
])
def test_words_after_a_name_are_not_swallowed(tmp_path, text, kept):
    _check(tmp_path, text, kept)


def test_single_lawyer_name_result_is_unchanged(tmp_path):
    assert _mask(tmp_path, "담당변호사 김철수").masked_text == "담당변호사 [PERSON_001]"
    assert _mask(tmp_path, "소송대리인 변호사 김철수 (인)").masked_text == "소송대리인 변호사 [PERSON_001] (인)"


@pytest.mark.parametrize("filler", ["\t", " ", " \t", "\n ", ", ", " 및 "])
def test_long_runs_of_separators_after_a_name_stay_fast(filler):
    """이어 적은 이름을 찾는 규칙이 이름 뒤의 긴 공백·구분자 반복에서 느려지지 않는다(입력 길이에 비례)."""
    from time import perf_counter

    def seconds(size):
        text = "담당변호사 김철수" + filler * size + "끝"
        best = float("inf")
        for _ in range(3):
            started = perf_counter()
            detect(text)
            best = min(best, perf_counter() - started)
        return best

    small, large = seconds(4000), seconds(32000)
    assert large < 5.0
    assert large < max(small, 0.005) * 40          # 길이 8배에 시간 40배 미만(제곱이면 64배)

