"""일수 — 경과 일수·기간 일수의 꼴과 민법상 기간 만료일.

`claim_engine.date_verifier`에 있던 정의를 글자 그대로 옮겼다.
"""
from __future__ import annotations

import calendar
import datetime
import re

from .calendar_days import _adjust_for_holiday

# 일수 경과 패턴: 예) "통지일로부터 N일이 지난 YYYY. M. D.", "YYYY. M. D.로부터 N일이 지난 YYYY. M. D."
DAYS_ELAPSED_RE = re.compile(
    r"(?:(?:(?P<from_y>\d{4})[.\s년/-]+(?P<from_m>\d{1,2})[.\s월/-]+(?P<from_d>\d{1,2})[일\s.]*)|(?:해고일|퇴사일|처분일|작성일|통지일))(?:로부터|부터|에서|이후|후)\s*"
    r"(?P<days>\d{1,4})\s*(?:일|日)\s*(?:이\s*지난|경과한|후의?|째\s*되는)?\s*"
    r"(?P<to_y>\d{4})[.\s년/-]+(?P<to_m>\d{1,2})[.\s월/-]+(?P<to_d>\d{1,2})[일\s.]*"
)

# T1: 'A부터 B까지 N일(간|동안)' — 양 끝을 넣어 세는 기간 일수(민법 제157조 초일 불산입 여부에 따라 1일 차이 허용)
DAYS_RANGE_RE = re.compile(
    r"(?P<from_y>\d{4})[.\s년/-]+(?P<from_m>\d{1,2})[.\s월/-]+(?P<from_d>\d{1,2})[일.]?\s?(?:부터|에서)\s?"
    r"(?P<to_y>\d{4})[.\s년/-]+(?P<to_m>\d{1,2})[.\s월/-]+(?P<to_d>\d{1,2})[일.]?\s?까지\s?"
    r"(?:(?:총|모두|합계)\s?)?(?P<days>\d{1,4})\s?일\s?(?:간|동안|에\s?걸쳐)"
)

_DAY_COUNT_BASIS_RE = re.compile(r"영업일|근무일|평일|공휴일|휴일|주말|근로일|출근일|실근무|제외")


def _add_civil_period(
    start: datetime.date,
    n: int,
    unit: str,
    *,
    inclusive: bool = False,
    adjust_holiday: bool = False,
) -> datetime.date:
    """민법 제157조(초일 불산입 및 오전 0시 기산 초일 산입)·제159조·제160조(역에 의한 계산)·제161조(공휴일 익일 만료) 기간 만료일 산출.

    - 일 단위: 초일 불산입 시 start + n일, 초일 산입(오전 0시 시작 등 예외) 시 start + max(0, n - 1)일.
    - 월/달/개월·년 단위: 역에 의하여 계산하되 마지막 달에 해당 일이 없으면 그 달의 말일로 하며(민법 제160조 제3항),
      초일 불산입 시 전일(해당일)에 만료하고, 초일 산입 시 하루 앞선 날을 최소 만료 가능일로 반환한다.
    - adjust_holiday: 민법 제161조에 따라 말일이 토요일 또는 공휴일인 경우 익일 만료 순연 적용.
    """
    if unit == "일":
        offset = max(0, n - 1) if inclusive else n
        expiry = start + datetime.timedelta(days=offset)
    else:
        months = n * 12 if unit == "년" else n
        y, m = divmod(start.month - 1 + months, 12)
        year, month = start.year + y, m + 1
        last_day = calendar.monthrange(year, month)[1]
        expiry_excl = datetime.date(year, month, min(start.day, last_day))
        expiry = expiry_excl - datetime.timedelta(days=1) if inclusive else expiry_excl

    if adjust_holiday:
        expiry = _adjust_for_holiday(expiry)
    return expiry
