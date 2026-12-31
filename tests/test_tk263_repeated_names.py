"""TK-263: 당사자 표시와 함께 가린 이름은 표시 없이 다시 나와도 가린다."""
import pytest

from packages.common.schemas import Block, NormalizedDocument, Page
from packages.pii_engine.engine import PIIEngine
from packages.pii_engine.pseudonym import PseudonymStore


@pytest.fixture
def engine(tmp_path):
    return PIIEngine(PseudonymStore("names", root=tmp_path))


@pytest.mark.parametrize("text,name", [
    ("원고 서리온은 피고에게 금원을 대여하였다. 그 뒤 서리온은 변제를 독촉하였다.", "서리온"),
    ("피고인 채온율은 이를 부인한다.\n근무표의 작성자는 채온율이다. 채온율의 진술과 다르다.", "채온율"),
    ("성명: 모채린\n담당자 확인란에는 모채린, 다른 직원의 서명이 있다.", "모채린"),
    ("신청인 문가온\n\n문가온이 제출한 자료와 문가온에게 보낸 통지", "문가온")])
def test_name_seen_with_a_label_is_masked_everywhere(engine, text, name):
    result = engine.mask_text(text)
    assert name not in result.masked_text
    assert len({token for token, kind in result.replacements.items() if kind == "PERSON"}) == 1
    for start, end, token in result.token_spans:
        assert result.masked_text[start:end].strip("[]") == token


def test_name_is_masked_in_a_later_sentence_sent_alone(engine):
    doc = NormalizedDocument("d", "b.txt", "text/plain", "h", pages=[Page(1, blocks=[
        Block("b1", "원고 서리온은 피고에게 금원을 대여하였다.", 1)])])
    engine.mask_document(doc)
    assert "서리온" not in engine.mask_text("서리온은 변제기가 지났다고 주장한다.").masked_text


def test_name_in_another_block_of_the_document_is_masked(engine):
    doc = NormalizedDocument("d", "b.txt", "text/plain", "h", pages=[Page(1, blocks=[
        Block("b1", "서리온이 작성한 확인서이다.", 1), Block("b2", "원고 서리온", 1)])])
    assert all("서리온" not in block["text"] for block in engine.mask_document(doc).blocks)


@pytest.mark.parametrize("text,kept", [
    ("원고 처분은 위법하다. 이 사건 처분의 경위를 본다. 처분은 취소되어야 한다.", "처분의 경위"),
    ("피고 해임 통보. 원고에 대하여 한 해임은 무효이다.", "해임은 무효"),
    ("원고 서리온은 주장한다. 서리온상사는 별개의 회사이다.", "서리온상사"),
    ("원고 서리온은 주장한다. 최서리온은 다른 사람이다.", "최서리온"),
    ("고 소 인 고소인\n고소인은 피고소인을 처벌하여 달라고 한다.", "고소인은 피고소인을"),
    ("반소원고 반소피고는 답변하였다. 반소피고는 반소원고에게 금원을 지급하라.", "반소피고는 반소원고에게"),
    ("원고 표기는 다르다. 이 두 표기는 단위만 바꾸었다.", "두 표기는"),
    ("상속인 전원이 동의하였다. 그 밖의 전원이 출석하였다.", "밖의 전원이"),
    ("피상속인 유족이 신청하였다. 유족이 아닌 자", ". 유족이 아닌"),
    ("대금은 서리온에게 지급되었다.", "서리온에게")])
def test_ordinary_words_and_longer_names_are_left_alone(engine, text, kept):
    assert kept in engine.mask_text(text).masked_text


def test_names_from_another_run_are_not_carried_over(tmp_path):
    PIIEngine(PseudonymStore("names", root=tmp_path)).mask_text("원고 서리온은 주장한다.")
    text = "서리온이라는 상호의 가게가 있다."
    assert PIIEngine(PseudonymStore("names", root=tmp_path)).mask_text(text).masked_text == text


ROLES = """피고소인 피고발인 피항소인 피상고인 항고인 피항고인 재항고인 참가인 보조참가인 독립당사자참가인 소송참가인 반소원고 반소피고
재심원고 재심피고 재심청구인 심판청구인 이의신청인 진정인 피진정인 징계혐의자 피징계자 심의대상자 소청인 감정인 전차인 하수급인 주채무자
피후견인 상속인 피상속인 유언자 수증자 수유자 망인 사건본인 청구외 소외인 신고인 피신고인 신고자 가해자 가해학생 피해학생 압류채권자 가압류채권자
경매신청인 회생채무자 파산관재인 처분상대방""".split()


@pytest.mark.parametrize("role", ROLES)
@pytest.mark.parametrize("form", ["{}: 정해원 (전 팀장)", "{} 정해원은 이를 다투었다.", "{}\n정해원"])
def test_name_after_a_procedural_role_is_masked(engine, role, form):
    masked = engine.mask_text(form.format(role)).masked_text
    assert "정해원" not in masked and role in masked


@pytest.mark.parametrize("text", ["피고 2 박준호는 다투었다.", "원고 1. 박준호", "피 고 3. 박준호\n주소", "피고1 박준호는 다투었다."])
def test_name_after_a_numbered_party_is_masked(engine, text):
    assert "박준호" not in engine.mask_text(text).masked_text


@pytest.mark.parametrize("text", [
    "피고소인 조사를 마쳤다.", "상속인 전원 동의가 필요하다.", "상속인 유류분 반환을 구한다.", "보조참가인 신청은 적법하다.", "반소피고 주장은 이유 없다.",
    "가해학생 조치 결정을 다툰다.", "피고 2 기각", "원고 1 청구는 이유 없다.", "신고인 보호 의무가 있다.", "항고인 주장과 같다."])
def test_ordinary_word_after_a_role_is_kept(engine, text):
    assert engine.mask_text(text).masked_text == text
