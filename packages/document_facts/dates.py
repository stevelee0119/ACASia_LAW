"""날짜 꼴 — 연·월·일이 모두 적힌 날짜.

`claim_engine.evidence_consistency`에 있던 꼴을 그대로 옮겼다(증거 정합성·법리 규칙이 함께 쓴다).
`claim_engine.chronology.DATE_RE`는 끝의 마침표를 날짜에 넣지 않는 다른 꼴이다. 하나로 모으는 일은
결과가 달라지는 변경이라 따로 한다(구조 개편 계획 2B 날짜).
"""
from __future__ import annotations

import re

FULL_DATE_RE = re.compile(r"(?P<y>(?:19|20)\d{2})\s*[.\-년]\s*(?P<m>\d{1,2})\s*[.\-월]\s*(?P<d>\d{1,2})\s*[.일]?")
