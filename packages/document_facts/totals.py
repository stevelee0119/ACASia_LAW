"""합계 줄의 표지 — 줄이 합계를 적은 줄인지를 낱말로 가린다.

구조 개편 계획 2B 개념 2. '계'라는 글자가 줄 어딘가에 들어 있다는 것만으로는 합계 줄이 아니다
('계약서', '세금계산서', '통계'). 합계 표지는 낱말로 서 있어야 한다.

- 두 글자 넘는 표지(합계·총계·소계·총액 …)는 앞에 다른 말이 붙어도 된다('매출합계'). 뒤에는 '액·금·금액'이나
  조사만 붙을 수 있다('합계액은'). '합계표'·'총액제'처럼 다른 낱말로 이어지면 표지가 아니다.
- 한 글자 '계'는 앞뒤에 글자가 붙지 않고 홀로 서 있을 때만 표지다. 글자를 띄어 쓴 낱말('세 금 계 산 서')의
  한 글자도 표지가 아니다.

지적을 내지 않는다.
"""
from __future__ import annotations

import re
from typing import Optional

_WORDS = (r"공제\s*합계|공제\s*총액|공제\s*계|지급\s*총액|지급\s*계|총\s*금\s*액|총\s*합\s*계|합\s*계|총\s*계|소\s*계"
          r"|총\s*액|실지급액|차인지급액|총수령액")
_PARTICLE = r"(?:은|는|이|가|을|를|의|도|만|로|으로|에|와|과)"
TOTAL_WORD_RE = re.compile(
    rf"(?P<word>{_WORDS})(?:금\s*액|액|금)?(?={_PARTICLE}(?![가-힣])|[^가-힣]|$)"
    r"|(?<![가-힣A-Za-z0-9])(?P<single>계)(?![가-힣A-Za-z0-9])"
)
_HANGUL = ("가", "힣")
_ITEM_TAIL_PARTICLES = ("을", "를", "이", "가", "은", "는", "의", "에", "과", "와", "도", "만", "씩", "으로", "로", "인", "임", "입", ",")

# 표 칸의 합계 행 이름. 칸 '전체'가 합계 표현이어야 한다('설계비'·'계약금'·'회계감사비'의 '계'는 합계가 아니다).
_CELL_WORD = r"(?:합계|총계|소계|총액|총금액|총합계|지급총액|공제총액|공제합계)(?:액|금액)?"
TOTAL_CELL_LABEL_RE = re.compile(
    rf"^(?:[가-힣A-Za-z0-9·ㆍ.,~\-]{{0,10}}?{_CELL_WORD}|계|지급계|공제계|실지급액|차인지급액|총수령액)$")


def _is_hangul(char: str) -> bool:
    return bool(char) and _HANGUL[0] <= char <= _HANGUL[1]


def _letter_spaced(text: str, start: int, end: int) -> bool:
    """홀로 선 한 글자가 글자를 띄어 쓴 낱말의 일부인가(한 칸 띄고 한 글자짜리 마디가 앞이나 뒤에 이어진다).

    '500,000원 계'의 '원'은 숫자에 붙은 글자라 한 글자짜리 마디가 아니다.
    """
    before, after = text[:start], text[end:]
    prev_single = (len(before) >= 2 and before[-1] == " " and _is_hangul(before[-2])
                   and (len(before) == 2 or before[-3].isspace()))
    next_single = (len(after) >= 2 and after[0] == " " and _is_hangul(after[1])
                   and (len(after) == 2 or after[2].isspace()))
    return prev_single or next_single


def total_label(text: str) -> Optional["re.Match[str]"]:
    """글에서 처음 나오는 합계 표지. 없으면 None. 돌려준 것의 `group(0)`이 표지 글자, `start()`가 자리다."""
    for found in TOTAL_WORD_RE.finditer(text or ""):
        if found.group("single") and _letter_spaced(text, found.start(), found.end()):
            continue
        return found
    return None


def is_total_label(label: str) -> bool:
    """표 칸 하나가 합계·소계 행 이름인가. 괄호·공백·쌍점은 무시한다('합 계', '소계(1)', '1월분 합계')."""
    compact = "".join(ch for ch in str(label or "") if not ch.isspace() and ch not in "()（）[]:：")
    if not compact.isdigit():
        compact = compact.rstrip("0123456789")
    return bool(TOTAL_CELL_LABEL_RE.match(compact))


def amount_closes_line(line: str, amount_end: int) -> bool:
    """금액이 줄을 닫는가 — '이름 + 금액' 꼴의 내역 줄인가.

    금액 뒤에 조사나 쉼표가 붙어 글이 이어지면('… 22,000,000원을 지급하고 …') 그 금액은 문장의 성분이다.
    그런 줄은 내역 줄이 아니므로 합계와 견줄 항목으로 모으지 않는다. 금액 뒤의 괄호 풀이와 '정'은 허용한다.
    """
    tail = (line or "")[amount_end:].strip()
    while tail.startswith(("(", "（", "[")):
        close = min((i for i in (tail.find(")"), tail.find("）"), tail.find("]")) if i >= 0), default=-1)
        if close < 0:
            break
        tail = tail[close + 1:].strip()
    tail = tail.lstrip("정").strip(" .。;")
    return not tail or not tail.startswith(_ITEM_TAIL_PARTICLES)
