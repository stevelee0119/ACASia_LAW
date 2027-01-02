"""TK-90 문서 안 진술 불일치(EVI-INCONS) 구조적 탐지 모듈.

조건부 승인(129) 및 2-2 공통 수용 규약 반영:
1. '결재일 > 송달일' 선후 비교 완전 삭제 (사건 간 순서는 A-4 범위, 병렬 검사 금지).
   동일 사건 하나에 날짜가 둘 이상인 경우만 다루며, A-4 중복 억제 규칙 적용.
2. 슬롯 추출은 결정적 규칙: 절 분리 -> 속성 사전 -> 값 -> 대상 명사구 및 지시어 해소.
3. 장소: 같은 주체 + 겹치는 시간 + 장소 명사구 + 처소조사(에/에서) + 머무름 술어 사전(전체 기재) + 한정 표지(오직, 내내, ~만 등).
   장소명 목록은 두지 않음.
4. 서명자: 당사자 표시/호칭/(이하 '...') 정의에서만 이름 추출 + 서명 술어 사전(전체 기재).
   서증 명시 작성자 vs 본문 서술 불일치 대조. 서명자명 목록은 두지 않음.
5. 수량·금액: 같은 대상 명사구 + 동일 시점 + 상이한 수치. 산술 계산 정규식(_ARITH_*) 완전 삭제,
   사칙연산은 수식 파서(arithmetic expression parser)로 분리(C등급).
6. 등급: B = 서증 명시 속성 vs 본문 서술 직접 모순(장소·서명자·금액), 동일 서증 조항 상반 원용.
         C = 본문 내 서술 상호 모순, 계산식 불일치.
"""
from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import List, Optional, Tuple, Dict, Any

from packages.claim_engine.date_verifier import TIME_RE, _parse_time_match
from packages.common.enums import EvidenceGrade, FindingType, Severity, VerificationStatus
from packages.common.schemas import Evidence, Finding, NormalizedDocument
from packages.document_engine.reading_text import build_reading_text, sentence_bounds

# 나눈 부품을 다시 들여온다. 이 모듈의 이름으로 쓰던 곳(제품 코드·시험)이 그대로 듣는다.
# 위 import 줄도 그대로 둔다: 이 모듈에서 가져올 수 있던 이름이 하나도 빠지지 않게 한다.
from .inconsistency.shared import (  # noqa: F401
    ENGINE_NAME,
    _CLAUSE_SPLIT_RE,
    _DATE_RE,
    _LEGITIMATE_EXCEPTION_RE,
    _RELATIVE_DATE_RE,
    _VAT_RE,
    _contract_category,
    _detect_author_party,
    _is_opponent_claim_sentence,
    _make_incons_finding,
)
from .inconsistency.amount import (  # noqa: F401
    CONTRACT_AMOUNT_NOUNS,
    KOREAN_NUM_MAP,
    _AmountStatement,
    _DEFINITIVE_PREDICATE_MATCH_RE,
    _DISCHARGE_PREDICATE_RE,
    _EXPLICIT_TOTAL_KEYWORD_RE,
    _KOREAN_MONEY_RE,
    _PARTIAL_PREFIX_RE,
    _korean_digit_val,
    _normalize_amount_noun,
    _parse_korean_amount,
    _parse_sub_chunk,
)
from .inconsistency.event_date import (  # noqa: F401
    EVENT_PREDICATE_MAP,
    _DateStatement,
    _EVENT_OWNER_RE,
    _TARGET_REF_RE,
    _TEMPORAL_SEQUENCE_WORDS_RE,
    _happens_to,
    _normalize_incident_kind,
)
from .inconsistency.role import (  # noqa: F401
    PARTY_ROLE_PAIRS,
    _PARTY_ROLE_STMT_RE,
    _ROLE_EXCLUDE_RE,
    _RoleStatement,
)
from .inconsistency.clause import (  # noqa: F401
    _CLAUSE_EXEMPTION_RE,
    _CLAUSE_IMPOSITION_RE,
    _EXHIBIT_CLAUSE_RE,
    _ExhibitClauseStatement,
)
from .inconsistency.location import (  # noqa: F401
    _EXCLUSIVE_LIMITER_RE,
    _LocationStatement,
    _STAY_PREDICATE_RE,
)
from .inconsistency.signer import (  # noqa: F401
    SIGNER_PREDICATES,
    _EXHIBIT_TARGET_RE,
    _PARTY_TITLE_NAME_RE,
    _SIGNER_DEMONSTRATIVE_RE,
    _SIGNER_DOC_SUFFIXES,
    _SIGNER_DOC_SUFFIX_ALT,
    _SIGNER_NEGATION_RE,
    _SIGNER_PREDICATE_RE,
    _SOLE_SIGNER_RE,
    _SignerStatement,
)
from .inconsistency.quantity import (  # noqa: F401
    _DEMONSTRATIVE_PREFIX_RE,
    _EXCLUDED_PROCEDURAL_NOUNS,
    _EXCLUDED_QUANTITY_UNITS_RE,
    _PARTICLE_STRIP_RE,
    _PARTY_TITLE_EXCLUDE_PAT,
    _PROPERTY_HEAD_PAT,
    _QUANTITY_ACTION_VERB_STEM,
    _QUANTITY_APPROX_RE,
    _QUANTITY_ARITHMETIC_EXCLUDE_RE,
    _QUANTITY_DEFINITIVE_MATCH_RE,
    _QUANTITY_FUTURE_RE,
    _QUANTITY_MODIFIER_ADVERBS,
    _QUANTITY_NEGATION_RE,
    _QUANTITY_PARTIAL_RE,
    _QUANTITY_RE,
    _QuantityStatement,
    _classify_quantity_stage,
    _extract_quantity_target,
)
from .inconsistency.same_event import (  # noqa: F401
    SAME_EVENT_NOUNS,
    _ANAPHORA_EVENT_RE,
    _ANAPHORA_EXT_BLOCK,
    _ANAPHORA_EXT_RE,
    _CLAUSE_ACTOR_GEN_RE,
    _CLAUSE_ACTOR_NOM_RE,
    _CLAUSE_DEADLINE_RE,
    _CLAUSE_NEGATION_FUTURE_RE,
    _CONTENT_EXCLUDE_WORDS,
    _CORRECTION_AS_MODIFIER_RE,
    _CORRECTION_WORDS,
    _DEFAULT_NOUN_STAGE,
    _EVENT_NOUN_ALT,
    _FULL_DATE_RE,
    _GENERAL_EVENT_RE,
    _MEDIUM_NOUNS,
    _MONTH_DAY_RE,
    _NON_ARGUMENT_SUFFIX_RE,
    _ORDINAL_TAG_RE,
    _PRONOUN_SYLLABLES,
    _RELATIVE_EVENT_VERB_RE,
    _SAME_EVENT_CLAUSE_SPLIT_RE,
    _SAME_EVENT_EXCEPTION_RE,
    _SAME_MONTH_DAY_RE,
    _SEQUENCE_CHANGE_RE,
    _STAGE_PREDICATE_PATTERNS,
    _SameEventSlot,
    _UNIQUENESS_MARKER_RE,
    _check_same_event_datetime_inconsistency,
    _clean_content_prefix,
    _correction_as_modifier_re,
    _determine_stage_role,
    _extract_event_from_clause,
    _has_dated_relative_clause,
    _has_same_event_exception,
    _is_medium_instrument,
    _relative_verb_stage,
)
from .inconsistency.anchored import (  # noqa: F401
    _ANCHOR_AMOUNT_NOUNS,
    _ANCHOR_AMOUNT_RE,
    _ANCHOR_DATE_NOUNS,
    _ANCHOR_DATE_RE,
    _ANCHOR_EXHIBIT_PREFIX,
    _ANCHOR_RATE_NOUNS,
    _ANCHOR_RATE_RE,
    _ANCHOR_STAGE_QUALIFIER_RE,
    _check_anchored_scalar_inconsistency,
    _parse_krw_amount,
)
from .inconsistency.entry import (  # noqa: F401
    check_internal_inconsistency,
)

# 옛 모듈에 있던 모듈 수준 풀이(`__annotations__`)도 그대로 남긴다. 값은 위에서 들여온 그대로이고 풀이만 적는다.
_SIGNER_DOC_SUFFIXES: Tuple[str, ...]
SAME_EVENT_NOUNS: Tuple[str, ...]
_STAGE_PREDICATE_PATTERNS: Tuple[Tuple[str, re.Pattern], ...]
_DEFAULT_NOUN_STAGE: Dict[str, str]
