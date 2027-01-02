# -*- coding: utf-8 -*-
"""날짜·요일 일치성 및 달력 유효성 검증 엔진 (DATE-WEEKDAY, DATE-INVALID, DAYS).

서면에 기재된 날짜(연·월·일)와 괄호 표기 요일(월~일)의 역법상 일치 여부,
평년 2월 29일이나 30일 등 달력상 존재하지 않는 날짜,
그리고 두 날짜 사이의 일수(경과일) 계산 오류를 검증한다.
"""
from __future__ import annotations

import calendar
import datetime
import re
from typing import Any, Dict, List, Optional, Tuple

from packages.common.confidence import score as confidence_score
from packages.common.enums import EvidenceGrade, FindingType, ForensicLevel, Severity, VerificationStatus
from packages.common.schemas import Evidence, Finding, NormalizedDocument
from packages.document_facts.exhibit_zone import is_exhibit_list_heading

# 나눈 부품을 다시 들여온다. 이 모듈의 이름으로 쓰던 곳(제품 코드·시험)이 그대로 듣는다.
from .date_checks.vocabulary import (  # noqa: F401
    DOCUMENT_OBJECT_NOUNS,
    ENGINE_NAME,
    EVENT_KIND_SURFACE_FORMS,
    EVENT_ORDER_RULES,
    GENERIC_EVENT_NOUNS,
    KOREAN_NUMERAL_MAP,
    ORGAN_ACTOR_END_RE,
    ORGAN_SUFFIX_RE,
    PARTY_TITLES,
    PARTY_TITLES_SET,
)
from .date_checks.reading import (  # noqa: F401
    HEADING_LINE_RE,
    SENTENCE_DELIM_RE,
    TIME_RE,
    _DATE_NO_YEAR_RE,
    _DATE_PAT,
    _detect_heading,
    _find_effective_heading,
    _parse_date_str,
    _parse_minutes,
    _parse_numeral,
    _parse_time_match,
    _parse_valid_date,
)
from .date_checks.calendar_days import (  # noqa: F401
    DATE_GENERAL_RE,
    DATE_WEEKDAY_RE,
    KOREAN_WEEKDAYS,
    WEEKDAY_MAP,
    _adjust_for_holiday,
    _is_holiday_or_weekend,
)
from .date_checks.day_counts import (  # noqa: F401
    DAYS_ELAPSED_RE,
    DAYS_RANGE_RE,
    _DAY_COUNT_BASIS_RE,
    _add_civil_period,
)
from .date_checks.block_checks import (  # noqa: F401
    _check_block_dates,
)
from .date_checks.notice import (  # noqa: F401
    PRIOR_NOTICE_EXCLUDE_RE,
    _DISP_EVENT_TAIL_RE,
    _NOTICE_OBJECT_RE,
    _ORDINAL_RE,
    _PRECEDING_NP_RE,
    _check_send_date_inversion,
    _disp_cores,
    _disposition_notice_target_match,
    _is_notice_object,
    _preceding_np_target,
)
from .date_checks.slot_parts import (  # noqa: F401
    CLAUSE_DELIMITER_RE,
    CONNECTIVE_CUT_WORDS,
    CORRECTION_MARKER_RE,
    DATE_TOKEN_RE,
    EXCLUDE_CASE_LAW_RE,
    EXCLUDE_CORRECTION_RE,
    EXCLUDE_FUTURE_RE,
    EXCLUDE_NEGATION_RE,
    EXCLUDE_OPPONENT_CLAIM_RE,
    EventSlot,
    PASSIVE_VERB_RE,
    RELATIVE_DURATION_RE,
    RELATIVE_NEXT_DAY_RE,
    RELATIVE_SAME_DAY_RE,
    SUBJECT_RE,
    TARGET_PRE_RE,
    UNAMBIGUOUS_PARTICLES,
    ZERO_HOUR_RE,
    _ANAPHORA_PATTERN,
    _POST_TARGET_TAIL_RE,
    _TARGET_WINDOW,
    _apply_correction_slots,
    _check_target_anaphora,
    _clean_target_candidate,
    _extract_target_modifier,
    _has_own_object_marker,
    _is_clause_excluded,
    _is_particle_cut_token,
    _is_passive_or_intransitive_event,
    _normalize_target,
    _same_object_noun,
)
from .date_checks.slots import (  # noqa: F401
    _extract_clause_slots,
)
from .date_checks.order_parts import (  # noqa: F401
    AUTHORITY_EXCLUDE_RE,
    CONJUGATED_ORDER_RE,
    DIFFERENT_SUBJECTS_RE,
    FUTURE_EXCLUDE_RE,
    RETROSPECTIVE_OBJECT_EXCLUDE_RE,
    SEPARATE_PERIOD_EXCLUDE_RE,
    SUBSEQUENT_ORDER_RE,
    _CAUSAL_APPEAL_EXCLUDE_RE,
    _CAUSAL_BASIS_REV_RE,
    _CAUSAL_FUTURE_EXCLUDE_RE,
    _CAUSAL_NP_CLAUSE_BOUNDARY_RE,
    _CAUSAL_NP_WITH_DATE_RE,
    _CAUSAL_RATIFICATION_EXCLUDE_RE,
    _CAUSAL_STATUTE_NORM_EXCLUDE_RE,
    _LEADING_ORDER_RE,
    _SENTENCE_BREAK_RE,
    _has_jongseong_nieun,
    _has_narrative_order_connective,
    _order_links_events,
)
from .date_checks.order import (  # noqa: F401
    _check_event_order,
)
from .date_checks.document import (  # noqa: F401
    verify_dates_in_document,
)
