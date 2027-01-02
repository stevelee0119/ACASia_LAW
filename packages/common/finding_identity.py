"""문서 간(프로젝트 단위) 지적의 신원 — 무엇이 같은 지적인가.

여러 문서를 함께 보는 검사들은 같은 어긋남을 저마다 찾을 수 있다(주장 대조와 사건 날짜 대조가 같은 두 자리를 본다).
그래서 모은 지적에서 같은 것을 하나로 줄이는데, 무엇이 '같은 것'인지는 이 한 곳에서 정한다.

1. 어긋난 자리(`sources`)와 어긋난 값(`differences`)을 밝힌 지적: 자리와 값이 같으면 같은 지적이다.
   찾은 검사가 달라도 같다.
2. 그 밖의 지적: 규칙·대상 문서와 위치·상대 문서·제목·설명이 모두 같아야 같은 지적이다.
   자리나 값을 밝히지 않은 지적끼리는 내용이 같다는 근거가 없으므로 서로 다른 지적으로 남긴다.
"""
from __future__ import annotations

import json
from typing import Any


def project_finding_identity(finding: Any) -> str:
    """문서 간 지적의 신원. 같은 문자열이면 같은 지적이다."""
    features = finding.confidence_features or {}
    places = sorted((source.get("document_id") or "", source.get("block_id") or "", tuple(source.get("span") or ()))
                    for source in features.get("sources") or [])
    differences = features.get("differences")
    if places and differences is not None:
        return json.dumps(["어긋남", places, differences], sort_keys=True, ensure_ascii=False, default=str)
    return json.dumps(
        ["지적", finding.rule_id or str(finding.type), finding.document_id or "", finding.block_id or "",
         finding.page, list(finding.span or ()), places, features.get("other_document_id") or "",
         finding.title, finding.detail],
        sort_keys=True, ensure_ascii=False, default=str)
