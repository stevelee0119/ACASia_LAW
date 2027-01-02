"""문서 종류 가늠 — 앞부분 몇 줄의 표제로 서면의 종류를 본다.

`claim_engine.classification`에 있던 것을 그대로 옮겼다(주장 분류·내부 인용 점검·검체 대조가 함께 쓴다).
"""
from __future__ import annotations

import re
from typing import Iterable


def document_kind(first_lines: Iterable[str]) -> str:
    """앞부분 몇 줄로 문서 종류를 가늠한다. 판단 근거가 없으면 UNKNOWN."""
    head = " ".join(list(first_lines)[:8])
    for kind, pattern in (
        ("TEST_MATERIAL", r"테스트|시험\s*자료|검증용|합성"),
        ("COMPLAINT", r"소\s*장"), ("BRIEF", r"준\s*비\s*서\s*면"), ("ANSWER", r"답\s*변\s*서"),
        ("APPEAL", r"항소이유서|상고이유서"), ("OPINION_LETTER", r"의견서"),
        ("CRIMINAL_COMPLAINT", r"고소장|고발장"), ("CONTRACT", r"계약서"), ("REPORT", r"보고서"),
    ):
        if re.search(pattern, head):
            return kind
    return "UNKNOWN"
