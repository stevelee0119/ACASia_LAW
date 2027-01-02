"""수량 진술 — 수량과 단위의 꼴, 제외 가드, 이행 단계 가리기, 대상 명사 찾기, 수량 진술 자료.

`claim_engine.internal_inconsistency`에 있던 정의를 글자 그대로 옮겼다.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal
from typing import Optional

# Y6, Q1, QQ1: 수량 속성 정규식 - 단위는 구조로 추출 (메모 129 준수, 닫힌 단위 목록 열거 금지, 과·와·도·만 허용)
_QUANTITY_RE = re.compile(
    r"(?P<num>\d+(?:,\d{3})*|\d+(?:\.\d+)?)\s*"
    r"(?P<unit>[가-힣]{1,2}?|[A-Za-z㎡㎏ℓ²³]{1,4})"
    r"(?=(?:으로|로|을|를|이|가|은|는|에|의|과|와|도|만|임|(?:이|였|이었)?(?:다|습니다|입니다|음)|(?:으)?로\s*(?:정하|약정|합의|기재|명시))(?:\s+|[.,;!?~]|$)|(?:\s+|[.,;!?~]|$))"
)

# Q1: 수량 단위 제외 규칙 (금액 단위, 날짜·시각, 조문·순번, 비율)
_EXCLUDED_QUANTITY_UNITS_RE = re.compile(
    r"^(?:원|만|억|천|만원|억원|천원|년|월|일|시|분|초|조|항|호|차|번|회|%|퍼센트|배)$|"
    r"[원만억천년월일시분초조항호차번회배%]|퍼센트"
)

_QUANTITY_ARITHMETIC_EXCLUDE_RE = re.compile(
    r"(?:[+=×÷*\/]|합계|총계|더한|합한|합쳐|산출|공제한|각\s*\d+|배수|곱한|정정값)"
)
_QUANTITY_PARTIAL_RE = re.compile(
    r"(?:그중|그\s*가운데|일부|나머지|추가로|1차|2차|3차|분할|선지급|선납|선인도|"
    r"반품|폐기|회수|잔여|남은|미납|미인도|부족)"
)
_QUANTITY_APPROX_RE = re.compile(
    r"(?:(?<![가-힣])(?:약|대략)\s*\d|\d[\d,.]*\s*[가-힣A-Za-z㎡㎏ℓ²³]{0,4}?\s*(?:가량|내외|남짓|이상|이하|미만|초과))"
)
_QUANTITY_NEGATION_RE = re.compile(
    r"(?:하지\s*않|안\s*하|못하|사실이\s*없|바\s*없|적\s*없|일\s*없|아니다|아니었|아니며|아니고)"
)
_QUANTITY_FUTURE_RE = re.compile(
    r"(?:"
    r"(?:할|될|을|ㄹ)\s*(?:예정|계획|방침|터|참)|"
    r"(?:예정|계획|방침)(?:\s*)(?:이다|입니다|이었|이며|이고|임|으로)|"
    r"하고자|(?:하려|려)\s*(?:고)?\s*(?:한|했|합니)|"
    r"(?:할|될)\s*것|"
    r"하겠|되겠|"
    r"기로\s*되어\s*있"
    r")"
)
_QUANTITY_ACTION_VERB_STEM = (
    r"(?:공급|납품|매매|인도|보유|제작|생산|설치|시공|수령|반입|출고|입고|"
    r"운송|배달|전달|교부|제공|매수|매도|구입|구매|판매|보관|적재)"
)
# Q3, QQ2: 수량 값 바로 뒤에 붙는 확정 서술 정규식 (앞에서부터 re.match 매칭, 능동·피동 이행 동사 포괄)
_QUANTITY_DEFINITIVE_MATCH_RE = re.compile(
    r"^(?:"
    r"\s*(?:(?:이|였|이었)(?:다|습니다|음)|입니다|이다|임)|"
    r"\s*(?:(?:으)?로\s*(?:정하|약정|합의|기재|명시))|"
    r"(?:\s*(?:을|를|만|만을)\s*|\s+)" + _QUANTITY_ACTION_VERB_STEM + r"(?:하|했|하였|한|하고|하여|함|합니다|했습니다|받|받았|받은)?|"
    r"(?:\s*(?:이|가|은|는|만|만이)\s*|\s+)" + _QUANTITY_ACTION_VERB_STEM + r"(?:되|되었|된|받|받았|받은)"
    r")"
)


def _classify_quantity_stage(following_q: str) -> str:
    """수량 확정 서술어의 거래·이행 단계를 분류한다 (서로 다른 단계 간 오탐 방지)."""
    if re.match(r"^(?:\s*(?:을|를|이|가|은|는|만|만을|만이)\s*|\s+)(?:공급|납품|인도|수령|운송|배달|전달|교부|제공)", following_q):
        return "DELIVERY"
    if re.match(r"^(?:\s*(?:을|를|이|가|은|는|만|만을|만이)\s*|\s+)(?:제작|생산|설치|시공)", following_q):
        return "MAKE_INSTALL"
    if re.match(r"^(?:\s*(?:을|를|이|가|은|는|만|만을|만이)\s*|\s+)(?:매매|매수|매도|구입|구매|판매)", following_q):
        return "TRADE"
    if re.match(r"^(?:\s*(?:을|를|이|가|은|는|만|만을|만이)\s*|\s+)(?:입고|반입)", following_q):
        return "STOCK_IN"
    if re.match(r"^(?:\s*(?:을|를|이|가|은|는|만|만을|만이)\s*|\s+)(?:출고)", following_q):
        return "STOCK_OUT"
    if re.match(r"^(?:\s*(?:을|를|이|가|은|는|만|만을|만이)\s*|\s+)(?:보유|보관|적재)", following_q):
        return "HOLD"
    return "GENERAL"

# Q2: 수량 대상 명사 구조적 추출 관련 정규식
_PARTY_TITLE_EXCLUDE_PAT = re.compile(
    r"^(?:원고|피고(?:인)?|신청인|피신청인|채권자|채무자|당사자|소외|참가인|대리인|변호사|보조참가인|상대방)(?:들|측)?(?:에게|한테|와의|과의|과|와|에|는|은|이|가|을|를|의)?$"
)
_DEMONSTRATIVE_PREFIX_RE = re.compile(r"^(?:위|이\s*사건|본건|해당|동)\s*")
_PROPERTY_HEAD_PAT = re.compile(r"(?:수량|개수|물량|공급량|인도량|납품량|총량|수치)")
_EXCLUDED_PROCEDURAL_NOUNS = {
    "소송", "본안", "청구", "서증", "호증", "제출", "주장", "진술", "항변", "입증",
    "사실", "이유", "당시", "경우", "관련", "기준", "내용", "결과", "기재",
}
# QQ3: 수량 수식 부사·관형사 문법 범주 (내용어가 아니므로 대상 명사에서 제외)
_QUANTITY_MODIFIER_ADVERBS = {
    "모두", "총", "전부", "약", "합계", "도합", "무려", "겨우", "최소", "최대",
}
_PARTICLE_STRIP_RE = re.compile(r"(?:을|를|이|가|은|는|의|에)$")

def _extract_quantity_target(
    clause: str,
    q_start: int,
    sentence: str,
    last_target: Optional[str] = None,
) -> Optional[str]:
    """Q2: 수량 앞의 주제·주어·목적어 명사구에서 핵심 명사를 구조적으로 추출한다."""
    preceding = clause[:q_start].strip()
    if not preceding and sentence:
        clause_idx = sentence.find(clause)
        if clause_idx > 0:
            preceding = sentence[:clause_idx].strip()

    # 1) '수량·개수·물량'처럼 속성 이름 자체가 머리 명사이면 그 앞 'X의'의 X를 추출 ('위 [X]의 인도 수량' -> X)
    m_prop = re.search(
        r"(?:(?P<pfx>위|이\s*사건|본건|해당|동)\s*)?(?P<target>[가-힣a-zA-Z0-9]{2,15})\s*의\s*(?:[가-힣a-zA-Z0-9]{1,10}\s+)*(?:수량|개수|물량|공급량|인도량|납품량|총량|수치)\s*(?:은|는|이|가|을|를|의)?\s*$",
        preceding
    )
    if m_prop:
        raw_t = m_prop.group("target")
        clean_t = _DEMONSTRATIVE_PREFIX_RE.sub("", raw_t).strip()
        clean_t = _PARTICLE_STRIP_RE.sub("", clean_t).strip()
        if not _PARTY_TITLE_EXCLUDE_PAT.match(clean_t) and clean_t not in _EXCLUDED_PROCEDURAL_NOUNS:
            if len(clean_t) >= 2:
                return clean_t

    # 1-1) 속성 명사만 지시어와 함께 단독으로 쓰인 경우 ('위 수량은', '해당 물량은') 직전 대상으로 푼다
    if re.search(r"(?:위|이\s*사건|본건|해당|동)\s*(?:수량|개수|물량|공급량|인도량|납품량|총량|수치)\s*(?:은|는|이|가|을|를|의)?\s*$", preceding):
        if last_target:
            return last_target

    # 2) 수량 바로 앞 수식 명사 ('노트북 10대', '사과 100상자', '신발 50켤레', QQ3: 전칭·수량 부사 '모두·총' 등 제외)
    m_direct = re.search(r"(?:(?P<pfx>위|이\s*사건|본건|해당|동)\s*)?(?P<noun>[가-힣a-zA-Z0-9]{2,15})\s*$", preceding)
    if m_direct:
        raw_n = m_direct.group("noun")
        clean_n = _DEMONSTRATIVE_PREFIX_RE.sub("", raw_n).strip()
        clean_n = _PARTICLE_STRIP_RE.sub("", clean_n).strip()
        if (
            not _PARTY_TITLE_EXCLUDE_PAT.match(clean_n)
            and not _PROPERTY_HEAD_PAT.match(clean_n)
            and clean_n not in _EXCLUDED_PROCEDURAL_NOUNS
            and clean_n not in _QUANTITY_MODIFIER_ADVERBS
        ):
            if len(clean_n) >= 2:
                return clean_n

    # 3) 수량 앞 주제·주어·목적어 명사구 (X(은|는|이|가|을|를|의)) 역순 탐색 (수량에 가장 가까운 것 우선)
    matches = list(re.finditer(
        r"(?:(?P<pfx>위|이\s*사건|본건|해당|동)\s*)?(?P<noun>[가-힣a-zA-Z0-9]{2,15})\s*(?P<p>은|는|이|가|을|를|의)",
        preceding
    ))
    for m in reversed(matches):
        raw_n = m.group("noun")
        clean_n = _DEMONSTRATIVE_PREFIX_RE.sub("", raw_n).strip()
        clean_n = _PARTICLE_STRIP_RE.sub("", clean_n).strip()
        if (
            _PARTY_TITLE_EXCLUDE_PAT.match(clean_n)
            or clean_n in _EXCLUDED_PROCEDURAL_NOUNS
            or clean_n in _QUANTITY_MODIFIER_ADVERBS
        ):
            continue
        if _PROPERTY_HEAD_PAT.match(clean_n):
            continue
        if len(clean_n) >= 2:
            return clean_n

    # 4) 수량 뒤에 '의 [명사구]'가 오는 후행 수식 구조 ('50대의 차량을', '100개의 부품을')
    following_scope = clause[q_start:min(len(clause), q_start + 40)]
    m_post = re.search(r"\d+\s*[가-힣a-zA-Z0-9㎡㎏ℓ²³]{1,4}\s*의\s*(?:(?P<pfx>위|이\s*사건|본건|해당|동)\s*)?(?P<noun>[가-힣a-zA-Z0-9]{2,15})", following_scope)
    if m_post:
        raw_n = m_post.group("noun")
        clean_n = _DEMONSTRATIVE_PREFIX_RE.sub("", raw_n).strip()
        clean_n = _PARTICLE_STRIP_RE.sub("", clean_n).strip()
        if not _PARTY_TITLE_EXCLUDE_PAT.match(clean_n) and clean_n not in _EXCLUDED_PROCEDURAL_NOUNS:
            if len(clean_n) >= 2:
                return clean_n

    # 5) 지시어만 남은 경우 직전 대상 승계
    if re.search(r"(?:위|본건|해당|이\s*사건)", preceding) and last_target:
        return last_target

    return None


@dataclass
class _QuantityStatement:
    target_key: str
    target_noun: str
    quantity: Decimal
    unit: str
    sentence: str
    page: int
    stage: str = "GENERAL"
