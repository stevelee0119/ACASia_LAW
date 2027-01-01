"""서면 속 위치를 '제1장 제2절'로 적는다. 쪽 번호가 없는 한글·워드 파일에서 쓴다(TK-266)."""
from __future__ import annotations

import re
from typing import List, Tuple

_LEVELS = "편장절관항"
_NUMBERED_RE = re.compile(r"^\s*제\s*(\d+)\s*([편장절관])(?![가-힣])")
_TOPIC_RE = re.compile(r"^\s*(?:심층\s*)?(쟁점|논점|주장)\s*(\d+)(?![가-힣\d])")
_NAMED_RE = re.compile(r"^\s*(서론|머리말|결론|맺음말|보론|목\s*차)\s*$")
_FINITE_END_RE = re.compile(r"다\s*\.?\s*$")


class SectionPath:
    """문단을 차례로 읽으며 지금 있는 장·절을 들고 있는다."""

    def __init__(self) -> None:
        self._parts: List[Tuple[int, str]] = []

    def read(self, paragraph: str) -> None:
        text = paragraph[:200]
        if (named := _NAMED_RE.match(text)):
            self._parts = [(0, re.sub(r"\s", "", named[1]))]
            return
        if (numbered := _NUMBERED_RE.match(text)):
            if _FINITE_END_RE.search(paragraph):        # '제1장에서 본 …하였다' 같은 본문 문장
                return
            level, label = _LEVELS.index(numbered[2]), f"제{numbered[1]}{numbered[2]}"
        elif (topic := _TOPIC_RE.match(text)):
            level, label = len(_LEVELS), f"{topic[1]} {topic[2]}"
        else:
            return
        self._parts = [p for p in self._parts if p[0] < level and p[1][0] == "제"] + [(level, label)]

    def __str__(self) -> str:
        return " ".join(label for _, label in self._parts)
