"""규범의 종류 — 이 인용의 원문은 어디에 있는가.

법령·행정규칙·자치법규의 원문은 공식 DB(국가법령정보)에 있다. 회사·단체·기관이 스스로 정한 규범
(○○회사의 운영규정, 피고의 인사규정, 어느 기관에나 있는 이름의 취업규칙·복무규정)은 공식 DB에 없는 것이 정상이고
그 근거는 서증이다. 공식 원문 대조를 전제로 한 판단 — 행정규칙 목록 조회, '원문 미확보 상태의 확정 서술' — 은
앞의 것에만 한다.
"""
from __future__ import annotations

import re
from typing import Any

from packages.common.enums import CitationType

# 법령이 아닌 규범의 이름 끝말. 법·법률·령·조례로 끝나는 이름은 법령 꼴이다.
RULE_ENDINGS = ("규칙", "규정", "지침", "훈령", "예규", "고시", "준칙", "요령")
# 이름에서 끝말을 뗀 나머지가 이 길이 이하면 어느 기관에나 있는 이름이다(인사규정·운영규정·취업규칙·복무규정).
GENERIC_STEM_LENGTH = 4
# 규범 이름 바로 앞에 놓인 임자: 회사·학교·지방자치단체 같은 기관.
_BODY_OWNER_RE = re.compile(
    r"(?:회사|법인|학교|대학|공단|공사|병원|은행|조합|재단|협회|센터|[가-힣]{2,6}(?:시|군|구|도|특별자치[시도]))(?:의|\s)*[「『]?\s*$")
# 규범 이름 바로 앞에 놓인 임자: 사건의 당사자.
_PARTY_OWNERS = ("원고", "피고", "피고인", "신청인", "피신청인", "채권자", "채무자", "청구인", "피청구인",
                 "당사", "본사", "폐사", "귀사", "사내")
# 한 낱말로 붙여 쓴 이름의 머리에 오는 임자('회사취업규칙'). 법령명의 첫 낱말일 수 있는 말(채무자·법인)은 넣지 않는다.
_GLUED_OWNERS = ("회사", "사내", "당사", "본사", "폐사", "귀사", "원고", "피고", "신청인", "피신청인")
OWNED_BY_BODY, OWNED_BY_PARTY = "기관", "당사자"


def _compact(name: str) -> str:
    return "".join(ch for ch in (name or "") if ch not in "「」『』" and not ch.isspace())


def rule_stem(law_name: str) -> str:
    """규범 이름에서 끝말(규칙·규정·지침 …)을 뗀 나머지."""
    name = _compact(law_name)
    for ending in RULE_ENDINGS:
        if name.endswith(ending):
            return name[:-len(ending)]
    return name


def generic_rule_name(law_name: str) -> bool:
    """어느 기관에나 있는 이름인가. 같은 이름의 다른 기관 규범을 이 서면의 규범으로 확인하면 안 된다."""
    return len(rule_stem(law_name)) <= GENERIC_STEM_LENGTH


def _written_name(citation: Any) -> str:
    """서면에 적힌 규범 이름(조 번호 앞까지). 이름 앞에 함께 잡힌 낱말이 남아 있을 수 있다."""
    raw = citation.raw_text or ""
    at, cut = raw.find("제"), -1
    while at >= 0 and cut < 0:
        rest = raw[at + 1:].lstrip()
        digits = len(rest) - len(rest.lstrip("0123456789"))
        if digits and rest[digits:].lstrip().startswith("조"):
            cut = at
        at = raw.find("제", at + 1)
    return (raw[:cut] if cut >= 0 else raw).strip() or (citation.law_name or "")


def _before_raw(citation: Any) -> str:
    """인용 글 앞에 적힌 글(40자)."""
    return (citation.context or "").split(citation.raw_text or "\0")[0][-40:]


def _before_last_word(citation: Any) -> str:
    """규범 이름의 마지막 낱말 앞에 적힌 글. 임자가 이름과 함께 잡힌 꼴('○○ 병원의 당직규칙')을 본다."""
    return _before_raw(citation) + " " + " ".join(_written_name(citation).split()[:-1])


def _last_word(text: str) -> str:
    words = text.rstrip().rstrip("「『").rstrip().split()
    return words[-1] if words else ""


def rule_owner(citation: Any) -> str:
    """규범 이름 바로 앞에 임자가 적혀 있으면 그 종류('기관'·'당사자'), 없으면 빈 글."""
    places = (_before_raw(citation), _before_last_word(citation))
    if any(_BODY_OWNER_RE.search(place) for place in places):
        return OWNED_BY_BODY
    for place in places:
        last = _last_word(place)
        if (last[:-1] if last.endswith("의") else last) in _PARTY_OWNERS:
            return OWNED_BY_PARTY
    name = (citation.law_name or "").strip("「」『』 ")
    if " " not in name and any(name.startswith(owner) and len(name) > len(owner) + 2 for owner in _GLUED_OWNERS):
        return OWNED_BY_BODY  # 임자가 이름에 붙어 적혔다('회사취업규칙')
    return ""


def official_source_expected(citation: Any) -> bool:
    """이 인용의 원문이 공식 DB에 있을 것으로 기대되는가.

    법령 꼴(법·법률·령·조례, 법령의 시행규칙)과 판례·해석례로 뽑힌 인용은 그렇다.
    규칙·규정·지침·훈령 꼴은 임자(기관·당사자)가 적혀 있거나 어느 기관에나 있는 이름이면 그렇지 않다.
    """
    if citation.type not in (CitationType.STATUTE, CitationType.ADMIN_RULE):
        return True
    name = _compact(citation.law_name or _written_name(citation))
    if not name.endswith(RULE_ENDINGS):
        return True
    if name.endswith("시행규칙") and name[:-4].endswith(("법", "법률", "령")):
        return True
    if rule_owner(citation):
        return False
    # 이름 앞에 '○○의'가 이어지면('부당한 지원행위의 심사지침') 적힌 이름은 뽑힌 이름보다 길다. 흔한 이름이 아니다.
    return not generic_rule_name(name) or _last_word(_before_raw(citation)).endswith("의")
