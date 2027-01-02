"""날짜·시각·소제목·문장 경계를 읽는 도우미.

`claim_engine.date_verifier`에 있던 정의를 글자 그대로 옮겼다.
"""
from __future__ import annotations

import datetime
import re
from typing import Optional, Tuple

from .vocabulary import KOREAN_NUMERAL_MAP

# 소제목/목차 번호 패턴 (한국 법률 서면의 일반적인 번호·기호 체계)
# 1. , 가. , (1) , (가) , 1) , [소제목] , 【소제목】 , <소제목> , 제1조 등
HEADING_LINE_RE = re.compile(
    r"^\s*(?:"
    r"(?:[0-9]{1,3}|[가나다라마바사아자차카타파하]|[ㄱ-ㅎ]|[IVXLCDM]+)\s*[\.\)]\s*|"  # 1. , 가. , 1) , I. 등
    r"\((?:[0-9]{1,3}|[가나다라마바사아자차카타파하]|[ㄱ-ㅎ])\)\s*|"                   # (1) , (가) 등 (교대 묶음 누락 수정)
    r"\[[^\]\n]{1,60}\]|"                                                            # [소제목]
    r"【[^】\n]{1,60}】|"                                                            # 【소제목】
    r"<[^>\n]{1,60}>|"                                                               # <소제목>
    r"제\s*[0-9]{1,3}\s*[조항]\s*"                                                   # 제1조 등 ([조항조] 중복 수정)
    r")\s*(?P<title>[^\n]{1,80})"
)

# 구조적 패턴용 날짜 부분 정규식 (하이픈, 슬래시, 온점, 년월일, 요일 괄호 병기 허용)
_DATE_PAT = (
    r"(?:19|20)\d{2}\s*(?:[.\-/]\s*\d{1,2}\s*[.\-/]\s*\d{1,2}\s*\.?|년\s*\d{1,2}\s*월\s*\d{1,2}\s*일)"
    r"(?:\s*\([월화수목금토일](?:요일)?\)|\s*[월화수목금토일]요일)?"
)

# 문장 종결자 정규식: 한글 뒤 마침표, 세미콜론, 개행 (날짜 마침표 오인 방지)
SENTENCE_DELIM_RE = re.compile(r"(?<=[가-힣])\.\s*|[;\n]+")


def _detect_heading(line: str) -> Optional[str]:
    """한 줄이 소제목/목차인지 검사하여 정리된 소제목 문자열을 반환한다."""
    line_s = line.strip()
    if not line_s or len(line_s) > 80:
        return None
    m = HEADING_LINE_RE.match(line_s)
    if m:
        return line_s
    return None


def _find_effective_heading(text: str, match_start: int, block_heading: Optional[str]) -> Optional[str]:
    """매칭 위치 이전의 텍스트 또는 블록/문서 흐름상 유효한 소제목을 반환한다."""
    prefix_text = text[:match_start]
    lines = prefix_text.splitlines()
    for line in reversed(lines):
        h = _detect_heading(line)
        if h:
            return h
    return block_heading


def _parse_valid_date(year: int, month: int, day: int) -> Optional[datetime.date]:
    """유효한 날짜인지 검사하고 date 객체를 반환한다. 유효하지 않으면 None."""
    try:
        return datetime.date(year, month, day)
    except (ValueError, OverflowError):
        return None


def _parse_date_str(text: str) -> Optional[datetime.date]:
    """날짜 문자열(YYYY. M. D., YYYY-MM-DD, YYYY년 M월 D일 등)에서 date 객체를 추출한다."""
    nums = [int(x) for x in re.findall(r"\d+", text)[:3]]
    if len(nums) != 3:
        return None
    return _parse_valid_date(nums[0], nums[1], nums[2])


def _parse_minutes(hhmm: str) -> Optional[int]:
    """HH:MM 문자열을 자정 기준 분(0~1440)으로 변환한다."""
    parts = hhmm.strip().split(":")
    if len(parts) != 2:
        return None
    try:
        h, m = int(parts[0]), int(parts[1])
        if 0 <= h <= 24 and 0 <= m < 60:
            return h * 60 + m
    except ValueError:
        pass
    return None


def _parse_numeral(val: str) -> Optional[int]:
    """숫자 또는 한국어 고유어 수관형사('한', '두', '세' 등)를 정수로 변환한다."""
    v = val.strip()
    if v.isdigit():
        return int(v)
    return KOREAN_NUMERAL_MAP.get(v)


# 시각 정규식 (HH:MM 또는 N시 M분, 오전/오후 결합 지원; D2: 시간 길이·서수·합성 명사 오탐 방지)
TIME_RE = re.compile(
    r"(?<![\d제])(?:(?P<ampm>오전|오후)\s?)?"
    r"(?:(?P<h1>[012]?\d):(?P<m1>[0-5]\d)|(?P<h2>[012]?\d)\s?시(?!간|각|행|효|점|기|장|설)(?:\s?(?P<m2>[0-5]\d)\s?분)?)(?!\d)"
)


def _parse_time_match(m: re.Match) -> Optional[Tuple[str, int]]:
    """TIME_RE 일치 객체에서 (원문 시각 문자열, 자정 기준 분 0~1440) 튜플을 반환한다 (T2)."""
    ampm = m.group("ampm")
    h_str = m.group("h1") or m.group("h2")
    m_str = m.group("m1") or m.group("m2") or "0"
    if h_str is None:
        return None
    h = int(h_str)
    minute = int(m_str)
    if not (0 <= h <= 24 and 0 <= minute < 60):
        return None
    if ampm == "오후" and 1 <= h <= 11:
        h += 12
    elif ampm == "오전" and h == 12:
        h = 0
    total_min = h * 60 + minute
    if total_min > 1440:
        return None
    return (m.group(0).strip(), total_min)


# 연도 생략 날짜 정규식 (R9: M월 D일 또는 M. D.)
_DATE_NO_YEAR_RE = re.compile(
    r"(?<!\d)(?:(?P<m1>[01]?\d)\s*월\s*(?P<d1>[0-3]?\d)\s*일|(?P<m2>[01]?\d)\s*[./-]\s*(?P<d2>[0-3]?\d)\s*\.?)"
    r"(?:\s*\([월화수목금토일](?:요일)?\)|\s*[월화수목금토일]요일)?"
)
