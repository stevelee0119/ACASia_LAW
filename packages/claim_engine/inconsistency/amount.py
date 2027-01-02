"""금액 진술 — 계약 총액의 꼴과 낱말, 한국어 금액 읽기, 금액 진술 자료.

`claim_engine.internal_inconsistency`에 있던 정의를 글자 그대로 옮겼다.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional

# 한국어 금액 파싱 패턴 (T5, Y8: 천·백·십 및 한글 수사 일~구, 스물~쉰 혼용 지원, 서술어 삼킴 방지)
_KOREAN_MONEY_RE = re.compile(
    r"(?:"
    r"(?P<eok>\d+(?:,\d{3})*|\d+)\s*억\s*(?:(?P<man>[0-9,천백십일이삼사오육칠팔구]+)\s*만\s*)?(?:(?P<won>[0-9,천백십일이삼사오육칠팔구]+)\s*)?원?"
    r"|"
    r"(?P<man_only>[0-9,천백십일이삼사오육칠팔구]+)\s*만\s*(?:(?P<won_sub>[0-9,천백십일이삼사오육칠팔구]+)\s*)?원?"
    r"|"
    r"(?P<won_only>\d+(?:,\d{3})*|\d+)\s*원"
    r")"
)

# T4, Y1: 계약 대금 명사 사전 (전체 기재: 매매대금, 공사대금, 용역대금, 차임, 보증금, 대여금, 약정금, 계약금액, 대금)
CONTRACT_AMOUNT_NOUNS = frozenset({
    "매매대금", "공사대금", "용역대금", "차임", "보증금", "임대차보증금",
    "대여금", "약정금", "계약금액", "대금",
})

# Y1: 명시 총액 표지 정규식 (총·총액·합계·전액 결합 시에만 참)
_EXPLICIT_TOTAL_KEYWORD_RE = re.compile(
    r"(?:(?<![가-힣])총\s*(?:매매대금|공사대금|용역대금|임대차보증금|보증금|대여금|약정금|계약금액|대금|차임|금액|비용)|"
    r"(?:매매대금|공사대금|용역대금|계약금액|대금|약정금|대여금)\s*총액|총액|전액|합계|총\s*약정금액)"
)

# Y1, Q3, QQ2: 금액 확정 서술 패턴 (값 바로 뒤에 붙는 서술만 re.match로 매칭)
_DEFINITIVE_PREDICATE_MATCH_RE = re.compile(
    r"^\s*(?:"
    r"(?:(?:이|였|이었)(?:다|습니다|음)|입니다|이다|임)|"
    r"(?:(?:으)?로\s*(?:정하|약정|합의|기재|명시))"
    r")"
)

# Y1: 지급·변제 배제 술어 패턴 (지급·변제·송금·입금·수령 등은 계약 총액 슬롯 제외)
_DISCHARGE_PREDICATE_RE = re.compile(
    r"(?:지급(?:하|합|했|하였|될|된|할|받)?|변제(?:하|합|했|하였|할)?|송금(?:하|합|했|하였|할)?|입금(?:하|합|했|하였|할)?|수령(?:하|합|했|하였|할)?|납부|상환|지출|결제)"
)

# Y1: 부분 금액 배제 수식어 (중·가운데·의 일부·그중 등 포함)
_PARTIAL_PREFIX_RE = re.compile(
    r"(?:잔금|잔대금|중[·\s]*잔금|나머지|일부|지연손해금|이자|원리금|계약금|중도금|중|가운데|의\s*일부|그중|그\s*가운데)\s*$"
)

# Y2: 대금 명사 정규형 매핑 함수
def _normalize_amount_noun(text: str) -> str:
    """대금 명사를 정규형(대금, 보증금, 차임, 대여금, 약정금 등)으로 변환한다 (Y2)."""
    if re.search(r"보증금|임대차보증금", text):
        return "보증금"
    if re.search(r"차임|월세", text):
        return "차임"
    if re.search(r"대여금", text):
        return "대여금"
    if re.search(r"약정금", text):
        return "약정금"
    if re.search(r"매매대금|공사대금|용역대금|계약금액|대금", text):
        return "대금"
    return "대금"

KOREAN_NUM_MAP = {
    "일": 1, "이": 2, "삼": 3, "사": 4, "오": 5, "육": 6, "칠": 7, "팔": 8, "구": 9,
    "스물": 20, "서른": 30, "마흔": 40, "쉰": 50,
}

def _korean_digit_val(s: Optional[str]) -> int:
    if not s:
        return 1
    s = s.strip()
    if s.isdigit():
        return int(s)
    return KOREAN_NUM_MAP.get(s, 1)

def _parse_sub_chunk(s: str) -> int:
    """천, 백, 십 단위 및 아라비아/한글 숫자가 혼용된 금액 청크를 정수로 변환한다 (T5, Y8)."""
    s = s.strip().replace(",", "")
    if not s:
        return 0
    if s.isdigit():
        return int(s)

    total = 0
    # 천 단위
    m_cheon = re.search(r"(\d+|[일이삼사오육칠팔구])?천", s)
    if m_cheon:
        val = _korean_digit_val(m_cheon.group(1))
        total += val * 1000
        s = s[:m_cheon.start()] + s[m_cheon.end():]
    # 백 단위
    m_baek = re.search(r"(\d+|[일이삼사오육칠팔구])?백", s)
    if m_baek:
        val = _korean_digit_val(m_baek.group(1))
        total += val * 100
        s = s[:m_baek.start()] + s[m_baek.end():]
    # 십 단위
    m_sip = re.search(r"(\d+|[일이삼사오육칠팔구])?십", s)
    if m_sip:
        val = _korean_digit_val(m_sip.group(1))
        total += val * 10
        s = s[:m_sip.start()] + s[m_sip.end():]
    # 한글 수사(스물, 서른 등)
    for k_w, k_v in [("스물", 20), ("서른", 30), ("마흔", 40), ("쉰", 50)]:
        if k_w in s:
            total += k_v
            s = s.replace(k_w, "")
    # 남은 숫자 (아라비아 숫자 또는 한글 일의 자리)
    m_rem = re.search(r"\d+", s)
    if m_rem:
        total += int(m_rem.group(0))
    else:
        for k_w, k_v in [("일", 1), ("이", 2), ("삼", 3), ("사", 4), ("오", 5), ("육", 6), ("칠", 7), ("팔", 8), ("구", 9)]:
            if k_w in s:
                total += k_v
                break
    return total


def _parse_korean_amount(text: str) -> Optional[int]:
    """한국어 금액 표현을 원 단위 정수로 환산한다 (T5, Y8).
    
    천·백·십 혼용 ('2억 5천만 원', '3천5백만 원', '1억2천만 원', '5,000만 원' 등)을 지원한다.
    """
    m = _KOREAN_MONEY_RE.search(text)
    if not m:
        return None
    eok_str = m.group("eok")
    man_str = m.group("man") or m.group("man_only")
    won_str = m.group("won") or m.group("won_sub") or m.group("won_only")

    total = 0
    if eok_str:
        total += int(eok_str.replace(",", "")) * 100_000_000
    if man_str:
        total += _parse_sub_chunk(man_str) * 10_000
    if won_str:
        total += _parse_sub_chunk(won_str)
    return total if total > 0 else None


# --- 3. 슬롯 데이터 클래스 ---

@dataclass
class _AmountStatement:
    target_key: str
    amount: int
    raw_amount: str
    sentence: str
    page: int
