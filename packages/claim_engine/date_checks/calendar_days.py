"""요일과 달력 — 요일 이름, 날짜·요일 병기 꼴, 주말·공휴일.

`claim_engine.date_verifier`에 있던 정의를 글자 그대로 옮겼다.
"""
from __future__ import annotations

import datetime
import re

# 요일 매핑 (0: 월요일, 6: 일요일)
KOREAN_WEEKDAYS = ["월", "화", "수", "목", "금", "토", "일"]
WEEKDAY_MAP = {name: idx for idx, name in enumerate(KOREAN_WEEKDAYS)}

# 날짜 + 요일 병기 패턴: 예) 2026. 3. 20.(목), 2026년 3월 20일(목요일), 2025. 9. 1. 화요일에
# 요일 단어 뒤에 조사(에, 은, 는, 이, 가, 을, 를, 의, 로, 으로, 부터, 까지)가 붙는 서식도 허용
DATE_WEEKDAY_RE = re.compile(
    r"(?P<year>\d{4})[.\s년/-]+(?P<month>\d{1,2})[.\s월/-]+(?P<day>\d{1,2})(?:일)?[\s.]*"
    r"(?:\((?P<weekday>[월화수목금토일])(?:요일)?\)|(?P<weekday_word>[월화수목금토일])요일)"
    r"(?:[에은는이가을를의]|으로|로|부터|까지)?(?![가-힣])"
)

# 일반 날짜 패턴: 예) 2026. 2. 29., 2026년 2월 29일
DATE_GENERAL_RE = re.compile(
    r"(?P<year>\d{4})[.\s년/-]+(?P<month>\d{1,2})[.\s월/-]+(?P<day>\d{1,2})[일]?"
)


def _is_holiday_or_weekend(d: datetime.date) -> bool:
    """토요일(5), 일요일(6) 또는 관공서 법정 공휴일 여부를 판정한다 (민법 제161조)."""
    if d.weekday() in (5, 6):
        return True
    fixed_holidays = {
        (1, 1),   # 신정
        (3, 1),   # 삼일절
        (5, 5),   # 어린이날
        (6, 6),   # 현충일
        (8, 15),  # 광복절
        (10, 3),  # 개천절
        (10, 9),  # 한글날
        (12, 25), # 기독탄신일
    }
    return (d.month, d.day) in fixed_holidays


def _adjust_for_holiday(d: datetime.date) -> datetime.date:
    """민법 제161조에 따라 말일이 토요일 또는 공휴일인 경우 익일(다음 영업일)로 순연한다."""
    cur = d
    while _is_holiday_or_weekend(cur):
        cur += datetime.timedelta(days=1)
    return cur
