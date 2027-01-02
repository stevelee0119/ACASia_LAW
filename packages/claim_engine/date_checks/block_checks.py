"""블록마다 보는 날짜 검사 — 요일 불일치, 달력에 없는 날짜, 기간 일수, 경과 일수.

`claim_engine.date_verifier.verify_dates_in_document`의 첫 덩어리(본문 블록 반복문)를 글자 그대로 옮겨 함수로 묶었다.
"""
from __future__ import annotations

import calendar
import datetime
import re
from typing import List, Optional

from packages.common.enums import EvidenceGrade, FindingType, Severity, VerificationStatus
from packages.common.schemas import Evidence, Finding, NormalizedDocument

from .vocabulary import ENGINE_NAME
from .reading import _detect_heading, _find_effective_heading, _parse_valid_date
from .calendar_days import DATE_GENERAL_RE, DATE_WEEKDAY_RE, KOREAN_WEEKDAYS
from .day_counts import DAYS_ELAPSED_RE, DAYS_RANGE_RE, _DAY_COUNT_BASIS_RE


def _check_block_dates(
    doc: NormalizedDocument,
    findings: List[Finding],
    context_incident_date: Optional[datetime.date],
) -> Optional[str]:
    """블록마다 요일 불일치·없는 날짜·기간 일수·경과 일수를 본다. 지적은 `findings`에 더하고, 마지막으로 본 소제목을 돌려준다."""
    from packages.document_engine.ocr import normalize_ocr_legal_tokens

    _raw_ocr_pages = (getattr(doc, "structure", None) or {}).get("ocr_pages")
    ocr_pages = set(_raw_ocr_pages) if isinstance(_raw_ocr_pages, (list, tuple, set)) else set()
    # 문서 흐름상 직전 소제목/목차 추적
    current_heading: Optional[str] = None

    for block in doc.body_blocks():
        text = block.text
        if not text:
            continue
        if getattr(block, "source_layer", None) == "ocr_layer" or block.page in ocr_pages:
            text, _ = normalize_ocr_legal_tokens(text)

        # 블록의 첫 번째 줄이 소제목인지 검사하여 현재 활성 소제목을 갱신한다
        first_line = text.splitlines()[0] if text.splitlines() else ""
        first_heading = _detect_heading(first_line)
        if first_heading:
            current_heading = first_heading

        # 1. 날짜 + 요일 불일치 검증 (DATE-WEEKDAY)
        for m in DATE_WEEKDAY_RE.finditer(text):
            y = int(m.group("year"))
            month = int(m.group("month"))
            day = int(m.group("day"))
            weekday_str = m.group("weekday") or m.group("weekday_word")

            d_obj = _parse_valid_date(y, month, day)
            if d_obj is not None:
                actual_weekday_idx = d_obj.weekday()
                actual_weekday_str = KOREAN_WEEKDAYS[actual_weekday_idx]

                if weekday_str != actual_weekday_str:
                    matched_str = m.group(0)
                    eff_h = _find_effective_heading(text, m.start(), current_heading)

                    features = {
                        "deterministic_rule": True,
                        "stated_date": f"{y}. {month}. {day}.",
                        "stated_weekday": weekday_str,
                        "actual_weekday": actual_weekday_str,
                        "rule_id": "claim_engine.date_verifier:DATE_WEEKDAY_MISMATCH",
                    }
                    if eff_h:
                        features["heading"] = eff_h

                    h_prefix = f"[{eff_h}] " if eff_h else ""

                    findings.append(
                        Finding.create(
                            type=FindingType.TIMELINE_CONTRADICTION,
                            status=VerificationStatus.CONTRADICTED,
                            severity=Severity.MEDIUM,
                            evidence_grade=EvidenceGrade.A,
                            title=f"날짜와 요일 불일치: {y}. {month}. {day}.({weekday_str}) → 실제 {actual_weekday_str}요일",
                            detail=(
                                f"{h_prefix}본문에 기재된 '{matched_str}'의 요일 표기가 달력과 일치하지 않는다. "
                                f"{y}년 {month}월 {day}일은 {actual_weekday_str}요일이나 본문에는 {weekday_str}요일로 기재되었다."
                            ),
                            confidence=1.0,
                            confidence_features=features,
                            document_id=doc.document_id,
                            block_id=block.block_id,
                            page=block.page,
                            engine=ENGINE_NAME,
                            rule_id="DATE.WEEKDAY_MISMATCH",
                            tags=["TIMELINE", "DATE-WEEKDAY", "CALENDAR"],
                            evidence=[
                                Evidence.create(
                                    description=f"{h_prefix}달력 역법상 요일 불일치".strip(),
                                    grade=EvidenceGrade.A,
                                    document_id=doc.document_id,
                                    block_id=block.block_id,
                                    page=block.page,
                                    excerpt=matched_str,
                                    supports=True,
                                )
                            ],
                        )
                    )

        # 2. 존재하지 않는 날짜 검증 (DATE-INVALID)
        # 예: 2026. 2. 29. (2026년은 평년) 또는 "2026. 2." 아래 "2. 29." / "2월 29일"
        # 1) YYYY. MM. DD. 직접 매칭
        for m in DATE_GENERAL_RE.finditer(text):
            y = int(m.group("year"))
            month = int(m.group("month"))
            day = int(m.group("day"))

            # 1~12월 범위에서 일이 1~31 범위 내이나 달력상 존재하지 않는 경우 (예: 4월 31일, 평년 2월 29일 등)
            if 1 <= month <= 12 and 1 <= day <= 31:
                if _parse_valid_date(y, month, day) is None:
                    matched_str = m.group(0)
                    is_leap = calendar.isleap(y)
                    eff_h = _find_effective_heading(text, m.start(), current_heading)

                    features = {
                        "deterministic_rule": True,
                        "year": y,
                        "month": month,
                        "day": day,
                        "is_leap_year": is_leap,
                        "rule_id": "claim_engine.date_verifier:DATE_INVALID",
                    }
                    if eff_h:
                        features["heading"] = eff_h

                    h_prefix = f"[{eff_h}] " if eff_h else ""

                    findings.append(
                        Finding.create(
                            type=FindingType.EVIDENCE_DATE_INVALID,
                            status=VerificationStatus.CONTRADICTED,
                            severity=Severity.HIGH,
                            evidence_grade=EvidenceGrade.A,
                            title=f"달력상 존재하지 않는 날짜 기재: {matched_str}",
                            detail=(
                                f"{h_prefix}{y}년 {month}월에는 {day}일이 존재하지 않는다"
                                + (f" ({y}년은 평년으로 2월 28일까지 존재)." if month == 2 and not is_leap else ".")
                            ),
                            confidence=1.0,
                            confidence_features=features,
                            document_id=doc.document_id,
                            block_id=block.block_id,
                            page=block.page,
                            engine=ENGINE_NAME,
                            rule_id="DATE.INVALID",
                            tags=["TIMELINE", "DATE-INVALID", "CALENDAR"],
                            evidence=[
                                Evidence.create(
                                    description=f"{h_prefix}존재하지 않는 날짜 표기".strip(),
                                    grade=EvidenceGrade.A,
                                    document_id=doc.document_id,
                                    block_id=block.block_id,
                                    page=block.page,
                                    excerpt=f"{matched_str} — {text[max(0, m.start() - 120):min(len(text), m.end() + 120)].strip()}",
                                    supports=True,
                                )
                            ],
                        )
                    )

        # 2) 블록 내 선행 연도(예: 2026.) 아래 "2. 29." 또는 "2월 29일" 매칭
        m_feb29 = re.search(r"(?<!\d)(?:2|02)(?:\s*월\s*|[./-]\s*)29(?:일|(?=\D|$))", text)
        years = list(re.finditer(r"(?<!\d)([12]\d{3})(?:년|\s*\.)", text[:m_feb29.start()])) if m_feb29 else []
        block_year = int(years[-1].group(1)) if years else None
        if block_year is not None and not calendar.isleap(block_year):
            # 평년인데 2. 29. 또는 2월 29일이 있는 경우
            if m_feb29 and not any(m.start() <= m_feb29.start() < m.end() for m in DATE_GENERAL_RE.finditer(text)):
                # 이미 1)에서 찾은 것이 아닌 경우
                if not any(f.type == FindingType.EVIDENCE_DATE_INVALID and "29" in f.title for f in findings if f.block_id == block.block_id):
                    matched_str = m_feb29.group(0)
                    eff_h = _find_effective_heading(text, m_feb29.start(), current_heading)

                    features = {
                        "deterministic_rule": True,
                        "year": block_year,
                        "month": 2,
                        "day": 29,
                        "is_leap_year": False,
                        "rule_id": "claim_engine.date_verifier:DATE_INVALID_FEB29",
                    }
                    if eff_h:
                        features["heading"] = eff_h

                    h_prefix = f"[{eff_h}] " if eff_h else ""

                    findings.append(
                        Finding.create(
                            type=FindingType.EVIDENCE_DATE_INVALID,
                            status=VerificationStatus.CONTRADICTED,
                            severity=Severity.HIGH,
                            evidence_grade=EvidenceGrade.A,
                            title=f"달력상 존재하지 않는 날짜 기재: {block_year}년 2월 29일 ({matched_str})",
                            detail=(
                                f"{h_prefix}{block_year}년은 평년으로 2월 28일까지 존재하므로 2월 29일은 달력에 존재하지 않는다."
                            ),
                            confidence=1.0,
                            confidence_features=features,
                            document_id=doc.document_id,
                            block_id=block.block_id,
                            page=block.page,
                            engine=ENGINE_NAME,
                            rule_id="DATE.INVALID_FEB29",
                            tags=["TIMELINE", "DATE-INVALID", "CALENDAR"],
                            evidence=[
                                Evidence.create(
                                    description=f"{h_prefix}존재하지 않는 평년 2월 29일 표기".strip(),
                                    grade=EvidenceGrade.A,
                                    document_id=doc.document_id,
                                    block_id=block.block_id,
                                    page=block.page,
                                    excerpt=f"{matched_str} — {text[max(0, m_feb29.start() - 120):min(len(text), m_feb29.end() + 120)].strip()}",
                                    supports=True,
                                )
                            ],
                        )
                    )

        # 3-1. 기간 일수(양 끝 포함) 검증 (T1)
        for m in DAYS_RANGE_RE.finditer(text):
            fd = _parse_valid_date(int(m.group("from_y")), int(m.group("from_m")), int(m.group("from_d")))
            td = _parse_valid_date(int(m.group("to_y")), int(m.group("to_m")), int(m.group("to_d")))
            stated = int(m.group("days"))
            if not fd or not td or td < fd:
                continue
            # 셈법이 다른 일수(영업일·근무일·평일·휴일 제외 등)는 달력 일수와 비교하지 않는다
            around = text[max(0, m.start() - 20):min(len(text), m.end() + 15)]
            if _DAY_COUNT_BASIS_RE.search(around):
                continue
            inclusive = (td - fd).days + 1
            if abs(inclusive - stated) > 1:
                findings.append(
                    Finding.create(
                        type=FindingType.TIMELINE_CONTRADICTION,
                        status=VerificationStatus.CONTRADICTED,
                        severity=Severity.MEDIUM,
                        evidence_grade=EvidenceGrade.A,
                        title=f"기간 일수 계산 오류: 기재 {stated}일 → 실제 {inclusive}일({fd}~{td}, 양 끝 포함)",
                        detail=f"{fd}부터 {td}까지는 양 끝을 넣어 {inclusive}일(초일을 빼면 {inclusive - 1}일)인데 본문에는 {stated}일로 적혀 있다.",
                        confidence=1.0,
                        confidence_features={"deterministic_rule": True, "rule_id": "claim_engine.date_verifier:DAYS_RANGE_MISMATCH",
                                             "from_date": str(fd), "to_date": str(td), "stated_days": stated, "inclusive_days": inclusive},
                        document_id=doc.document_id, block_id=block.block_id, page=block.page, engine=ENGINE_NAME,
                        rule_id="DATE.DAYS_RANGE_MISMATCH",
                        tags=["TIMELINE", "DAYS", "CALCULATION"],
                        evidence=[Evidence.create(description="기간 일수 기재", grade=EvidenceGrade.A, document_id=doc.document_id,
                                                  block_id=block.block_id, page=block.page, excerpt=m.group(0), supports=True)],
                    )
                )

        # 3. 경과 일수 계산 검증 (DAYS)
        # 예: "기준일로부터 N일이 지난 날짜" → 두 날짜의 실제 일수와 N을 비교한다
        for m in DAYS_ELAPSED_RE.finditer(text):
            stated_days = int(m.group("days"))
            to_y = int(m.group("to_y"))
            to_m = int(m.group("to_m"))
            to_d = int(m.group("to_d"))
            to_date = _parse_valid_date(to_y, to_m, to_d)

            from_date = None
            if m.group("from_y"):
                from_date = _parse_valid_date(int(m.group("from_y")), int(m.group("from_m")), int(m.group("from_d")))
            elif context_incident_date:
                from_date = context_incident_date

            if from_date and to_date:
                actual_days = (to_date - from_date).days
                # 1일 차이는 초일 산입 여부(민법 제157조: 초일 불산입 원칙, 오전 0시부터 시작하면 산입)에 따라
                # 달라질 수 있으므로 계산 오류로 보지 않는다. 2일 이상 차이만 판정한다.
                if actual_days > 0 and abs(actual_days - stated_days) > 1:
                    matched_str = m.group(0)
                    eff_h = _find_effective_heading(text, m.start(), current_heading)

                    features = {
                        "deterministic_rule": True,
                        "from_date": str(from_date),
                        "to_date": str(to_date),
                        "stated_days": stated_days,
                        "actual_days": actual_days,
                        "difference": actual_days - stated_days,
                        "rule_id": "claim_engine.date_verifier:DAYS_ELAPSED_MISMATCH",
                    }
                    if eff_h:
                        features["heading"] = eff_h

                    h_prefix = f"[{eff_h}] " if eff_h else ""

                    findings.append(
                        Finding.create(
                            type=FindingType.TIMELINE_CONTRADICTION,
                            status=VerificationStatus.CONTRADICTED,
                            severity=Severity.MEDIUM,
                            evidence_grade=EvidenceGrade.A,
                            title=f"경과 일수 계산 오류: 기재 {stated_days}일 → 실제 {actual_days}일",
                            detail=(
                                f"{h_prefix}{from_date}부터 {to_date}까지의 실제 경과 일수는 {actual_days}일이나, "
                                f"본문에는 {stated_days}일로 기재되어 차이({abs(actual_days - stated_days)}일)가 발생한다."
                            ),
                            confidence=1.0,
                            confidence_features=features,
                            document_id=doc.document_id,
                            block_id=block.block_id,
                            page=block.page,
                            engine=ENGINE_NAME,
                            rule_id="DATE.DAYS_ELAPSED_MISMATCH",
                            tags=["TIMELINE", "DAYS", "CALCULATION"],
                            evidence=[
                                Evidence.create(
                                    description=f"{h_prefix}일수 경과 계산 불일치".strip(),
                                    grade=EvidenceGrade.A,
                                    document_id=doc.document_id,
                                    block_id=block.block_id,
                                    page=block.page,
                                    excerpt=matched_str,
                                    supports=True,
                                )
                            ],
                        )
                    )

    return current_heading
