"""소제목과 문단 경계 — 블록 글에서 제목 줄을 가리고, 합쳐진 블록을 원래 문단으로 되돌린다.

`claim_engine.chronology`에 있던 것을 그대로 옮겼다(사건 추출과 인용 추출이 함께 쓴다).
"""
from __future__ import annotations

import re
import unicodedata
from typing import List, Tuple

_STRUCTURE_HEADING_RE = re.compile(r"^\s*(?:제\s*\d+\s*[장절관편]|(?:심층\s*)?(?:쟁점|논점|주장)\s*\d+|목\s*차)(?![가-힣])")
_NUMBERED_RE = re.compile(r"^\s*(?:[ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩIVX]+|\d{1,2}|[가-하]|[(（]?\d{1,2}[)）]|[①-⑳])\s*[.)]?\s+")
_TRAILING_DATE_RE = re.compile(r"[(（][^()（）]*\d{1,2}\s*\.[^()（）]*[)）]\s*$")
_FINITE_END_RE = re.compile(r"(?:다|요|까|음|함|됨|임)\s*[.?!。]?\s*$")


def is_heading(text: str) -> bool:
    """장·절 제목, 목차 줄, 날짜를 괄호로 덧붙인 번호 제목. 서술어로 끝나는 문장은 제목이 아니다."""
    stripped = text.strip()
    if _FINITE_END_RE.search(stripped):
        return False
    if _STRUCTURE_HEADING_RE.match(stripped):
        return True
    return len(stripped) <= 120 and bool(_NUMBERED_RE.match(stripped) and _TRAILING_DATE_RE.search(stripped))


# 뒤 낱말로 이어지는 끝(…의 / …에 관한): 이름이 다음 줄로 넘어간 것일 수 있다.
_CONTINUING_WORDS = ("관한", "대한", "위한", "따른", "및", "등", "또는")
LABEL_LINE_LENGTH = 20


def is_label_line(text: str) -> bool:
    """혼자 한 블록을 이루는 아주 짧은 표지 줄인가('관련 법령', '결 론', '청 구 원 인').

    서술어로 끝나는 문장, 다음 줄로 이어지는 끝(…의·…에 관한), 닫히지 않은 낫표가 있는 줄은 표지가 아니다.
    """
    stripped = text.strip()
    if not stripped or len(stripped) > LABEL_LINE_LENGTH or "\n" in stripped or _FINITE_END_RE.search(stripped):
        return False
    if stripped[-1] in "의에과와,·" or stripped.split()[-1] in _CONTINUING_WORDS:
        return False
    return stripped.count("「") == stripped.count("」") and stripped.count("『") == stripped.count("』")


_SENTENCE_STOPS = (".", "。", "?", "!", ":")
NARROW_LINE_SHARE = 0.6


def label_line_ends(text: str, lines: object, is_label=is_label_line) -> List[int]:
    """좌표가 있는 줄(PDF)로 이루어진 블록에서, 본문에 섞여 합쳐진 표지 줄 바로 다음 줄이 시작하는 위치.
    표지 줄이 블록의 마지막 줄이면 블록의 끝(len(text))을 준다 — 다음 블록이 그 표지의 본문이다.

    표지 줄은 (1) 앞 줄이 문장으로 끝났고 (2) 단의 너비를 채우지 않으며(가장 넓은 줄의 60% 미만) (3) 제목 꼴인 줄이다.
    너비를 채운 줄은 문단 안에서 줄이 바뀐 것이므로 표지가 아니다.
    """
    if not isinstance(lines, list) or len(lines) < 2 or not all(
            isinstance(item, dict) and item.get("bbox") and item.get("text") for item in lines):
        return []
    widest = max(item["bbox"][2] - item["bbox"][0] for item in lines)
    out, cursor, previous = [], 0, ""
    for index, item in enumerate(lines):
        line = unicodedata.normalize("NFKC", item["text"]).strip()
        start = text.find(line, cursor)
        if start < 0:
            return []
        if out and out[-1] is None:
            out[-1] = start
        cursor = start + len(line)
        narrow = item["bbox"][2] - item["bbox"][0] < widest * NARROW_LINE_SHARE
        if narrow and is_label(line) and (not previous or previous.endswith(_SENTENCE_STOPS)):
            out.append(None)
        previous = line
    return [len(text) if offset is None else offset for offset in out]


def paragraph_spans(text: str, lines: object) -> List[Tuple[int, int]]:
    """파서가 여러 문단을 한 블록으로 합쳤으면 원래 문단 경계로 되돌린다.

    좌표가 있는 줄(PDF)은 눈에 보이는 줄일 뿐 문단이 아니므로 나누지 않는다.
    """
    whole = [(0, len(text))]
    if not isinstance(lines, list) or not lines or not all(
            isinstance(item, dict) and item.get("bbox") is None and item.get("text") for item in lines):
        return whole
    spans, cursor = [], 0
    for item in lines:
        # 합치는 단계가 글자를 정규화하므로('①'→'1') 같은 방식으로 맞춰 찾는다.
        line = unicodedata.normalize("NFKC", item["text"]).strip()
        start = text.find(line, cursor)
        if start < 0:
            return whole
        cursor = start + len(line)
        spans.append((start, cursor))
    return spans
