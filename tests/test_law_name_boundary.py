"""법령 이름의 경계 — 제목 줄과 부사·접속어는 이름에 붙지 않는다(구조 개편 2B, TK-287 원인 4)."""
import pytest

from packages.document_engine import parse_document
from packages.document_facts.sections import is_label_line, label_line_ends
from packages.legal_engine.citation_extractor import extract_citations, extract_from_text
from packages.legal_engine.normalize import canonical_law_name, outside_law_name


def _names(text):
    return [c.law_name.replace(" ", "") for c in extract_from_text(text)]


@pytest.mark.parametrize("word", ["이와달리", "엄연히", "마찬가지로", "비로소", "이미", "종래", "이번", "돌이켜보건대"])
def test_adverb_before_a_law_name_is_not_part_of_it(word):
    assert outside_law_name(word) or word.endswith("로")       # '-로'는 조사로 이미 끊긴다
    assert _names(f"{word} 항만운송사업법 제9조가 적용됩니다.") == ["항만운송사업법"]


def test_pointing_phrase_before_a_rule_name_is_not_part_of_it():
    assert _names("이 사건 출장비정산규정 제4조가 적용됩니다.") == ["출장비정산규정"]


@pytest.mark.parametrize("name", ["제주4·3사건 진상규명 및 희생자 명예회복에 관한 특별법", "화물자동차 운수사업법",
                                  "이자제한법", "현재가치 산정법", "먼저살피기 특례법"])
def test_words_inside_a_law_name_stay(name):
    assert _names(f"{name} 제2조가 적용됩니다.") == [name.replace(" ", "")]
    if not any(ch.isdigit() for ch in name):
        assert canonical_law_name(name).replace(" ", "") == name.replace(" ", "")


def test_label_line():
    assert is_label_line("적용 법조") and is_label_line("결 론")
    assert not is_label_line("피고는 이를 지급하였습니다.")
    assert not is_label_line("공공기관의 정보공개에 관한")      # 이름이 다음 줄로 이어진다
    assert not is_label_line("원고는 이 사건 처분 당시 시행되던 규정에 따라 적법하게 신청하였고")  # 길다


def test_label_line_ends_needs_a_narrow_line_after_a_finished_sentence():
    text = "피고는 대금을 지급하였습니다. 적용 법조 항만운송사업법 제9조가 적용됩니다."
    wide = {"bbox": (70.0, 100.0, 500.0, 110.0)}
    lines = [dict(wide, text="피고는 대금을 지급하였습니다."), {"text": "적용 법조", "bbox": (70.0, 115.0, 120.0, 125.0)},
             dict(wide, text="항만운송사업법 제9조가 적용됩니다.")]
    assert label_line_ends(text, lines) == [text.index("항만운송사업법")]
    full = [lines[0], dict(wide, text="적용 법조"), lines[2]]       # 단을 채운 줄은 줄바꿈일 뿐이다
    assert label_line_ends(text, full) == []
    assert label_line_ends(text, [{"text": "적용 법조"}]) == []       # 좌표 없는 줄은 보지 않는다


@pytest.mark.parametrize("heading", ["4. 적용 법조", "다. 근거 규정", "적용 법조"])
def test_heading_block_does_not_join_the_next_law_name(tmp_path, heading):
    path = tmp_path / "brief.txt"
    path.write_text("\n\n".join(["준 비 서 면", "피고는 다음과 같이 변론을 준비합니다.", heading,
                                 "항만운송사업법 제9조는 등록 요건을 정하고 있습니다."]), encoding="utf-8")
    doc = parse_document(str(path), document_id="D", filename="brief.txt", mime_type="text/plain", sha256="x")
    assert [c.law_name for c in extract_citations(doc)] == ["항만운송사업법"]


def test_law_name_split_across_blocks_still_joins(tmp_path):
    path = tmp_path / "brief.txt"
    path.write_text("\n\n".join(["준 비 서 면", "원고는 이 사건 처분이 공공기관의 정보공개에 관한",
                                 "법률 제9조 제1항에 어긋난다고 주장합니다."]), encoding="utf-8")
    doc = parse_document(str(path), document_id="D", filename="brief.txt", mime_type="text/plain", sha256="x")
    assert [c.law_name for c in extract_citations(doc)] == ["공공기관의 정보공개에 관한 법률"]
