"""서증 조항 원용 진술 — 서증 번호와 조항의 꼴, 면제·부과 낱말, 조항 진술 자료.

`claim_engine.internal_inconsistency`에 있던 정의를 글자 그대로 옮겼다.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

# 서증 번호 및 조항 인용 패턴
_EXHIBIT_CLAUSE_RE = re.compile(
    r"(?P<exhibit>(?:갑|을)\s*제?\s*\d+\s*호증(?:\s*\([^)]*\))?)\s*(?P<clause>제\s*\d+\s*조)"
)
_CLAUSE_EXEMPTION_RE = re.compile(r"(?:지체상금[이가을를]?\s*(?:전액\s*)?면제|면제되었|책임이\s*없|성립하지\s*않|부존재|무효)")
_CLAUSE_IMPOSITION_RE = re.compile(r"(?:(?:지체상금|손해배상금|위약금|대금)[이가을를]?\s*(?:전액\s*)?(?:부과|청구)|부과되|부과하여야|지급하여야|청구하여야|유효)")


@dataclass
class _ExhibitClauseStatement:
    exhibit_clause_key: str
    effect: str
    sentence: str
    page: int
