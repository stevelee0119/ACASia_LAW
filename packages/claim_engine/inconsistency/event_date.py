"""일자 진술 — 사건 술어 사전, 그 술어가 어느 사건의 것인지, 선후 낱말 가드, 일자 진술 자료.

`claim_engine.internal_inconsistency`에 있던 정의를 글자 그대로 옮겼다.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Tuple

# Y3, Q3: 대상 핵심 명사 및 사건 술어 종류 닫힌 사전 (사건 술어 받침 결합 활용형 '일어난' 확장)
EVENT_PREDICATE_MAP = {
    "사고": re.compile(r"(?:발생(?:하|했|하였|한|하고|하여|자마자)?|일어나|일어난|일어났|났|난)"),
    "화재": re.compile(r"(?:발생(?:하|했|하였|한|하고|하여|자마자)?|일어나|일어난|일어났|났|난)"),
    "계약": re.compile(r"(?:체결(?:하|했|하였|한|하고|하여)?|맺(?:었|은|고)?)"),
    # 평가 측 후속 I6: 접미가 선택이면 명사로만 쓰인 '해지·해제'('해지 예고 결정')도 사건 서술로 읽힌다 — 서술 접미 필수
    "해지": re.compile(r"(?:해지(?:하|했|하였|한|하고|하여|되었|된|되))"),
    "해제": re.compile(r"(?:해제(?:하|했|하였|한|하고|하여|되었|된|되))"),
}

_EVENT_OWNER_RE = re.compile(r"(?P<noun>[가-힣]{2,}?)(?P<josa>이|가)?\s*(?=발생)")


def _happens_to(clause: str, kind: str, predicate: "re.Pattern") -> bool:
    """술어가 그 사건의 것인가. '집중호우 발생 이후 사고 수습'의 '발생'은 사고의 것이 아니다."""
    others = [(m.end(), m.end() + 2) for m in _EVENT_OWNER_RE.finditer(clause)
              if not m.group("noun").endswith(kind) and (m.group("josa") or not re.match(r"발생(?:하|했|한)", clause[m.end():]))]
    return any(not any(start <= m.start() < end for start, end in others) for m in predicate.finditer(clause))

# T3: 동일 대상 지시어 패턴 (지시어는 키에서 제외하고 핵심 명사만 추출)
_TARGET_REF_RE = re.compile(
    r"(?:(?P<prefix>위|이\s*사건|본건|해당|동)\s*)?(?P<kind>교통사고|사고|화재|매매계약|공사계약|도급계약|대여금계약|임대차계약|계약|대여금|채무|거래)"
)

# A-4 선후 관계 키워드 (B-3 일시 모순에서 A-4 중복 배제 가드)
_TEMPORAL_SEQUENCE_WORDS_RE = re.compile(
    r"(?:발송|도달|수령|송달|신청|처분|통지|체결|해지|해제|입사|퇴사|보정명령)"
)


@dataclass
class _DateStatement:
    target_key: str
    date_val: Tuple[int, int, int]
    raw_date: str
    sentence: str
    page: int


def _normalize_incident_kind(kind: str) -> str:
    """T3: 사고/사건 명사를 정규화하여 지시어와 무관하게 결합한다."""
    if re.search(r"교통사고|사고", kind):
        return "사고"
    if re.search(r"화재", kind):
        return "화재"
    if re.search(r"매매계약", kind):
        return "매매계약"
    if re.search(r"공사계약|도급계약", kind):
        return "공사도급계약"
    if re.search(r"임대차계약", kind):
        return "임대차계약"
    if re.search(r"대여금|채무|거래", kind):
        return "대여금채무"
    return kind
