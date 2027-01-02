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
