"""문서 안 진술 불일치 검사들이 함께 쓰는 것 — 예외 가드, 절 나누기, 작성 당사자 가늠, 날짜 꼴, 지적 만들기.

`claim_engine.internal_inconsistency`에 있던 정의를 글자 그대로 옮겼다.
"""
from __future__ import annotations

import re
from typing import Optional, Dict, Any

from packages.common.enums import EvidenceGrade, FindingType, Severity, VerificationStatus
from packages.common.schemas import Evidence, Finding, NormalizedDocument

ENGINE_NAME = "claim_engine"


# --- 정당한 차이 (Legitimate Differences) 및 예외 가드 ---
_LEGITIMATE_EXCEPTION_RE = re.compile(
    r"(?:오기(?:이므로|로\s*인하여)?\s*.*?(?:바로잡|정정)|"
    r"(?:바로잡|정정)합니다|"
    r"착오로\s*(?:잘못\s*)?기재|"
    r"주위적(?:으로)?|예비적(?:으로)?|"
    r"설령\s*.*?(?:가정하더라도|본다\s*하더라도)|"
    r"(?:원고|피고|상대방)(?:는|의)\s*.*?(?:주장은\s*사실과\s*다르|주장은\s*이유\s*없))"
)

# 부가세/세액 구분 예외 패턴
_VAT_RE = re.compile(r"(?:부가(?:가치)?세|공급가액|세액|VAT)", re.IGNORECASE)

# 절 분리 정규식: 숫자가 아닌 쉼표, 세미콜론, 서술어 어간 뒤 연결어미
_CLAUSE_SPLIT_RE = re.compile(
    r"(?<!\d),(?!\d)|;|"
    r"(?<=[하되있없었였겠])(?:고|며|나|지만|는데|자)\s+|"
    r"(?<=[가-힣])(?:한\s*(?:후|뒤|다음))\s+"
)

def _detect_author_party(doc: NormalizedDocument) -> Optional[str]:
    """서면 작성 당사자(원고 또는 피고 등)를 식별한다 (Y4)."""
    for b in doc.body_blocks():
        text = b.text or ""
        if re.search(r"원고(?:\s*소송)?대리인|신청인\s*대리인|채권자\s*대리인", text):
            return "원고"
        if re.search(r"피고(?:\s*소송)?대리인|피신청인\s*대리인|채무자\s*대리인", text):
            return "피고"
        m_author = re.search(r"(?:작성자|서면작성인|제출인)\s*[:：]?\s*(원고|피고)", text)
        if m_author:
            return m_author.group(1)
    return None

def _is_opponent_claim_sentence(sentence: str, author_party: Optional[str]) -> bool:
    """문장 경계 안에서 상대방 주장/다툼인지 검사한다 (Y4).

    1) 날짜 표기 마침표에 끊기지 않도록 문장 경계 안에서 검사
    2) 술어: (주장|진술|항변|번복)(하|합|했|하였) | 다(투|툽|퉜|퉈)
    3) 주어: 작성자의 상대 당사자. 작성자 미정 시 피고 주장 또는 반박 표지 결합 인용 제외.
    """
    pred_pat = r"(?:(?:주장|진술|항변|번복)(?:하|합|했|하였)|다(?:투|툽|퉜|퉈))"

    # 반박 표지 또는 대비 연결어미 (-나, -지만, -는데, -으나, 사실과 다르, 이유 없 등)
    has_rebuttal = bool(re.search(r"(?:사실과\s*다르|이유\s*없|배척되어야|부당하|어불성설)", sentence))
    has_contrast = bool(re.search(
        r"(?:(?:주장|진술|항변|번복)(?:하|합|했|하였)?(?:이나|으나|지만|는데|자|며|고\s*있으나)|"
        r"(?:주장|진술|항변|번복)과\s*달리)",
        sentence
    ))

    # 1. 다툼 술어 ('다툽니다', '다투었으나', '다투지만' 등)
    if re.search(r"(?:[다라]고|[다라]며)?\s*다(?:투|툽|퉜|퉈)", sentence):
        if author_party == "원고" and re.search(r"(?:원고|신청인|채권자)(?:는|은|이|가)\s+.*다(?:투|툽|퉜|퉈)", sentence):
            return False
        return True

    # 2. 피고/상대방/피신청인이 주어인 경우 (피고 측 본인 서면 제외)
    if re.search(rf"(?:피고|상대방|피신청인|채무자)(?:는|은|이|가|측은)\s+.*{pred_pat}", sentence, re.DOTALL):
        if author_party != "피고":
            return True

    # 3. 원고/신청인이 주어인 경우
    if re.search(rf"(?:원고|신청인|채권자)(?:는|은|이|가|측은)\s+.*{pred_pat}", sentence, re.DOTALL):
        if author_party == "피고" or has_rebuttal or has_contrast:
            return True
        return False

    # 4. 주어가 특정되지 않은 인용절 뒤 주장/진술
    if re.search(rf"(?:[다라]고|[다라]며)\s*{pred_pat}", sentence):
        if has_rebuttal or has_contrast:
            return True

    return False

# --- 1. 속성 사전 (표면형 전체 코드 상수화) ---

# 상대 날짜 표지 (T6)
_RELATIVE_DATE_RE = re.compile(r"(?:같은\s*날|당일(?:인)?|그날|동일한\s*날|해당\s*일)")

# 날짜 패턴 (YYYY. M. D. 또는 YYYY년 M월 D일)
_DATE_RE = re.compile(r"(?P<y>\d{4})[.\s년]+(?P<m>\d{1,2})[.\s월]+(?P<d>\d{1,2})[.\s일]*")


def _make_incons_finding(
    doc: NormalizedDocument,
    kind: FindingType,
    grade: EvidenceGrade,
    severity: Severity,
    status: VerificationStatus,
    title: str,
    detail: str,
    excerpt: str,
    page: int,
    features: Dict[str, Any],
    *,
    rule_id: str,
) -> Finding:
    """Finding 규격에 부합하는 일관된 모순 Finding 객체를 생성한다."""
    evidence_list = []
    if excerpt:
        evidence_list.append(Evidence.create(
            description="진술 모순 대조 발췌",
            grade=grade,
            document_id=doc.document_id,
            page=page,
            excerpt=excerpt[:300],
        ))

    return Finding.create(
        type=kind,
        status=status,
        severity=severity,
        evidence_grade=grade,
        title=title,
        detail=detail,
        confidence=0.7 if grade == EvidenceGrade.B else 0.5,
        confidence_features={"deterministic_rule": True, **features},
        document_id=doc.document_id,
        page=page,
        engine=ENGINE_NAME,
        rule_id=rule_id,
        tags=["EVIDENCE"],
        evidence=evidence_list,
    )


def _contract_category(text: str) -> str:
    """계약/채무 진술의 대분류(매매, 공사, 대여, 임대차 등)를 정규화한다."""
    if re.search(r"매매", text):
        return "SALE"
    if re.search(r"공사|도급", text):
        return "CONSTRUCTION"
    if re.search(r"대여", text):
        return "LOAN"
    if re.search(r"임대차", text):
        return "LEASE"
    if re.search(r"위임", text):
        return "MANDATE"
    return "CONTRACT"
