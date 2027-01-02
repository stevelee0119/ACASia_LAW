"""문서 한 건의 날짜 검증 — 진입 함수.

`claim_engine.date_verifier.verify_dates_in_document`를 옮겼다. 본문은 최상위 문장 경계에서 세 덩어리로 잘라
`block_checks`·`notice`·`order`의 함수로 보냈고, 여기서는 같은 순서로 부른다.
"""
from __future__ import annotations

import datetime
import re
from typing import List, Optional

from packages.common.schemas import Finding, NormalizedDocument

from .reading import _parse_valid_date
from .block_checks import _check_block_dates
from .notice import _check_send_date_inversion
from .order import _check_event_order


def verify_dates_in_document(doc: NormalizedDocument) -> List[Finding]:
    """문서 내 모든 텍스트 블록에서 날짜 유효성, 요일 정합성, 경과일수를 검증한다."""
    findings: List[Finding] = []

    # 서면의 기준 해고일/처분일 등 추출 시도 (문맥용)
    context_incident_date: Optional[datetime.date] = None
    for block in doc.body_blocks():
        t = block.text
        m_inc = re.search(r"(?:해고일|처분일|통지일)은?\s*(?:은|는|이|가)?\s*(\d{4})[.\s년/-]+(\d{1,2})[.\s월/-]+(\d{1,2})", t)
        if m_inc:
            y, m, d = int(m_inc.group(1)), int(m_inc.group(2)), int(m_inc.group(3))
            d_obj = _parse_valid_date(y, m, d)
            if d_obj:
                context_incident_date = d_obj
                break

    current_heading = _check_block_dates(doc, findings, context_incident_date)
    _check_send_date_inversion(doc, findings)
    _check_event_order(doc, findings, current_heading)

    return findings
