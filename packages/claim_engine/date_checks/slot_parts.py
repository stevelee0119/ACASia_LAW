"""사건 슬롯의 부품 — 주체·절 경계·제외 표지의 꼴, 대상 명사 다듬기와 비교, 슬롯 구조체, 정정 서술 처리.

`claim_engine.date_verifier`에 있던 정의를 글자 그대로 옮겼다.
"""
from __future__ import annotations

import datetime
import re
from typing import List, Optional, Tuple

from .vocabulary import DOCUMENT_OBJECT_NOUNS, ORGAN_ACTOR_END_RE, PARTY_TITLES, PARTY_TITLES_SET
from .reading import SENTENCE_DELIM_RE, _DATE_PAT, _parse_date_str

# 주체 추출 정규식: 당사자 호칭 또는 기관명 접미 + 주격/보조사
SUBJECT_RE = re.compile(
    r"(?:(?P<party>" + "|".join(PARTY_TITLES) + r")|(?P<organ>[가-힣]{0,15}(?:법원|위원회|세무서|경찰서|소방서|관할청|처분청|행정청|검찰청|노동청|국세청|구청|시청|지청|공단|사무소|공사|재판장|판사)))"
    r"(?P<particle>[은는이가의])"
)

# 절 분리 정규식: 쉼표, 세미콜론, 연결어미 (-고, -며, -나, -한 후, -한 뒤, -하여, -한바 등), 관형절 경계, 문장 종결어미 (R2)
CLAUSE_DELIMITER_RE = re.compile(
    r",\s*|;\s*|\n+|"
    r"(?<=[가-힣][다음함임것바기]\.)\s+|"
    r"(?:"
    r"(?<=[가-힣])(?:하고|했고|하고는|하며|했으나|하나|하지만|하였고|하였으나|하였으며|(?<!대)(?<!관)(?<!의)하여|한바|인바|"
    r"하였는데|되었는데|했는데|한데|인데|였는데|았는데|었는데|은바|는바|"
    r"(?:한|된|받은|보낸|마친|끝난)\s*(?:후|뒤|다음)(?:에|는|,|\s)?)|"
    r"(?:(?<=\.)|(?<=\d)|\s+)이(?:고|며|나|지만|인데)|"
    r"(?:(?<=\.)|(?<=\d)|\s+)에\s*대한|"
    r"(?<=[가-힣])(?:내린|처분한|결정한|신청한|청구한|제출한|발송한|송부한|체결한|약정한|작성한|"
    r"체결된|약정된|작성된|발송된|통지된|송달된|부과된|발령된|접수된|개최된)\s+(?=[가-힣]{2,})|"
    r"(?<=[가-힣])(?:다가|자마자|자)\s+"
    r")\s*"
)

# R6: 명확한 5대 제외 대상 정규식 (절 단위 검사)
EXCLUDE_CASE_LAW_RE = re.compile(
    r"(?:대법원|판결|판례|헌법재판소|결정례|선고|대판|선기)\s*(?:\d{2,4}[가-힣]+\d+|\d{4}\.\s*\d{1,2}\.\s*\d{1,2}\.|\([가-힣\s]+\))|"
    r"(?:법|령|규칙)\s*제\s*\d+\s*조"
)
EXCLUDE_FUTURE_RE = re.compile(
    r"(?:변제기|이행기|예정(?:이다|일|이며|이나)?|하기로\s*한다|하기로\s*약정|도래하지|기한이\s*도래)"
)
EXCLUDE_OPPONENT_CLAIM_RE = re.compile(
    r"(?:(?:라고|다고|라며|다며)\s*(?:(?:주장|진술|항변|번복)(?:하|합|했|하였|한)|다(?:투|툽|퉜|퉈))|"
    r"(?:라는|다는)\s*(?:피고|원고|신청인|상대방)?\s*(?:의\s*)?주장은)"
)
EXCLUDE_NEGATION_RE = re.compile(
    r"(?:하지\s*않았|하지\s*아니하였|한\s*사실이\s*없|한\s*바\s*없|되지\s*않았|아니하였다|없었다|아니다)"
)
# U2: 정정 서술 표지 통합 및 확장 ('착오이므로·오기이므로·바로잡는다' 포괄)
CORRECTION_MARKER_RE = re.compile(
    r"(?:(?:착오|오기)(?:이므로|이다|로|였|입)?|바로잡(?:는|는다면|는다|음|은|고자)?|정정(?:한다|합니다|하여|한|합니|되)?|이\s*아니라|가\s*아니라)"
)
EXCLUDE_CORRECTION_RE = CORRECTION_MARKER_RE


def _normalize_target(t: str) -> str:
    """대상 명사구에서 지시어('이 사건', '위', '해당', '동', '본건', '이', '그') 및 공백을 정규화하고,
    대상 끝에 붙은 사건 낱말(신청·청구·처분·통지·명령·결정·계약)을 분리한다 (W3, Z2).
    """
    if not t:
        return ""
    cleaned = re.sub(r"^(?:이\s*사건|위|해당|동|본건|이|그)\s*", "", t).strip()
    # 관형사형 용언 접두어(낸, 한, 제출한, 제기한, 내린, 받은, 보낸, 작성한, 송부한 등) 제거 (Z2)
    cleaned = re.sub(r"^(?:낸|한|제출한|제기한|내린|받은|보낸|작성한|송부한)\s*", "", cleaned)
    # 대상 끝에 사건 낱말이 붙어 있고 앞에 핵심 명사가 있는 경우(예: '인가 신청' -> '인가', '인가 처분' -> '인가') 분리
    m = re.match(r"^(?P<core>.+?)\s*(?:신청|청구|처분|통지|명령|결정|계약)(?:서|문)?$", cleaned)
    if m and m.group("core").strip():
        cleaned = m.group("core").strip()
    return re.sub(r"\s+", "", cleaned)


def _extract_target_modifier(t: str) -> Optional[str]:
    """대상 명사구 앞 수식어('1차', '2차', 'A', 'B' 등)를 추출한다 (R4)."""
    if not t:
        return None
    cleaned = re.sub(r"^(?:이\s*사건|위|해당|동|본건|이|그)\s*", "", t).strip()
    m = re.match(r"^((?:\d+차|[A-Za-z]))(?:\s+|$)", cleaned)
    return m.group(1) if m else None


def _same_object_noun(
    left: str,
    right: str,
    left_has_anaphora: bool = False,
    right_has_anaphora: bool = False,
) -> bool:
    """두 목적물 명사가 엄격히 일치하는지 판정한다 (R4, W3, Z4).

    핵심 명사와 수식어가 모두 같아야 하며, '1차 처분'과 '2차 처분'처럼 수식어가 다르면 다른 대상으로 본다.
    접미 일치는 짧은 쪽이 지시어로 해소된 대상(has_anaphora)이고, 긴 쪽이 바로 앞 대상일 때만 허용한다 (Z4).
    그 밖에는 핵심 명사 완전 일치만 인정한다.
    """
    mod_l = _extract_target_modifier(left)
    mod_r = _extract_target_modifier(right)
    if mod_l or mod_r:
        if mod_l != mod_r:
            return False

    a = _normalize_target(left)
    b = _normalize_target(right)
    if not a or not b:
        return False
    if a == b:
        return True
    # Z4: 접미 일치는 짧은 쪽이 지시어로 해소된 대상이고 긴 쪽의 접미어일 때만 허용
    if len(a) > len(b) and a.endswith(b) and len(b) >= 2 and right_has_anaphora:
        return True
    if len(b) > len(a) and b.endswith(a) and len(a) >= 2 and left_has_anaphora:
        return True
    return False


class EventSlot:
    """결정적 절 분리를 통해 추출된 단일 사건 슬롯 구조체 (주체, 사건종류, 대상, 일시)."""

    def __init__(
        self,
        clause_text: str,
        kind: str,
        surface_form: str,
        date_obj: Optional[datetime.date] = None,
        date_raw: str = "",
        time_str: Optional[str] = None,
        time_min: Optional[int] = None,
        relative_duration: Optional[Tuple[int, str]] = None,
        is_next_day: bool = False,
        is_zero_hour: bool = False,
        is_new_cycle: bool = False,
        has_subsequent_order: bool = False,
        period_group_id: Optional[int] = None,
        subject: Optional[str] = None,
        target: Optional[str] = None,
        cause_target: Optional[str] = None,
        has_anaphora: bool = False,
        span_in_block: Tuple[int, int] = (0, 0),
    ):
        self.clause_text = clause_text
        self.kind = kind
        self.surface_form = surface_form
        self.date_obj = date_obj
        self.date_raw = date_raw
        self.time_str = time_str
        self.time_min = time_min
        self.relative_duration = relative_duration
        self.is_next_day = is_next_day
        self.is_zero_hour = is_zero_hour
        self.is_new_cycle = is_new_cycle
        self.has_subsequent_order = has_subsequent_order
        self.period_group_id = period_group_id
        self.subject = subject
        self.target = target
        self.cause_target = cause_target
        self.has_anaphora = has_anaphora
        self.span_in_block = span_in_block

    def __repr__(self) -> str:
        return f"<EventSlot kind={self.kind} date={self.date_obj} subj={self.subject} target={self.target} cause_tgt={self.cause_target}>"


# 상대 기간 정규식
RELATIVE_DURATION_RE = re.compile(
    r"(?P<n>\d{1,3}|한|두|세|석|네|넉|다섯|여섯|일곱|여덟|아홉|열|열한|열두)\s*"
    r"(?P<unit>개월|달|년|일)\s*(?:간|동안)?\s*(?:근무|재직|복무|사용|거주)?\s*(?:뒤|후|다음)?"
)

# 상대 일자 정규식
RELATIVE_NEXT_DAY_RE = re.compile(r"(?:다음\s*날|이튿날|익일)")

# 오전 0시 기산 정규식 (민법 제157조 단서)
ZERO_HOUR_RE = re.compile(r"(?:0시|오전\s*0시|자정|초일\s*산입)")

# 같은 날 상대 표지 정규식 (T2)
RELATIVE_SAME_DAY_RE = re.compile(r"(?:같은\s?날|당일|동일자|동일\s?일시|그날)")

# 대상 명사구 추출 정규식: 사건 표면형 앞 명사구 (최대 3개 명사, 날짜 앞뒤 유연화, 부사어 허용) (Z2)
TARGET_PRE_RE = re.compile(
    r"(?P<target>(?:[그위해당동이]\s*)?(?:(?:\d+차|[A-Za-z])\s+)?(?:[가-힣0-9]{1,15}\s+){0,2}[가-힣0-9]{1,15})"
    r"(?:\s*(?:\d{4}[.\s\-년]+\d{1,2}[.\s\-월]+\d{1,2}[일\s.]*|\d{1,2}[.\s\-월]+\d{1,2}[일\s.]*))?"
    r"(?:의|에\s*대한|에\s*대하여|에\s*관한|에\s*관하여|[을를]|자)"
    r"(?:\s*(?:\d{4}[.\s\-년]+\d{1,2}[.\s\-월]+\d{1,2}[일\s.]*|\d{1,2}[.\s\-월]+\d{1,2}[일\s.]*))?"
    r"(?:\s*[가-힣0-9]{1,10}(?:에|에게|으로|로))?"
    r"(?:\s*(?:기각|각하|인용|거부|불허|승인|취소|불승인|일체))?\s*$"
)

_TARGET_WINDOW = 400
_POST_TARGET_TAIL_RE = re.compile(r"에\s*(?:대한|대하여|따른)\s*(?:것(?:이다|입니다)|처분|결정|명령)")

# AA2 정정: 대상 명사구 창 끊기 토큰 규칙 및 지시어/호칭 규칙
UNAMBIGUOUS_PARTICLES = (
    "은", "는", "을", "를", "에게", "에서", "으로", "와", "과", "에는", "에도"
)
DATE_TOKEN_RE = re.compile(r"^[\d:.\-년월일시분초경]+(?:에|부터|까지)?$")
CONNECTIVE_CUT_WORDS = {
    "관한", "대한", "인한", "따른", "대해", "관해", "의한",
    "오전", "오후", "같은", "날", "당일", "동일자", "그날", "앞서", "이미", "이", "가",
}
_ANAPHORA_PATTERN = re.compile(r"^(?P<ana>그|위|해당|동|본건|이\s*사건)\s+(?P<rest>[가-힣].*)")


def _is_particle_cut_token(tok: str) -> bool:
    """AA2 정정: 앞쪽 토큰이 단의 조사, 날짜, 당사자 호칭+조사인지 판정한다."""
    if tok in PARTY_TITLES_SET or tok in CONNECTIVE_CUT_WORDS:
        return True
    if DATE_TOKEN_RE.match(tok):
        return True
    if any(tok.endswith(p) for p in UNAMBIGUOUS_PARTICLES):
        return True
    for p in ("이", "가", "의", "에"):
        if tok.endswith(p) and len(tok) > len(p):
            stem = tok[:-len(p)]
            if stem in PARTY_TITLES_SET:
                return True
    return False


def _clean_target_candidate(raw: str) -> str:
    """AA2 정정: 대상 명사구 창의 앞쪽 토큰이 조사/관형연결/당사자호칭이면 거기서 창을 끊는다.
    마지막 토큰은 끊지 않으며, '이 사건'의 '이'는 끊지 않는다.
    """
    tokens = raw.strip().split()
    if not tokens:
        return ""

    if len(tokens) == 1:
        tok = tokens[0]
        if tok in PARTY_TITLES_SET or tok in ("그", "위", "해당", "동", "본건"):
            return ""
        return raw.strip()

    cut_idx = 0
    # 마지막 토큰(tokens[-1])은 끊지 않는다
    for i in range(len(tokens) - 2, -1, -1):
        tok = tokens[i]
        # '이 사건'의 '이'는 끊지 않는다
        if tok == "이" and i + 1 < len(tokens) and tokens[i + 1].startswith("사건"):
            continue
        if _is_particle_cut_token(tok):
            cut_idx = i + 1
            break

    cleaned_tokens = tokens[cut_idx:]
    if not cleaned_tokens:
        return ""

    if len(cleaned_tokens) == 1:
        if cleaned_tokens[0] in PARTY_TITLES_SET or cleaned_tokens[0] in ("그", "위", "해당", "동", "본건"):
            return ""

    return " ".join(cleaned_tokens)


def _check_target_anaphora(t_raw: str) -> Tuple[bool, str]:
    """AA3: 독립 토큰 지시어 여부를 판정하고, 핵심 대상을 분리한다."""
    m_ana = _ANAPHORA_PATTERN.match(t_raw)
    if not m_ana:
        return False, t_raw
    ana_kw = re.sub(r"\s+", "", m_ana.group("ana"))
    rest_t = m_ana.group("rest").strip()
    # '해당'은 뒤 명사가 대상 명사(문서·계약·사건)일 때만 지시어로 본다 (기관·장소·용역 등 제외)
    if ana_kw == "해당":
        if ORGAN_ACTOR_END_RE.search(rest_t) or rest_t in ("기관", "장소", "청", "부서", "법원", "회사"):
            return False, t_raw
        is_valid_anaphora_object = (
            rest_t in DOCUMENT_OBJECT_NOUNS
            or any(rest_t.endswith(k) for k in ("계약", "협약", "합의", "신청", "청구", "처분", "명령", "사건", "소장", "화재", "사고", "손해", "재해", "보정"))
        )
        if not is_valid_anaphora_object:
            return False, t_raw
    return True, rest_t


def _has_own_object_marker(text: str) -> bool:
    """AA1: 절 안에 자기 목적어/대상 표지(X을/를, X에 대하여/대한/관하여, 대상X의)가 있는지 검사한다."""
    if re.search(r"[가-힣0-9]{1,15}\s*[을를]", text):
        return True
    m_prep = re.search(r"(?P<noun>[가-힣0-9]{1,15})\s*에\s*(?:대하여|대한|관하여|대해|관해)", text)
    if m_prep and m_prep.group("noun") not in ("이", "그", "저", "위", "해당"):
        return True
    for m_ui in re.finditer(r"(?P<noun>[가-힣0-9]{1,15})\s*의", text):
        n = m_ui.group("noun").strip()
        if n in PARTY_TITLES_SET or bool(ORGAN_ACTOR_END_RE.search(n)) or n in ("관할청", "처분청", "행정청", "재판장", "판사", "법원", "회사", "담당 부서"):
            continue
        return True
    return False


# AA6 정정: 피동 술어 정규식
PASSIVE_VERB_RE = re.compile(
    r"(?:되었|되어|되고|되는|된|돼|됐|받았|받아|당하|내려지|내려졌|이루어지|이루어졌)"
)


def _is_passive_or_intransitive_event(kind: str, surf: str, clause_text: str = "", following_text: str = "") -> bool:
    """피동·자동사 사건 낱말인지 판정한다 (AA6 정정: 자동사 접수·발생·도달 및 사건 낱말 또는 일치 끝부터 절 끝까지 피동 술어)."""
    if kind in ("접수", "발생", "도달"):
        return True
    if any(p in surf for p in ("접수", "발생", "도달", "송달", "되", "돼", "됐", "되었", "받", "당하", "내려지", "내려졌", "이루어지", "이루어졌")):
        return True
    if following_text and PASSIVE_VERB_RE.search(following_text):
        return True
    if clause_text and PASSIVE_VERB_RE.search(clause_text):
        return True
    return False


def _apply_correction_slots(block_text: str, slots: List[EventSlot]) -> List[EventSlot]:
    """정정 문장 안에서는 정정 전 값(표지 앞 값)의 슬롯을 지우고, 정정 후 값('…로 바로잡/정정')만 남겨 반환한다 (U2)."""
    if not CORRECTION_MARKER_RE.search(block_text):
        return slots

    new_slots = list(slots)
    handled_sentences = set()

    for m_corr in CORRECTION_MARKER_RE.finditer(block_text):
        m_start = m_corr.start()
        sent_start = 0
        for delim in SENTENCE_DELIM_RE.finditer(block_text[:m_start]):
            sent_start = delim.end()
        sent_end = len(block_text)
        m_end_delim = SENTENCE_DELIM_RE.search(block_text[m_start:])
        if m_end_delim:
            sent_end = m_start + m_end_delim.start()

        sent_key = (sent_start, sent_end)
        if sent_key in handled_sentences:
            continue
        handled_sentences.add(sent_key)

        sent_text = block_text[sent_start:sent_end]
        m_first = CORRECTION_MARKER_RE.search(sent_text)
        split_pos = sent_start + (m_first.start() if m_first else 0)

        pre_corr_text = block_text[sent_start:split_pos]
        post_corr_text = block_text[split_pos:sent_end]

        pre_dates = []
        for m_pd in re.finditer(_DATE_PAT, pre_corr_text):
            p_obj = _parse_date_str(m_pd.group(0))
            if p_obj:
                pre_dates.append((p_obj, m_pd.group(0).strip()))

        post_dates = []
        for m_n in re.finditer(_DATE_PAT, post_corr_text):
            n_obj = _parse_date_str(m_n.group(0))
            if n_obj:
                post_dates.append((n_obj, m_n.group(0).strip()))

        pre_slots = [
            s for s in new_slots
            if s.span_in_block[0] >= sent_start and s.span_in_block[0] < split_pos
        ]

        if post_dates:
            post_date_obj, post_date_raw = post_dates[-1]
            if pre_slots:
                for s in pre_slots:
                    s.date_obj = post_date_obj
                    s.date_raw = post_date_raw
            else:
                if pre_dates:
                    target_old_obj = pre_dates[-1][0]
                    for s in new_slots:
                        if s.date_obj == target_old_obj and s.span_in_block[0] < split_pos:
                            s.date_obj = post_date_obj
                            s.date_raw = post_date_raw
                            break
        else:
            for s in pre_slots:
                if s in new_slots:
                    new_slots.remove(s)

    return new_slots


def _is_clause_excluded(clause_text: str) -> bool:
    """해당 절이 4대 제외 대상(판례/법령, 장래/예정, 상대방 주장, 부정)에 해당하는지 검사한다 (R6, U2: 정정은 문장 단위 처리로 이전)."""
    if EXCLUDE_CASE_LAW_RE.search(clause_text):
        return True
    if EXCLUDE_FUTURE_RE.search(clause_text):
        return True
    if EXCLUDE_OPPONENT_CLAIM_RE.search(clause_text):
        return True
    if EXCLUDE_NEGATION_RE.search(clause_text):
        return True
    return False
