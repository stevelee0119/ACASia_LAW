"""날짜 꼴 — 연·월·일이 모두 적힌 날짜.

`claim_engine.evidence_consistency`에 있던 꼴을 그대로 옮겼다(증거 정합성·법리 규칙이 함께 쓴다).
`claim_engine.chronology.DATE_RE`는 끝의 마침표를 날짜에 넣지 않는 다른 꼴이다. 하나로 모으는 일은
결과가 달라지는 변경이라 따로 한다(구조 개편 계획 2B 날짜).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from typing import List, Optional, Pattern

FULL_DATE_RE = re.compile(r"(?P<y>(?:19|20)\d{2})\s*[.\-년]\s*(?P<m>\d{1,2})\s*[.\-월]\s*(?P<d>\d{1,2})\s*[.일]?")

# ── 날짜의 역할 (구조 개편 계획 2B 개념 3) ──────────────────────────────────────────────
# 글에 적힌 날짜가 모두 '그 문장의 행위가 일어난 날'이나 '그 문서를 작성한 날'은 아니다.
#   - 괄호 속 날짜는 바로 앞 말을 풀이한다: '지급기한(2026. 3. 9.)', '유예기간(… 부터 … 까지)'.
#   - 날짜 바로 뒤에 전달 낱말이 붙으면 그 날짜는 문서를 보내거나 받은 날이다: '2026. 3. 2. 발송'.
# 규칙마다 '첫 날짜'를 집어 쓰면 이 둘을 행위일·작성일로 잘못 읽는다. 지적을 내지 않는다.
DELIVERY_ROLES = ("발송", "발신", "송부", "수령", "수신", "도달", "도착", "송달", "접수", "배달", "교부")
_OPENERS, _CLOSERS = "(（[", ")）]"


@dataclass(frozen=True)
class DatedMention:
    iso: Optional[str]    # 달력에 없는 날짜면 None
    raw: str
    start: int
    end: int
    bracketed: bool       # 괄호 속에 적혔다
    head: str             # 괄호 속 날짜가 풀이하는 말(괄호 바로 앞 낱말). 괄호 밖 날짜면 ""
    role: str             # 날짜 바로 뒤의 전달 낱말('발송'·'수령' …). 없으면 ""


def delivery_role(text: str, date_end: int) -> str:
    """날짜 바로 뒤(빈칸·'에'·'자' 건너)에 붙은 전달 낱말. 없으면 ""."""
    tail = (text or "")[date_end:date_end + 8].lstrip(" .")
    for lead in ("자 ", "에 ", "자", "에"):
        if tail.startswith(lead):
            tail = tail[len(lead):].lstrip()
            break
    return next((word for word in DELIVERY_ROLES if tail.startswith(word)), "")


def dated_mentions(text: str, *, pattern: Pattern[str] = FULL_DATE_RE) -> List[DatedMention]:
    """글의 날짜를 자리·괄호 여부·풀이하는 말·역할과 함께 낸다."""
    text = text or ""
    out: List[DatedMention] = []
    heads: List[str] = []      # 열려 있는 괄호마다 그 앞 낱말
    cursor = 0
    for found in pattern.finditer(text):
        for index in range(cursor, found.start()):
            char = text[index]
            if char in _OPENERS:
                before = text[:index].split()
                heads.append(before[-1] if before else "")
            elif char in _CLOSERS and heads:
                heads.pop()
        cursor = found.start()
        try:
            iso = date(int(found.group("y")), int(found.group("m")), int(found.group("d"))).isoformat()
        except ValueError:
            iso = None
        out.append(DatedMention(iso, found.group(0), found.start(), found.end(), bool(heads),
                                heads[-1] if heads else "", delivery_role(text, found.end())))
    return out
