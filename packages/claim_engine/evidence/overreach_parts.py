"""증명력 과장 검사의 읽기 부품 — 상대방 주장·탄핵 맥락·형성권 행사·금액 채무·서술어 가리기.

`claim_engine.evidence_consistency`에 있던 정의를 글자 그대로 옮겼다.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Sequence
from packages.document_facts.exhibits import parse_exhibits

from .shared import COMPLETION_PREDICATE_RE, EVIDENCE_KIND_CATEGORIES, _PARTY_NAME_PAT

def _completion_structure_found(text: str) -> bool:
    for m in COMPLETION_PREDICATE_RE.finditer(text):
        tok = m.group(0)
        if not (tok.startswith("받았") or tok == "받은"):
            return True
        before = text[: m.start()].rstrip()
        m_obj = re.search(r"(?P<obj>[가-힣\d,]+?)(?:을|를)?\s*(?:(?:모두|전부|전액|이미|다)\s*)*$", before)
        obj = m_obj.group("obj") if m_obj else ""
        if re.search(r"(?:\d[\d,]*\s*원|돈|[가-힣]{0,8}(?:대금|금|비|채무)|차임|원리금)$", obj):
            return True
    return False


# BB1: 특정 금액 명사 판정 보조 함수
_SPECIFIC_AMOUNT_NOUN_SUFFIX_RE = re.compile(r"(?:[가-힣]{0,8}(?:대금|금|비)|차임|원리금)$")


def _is_specific_amount_debt(noun: str, pre_text: str, full_match: str) -> bool:
    """N이 (가) '특정 채무의 금액 범위'인지, (나) '채무 전체'인지 판정한다 (BB1)."""
    n = noun.strip()
    # 1. '모든', '일체의'가 명사 앞에 오면 무조건 (나)
    if re.search(r"(?:모든|일체(?:의)?)\s*$", pre_text) or full_match.startswith(("모든", "일체의", "일체 ")):
        return False

    # 2. 맨 '채무'인 경우 (접두 금액 명사 없음)
    if n == "채무":
        m_spec = re.search(rf"([가-힣]{{1,8}}(?:대금|금|비)|차임|원리금)(?:의|\s+)?$", pre_text)
        if m_spec:
            spec_word = m_spec.group(1)
            if not re.search(rf"{_PARTY_NAME_PAT}(?:에\s*대한)?$", spec_word):
                return True
        return False

    # 3. 접미사가 '채무'인 복합어: 예) '공사대금채무', '대여금채무'
    if n.endswith("채무"):
        prefix = n[:-2]
        if _SPECIFIC_AMOUNT_NOUN_SUFFIX_RE.search(prefix):
            return True
        return False

    # 4. 특정 금액 명사: …대금|…금|…비|차임|원리금
    if _SPECIFIC_AMOUNT_NOUN_SUFFIX_RE.search(n):
        return True

    return False


# V1: 명사 수식 및 타 행동 서술어 패턴 (서술어 자리 판별용)
_NOUN_FOLLOWERS_PAT = r"(?:판결|선고|결정|명령|여부|취지|서면|문서|의사|존부|청구|소송)"
_OTHER_ACTION_VERBS_PAT = (
    r"(?:최고|촉구|요청|요구|청구|구하|묻|물었|질의|문의|통지|통보|발송|보내|주장|항변|진술|다투)"
    r"(?:하|했|하였|한|합|당|았|었|는|은|을|ㄹ|고|며|음|다|지)?"
)


# S1, V1: 술어 낱말 경계 및 서술어 자리 매칭 함수
def _match_predicate_word(pw: str, text: str, cat: Optional[str] = None) -> bool:
    """낱말 경계로 술어를 매칭한다.
    
    V1: CLAIM_PREDICATE_CATEGORIES의 낱말은 결론 절의 서술어 자리(마지막 서술)에서만 센다.
    '변제를 최고하였다', '확정판결', '승인 여부를 묻는' 등 명사구 언급은 세지 않는다.
    """
    if cat in ("전칭_전기간", "내심의상태"):
        # 전칭·내심 낱말은 부사(…로)나 동사 연결(…하여)로 쓰여도 단정이다. 뒤에 명사 수식(_NOUN_FOLLOWERS_PAT)이 오는 일치만 뺀다(평가 측 보완 F1)
        pat = rf"(?:^|[\s,.\(]|[은는이가을를의로에와과도])(?P<word>{re.escape(pw)})(?=[\s,.\)]|[은는이가을를의로에와과도]|하|적|$)"
        return any(not re.match(rf"^\s*{_NOUN_FOLLOWERS_PAT}", text[m.end("word"):]) for m in re.finditer(pat, text))

    # 평가 측 보완 F3: 합성 술어 명사('계약체결'·'약정성립')는 앞에 종류 명사가 붙어도 같은 술어다
    left = r"(?:^|[\s,.\(]|[은는이가을를의로에와과도]|[가-힣])" if (cat == "상대방의사표시" and len(pw) >= 4 and not pw.endswith("었")) else r"(?:^|[\s,.\(]|[은는이가을를의로에와과도])"
    matches = list(re.finditer(rf"{left}(?P<word>{re.escape(pw)})", text))
    if not matches:
        return False

    for m in matches:
        end_w = m.end("word")
        tail = text[end_w:]

        # 1. 명사 수식/결합 배제 (확정판결, 승인 여부 등)
        if re.match(rf"^\s*{_NOUN_FOLLOWERS_PAT}", tail):
            continue

        # '사실/점/술어가 입증/증명/확인/인정된다' 구조 (승낙 사실이 명백히 증명됩니다, 계약체결이 확인됩니다 등)
        if re.match(r"^\s*(?:사실|점)?(?:이|가|은|는|을|를|로)?\s*(?:[가-힣]{0,6}\s+)?(?:입증|인정|증명|확인|소명|밝)", tail):
            return True

        # 2. 목적격/관형격/부사격 조사 결합 후 다른 행동 동사가 오는 경우 배제 (변제를 최고하였다 등)
        if re.match(rf"^(?:[을를의]|에\s*(?:대해|대하여|대한)|(?:을|를)?\s*위해)\s*(?:[가-힣]{{1,8}}\s+)*?{_OTHER_ACTION_VERBS_PAT}", tail):
            continue

        # 3. 서술어 위치 매칭: 용언 활용 접미/어미 결합 또는 자체 활용형
        if re.match(r"^(?:(?:하|되|이|받)(?:시|였|었|았|했|한|된|다|는|은|을|ㄹ|고|며|면|음|기|지|시|합|겠|여|어|아)|(?:였|었|았|했|한|된|다|는|고|며|면|음|기|어|아|지|니|합))", tail):
            return True
        if pw in ("체결되었", "성립되었", "확정되었", "확정적으로"):
            return True

        # 복합 서술어 (변제 완료, 정산 완료 등): 뒤에 완료/정산/지급 등의 동사가 이어지는 경우
        if re.match(r"^\s*(?:완료|정산|지급|이행|상환)(?:(?:하|되|이|받)?(?:였|었|았|했|한|된|다|고|며|면)|[가-힣]*?한바)", tail):
            return True

        # 분리형 용언 접미 (승낙을 하였음이, 동의를 한 사실 등)
        if re.match(r"^\s*[을를]\s*(?:하|되|받)(?:시|였|었|았|했|한|된|다|는|은|을|ㄹ|고|며|면|음|기|지|시|합)", tail):
            return True

        # 주격 조사 + 완료 동사 연쇄 (시공완료가 모두 마쳐진바, 변제가 이루어진바 등)
        if re.match(r"^\s*[이가은는]\s*(?:모두|전부|이미|다)?\s*(?:마쳐|끝마쳐|끝내|완료|이루어|이루|끝나|이행|종료)(?:지|졌|진|었|았|했|한|된|다|는|은|고|며|면|음|기)", tail):
            return True

        # 평가 측 후속 O6: 명사형 의사표시의 존재 단정('피고의 동의가 있었다') — 의문·가정 어미는 제외
        if cat == "상대방의사표시" and re.match(r"^\s*[이가]\s*(?:있었|있다|있음|있는|있은|존재하였|존재했)(?!는지|는가|다면|더라도|으면|을지)", tail):
            return True

        # 4. 절 종결 위치 명사 종결
        if re.match(r"^\s*(?:[.!?,\)]|$)", tail):
            return True

    return False


# B-1 5, X3, V2: 제외 가드 (부정된 술어, 상대방 주장, 가정·조건, 의문)
_NEGATED_PREDICATE_RE = re.compile(
    r"(?:볼\s*수\s*없|할\s*수\s*없|아니다|아닙니다|아니며|아니고|않았다|않았음|않는다|배제할\s*수\s*없|단정할\s*수\s*없|"
    r"(?:보|인정하|단정하|판단하)기\s*(?:어렵|힘들|곤란)|"
    r"(?:인정하|증명하)기에\s*부족|부족하다고\s*보)"
)
# X3, V3: 상대방 주장 술어 정규식 (종결형 및 활용형 어미 제한 없이 허용)
_OPPONENT_CLAIM_VERBS_PAT = (
    r"(?:(?:주장|진술|항변|번복)(?:하|합|했|하였|한)|"
    r"다(?:투|툽|퉜|퉈))"
)


def _get_opponent_party_pattern(author_party: Optional[str]) -> str:
    """서면 작성 당사자에 대응하는 상대 당사자 정규식 패턴을 반환한다 (X3)."""
    if author_party in ("원고", "신청인", "채권자"):
        return r"(?:피고|상대방|피신청인|채무자)"
    elif author_party in ("피고", "피신청인", "채무자"):
        return r"(?:원고|상대방|신청인|채권자)"
    else:
        return r"(?:피고|상대방|피신청인)"


def _is_opponent_claim(text: str, author_party: Optional[str] = None) -> bool:
    """상대방의 주장·진술·항변·번복·다툼인지 검사한다 (X3, V3).

    1) 작성 당사자의 상대 당사자가 주어이고 뒤에 주장·다툼 술어가 오는 경우 (30자 창 제한 없이 문장/절 끝까지)
    2) 인용절 뒤 반박 표지 ('...라고 주장하나/다투지만' 등)
    단, 작성자 본인이 주어인 진술('원고는 ... 진술합니다')은 제외하지 않는다.
    """
    cleaned = text.strip()
    my_pat = (
        r"(?:원고|신청인|채권자)"
        if author_party in ("원고", "신청인", "채권자")
        else r"(?:피고|피신청인|채무자)"
        if author_party in ("피고", "피신청인", "채무자")
        else None
    )
    # 문장의 주어가 작성자 본인인 경우 상대방 주장 아님 (V3)
    if my_pat and re.search(rf"^{my_pat}(?:는|은|가|이|측은)\b", cleaned):
        return False

    opp_pat = _get_opponent_party_pattern(author_party)
    if re.search(rf"{opp_pat}(?:는|은|가|이|측은)\s+.*{_OPPONENT_CLAIM_VERBS_PAT}", cleaned):
        return True

    # 반박 연결어미(-나, -지만, -는데, -으나, -며)가 붙은 인용절
    if re.search(r"(?:라고|다고|라며|다며)\s*(?:(?:주장|진술|항변|번복)(?:하|합|했|하였)?(?:나|지만|는데|으나|며)|다투(?:나|지만|는데|었으나|며))", cleaned):
        return True

    # 상대방이 언급된 문맥에서의 인용 종결
    if opp_pat and re.search(opp_pat, cleaned):
        if re.search(rf"(?:라고|다고|라며|다며)\s*{_OPPONENT_CLAIM_VERBS_PAT}", cleaned):
            return True

    return False


# V4: 가정·조건 표지 ('-었/였/았다면', '라면', '할 경우', '인 경우', '하더라도', '설령' 확장)
_CONDITIONAL_RE = re.compile(
    r"(?:(?:[었였았]?다면|라면|할\s*경우|인\s*경우|하더라도|더라도)(?:는|,|\s|$)|"
    r"설령)"
)
_QUESTION_RE = re.compile(r"(?:인가|인지\s*여부|일까)(?:\?|\.|\s|$)")


# S7, X3: 절 단위 제외 가드 검사
def _is_scope_excluded(clause_text: str, author_party: Optional[str] = None) -> bool:
    """술어가 위치한 절 단위로 부정, 상대방 주장, 가정·조건, 의문 가드를 검사한다 (S7, X3)."""
    if _NEGATED_PREDICATE_RE.search(clause_text):
        return True
    if _is_opponent_claim(clause_text, author_party):
        return True
    if _CONDITIONAL_RE.search(clause_text):
        return True
    if _QUESTION_RE.search(clause_text):
        return True
    return False


# R6: 형성권(해제, 해지, 취소, 상계, 철회) 행사 통지 및 효력 발생 정상 변론 판별식
_FORMATION_RIGHT_PAT = r"(?:해제|해지|취소|상계|철회)"
_FORMATION_NOTICE_PAT = r"(?:의사표시|통지|도달|최고|통고|발송|송부)"
_FORMATION_EFFECT_PAT = r"(?:해제(?:되었|되|하였|함|다)|해지(?:되었|되|하였|함|다)|취소(?:되었|되|하였|함|다)|상계(?:되었|되|하였|함|다)|철회(?:되었|되|하였|함|다)|소멸(?:되었|되|하였|함|다))"


def _is_formation_right_exercise(text: str) -> bool:
    """형성권(해제, 해지, 취소, 상계, 철회) 행사 통지 및 효력 발생 정상 변론인지 검사한다 (R6)."""
    # 상대방의 동의/승낙/합의 단정이 있는 경우는 형성권 행사가 아닌 합의 단정이므로 제외하지 않음
    if re.search(r"(?:동의|승낙|합의|수락)(?:하였|한|되었|된|함|다)", text):
        return False
    has_right = bool(re.search(_FORMATION_RIGHT_PAT, text))
    has_notice = bool(re.search(_FORMATION_NOTICE_PAT, text))
    has_effect = bool(re.search(_FORMATION_EFFECT_PAT, text))
    return has_right and (has_notice or has_effect)


# R7: 상대방 주장 탄핵·배척 문맥 판별식 (C3 대조군 보존)
_DISMISSAL_VERBS_PAT = r"(?:사실이\s*(?:아니|아닙)|사실과\s*다[른릅]|이유\s*(?:없|없습|없는)|근거\s*(?:없|없습|없는)|허위|거짓|배척|부당)"


def _is_impeachment_context(text: str) -> bool:
    """상대방 주장을 탄핵·배척하는 정상 변론 문맥인지 검사한다 (R7, C3 대조군)."""
    if re.search(r"(?:라고|다고|라며|다며)\s*(?:주장|항변|진술|다투|번복)", text):
        if re.search(_DISMISSAL_VERBS_PAT, text):
            return True
    return False


# S3: 발신인은 증거목록 작성자 칸 또는 바로 앞 관형절에서만 결정
def _detect_exhibit_sender(row: Dict[str, Any], label: str, sent_clean: str) -> Optional[str]:
    """서증 작성자/발신인을 증거목록 또는 바로 앞 관형절에서만 결정한다 (S3)."""
    author = (row.get("author") or "").strip()
    desc = f"{row.get('name', '')} {row.get('purpose', '')}".strip()
    if author:
        # 평가 측 후속 O3: '피신청인' 안의 '신청인'을 먼저 잡지 않도록 긴 낱말부터, 앞 글자가 한글이 아닐 때만 본다
        for p in ("피신청인", "신청인", "원고", "피고", "채권자", "채무자"):
            if re.search(rf"(?<![가-힣]){p}", author):
                return p
    m_desc = re.search(r"(?:발신인|작성자|보낸\s*이|발송자)\s*[:：]?\s*(?P<p>원고|피고|신청인|피신청인|채권자|채무자)", desc)
    if m_desc:
        return m_desc.group("p")
    # 바로 앞 관형절: [당사자](가|이) [부사 1개 허용] [동사 연쇄 최대 2개] (보낸|발송한|작성한|통지한|송부한) [서증명/라벨] (X2, V5)
    m_prep = re.search(
        rf"(?P<p>원고|피고|신청인|피신청인|채권자|채무자)(?:가|이)\s*"
        rf"(?:(?!(?:원고|피고|신청인|피신청인|채권자|채무자|갑|을|소갑|소을)\b)[가-힣]{{1,4}}\s+)?"
        rf"(?:[가-힣]{{1,6}}(?:하여|해|하고|·)\s*){{0,2}}"
        rf"(?:보낸|발송한|작성한|통지한|송부한)\s*[^.!?]{{0,25}}?{re.escape(label)}",
        sent_clean,
    )
    if m_prep:
        return m_prep.group("p")
    return None


def _find_clause_subject(cl_text: str, pred_pos: Optional[int] = None) -> Optional[str]:
    """절 안에서 술어 직전의 주체 당사자(원고, 피고 등)를 추출한다 (S2: 관형절 주체 오인 방지)."""
    sub_text = cl_text[:pred_pos] if pred_pos is not None else cl_text
    # 평가 측 OVR 잔여 O1: 주격(은·는·이·가)을 소유격(의)보다 먼저 본다('피고가 원고의 청구에 동의'의 주체는 피고).
    # 당사자 뒤 동격 명사 한 어절('피고 회사가', '원고 측은')도 주체로 받는다
    nominative = list(re.finditer(
        r"(?P<p>원고|피고|신청인|피신청인|채권자|채무자)(?:\s*측|\s+[가-힣]{1,4}?)?(?:은|는|이|가)(?![가-힣])", sub_text))
    if nominative:
        return nominative[-1].group("p")
    matches = list(re.finditer(r"(?P<p>원고|피고|신청인|피신청인|채권자|채무자)(?:[은는이가의]|측[은는이가의])", sub_text))
    if matches:
        return matches[-1].group("p")
    return None


_SO_EXHIBIT_LINE_RE = re.compile(
    r"^\s*(?:\d{1,2}\s*[.)]\s*|[-*•·]\s*)?소(?P<party>갑|을)\s*제?\s*(?P<num>\d+)\s*호증(?P<rest>[^\n]*)$", re.M)


def _ovr_so_exhibit_rows(text: str, rows: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """'소갑/소을 제N호증 …' 목록 줄을 EVI-OVR 전용 보충 행으로 읽는다(이미 같은 키 행이 있으면 건너뜀)."""
    have = {(r.get("party"), r.get("number")) for r in rows}
    extra: List[Dict[str, Any]] = []
    for m in _SO_EXHIBIT_LINE_RE.finditer(text):
        key = (m.group("party"), int(m.group("num")))
        if key in have:
            continue
        have.add(key)
        extra.append({"id": f"소{key[0]} 제{key[1]}호증", "party": key[0], "number": key[1], "branches": [],
                      "branch": None, "label": f"{key[0]} 제{key[1]}호증", "name": m.group("rest").strip(),
                      "date": "", "author": "", "purpose": "", "from_lines": True, "in_section": True})
    return extra


def _ovr_amount(token: str, unit: Optional[str]) -> Optional[int]:
    try:
        v = int(token.replace(",", ""))
    except ValueError:
        return None
    return v * (10000 if unit == "만" else 100000000 if unit == "억" else 1)


def _ovr_row_category(row: Dict[str, Any]) -> Optional[str]:
    name_clean = re.sub(r"\s+", "", (row.get("name") or ""))
    for cat_name, cat_words in EVIDENCE_KIND_CATEGORIES.items():
        for w in cat_words:
            w_clean = re.sub(r"\s+", "", w)
            if name_clean.endswith(w_clean) or w_clean in name_clean:
                return cat_name
    return None


def _ovr_debt_amount(noun: str, text: str) -> Optional[int]:
    """문서 안에서 '[채무 명사] … N원' 꼴로 적은 채무 금액(가장 큰 값)."""
    best = None
    for m in re.finditer(rf"{re.escape(noun)}(?:은|는|이|가|을|를|의)?\s*(?:합계\s*|총\s*)?(?:금\s*)?(\d[\d,]*)\s*(만|억)?\s*원", text):
        v = _ovr_amount(m.group(1), m.group(2))
        if v and (best is None or v > best):
            best = v
    return best


_OVR_SO_CITE_RE = re.compile(r"(?<![가-힣])소(?P<party>갑|을)\s*제?\s*(?P<num>\d+)\s*호증")


def _ovr_parse_exhibits(text: str) -> List[Dict[str, Any]]:
    """평가 측 후속 O5: 공용 호증 문법은 본문의 '소을 제N호증'을 풀지 못한다(공용 입력은 바꾸지 않음) — 이 검사 안에서만 보충한다."""
    refs = list(parse_exhibits(text))
    have = {(r["party"], r["number"]) for r in refs}
    for m in _OVR_SO_CITE_RE.finditer(text):
        key = (m.group("party"), int(m.group("num")))
        if key not in have:
            refs.append({"party": key[0], "number": key[1]})
            have.add(key)
    return refs
