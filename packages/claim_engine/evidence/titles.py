"""표제로 문서 종류 가리기 — 진술서의 시작, 소장 요소, 표제 분류.

`claim_engine.evidence_consistency`에 있던 정의를 글자 그대로 옮겼다.
"""
from __future__ import annotations

import re
from typing import List, Optional, Tuple
from packages.common.schemas import NormalizedDocument
from packages.document_engine.reading_text import build_reading_text

from .shared import (
    DOC_KIND_EVIDENCE_EXPLANATION,
    DOC_KIND_EVIDENCE_ORIGINAL,
    DOC_KIND_FACT_CONFIRMATION,
    DOC_KIND_OTHER,
    DOC_KIND_PLEADING,
    DOC_KIND_STATEMENT,
    _DERIVED_DOC_NAME_RE,
    _HEADING_LIST_ITEM_RE,
)

# 진술인 명의 문서의 제목 줄(문단 전체가 제목). 증거 목록 속 "각 진술서"는 제목이 아니다.
STATEMENT_HEADING_RE = re.compile(r"(?:^|\n)\s*(?:진\s*술\s*서|사\s*실\s*확\s*인\s*서|확\s*인\s*서)\s*(?:\n|$)")
# 서면 공통 서두 표제부(송달장소, 요청취지, 제출경위 등) 패턴
# 진술서 제목이 머리글로만 분리된 경우, 표제부 뒤부터가 실제 진술 구역이다.
PREAMBLE_HEADING_RE = re.compile(
    r"(?:송달장소\s*:[^\n]+(?:\n|$)|"
    r"(?:요청|청구)\s*취지[^\n]+(?:\n|$)|"
    r"제출\s*경위[^\n]+(?:\n|$))"
)


def _statement_start(doc_or_text: NormalizedDocument | str, reading_text: Optional[str] = None) -> Optional[int]:
    """진술서·확인서 문서의 실제 진술 본문 시작 오프셋을 반환한다.
    
    1. 본문 텍스트 내에 '진술서·사실확인서·확인서' 제목 줄이 직접 있는 경우 그 제목 줄 바로 뒤의 오프셋을 반환한다.
    2. 여러 쪽에 반복되는 머리글(running_head)로 분류되어 본문 텍스트에서는 제외되었으나
       문서 블록에 해당 제목이 있는 경우, 서면 표제부(송달장소·요청취지 등 공통 서두) 뒤의 실제 진술 구역 시작 오프셋을 반환한다.
    진술서·확인서 계열 문서가 아니면 None을 반환한다.
    """
    if isinstance(doc_or_text, str):
        text = doc_or_text
        doc = None
    else:
        doc = doc_or_text
        text = reading_text if reading_text is not None else build_reading_text(doc).text

    # 1. 본문 텍스트 내 직접 제목 줄 탐색
    heading = STATEMENT_HEADING_RE.search(text)
    if heading:
        return heading.end()

    # 2. doc 객체가 주어진 경우, 머리글(running_head) 또는 상단 블록의 진술서 제목 탐색
    if doc is not None:
        is_statement = any(
            STATEMENT_HEADING_RE.search(b.text or "")
            for b in doc.blocks
            if b.block_type in ("running_head", "paragraph")
        )
        if is_statement:
            # 진술서 제목이 머리글로만 분리된 경우:
            # 서면 서두의 표제부(송달장소, 요청취지, 제출경위 등 다른 서면과 공통인 부분)가 있으면 그 뒤부터 진술 구역으로 본다.
            preamble_matches = list(PREAMBLE_HEADING_RE.finditer(text[:2000]))
            if preamble_matches:
                return preamble_matches[-1].end()
            return 0

    return None


# 직위 낱말 배제 패턴 (경찰관 계급 '경위' 및 기관·부대·현장 직위 '소장' 등이 표제에 쓰인 경우 배제)
_HEADING_JOB_TITLE_RE = re.compile(
    r"(?:사법경찰관\s*)?경위\s+[가-힣]{1,4}|(?:순경|경장|경사|경위|경감|경정|총경)\b"
    r"|(?:[가-힣]{1,10}(?:소|현장|공장|부대|연구원|지소|본부|센터|사무소|지사|지점))\s*소\s*장\b"
    r"|소\s*장\s+(?:보고|결재|결재문|의견|의견서|통보|통보문|확인서|인사말|훈시|지시|소견|서명|날인)\b"
)
# 비진술서 전용 첫머리 표제 정규식 (1쪽 상단 running_head 또는 첫머리 단독 표제 행 매칭)
# 증거설명서 전용 표제
_EVIDENCE_EXPLANATION_TITLE_RE = re.compile(
    r"^\s*(?:[A-Za-z0-9\-_]{1,15}\s*[|―—\-]\s*)?"
    r"[\[【<「『―—\-]*\s*(?:[가-힣]{1,6}\s+)?증\s*거\s*설\s*명\s*서\s*[\]】>」』]*"
    r"(?:\s*$|\s*[|―—\-/:]|\s*[(（【[].*?[)）】\]])"
)
# 사실경위서 전용 표제 (FACT_CONFIRMATION 어휘 범위: 사실경위서, 사건경위서, 사고경위서, 경위서)
# - 뒤 낱말을 구분 기호(―, —, -, |, /, :) 뒤 부제, 괄호 안 부제, 또는 작성자 표기로 한정한다.
# - '사본', '송부', '안내', '요청', '제출', '접수' 등 경위서 자체가 아닌 파생 문서명은 엄격히 제외한다.
_FACT_CONFIRMATION_TITLE_RE = re.compile(
    r"^\s*(?:[A-Za-z0-9\-_]{1,15}\s*[|―—\-]\s*)?"
    r"[\[【<「『―—\-]*\s*(?:[가-힣]{1,6}\s+)?"
    r"(?:사\s*실\s*경\s*위\s*서|사\s*건\s*경\s*위\s*서|사\s*고\s*경\s*위\s*서|경\s*위\s*서)\s*[\]】>」』]*"
    r"(?:"
    r"\s*$"
    r"|"
    r"\s*[|―—\-/:]\s*(?!(?:사\s*본|송\s*부|안\s*내|요\s*청|제\s*출|접\s*수|발\s*급|회\s*신)\b)[^\s.]+"
    r"|"
    r"\s*[(（【[].*?[)）】\]]"
    r"|"
    r"\s+(?:작\s*성\s*자|진\s*술\s*인|보\s*고\s*자|확\s*인\s*자)\s*[:：]?\s*[가-힣]{2,4}"
    r")"
)
# 서술형 원본 서증 표제 (TK-76 E: 사실경위서 밖의 원본 서증으로 원문 범위를 넓힌다)
# - 어휘는 '남이 쓴 서술'을 담은 원본 서증으로 한정한다: 보고서 계열·감정서·소견서·진단서·진료기록·시말서.
# - 계약서·합의서·각서·영수증·명세서·증명서 등 정형 서증은 넣지 않는다. 그 문구를 서면에 옮기는 것은
#   정상 인용이므로 원문 범위에 넣으면 오탐이 된다.
# - '의견서'(소송서면)와 '소견서'(원본 서증)를 섞지 않는다.
# - 뒤 낱말 제한과 파생 문서명 배제는 사실경위서 표제와 같은 엄격함을 쓴다.
_EVIDENCE_ORIGINAL_TITLE_RE = re.compile(
    r"^\s*(?:[A-Za-z0-9\-_]{1,15}\s*[|―—\-]\s*)?"
    # 수식어는 띄어 쓸 수도 있고 붙여 쓸 수도 있다('상해 진단서'·'상해진단서'). 어휘로 끝나야 하므로
    # '의견서'처럼 어휘에 없는 서면 표제는 수식어를 붙여도 매칭되지 않는다.
    r"[\[【<「『―—\-]*\s*(?:[가-힣]{1,6}\s*)?"
    r"(?:"
    r"(?:사\s*고|상\s*황|조\s*사|점\s*검|감\s*사|사\s*실\s*조\s*사)\s*보\s*고\s*서"
    r"|감\s*정\s*평\s*가\s*서|감\s*정\s*서"
    r"|소\s*견\s*서"
    r"|진\s*단\s*서"
    r"|진\s*료\s*기\s*록(?:\s*부)?|의\s*무\s*기\s*록(?:\s*지)?"
    r"|시\s*말\s*서|자\s*술\s*서|사\s*유\s*서|해\s*명\s*서"
    r"|사\s*실\s*확\s*인\s*서|확\s*인\s*서|진\s*술\s*서"
    r"|(?:운\s*행|업\s*무|작\s*업|근\s*무)\s*일\s*지"
    r"|(?:진\s*술|조\s*사)\s*조\s*서"
    r")\s*[\]】>」』]*"
    r"(?:"
    r"\s*$"
    r"|"
    r"\s*[|―—\-/:]\s*(?!(?:사\s*본|송\s*부|안\s*내|요\s*청|제\s*출|접\s*수|발\s*급|회\s*신)\b)[^\s.]+"
    r"|"
    r"\s*[(（【[].*?[)）】\]]"
    r"|"
    r"\s+(?:작\s*성\s*자|진\s*술\s*인|보\s*고\s*자|확\s*인\s*자|감\s*정\s*인|의\s*사)\s*[:：]?\s*[가-힣]{2,4}"
    r")"
)
# 소송 대리 서면 전용 표제
# - 사건명 + '청구의 소' 꼴 (예: '손해배상 청구의 소', '대여금 청구의 소')
# - 단독·당사자 표기형 '소장' (수식어+'소장'은 첫머리 구조 표지 검사와 함께 _MODIFIED_SOJANG_TITLE_RE로 별도 판별)
# - '준비서면', '답변서', '의견서', '항소장', '상고장', '고소장' 등 명확한 소송서면 표제 꼴
_PLEADING_TITLE_RE = re.compile(
    r"^\s*(?:[A-Za-z0-9\-_]{1,15}\s*[|―—\-]\s*)?[\[【<「『―—\-]*\s*(?:"
    # 분기 1: 사건명 + '청구의 소' (예: 손해배상(기) 청구의 소)
    r"(?:[가-힣0-9\s()·]{1,25}\s+)?청\s*구\s*의\s*소"
    r"|"
    # 분기 2: '소장' (단독 또는 당사자 표기형: 원고/피고/고소인/신청인 소장)
    r"(?:(?:원\s*고|피\s*고|고\s*소\s*인|신\s*청\s*인)\s+)?"
    r"소\s*장"
    r"|"
    # 분기 3: 기타 소송서면 (준비서면, 답변서, 의견서, 항소장, 상고장, 고소장, 변론요지서)
    r"(?:(?:원\s*고|피\s*고|신\s*청\s*인|피\s*신\s*청\s*인|항\s*소\s*인|피\s*항\s*소\s*인|고\s*소\s*인|피\s*고\s*소\s*인|제\s*\d+\s*[차회]|\d+\s*[차회]|[가-힣]{1,8}\s*청구)\s+)?"
    r"(?:준\s*비\s*서\s*면|답\s*변\s*서|의\s*견\s*서|항\s*소\s*장|상\s*고\s*장|고\s*소\s*장|변\s*론\s*요\s*지\s*서)"
    r")\s*[\]】>」』]*"
    # 뒤 낱말 허용: 줄 끝, 구분 기호 뒤 부제, 관리번호 표기, 또는 괄호 안 부제
    r"(?:\s*$|\s*[|―—\-/:]|\s*[(（【[].*?[)）】\]]|\s*관리번호\b)"
)
# 수식어 + '소장' 표제 정규식 (사건명 + 소장 등, 예: '대금 청구 소장', '손해배상(기) 소장')
# 직위 '소장'(군 계급·시설장 단독 줄, 괄호 부기, 구분 기호 부제) 오탐을 차단하기 위해,
# 이 패턴은 문서 첫머리(첫 1쪽 또는 2,000자)에 당사자 표시·'청구취지'·'청구원인' 중 둘 이상이 있을 때만 PLEADING으로 인정한다.
_MODIFIED_SOJANG_TITLE_RE = re.compile(
    r"^\s*(?:[A-Za-z0-9\-_]{1,15}\s*[|―—\-]\s*)?[\[【<「『―—\-]*\s*"
    r"(?!(?:[가-힣]{1,10}(?:소|현장|공장|부대|연구원|지소|본부|센터|사무소|지사|지점))\s+)"
    r"(?:[가-힣0-9()·\s]{1,15}\s*청\s*구|[가-힣0-9()·]{1,8})\s+"
    r"소\s*장\s*[\]】>」』]*"
    r"(?:\s*$|\s*[|―—\-/:]|\s*[(（【[].*?[)）】\]]|\s*관리번호\b)"
)
# 수식어+'소장' 표제 검증용 첫머리(첫 1쪽 또는 2,000자) 소장 구조 요소 정규식
_COMPLAINT_PARTY_RE = re.compile(
    r"(?:원\s*고|피\s*고|당\s*사\s*자\s*(?:의\s*)?표\s*시|신\s*청\s*인|피\s*신\s*청\s*인|채\s*권\s*자|채\s*무\s*자)"
)
_COMPLAINT_PURPORT_RE = re.compile(r"청\s*구\s*(?:의\s*)?취\s*지")
_COMPLAINT_CAUSE_RE = re.compile(r"청\s*구\s*(?:의\s*)?원\s*인")


def _has_complaint_elements_in_head(doc: NormalizedDocument, reading_text: str) -> bool:
    """문서 첫머리(첫 1쪽 또는 2,000자)에 당사자 표시·'청구취지'·'청구원인' 중 둘 이상이 있는지 판별한다."""
    first_page_text = ""
    if doc.pages:
        first_page_text = "\n".join((b.text or "") for b in doc.pages[0].blocks)
    head_text = first_page_text + "\n" + reading_text[:2000]

    count = (
        int(bool(_COMPLAINT_PARTY_RE.search(head_text)))
        + int(bool(_COMPLAINT_PURPORT_RE.search(head_text)))
        + int(bool(_COMPLAINT_CAUSE_RE.search(head_text)))
    )
    return count >= 2


def _document_title_kind(doc: NormalizedDocument, reading_text: Optional[str] = None) -> Tuple[str, Optional[int]]:
    """문서의 첫머리 제목을 분석하여 (문서 종류, 본문 시작 오프셋)을 반환한다.

    1순위: 진술서·사실확인서 (Steve 원본 _statement_start 100% 동일, TC-05 등 복합 서면 보호)
    2순위: 문서 첫머리(1쪽 상단 머리글·블록 및 상단 15줄/600자 이내) 단독 제목 행 분석
           - 목록 줄(번호/호증/첨부서류 목록) 및 직위 낱말('경위') 철저 배제
           - 증거설명서 (EVIDENCE_EXPLANATION)
           - 사실경위서 (FACT_CONFIRMATION: 사실경위서, 사건경위서, 사고경위서, 경위서 등 원본 서증)
           - 소송대리 서면 (PLEADING: 소장, 준비서면, 답변서, 의견서, 항소장, 상고장, 고소장)
    그 외: 기타 (OTHER)
    """
    text = reading_text if reading_text is not None else build_reading_text(doc).text

    # 1. 진술서 / 사실확인서 (진술인 명의 진술 서증 최우선 판별: Steve 원본과 100% 동일하게 동작)
    stmt_start = _statement_start(doc, text)
    if stmt_start is not None:
        return DOC_KIND_STATEMENT, stmt_start

    # 2. 문서 첫머리(1쪽 상단 블록 5개 및 본문 상단 15줄/600자 이내)의 표제 행 검사
    # build_reading_text(doc)는 running_head 블록을 본문에서 제외하므로,
    # 1쪽 상단 블록(running_head 포함)의 첫 줄들을 함께 수집하여 첫머리 표제를 판별한다.
    candidate_lines: List[str] = []
    if doc.pages:
        for b in doc.pages[0].blocks[:5]:
            for bline in (b.text or "").splitlines()[:3]:
                if bline.strip():
                    candidate_lines.append(bline)
    else:
        for b in doc.blocks[:5]:
            for bline in (b.text or "").splitlines()[:3]:
                if bline.strip():
                    candidate_lines.append(bline)

    top_chunk = text[:600]
    candidate_lines.extend(top_chunk.splitlines()[:15])

    for line in candidate_lines:
        stripped = line.strip()
        if not stripped:
            continue
        # 목록 줄 제외 (예: 1. 사실경위서, 갑 제1호증 경위서, 첨부서류: 등)
        if _HEADING_LIST_ITEM_RE.search(stripped):
            continue
        # 직위 낱말 제외 (예: 사법경찰관 경위, 경위 홍길동 등)
        if _HEADING_JOB_TITLE_RE.search(stripped):
            continue
        # 일반 서술 문장 제외 (길이 80자 초과 또는 문장 종결 구두점/어미)
        if len(stripped) > 80 or stripped.endswith((".", ",", ";", "!", "?", "다", "함", "음", "요")):
            continue

        # 파생 문서명('… 사본'·'…(송부)'·'…[접수]' 등)은 그 문서 자체가 아니라 송부·접수 과정의
        # 파생 문서다. 서증 종류 세 분기(증거설명서·사실경위서·서술형 원본 서증)를 분류 전에 건너뛴다.
        # 기존 정규식의 뒤 낱말 제한은 구분자 뒤·공백 접미만 막아 괄호·대괄호 안이 통과했다(TK-76 E 후속).
        # 소송서면(PLEADING)과 진술서(STATEMENT) 판별은 그대로 둔다 — '소장(사본)'도 내용은 그 서면이다.
        derived_title = bool(_DERIVED_DOC_NAME_RE.search(stripped))

        # 증거설명서 단독 표제
        if _EVIDENCE_EXPLANATION_TITLE_RE.match(stripped) and not derived_title:
            return DOC_KIND_EVIDENCE_EXPLANATION, 0

        # 사실경위서 단독 표제 (원본 서증)
        m_fact = _FACT_CONFIRMATION_TITLE_RE.match(stripped)
        if m_fact and not derived_title:
            pos = text.find(line)
            end_offset = (pos + len(line)) if pos != -1 else 0
            return DOC_KIND_FACT_CONFIRMATION, end_offset

        # 서술형 원본 서증 단독 표제 (TK-76 E). 사실경위서 검사 뒤에 두어 기존 판정을 바꾸지 않는다.
        m_evi = _EVIDENCE_ORIGINAL_TITLE_RE.match(stripped)
        if m_evi and derived_title:
            continue
        if m_evi:
            pos = text.find(line)
            end_offset = (pos + len(line)) if pos != -1 else 0
            return DOC_KIND_EVIDENCE_ORIGINAL, end_offset

        # 소송 대리 서면 단독 표제 (단독·당사자 표기형 '소장', '청구의 소', '준비서면' 등)
        if _PLEADING_TITLE_RE.match(stripped):
            return DOC_KIND_PLEADING, 0

        # 수식어 + '소장' 표제: 첫머리(첫 1쪽 또는 2,000자)에 당사자 표시·'청구취지'·'청구원인' 중 둘 이상 있을 때만 PLEADING 인정
        if _MODIFIED_SOJANG_TITLE_RE.match(stripped) and _has_complaint_elements_in_head(doc, text):
            return DOC_KIND_PLEADING, 0

    return DOC_KIND_OTHER, None
