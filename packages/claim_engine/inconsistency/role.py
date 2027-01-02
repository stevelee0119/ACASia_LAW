"""당사자 지위 진술 — 맞서는 지위의 짝, 제외 낱말, 지위 진술 자료.

`claim_engine.internal_inconsistency`에 있던 정의를 글자 그대로 옮겼다.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

# T8: 당사자 지위 닫힌 짝 사전 (임대인/임차인, 매도인/매수인, 도급인/수급인, 대주/차주, 위임인/수임인)
PARTY_ROLE_PAIRS = {
    "임대인": "임차인",
    "임차인": "임대인",
    "매도인": "매수인",
    "매수인": "매도인",
    "도급인": "수급인",
    "수급인": "도급인",
    "대주": "차주",
    "차주": "대주",
    "위임인": "수임인",
    "수임인": "위임인",
}

# T8: 당사자 지위 결합 정규식: X는 (… 계약의|에서) Z(이다|로서|인)
_PARTY_ROLE_STMT_RE = re.compile(
    r"(?P<party>원고|피고(?:인)?|신청인|피신청인)(?:는|은|이|가)\s*"
    r"(?:[^.\n]{0,30}?(?P<contract>임대차|매매|도급|공사|대여|위임)(?:계약)?(?:의|에서|상)\s*)?"
    r"(?P<role>임대인|임차인|매도인|매수인|도급인|수급인|대주|차주|위임인|수임인)"
    r"(?:이다|입니다|(?:으)?로서|인|이며|이고|에\s*해당)"
)
_ROLE_EXCLUDE_RE = re.compile(r"(?:전대|전차|전대차|반소|별개)")


@dataclass
class _RoleStatement:
    target_key: str
    party: str
    contract: str
    role: str
    sentence: str
    page: int
