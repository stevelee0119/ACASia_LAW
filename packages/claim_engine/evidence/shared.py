"""증거 정합성 검사들이 함께 쓰는 것 — 지적 만들기, 작성 당사자 가늠, 공용 꼴.

`claim_engine.evidence_consistency`에 있던 정의를 글자 그대로 옮겼다.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Optional, Sequence, Tuple
from packages.common.enums import EvidenceGrade, FindingType, Severity, VerificationStatus
from packages.common.schemas import Evidence, Finding, NormalizedDocument
from packages.document_facts.dates import FULL_DATE_RE

ENGINE_NAME = "claim_engine.evidence_consistency"
DATE_RE = FULL_DATE_RE   # 옮긴 꼴의 옛 이름(packages.document_facts.dates)
# 지각 범위 구조(TK-76): 같은 문장이 지각할 수 없었던 조건을 스스로 밝히면서 직접 지각을 주장하는 꼴.
# 장면 낱말이 아니라 '접근 부정·닫힌 상태·부재·의식 없음·다른 장소 같은 시각·소리만' 구조와 지각 동사 범주로 본다.
_PERC_RE = re.compile(r"(?:보았|봤|목격(?:하였|했|한)|읽었|들었|확인(?:하였|했)|직접\s*(?:본|들은|읽은))"
                      r"(?!\S{0,3}\s*(?:바|적|일)(?:는|은|가|이)?\s*없)")
# 평가 측 후속 L1a: '[인칭 대명사] (두) 눈으로'도 직접 지각 표지다
_DIRECT_RE = re.compile(r"직접|똑똑히|분명히|생생히|육안으로|두\s*눈으로|(?:제|내|저의|나의|본인의|이)\s*(?:두\s*)?눈으로|귀로")
_MEDIATED_RE = re.compile(r"전해\s*들|(?:전화|통화|화상|영상|녹음|녹화|문자|메시지|사진|화면|카메라|CCTV|cctv)"
                          r"(?:으로|로|를\s*통해|을\s*통해)|보고(?:를)?\s*받|통해\s*(?:들|보|알)")
# EV-1 R5: 남의 말을 옮긴 것(…다고 들었다)은 직접 지각 주장이 아니다
_REPORTED_RE = re.compile(r"(?:다|라)고\s*(?:[가-힣]+\s*){0,2}?(?:들었|들은|전해)")
_FIRST_PERSON_RE = re.compile(r"저는|제가|저도|본인은|진술인은|증인은|나는|내가")
# 다른 주어(…가·…이·…은·…는). '…이 아니라'(서술격)와 '-이'로 끝나는 부사(깊이·같이 등)는 주어가 아니다.
_OTHER_SUBJECT_RE = re.compile(r"([가-힣]{2,})(?:가|는|은|이)\s(?!아니)")
# '-이' 부사 가운데 이 정규식(앞 두 글자 이상)에 걸리는 것만 낱말 전체로 비교한다(끝 글자 비교는 '남편이'를 부사로 오판).
_ADVERB_I = ("일찍", "곰곰", "틈틈", "깨끗", "번번", "나날", "다달")
_PERCEPTION_PATTERNS = {
    "UNOPENED_INSIDE": "열지 않았다고 하면서 그 안의 내용을 지각했다고 한다",
    "CLOSED_INSIDE": "닫힌 상태의 대상 안을 연 일 없이 직접 지각했다고 한다",
    "NEVER_PRESENT": "그곳에 간 적이 없다고 하면서 직접 지각했다고 한다",
    "INCAPACITATED": "잠들었거나 의식이 없던 동안 지각했다고 한다",
    "ELSEWHERE_SAME_TIME": "다른 장소에 있었다고 하면서 같은 시각 그 장소의 일을 지각했다고 한다",
    "SOUND_ONLY_VISUAL": "소리만 들었다고 하면서 눈으로 볼 내용을 직접 확인했다고 한다",
    "VISUAL_BLOCKED_DETAIL": "시야가 차단되거나 암흑 상태라고 하면서 미세한 시각 정보를 육안으로 확인했다고 한다",
    "VISUAL_ONLY_AUDITORY": "소리 없는 영상·사진만 보았다고 하면서 대화·발언 내용을 직접 들었다고 한다",
    "ARRIVED_AFTER_EVENT": "사건 발생 이후에 도착했다고 하면서 사건 당시 장면을 직접 목격했다고 한다",
}
# 본문 서술 문맥의 단순 인용·참조 표기 (예: '중 발췌하여', '참조바람', '보더라도' 등)
_EXHIBIT_REF_SENTENCE_RE = re.compile(
    r"(?:중\s*발췌(?:하여|한|해|하더라도)?|참조(?:\b|(?=[,.\s]))|\(참조\)|앞서\s*제출한|에서\s*확인되는|에\s*비추어)"
)


def _finding(doc: NormalizedDocument, kind: FindingType, grade: EvidenceGrade, severity: Severity, title: str,
             detail: str, excerpt: str = "", *, rule_id: str = "", page: Optional[int] = None,
             features: Optional[Dict] = None,
             status: VerificationStatus = VerificationStatus.CONTRADICTED) -> Finding:
    features = {"deterministic_rule": True, "rule_id": f"EVI.{kind}", **(features or {})}
    # rule_id를 주지 않은 호출(시험이 얼려 둔 옛 원문 등)은 옛 이름표를 경로 이름으로 쓴다
    rule_id = rule_id or str(features["rule_id"])
    return Finding.create(
        type=kind, status=status, severity=severity, evidence_grade=grade, title=title, detail=detail,
        confidence=0.9 if grade == EvidenceGrade.A else 0.7 if grade == EvidenceGrade.B else 0.5,
        confidence_features=features, document_id=doc.document_id, page=page, engine=ENGINE_NAME,
        rule_id=rule_id, tags=["EVIDENCE"],
        evidence=[Evidence.create(description="문서 기재", grade=grade, document_id=doc.document_id, page=page,
                                  excerpt=excerpt[:300])] if excerpt else [])


# B-1 1. 7대 서증 닫힌 범주 사전 (조건 1: '현장'·'감정서' 완전 제외, 조건 5: 서증 명칭에서만 추출, V3: 접미 일치 표면형 보강, BB3: 거래내역 통합, CC1: 각서·합의서 제외, 배달증명 추가)
EVIDENCE_KIND_CATEGORIES: Dict[str, Tuple[str, ...]] = {
    "일방통지": (
        "내용증명", "최고서", "통고서", "통지서", "안내문", "공문", "내용증명우편", "배달증명",
        "이메일", "전자우편", "문자", "문자메시지", "카카오톡", "카톡", "요청서", "질의서",
    ),
    "견적계획": (
        "견적서", "견적", "공사계획서", "산출내역서", "공사비산출내역서", "공사비 산출내역서",
        "설계도", "예산서", "내역서", "청구서", "명세서", "제안서", "계획서",
    ),
    "명의식별": (
        "통장표지", "통장사본", "통장 표지", "사업자등록증", "등록증", "신분증", "가족관계증명서",
        "주민등록등본", "법인등기부", "등기부등본", "건축물대장", "토지대장", "재직증명서",
    ),
    "진단상태": ("진단서", "소견서", "진료기록", "의무기록", "상해진단서", "처방전", "진료확인서", "입퇴원확인서"),  # 감정서 제외
    "영상사진": ("사진", "영상", "캡처", "녹화", "동영상", "화면캡처", "녹취록", "녹음", "블랙박스", "CCTV"),  # 현장 제외
    "영수입금": (
        "영수증", "입금증", "이체확인증", "송금확인증", "무통장입금표", "계좌이체영수증", "입금확인증",
        "계좌거래내역", "통장거래내역", "거래내역", "세금계산서", "지급증명서", "확인증",
        "출금내역", "카드내역", "매출전표", "현금영수증", "납입확인서", "지급내역",
    ),
    "진술확인": (
        "확인서", "인우보증서", "진술서", "사실확인서", "경위서", "사실경위서", "탄원서",
        "진정서", "회의록", "업무일지", "메모",
    ),
    "내부품의": (
        "품의서", "기안문", "기안서", "내부결재", "내부결재서", "지출결의서",
        "출장복명서", "내부보고서", "업무보고서", "자체검토서", "업무수첩", "자필메모",
    ),
}
# V2, BB2: 완료 술어 구조 정규식 (평가 측 후속 O4: 목적어에 _AMOUNT_NOUN_PAT과 같게 '차임·원리금'을 넣는다) (어간 + 어미/피동 결합, 대상 명사구와 결합, 지급 행위 어간 '치르·받·납부·송금' 포함)
_COMPLETION_VERB_STEMS = (
    r"(?:마치|마쳤|마친|마쳐|"
    r"끝마치|끝마쳤|끝마친|끝마쳐|"
    r"끝내|끝냈|끝낸|"
    r"끝나|끝났|끝난|"
    r"갚|"
    r"치르|치렀|치른|치러|"
    r"받았|받은|받아|"
    r"납부(?:하|하여|하였|했|한|해|합)|"
    r"송금(?:하|하여|하였|했|한|해|합))"
)
COMPLETION_PREDICATE_RE = re.compile(
    rf"(?:(?:지급|변제|납부|이행|시공|공사|인도|대금|채무|차임|원리금|[가-힣]{{0,8}}(?:대금|금|비|채무))"
    rf"(?:[을를이가]|의)?\s*(?:(?:모두|전부|전액|이미|다)(?:[을를이가은는의]|으로|로)?\s*)*"
    rf"(?:{_COMPLETION_VERB_STEMS}(?:(?:지|졌)[가-힣]*|[가-힣]*)|(?:지급|변제|수령|정산|상환|결제)(?:하|하여|하였|했|한|해|합|받)[가-힣]*))|"
    r"(?<![가-힣])(?:갚[가-힣]+|치르(?:었[가-힣]*|어[가-힣]*|고|면|다)|치렀[가-힣]*|치른|치러[가-힣]*|받았[가-힣]*|받은|"
    r"납부(?:하|하여|하였|했|한|해|합)[가-힣]*|송금(?:하|하여|하였|했|한|해|합)[가-힣]*|냈[가-힣]*|낸|"
    # 평가 측 OVR 잔여 O3: 맨 '이행하였다/이행했다/이행한'도 완료 단정(의문·가정 어미는 제외)
    r"이행(?:하였|했)(?!는지|는가|다면|더라도|으면)[가-힣]*|이행한(?=\s|$))"
)
_PARTY_NAME_PAT = r"(?:원고|피고|신청인|피신청인|채권자|채무자|상대방)"
_PRIOR_SUBMISSION_RE = re.compile(r"(?:이미|앞서|종전(?:\s*에)?|기|제?\s*\d+\s*차\s*준비서면에서?)\s*제출(?:한|된|하여)?")


def _detect_author_party(
    doc: NormalizedDocument, exhibits: Sequence[Dict[str, Any]]
) -> Tuple[Optional[str], set]:
    """서면의 작성 당사자(원고/피고)와 자기 당사자 호증 부호 집합을 결정한다.

    1순위: 문서 후반부 서명·제출인 줄 (... 소송대리인, ... 원고, ... 피고)
           - 피고 답변서 끝에 흔히 오는 '원고의 청구를 기각하여...'와 같은
             신청취지/주문 문구를 오인하지 않도록 서명·제출 줄 형식을 엄격히 확인한다.
    2순위: 문서 표제부/서두 (소장, 답변서, 준비서면(원고/피고) 등)
    3순위: 증거목록(exhibits)에 기재된 부호
    """
    author_party = None
    blocks = [b for b in doc.body_blocks() if b.block_type != "running_head"]

    # 1순위: 문서 후반부 서명/제출인 줄 검사 (뒤에서부터 탐색, 블록 내 줄 단위 분할)
    tail_blocks = blocks[-15:] if blocks else []
    for b in reversed(tail_blocks):
        b_text = (b.text or "").strip()
        lines = [ln.strip() for ln in b_text.splitlines() if ln.strip()]
        for line in reversed(lines):
            # 피고 답변서 끝에 흔히 오는 주문/신청취지 문맥("원고의 청구를 기각...") 제외
            if any(k in line for k in ("청구를 기각", "소송비용은", "판결을 구합니다", "결정을 구합니다")):
                continue
            # 피고 제출인/서명 줄
            if re.search(
                r"(?:^|\s)(?:피\s*고|피\s*신\s*청\s*인|채\s*무\s*자|피\s*고\s*인)"
                r"(?:\s*(?:들\s*)?(?:소\s*송\s*)?대\s*리\s*인|\s+[가-힣]{2,4})?"
                r"(?:\s*\(?\s*인\s*\)?|\s*印|\s*법무법인|\s*변호사|\s*$)",
                line,
            ):
                author_party = "피고"
                break
            # 원고 제출인/서명 줄
            if re.search(
                r"(?:^|\s)(?:원\s*고|신\s*청\s*인|채\s*권\s*자|고\s*소\s*인|청\s*구\s*인)"
                r"(?:\s*(?:들\s*)?(?:소\s*송\s*)?대\s*리\s*인|\s+[가-힣]{2,4})?"
                r"(?:\s*\(?\s*인\s*\)?|\s*印|\s*법무법인|\s*변호사|\s*$)",
                line,
            ):
                author_party = "원고"
                break
        if author_party:
            break

    # 2순위: 문서 표제부/서두 검사
    if not author_party and blocks:
        head_text = "\n".join((b.text or "").strip() for b in blocks[:8])
        if re.search(r"(?:^|\n)\s*(?:답\s*변\s*서|준비서면\s*\(피고\)|피고\s+준비서면)", head_text):
            author_party = "피고"
        elif re.search(r"(?:^|\n)\s*(?:소\s*장|신\s*청\s*서|고\s*소\s*장|준비서면\s*\(원고\)|원고\s+준비서면)", head_text):
            author_party = "원고"

    # 목록에 실제 등장하는 부호 수집 (#126 호환; 고·설·수·행·증 등 비정형 부호 보존)
    listed_parties = {r.get("party") for r in exhibits if r.get("party")}
    non_standard_listed = {p for p in listed_parties if p not in ("갑", "소갑", "을", "소을")}

    if author_party == "원고":
        my_party_chars = {"갑", "소갑"} | non_standard_listed
    elif author_party == "피고":
        my_party_chars = {"을", "소을"} | non_standard_listed
    elif listed_parties:
        my_party_chars = set(listed_parties)
    else:
        my_party_chars = {"갑", "을", "증", "고", "수", "행", "설"}

    return author_party, my_party_chars


# 문서 종류 상수 (B-2 비진술서 복제 탐지용)
DOC_KIND_FACT_CONFIRMATION = "FACT_CONFIRMATION"      # 사실경위서 등 원본 서증
DOC_KIND_EVIDENCE_ORIGINAL = "EVIDENCE_ORIGINAL"      # 서술형 원본 서증(보고서·감정서·진단서 계열, TK-76 E)
DOC_KIND_STATEMENT = "STATEMENT"                      # 진술서, 사실확인서 등 진술 서증
DOC_KIND_EVIDENCE_EXPLANATION = "EVIDENCE_EXPLANATION"  # 증거설명서 (민사소송규칙 제106조 예외)
DOC_KIND_PLEADING = "PLEADING"                        # 소장, 준비서면, 답변서, 의견서 등 소송서면
DOC_KIND_OTHER = "OTHER"
# 첫머리 표제 검사 시 목록 줄 배제 패턴 (예: 번호 목록, 호증 목록, 첨부/입증 목록 등)
_HEADING_LIST_ITEM_RE = re.compile(
    r"^\s*(?:"
    r"\d+[\.\)]\s*"                              # 1. 2)
    r"|[가-하][\.\)]\s*"                          # 가. 나)
    r"|\([0-9가-하a-zA-Z]\)\s*"                  # (1) (가)
    r"|[①-⑳]\s*"                                 # ① ②
    r"|제\s*\d+\s*(?:호|항|조)\b"                 # 제1호
    r"|(?:갑|을|병)\s*제?\s*\d+\s*호증\b"        # 갑 제1호증
    r"|(?:첨부|입증|증거|제출)\s*(?:서류|방법|목록)?\s*[:\-]" # 첨부서류:
    r")"
)
# 파생 문서명 낱말 (TK-76 E 보완). 표제 줄 어디에 있든 원본 서증이 아니라 그 파생 문서다.
# 수식어를 붙여 쓴 경우('사본진단서'), 괄호·대괄호 안('진단서(사본)'·'진단서[송부]'), 구분자 앞뒤 모두
# 한 곳에서 걸러야 한다. 표제 정규식 안의 뒤 낱말 제한만으로는 앞·괄호 축이 남는다.
_DERIVED_DOC_NAME_RE = re.compile(r"사\s*본|송\s*부|안\s*내|요\s*청|제\s*출|접\s*수|발\s*급|회\s*신")
