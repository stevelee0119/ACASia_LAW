"""서명자 진술 — 서명 술어 사전, 호칭과 이름의 꼴, 문서 이름 접미, 서명자 진술 자료.

`claim_engine.internal_inconsistency`에 있던 정의를 글자 그대로 옮겼다.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Tuple

# 서명 술어 사전 (조건 4: 표면형 전체 기재)
SIGNER_PREDICATES = frozenset({
    "서명", "서명하", "서명하였", "서명한", "서명하고", "서명하여", "서명인", "서명자",
    "날인", "날인하", "날인하였", "날인한", "날인하고", "날인하여", "날인자", "날인인",
    "기명", "기명하", "기명하였", "기명한", "기명날인", "기명날인하", "기명날인하였", "기명날인한",
    "작성", "작성하", "작성하였", "작성한", "작성하고", "작성자", "작성인", "작성인은", "작성자는",
    "조인", "조인하", "조인하였", "조인한", "조인하고",
})

_SIGNER_PREDICATE_RE = re.compile(
    r"(?:" + "|".join(re.escape(w) for w in sorted(SIGNER_PREDICATES, key=len, reverse=True)) + r")"
)

# 단독/유일 서명 표지 (T7: 단독, 유일, 한 명, 만, 만이, 혼자, 외에는)
_SOLE_SIGNER_RE = re.compile(r"(?:단독(?:으로)?|유일(?:한|하게)?|한\s*명(?:만)?|1명(?:만)?|만이?|혼자|외에는\s*(?:없|않))")

# 당사자 호칭 및 직책 결합 서명자 성명 정규식 (T7: 원고 김민수, 피고 박지훈, 채무자/보증인/소외 + 성명 등 호칭+이름 포함)
_PARTY_TITLE_NAME_RE = re.compile(
    r"(?:"
    r"(?P<role_party>원고|피고(?:인)?|신청인|피신청인|채권자|채무자|보증인|연대보증인|위임인|수임인|임대인|임차인|매도인|매수인|도급인|수급인|대주|차주|대리인|소외(?:인)?|증인)\s+(?P<party_name>[가-힣]{2,4})(?=[이가은는을를의]|입니다|이고|이며|\s|$)"
    r"|"
    r"(?P<role>원고|피고(?:인)?|신청인|피신청인)"
    r"|"
    r"(?:\((?:이하\s*['\"]?)(?P<alias>[가-힣]{2,10})(?:['\"]?\s*(?:이라\s*함|\))|\)))"
    r"|"
    r"(?P<title>대표(?:이사)?|이사|사장|변호사|법무사|담당자|팀장|과장|부장)\s*(?P<name>[가-힣]{2,4})(?=[이가은는을를의]|입니다|이고|이며|\s|$)"
    r"|"
    r"(?P<name2>[가-힣]{2,4})\s*(?:씨|귀하)"
    r")"
)

# 서증 및 확인서류 문서 대상 접미 사전 (지시어 결속 및 일반 문서명 포괄)
_SIGNER_DOC_SUFFIXES: Tuple[str, ...] = (
    "연대보증서", "현금보관증", "사실확인서", "차용증서",
    "계약서", "확인서", "동의서", "각서", "합의서",
    "약정서", "협약서", "보증서", "위임장", "차용증",
    "영수증", "인수증", "보관증", "진술서", "경위서",
    "신청서", "청구서", "결의서", "의결서", "회의록", "의사록", "증서",
)
_SIGNER_DOC_SUFFIX_ALT = "|".join(_SIGNER_DOC_SUFFIXES)

# 서증 및 확인서류 문서 대상 패턴 (지시어·소갑/소을/병·가지번호 포함)
_EXHIBIT_TARGET_RE = re.compile(
    r"(?P<ex>(?:소)?(?:갑|을|병)\s*제?\s*\d+\s*호증(?:의\s*\d+)?|"
    r"(?:(?:이\s*사건|위|본건|해당|동)\s+)?[가-힣]{0,8}(?:" + _SIGNER_DOC_SUFFIX_ALT + r"))"
)
_SIGNER_DEMONSTRATIVE_RE = re.compile(r"^(?:이\s*사건|위|본건|해당|동)\s+")
_SIGNER_NEGATION_RE = re.compile(
    r"(?:서명|날인|기명|작성|조인)[^.,;]{0,15}?(?:하지\s*않|안\s*하|못하|사실이\s*없|바\s*없|적\s*없|일\s*없|아니|없)"
)


@dataclass
class _SignerStatement:
    exhibit_or_target: str
    signer_name: str
    is_sole: bool
    sentence: str
    page: int
    is_anaphora: bool = False
