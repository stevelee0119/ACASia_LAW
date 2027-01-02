"""증거 목록 구역과 줄의 역할 — 호증 번호로 시작하는 줄이 목록 줄인지, 본문 언급인지, 소제목인지 가린다.

구조 개편 계획 2B 개념 1. 여러 규칙이 저마다 목록 머리글 어휘를 두고 있던 것을 여기 한 벌로 모은다.
지적을 내지 않는다. 줄의 역할만 돌려준다.

판단의 근거는 글자 하나가 아니라 줄의 자리와 꼴이다.
- 머리글: '증거·서증·입증·소명·첨부'와 '목록·내역·명세·자료·방법·서류'의 조합이 줄 전체를 이룬다.
- 머리글이 없어도 호증으로 시작하는 목록 꼴 줄이 셋 넘게 잇따르면 그 줄들은 목록 구역이다.
- 구역 밖에서 호증으로 시작하는 줄이 문장으로 끝나면 본문 언급, 항목 기호로 시작하고 바로 뒤에 서술 문단이
  이어지면 소제목이다.
"""
from __future__ import annotations

import re
from typing import List, Optional, Sequence, Tuple

from .dates import FULL_DATE_RE
from .exhibits import parse_exhibits

HEADING = "heading"          # 목록 구역의 머리글
HEADING_TAIL = "heading_tail"  # 문단 끝에 머리글이 붙은 본문 문단(문단 복원이 머리글을 앞 문단에 이은 것)
ITEM = "item"                # 목록 구역 안의 목록 줄
LOOSE_ITEM = "loose_item"    # 구역 밖에 홀로 있는 목록 꼴 줄(옛 행동 그대로 목록 줄 후보로 둔다)
MENTION = "mention"          # 호증으로 시작하는 본문 문장
DATED_MENTION = "dated_mention"  # 본문 문장이지만 '호증 이름 작성일' 꼴로 목록 줄의 내용을 담은 것
SUBHEADING = "subheading"    # 호증으로 시작하는 본문 소제목
OTHER = "other"

_SP = r"\s*"


def _spaced(word: str) -> str:
    return _SP.join(word)


_SUBJECT = "|".join(_spaced(word) for word in ("입증", "증거", "서증", "소명", "증빙", "첨부"))
# '증거설명서'는 서면의 표제다. 그 아래가 모두 목록은 아니므로 머리글로 보지 않는다
_FORM = "|".join(_spaced(word) for word in ("방법", "목록", "서류", "자료", "내역", "명세서", "명세", "일람표", "일람"))
_LEAD = "|".join(_spaced(word) for word in ("제출", "최종", "별지", "첨부", "별첨"))
_MARK = (r"(?:(?:\d{1,2}|[가-하]|[ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩIVX]{1,4})\s*[.)]|\(\s*(?:\d{1,2}|[가-하])\s*\)"
         r"|\[\s*(?:\d{1,2}|[가-하])\s*\]|[①-⑳]|[■□▶◆◇○●※])")
_OPEN = r"[\[【<〈《(]"
_CLOSE = r"[\]】>〉》)]"
_BARE = "|".join(_spaced(word) for word in ("증거", "서증"))
# '증거 목록' 꼴, 또는 꾸밈말이 붙은 '제출 증거'·'첨부 서증' 꼴(꾸밈말 없는 '증거' 한 낱말은 머리글이 아니다)
_TERM = (rf"(?:(?:(?:{_LEAD}){_SP}){{0,2}}(?:(?:{_SUBJECT}){_SP}){{1,2}}(?:{_FORM})"
         rf"|(?:(?:{_LEAD}){_SP}){{1,2}}(?:{_BARE}))")
# 줄 전체가 머리글이어야 한다: 앞의 항목 기호·괄호, 뒤의 괄호 부연·쌍점 부연까지만 허락한다
EXHIBIT_LIST_HEADING_RE = re.compile(
    rf"^\s*(?:{_MARK}\s*){{0,3}}{_OPEN}?\s*"
    rf"{_TERM}(?:\s*(?:및|·|,|/)\s*{_TERM})?"
    rf"\s*{_CLOSE}?(?:\s*\([^)]*\))*(?:\s*[:：\-–—]\s*.*)?\s*$"
)
# 문장이 끝난 뒤 문단 끝에 머리글만 남은 꼴('… 하였다. 입 증 방 법')
_HEADING_TAIL_RE = re.compile(rf"[.!?。]\s+(?:{_MARK}\s*){{0,3}}{_OPEN}?\s*(?P<head>{_TERM})\s*{_CLOSE}?\s*$")
_BULLET_RE = re.compile(r"^(?:\d{1,2}\s*[.)]|\(\s*(?:\d{1,2}|[가-하])\s*\)|[-*•·]\s*|[가-하]\s*[.)]|[①-⑳]\s*)")
# 문장으로 끝나는 꼴: 종결 어미 + 마침표, 또는 마침표 없이도 분명한 종결 어미
_SENTENCE_END_RE = re.compile(
    r"(?:[다요음함임됨]\s*[.。]|(?:니다|습니까|였다|았다|었다|한다|된다|있다|없다|이다|보인다|같다)\s*)"
    r"(?:\s*\([^)]{0,40}\))?\s*$"
)
# 호증 이름 바로 뒤에 조사가 붙어 문장 성분이 된 꼴(가지번호 '의 1'은 조사가 아니다)
_PARTICLE_LEAD_RE = re.compile(r"^(?:[이가은는을를에와과도만]|에서|에는|에도|으로|부터|까지|보다)(?:\s|$)")
# 이름 끝에 붙어 그 뒤의 날짜가 다른 절의 것임을 알리는 조사
_NAME_PARTICLE_ENDS = ("에는", "에도", "에서는", "에서", "에", "은", "는", "을", "를")
# 목록 줄로 보기에는 긴 줄(이름·작성일·작성자·입증취지까지 적은 줄도 이 안에 든다)
_ITEM_MAX = 160
# 머리글 없이 목록 구역으로 볼 잇따른 목록 꼴 줄의 수
RUN_MIN = 3


def is_exhibit_list_heading(line: str) -> bool:
    """이 줄이 증거 목록 구역의 머리글인가."""
    stripped = (line or "").strip()
    return bool(stripped) and bool(EXHIBIT_LIST_HEADING_RE.match(stripped))


def heading_tail_start(paragraph: str) -> Optional[int]:
    """문단 끝에 목록 머리글이 붙어 있으면 그 머리글이 시작하는 자리, 아니면 None."""
    found = _HEADING_TAIL_RE.search(paragraph or "")
    if not found:
        return None
    start = found.start() + 1
    while start < len(paragraph) and paragraph[start].isspace():
        start += 1
    return start


def leading_exhibit(line: str) -> Optional[Tuple[str, str]]:
    """호증 번호로 시작하는 줄이면 (앞의 항목 기호, 기호를 뗀 나머지)를, 아니면 None."""
    stripped = (line or "").strip()
    bullet = _BULLET_RE.match(stripped)
    rest = stripped[bullet.end():].strip() if bullet else stripped
    refs = parse_exhibits(rest[:24]) if rest else []
    if refs and refs[0]["span"][0] == 0:
        return (bullet.group(0) if bullet else "", rest)
    return None


def _after_label(rest: str) -> str:
    refs = parse_exhibits(rest[:40])
    return rest[refs[0]["span"][1]:].strip() if refs else rest


def particle_led(text: str) -> bool:
    """호증 번호 바로 뒤가 조사인가('갑 제3호증을 …'). 가지번호 '의 1'은 조사가 아니다."""
    return bool(_PARTICLE_LEAD_RE.match((text or "").strip()))


def is_sentence(text: str) -> bool:
    """문장으로 끝나는가(이름씨로 끝나는 목록 줄과 가른다)."""
    return bool(_SENTENCE_END_RE.search((text or "").strip()))


def _name_then_date(rest: str) -> bool:
    """'호증 이름 작성일 …' 꼴인가: 호증 번호 뒤에 이름씨가 오고 곧바로 날짜가 붙는다."""
    tail = _after_label(rest)
    found = FULL_DATE_RE.search(tail)
    if not found:
        return False
    name = tail[:found.start()].strip()
    if not name or len(name) > 30 or particle_led(name):
        return False
    # 이름 마디 어디에도 조사가 붙지 않아야 한다('거래명세서를 보면 2026. 3. 2.'는 서술 문장이다)
    return not any(word.endswith(_NAME_PARTICLE_ENDS) for word in name.split())


def _list_shaped(line: str) -> bool:
    found = leading_exhibit(line)
    if not found:
        return False
    rest = found[1]
    if particle_led(_after_label(rest)):
        return False
    return len(rest) <= _ITEM_MAX and not is_sentence(rest)


def exhibit_line_roles(paragraphs: Sequence[str]) -> List[str]:
    """문단마다 역할을 돌려준다. 빈 문단은 `OTHER`."""
    roles = [OTHER] * len(paragraphs)
    filled = [index for index, paragraph in enumerate(paragraphs) if (paragraph or "").strip()]
    shaped = {index: _list_shaped(paragraphs[index]) for index in filled}
    leading = {index: leading_exhibit(paragraphs[index]) is not None for index in filled}
    # 머리글 없이 잇따르는 목록 꼴 줄
    in_run = set()
    run: List[int] = []
    for index in filled + [None]:
        if index is not None and shaped[index]:
            run.append(index)
            continue
        if len(run) >= RUN_MIN:
            in_run.update(run)
        run = []
    in_section = False
    for position, index in enumerate(filled):
        paragraph = paragraphs[index]
        if is_exhibit_list_heading(paragraph):
            roles[index] = HEADING
            in_section = True
            continue
        if not in_section and heading_tail_start(paragraph) is not None:
            # 이 문단은 본문이고, 다음 문단부터 목록 구역이다
            if not leading[index]:
                roles[index] = HEADING_TAIL
            in_section = True
            continue
        if not leading[index]:
            continue
        if in_section or index in in_run:
            roles[index] = ITEM
            continue
        if not shaped[index]:
            roles[index] = DATED_MENTION if _name_then_date(leading_exhibit(paragraph)[1]) else MENTION
            continue
        following = paragraphs[filled[position + 1]] if position + 1 < len(filled) else ""
        tail = heading_tail_start(following)
        if tail is not None:
            following = following[:tail]
        mark = _BULLET_RE.match(paragraph.strip())
        if mark and mark.group(0)[0] not in "-*•·" and following and is_sentence(following) \
                and not shaped.get(filled[position + 1], False):
            roles[index] = SUBHEADING
            continue
        roles[index] = LOOSE_ITEM
    return roles


# 이름씨 끝에 붙어 서증명이 거기서 끝남을 알리는 조사
_NAME_PARTICLE_RE = re.compile(r"^(?P<stem>.+?)(?:에서는|에는|에도|에서|으로|에|은|는|이|가|을|를|의|와|과|로)$")


def mention_name(text: str) -> str:
    """본문 문장에서 호증 번호 뒤에 오는 서증명(첫 이름씨 마디)을 돌려준다. 가릴 수 없으면 빈 글.

    '물품공급계약서에는 납품 기한이 …'에서 '물품공급계약서'를 얻는다. 문장의 나머지는 서증명이 아니다.
    이름 뒤에 조사가 붙은 서술 문장만 다룬다.
    """
    words: List[str] = []
    for word in (text or "").split()[:5]:
        if word.rstrip(".,;:") != word:
            # 이름 뒤가 조사가 아니라 쉼표·쌍점이면 서증을 풀이하는 꼴이다('이름, 식별번호 …'). 여기서 가리지 않는다
            return ""
        found = _NAME_PARTICLE_RE.match(word)
        if found and len(found.group("stem")) >= 2:
            words.append(found.group("stem"))
            return "".join(words)
        words.append(word)
    return ""


def same_exhibit_name(names: Sequence[str]) -> bool:
    """본문에서 얻은 서증명들이 한 서증을 가리킨다고 볼 수 있는가: 서로 같거나 한쪽이 다른 쪽에 들어 있다.

    줄여 부른 이름('계약서')과 온 이름('물품공급계약서')은 글자만으로 다른 서증이라고 단정할 수 없다.
    """
    cleaned = ["".join((name or "").split()) for name in names]
    if not cleaned or any(not name for name in cleaned):
        return False
    return all(a in b or b in a for index, a in enumerate(cleaned) for b in cleaned[index + 1:])


def list_zone_start(text: str) -> Optional[int]:
    """증거 목록 구역이 시작하는 글자 자리(머리글, 또는 머리글 없이 잇따르는 목록 줄의 첫 줄). 없으면 None."""
    paragraphs = (text or "").split("\n")
    roles = exhibit_line_roles(paragraphs)
    offset = 0
    for paragraph, role in zip(paragraphs, roles):
        if role in (HEADING, ITEM):
            return offset
        if role == HEADING_TAIL:
            return offset + (heading_tail_start(paragraph) or 0)
        offset += len(paragraph) + 1
    return None
