"""증거 형식 — 제출·식별 결함과 서식 구조(서명·날짜·빈칸).

`claim_engine.evidence_consistency`에 있던 정의를 글자 그대로 옮겼다.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Sequence
from packages.common.enums import EvidenceGrade, FindingType, Severity, VerificationStatus
from packages.common.schemas import Finding, NormalizedDocument
from packages.document_engine.reading_text import build_reading_text, sentence_bounds
from packages.document_facts.exhibits import parse_exhibits

from .shared import _detect_author_party, _finding
from .exhibit_list import exhibit_rows

_NORMAL_FUTURE_SUBMISSION_RE = re.compile(
    r"(?:제출|보완|신청|제시|지참)\s*(?:할\s*)?예정(?:입니다|임|이며|이고|할\s*계획|에\s*있)"
)
# 정상 실무 보호 2: 물리 매체(USB, CD 등) 별도 제출 표기는 정상 실무이므로 제외
_EVI_FORM_SEPARATE_MEDIA_RE = re.compile(
    r"(?:USB|CD|DVD|외장하드|저장매체|디스크)\s*(?:등)?\s*(?:추후\s*)?(?:별도\s*)?(?:제출|송부|첨부)"
)
# 정상 실무 보호 3: 결함 해소·추완 진술, 이중 부정 반박, 상대방 주장/인용 반박, 부정의 부정(결손 부존재), 제출 철회 제외 (대조군 보호)
_EVI_FORM_NON_DEFECT_CONTEXT_RE = re.compile(
    r"(?:보완하여|추후\s*보완|금일\s*다시|기일에\s*지참|다시\s*제출|추완)"
    r"|(?:볼\s*수\s*없|이유\s*없|단정할\s*수\s*없|아니다)"
    r"|(?:주장하나|주장하지만|주장과\s*달리|주장에\s*불과|주장도\s*이유|주장은\s*이유)"
    # TK-81: 주어 없는 (다고|라고)...(지만|나...) 제거(상대방 배제 블록의 주어 조건 규칙만 남김)
    # TK-81 잔여 보완: 상대방 주장 관형형('-다는/-라는 + 주장/지적') + 부정 평가 반박 결함 제외 (부정어 결합 수긍 문장 차단 룩어헤드 및 단독 틀립니다·잘못입니다 보강)
    r"|(?:다는|라는)\s*(?:피고|원고|상대방|상대측)?\s*(?:의\s*)?(?:주장|지적|항변|진술|의견|말|의혹)(?:은|는|이|가|도)?[^\n.]{0,25}?"
    r"(?:"
    r"사실과\s*(?:다르|다릅|달라|달랐)(?!\s*(?:지\s*(?:않|아니)|않|아니|아닙))"
    r"|사실이\s*(?:아닙|아니|아님)(?!\s*(?:지\s*(?:않|아니)|않|아니))"
    r"|(?:사실과\s*)?(?:틀립[니시]|틀렸[다습음으]|틀려[서야도]|틀리다|틀린\s*(?:것|주장|지적)(?:이|입|으))(?!\s*(?:지\s*(?:않|아니)|않|아니|아닙|없))"
    r"|(?:명백한\s*)?잘못(?:입니다|이다|임|되었[다습음으]|되어\b|된\s*(?:것|주장|지적|판단)(?:이|입|으)|(?:\s*(?:알|파악|이해|해석|판단)(?:하고|한|하였)))(?!\s*(?:지\s*(?:않|아니)|않|아니|아닙|없))"
    r"|그릇된"
    r"|착오에\s*기인"
    r"|이유\s*(?:없|아닙|아니)(?!\s*(?:지\s*않|지\s*아니))"
    r"|근거\s*(?:없|부족)(?!\s*(?:지\s*않|지\s*아니))"
    r"|부당"
    r"|터무니\s*없"
    r"|어불성설"
    r"|받아들일\s*수\s*없"
    r")"
    r"|(?:빠진|누락(?:된)?|공란(?:인)?|흠결(?:이)?|결여(?:된)?)[^\n.]{0,20}?(?:이|가|은|는|도|사항이)?\s*(?:전혀\s*)?(?:없|아니|아닙|아님)"
    r"|(?:제출\s*철회|신청\s*철회|철회(?:합니다|함|하였음|된|사유)?)"
)
# 정상 실무 보호 4: 절차 사유 (추가 제출 부존재, 중복 첨부 생략, 공적 전산 확인, 촉탁·제출명령 사유) 결함 제외 (전달문 17 조건 1, TK-81)
_EVI_FORM_PROCEDURAL_JUSTIFICATION_RE = re.compile(
    # (가) 이 증거 외에 다른·그 밖의·추가 증거를 내지 않겠다는 진술 (TK-81: 단독 '밖에'를 제외하고 '이 밖에'·'그 밖에'만 유지)
    r"(?:이|본|위|해당)?\s*(?:증거|서증|자료|호증)?[^\n.]{0,10}?(?:외에|이외에|이\s*밖에|그\s*밖에)(?:는)?\s*[^\n.]{0,25}?"
    r"(?:다른|그\s*밖의|별도의|추가의|추가적인|추가로?|더\s*이상의)?\s*(?:증거|서증|자료|서류|입증방법)?(?:를|을|는|은|가|이)?\s*"
    r"(?:"
    r"(?:제출|신청|제시|입증|첨부)(?:하지|되지)\s*(?:않|못|아니|아닙|아님)"
    r"|내지\s*(?:않|못|아니|아닙|아님)"
    r"|(?:제출|신청|제시|입증|첨부|내)(?:할|하지|되지|하고\s*있지)?\s*(?:계획|생각|예정|의사|것)(?:이|은)?\s*(?:전혀\s*)?(?:없|아니|아닙|아님)"
    r"|(?:제출|신청|제시|입증|첨부|낼)\s*수가?\s*(?:전혀\s*)?없"
    r"|(?:다른|그\s*밖의|별도의|추가의|추가적인|더\s*이상의)\s*(?:증거|서증|자료|서류|입증방법)?(?:가|는|이|은)?\s*(?:전혀\s*)?(?:없|아니|아닙|아님)"
    r")"
    r"|더\s*이상(?:의)?\s*(?:증거|자료|서류|입증방법)?(?:를|는|가)?\s*(?:제출하지|내지)\s*(?:않|못|아니|아닙|아님)"
    r"|추가(?:로)?\s*(?:제출|제시|신청)(?:하지|할)\s*(?:않|계획이\s*없|것은\s*(?:아니|아닙))"
    # (나) 앞 서면에 이미 낸 증거를 중복 첨부하지 않는다는 진술
    r"|(?:기왕에|종전에|이미|앞선\s*서면에|종전\s*서면에|전의\s*서면에|기존에|앞서)\s*(?:이미\s*)?(?:제출|첨부)(?:하였|했|한\s*바\s*있|되었|된)"
    r"|중복\s*(?:제출|첨부)\s*(?:방지|생략|을\s*피하기)|별도로\s*중복\s*제출하지"
    # (다) 공적 전산으로 확인할 수 있어 첨부하지 않는다는 진술
    r"|(?:전자소송|전산망|대법원|등기부|가족관계|공적\s*장부|공적\s*전산|시스템)\s*(?:등?을\s*통해|에서)?\s*(?:확인\s*(?:가능|할\s*수\s*있)|조회\s*(?:가능|할\s*수\s*있)|열람\s*(?:가능|할\s*수\s*있))"
    r"|(?:전자적으로|전산으로)\s*(?:확인|조회|열람)"
    # (라) 문서송부촉탁·제출명령 신청 사유로 원본을 갖고 있지 않다고 적은 진술
    r"|(?:문서송부촉탁|문서제출명령|사실조회|법원촉탁|검찰청촉탁|과세정보제출명령)\s*(?:등?을\s*)?(?:통해|신청|구하|신청하였|신청할|결과를\s*기다려)"
    r"|(?:촉탁|사실조회|제출명령)\s*(?:신청\s*사유|신청에\s*따라)"
)
# 축 1: 서증 자리표시 기호/마크업 또는 내용 없이 파일명 단독 (SUSPICIOUS · B)
_EVI_FORM_PLACEHOLDER_RE = re.compile(
    r"\[\s*[^\]]{1,30}?(?:준비|삽입|첨부|입력|누락|공란|미완성|별도)[^\]]*\]"
    r"|<\s*[^>]{1,30}?(?:준비|삽입|첨부|입력|누락|공란|미완성|별도|사진|이미지|화면|캡처|내용)[^>]*>"
    r"|\(\s*[^)]{1,30}?(?:준비\s*중|준비중|삽입\s*예정|첨부\s*예정|추후\s*삽입|추후\s*첨부|별도\s*삽입)[^)]*?\)"
    r"|(?:화면|이미지|사진|캡처|사본|내용)\s*[:：]\s*(?:준비\s*중|준비중|삽입|첨부|누락|공란)"
    r"|\b[a-zA-Z0-9_\-]+\.(?:wav|mp3|mp4|avi|pdf|hwp|jpg|png|zip)\b[^\n.]{0,30}(?:내용\s*없음|본문\s*생략|사본\s*없음|내용이?\s*비어)"
)
# 축 2: 실물·원본·파일의 부재·미제출·분실·미확보·미보관 자인 (CONTRADICTED · B)
# 문법적 술어 형태 확장: 행위 부정(~하지 않/못), 행위 불능(할 수 없/하기 곤란), 상실(분실/망실), 존재 부정(없/아니)
_EVI_FORM_UNSUBMITTED_RE = re.compile(
    r"(?:영문\s*|국문\s*|한글\s*|스캔\s*|전자\s*|위\s*|이\s*|해당\s*|동\s*)?"
    r"(?:원본|실물|파일|음성|영상|녹음|원문|증거물|(?:위\s*|이\s*|해당\s*|동\s*)(?:자료|서류|문서))"
    r"[^\n.]{0,25}?"
    r"(?:"
    r"(?:회수|복구|발급|확보|수집|입수|취득|교부|출력|제출|첨부|보관|소지)(?:하지|받지|되지|하고\s*있지|되어\s*있지)\s*(?:않|못|아니)"
    r"|(?:회수|복구|발급|확보|수집|입수|취득|교부|출력|제출|첨부|보관|소지)(?:할\s*수\s*없|하기\s*어렵|하기\s*곤란|에\s*실패)"
    r"|내지\s*(?:않|못|아니)"
    r"|가지고\s*있지\s*(?:않|못|아니)"
    r"|찾지\s*(?:않|못|아니)"
    r"|미제출|미첨부|미확보|미보관|미소지"
    r"|분실|유실|망실|소실"
    r"|(?:이|가|은|는)\s*(?:전혀\s*)?(?:없|아니)"
    r")"
    r"|(?:제출|첨부|내)(?:하지|되지|지)\s*(?:않|못|아니)[^\n.]{0,25}(?:요지|메모|내용|녹취|번역문|번역본|사본)(?:만|를|을)?"
    r"|(?:원문|외국어\s*문서|원본)[^\n.]{0,25}?(?:제출|첨부|확보|내)(?:하지|되지|지)\s*(?:않|못|아니)[^\n.]{0,25}?(?:번역문|번역본|사본)(?:만|를|을)?"
    r"|(?:원문|외국어\s*문서|원본)\s*(?:미제출|미첨부)[^\n.]{0,25}?(?:번역문|번역본|사본)(?:만)?"
)
# 축 2 보강: 호증 표지 자체가 주어인 미제출 자인 (CONTRADICTED · B)
_EVI_FORM_EXHIBIT_UNSUBMITTED_RE = re.compile(
    r"(?:갑|을|병|정|소갑|소을)\s*제?\s*\d+\s*호증(?:의\s*\d+)?"
    r"[^\n.]{0,25}?"
    r"(?:은|는|을|를|의\s*경우|자체는|에\s*대하여는)?"
    r"[^\n.]{0,15}?"
    r"(?:"
    r"(?:회수|복구|발급|확보|수집|입수|취득|교부|출력|제출|첨부|보관|소지)(?:하지|받지|되지|하고\s*있지|되어\s*있지)\s*(?:않|못|아니)"
    r"|(?:회수|복구|발급|확보|수집|입수|취득|교부|출력|제출|첨부|보관|소지)(?:할\s*수\s*없|하기\s*어렵|하기\s*곤란|에\s*실패)"
    r"|내지\s*(?:않|못|아니)"
    r"|가지고\s*있지\s*(?:않|못|아니)"
    r"|찾지\s*(?:않|못|아니)"
    r"|미제출|미첨부|미확보|미보관|미소지"
    r"|분실|유실|망실|소실"
    r")"
)
# 축 3: 필수 기재(작성자·서명·날인·날짜)의 부재 (SUSPICIOUS · B)
# 문법적 술어 형태 확장: 상태 부정 일반형(~되어 있지 않/못), 결손 술어(공란/누락/빠져), 주어 존재 부정(없/아니)
_EVI_FORM_BLANK_RE = re.compile(
    r"(?:작성자|명의인|작성명의인|진술인|작성인|본인|서명자|서명|날인|기명날인|서명날인|도장|인영|자필서명|작성일자|작성일|날짜|일자)(?:란)?"
    r"(?:\s*(?:성명|서명|날인|도장))?"
    r"[^\n.]{0,25}?"
    r"(?:"
    r"(?:되어|찍혀|들어가|남아|붙어|이루어져)\s*있지\s*(?:않|못|아니)"
    r"|공란|빈칸|비어(?:\s*있)?|누락|미기재|미날인|미서명|미작성|빠져(?:\s*있)?|결여|흠결"
    r"|(?:이|가|은|는|도)\s*(?:전혀\s*)?(?:없|아니)"
    r")"
    r"|(?:작성자|명의인|진술인|성명|서명|날인|기명날인|작성일자|일자)\s*[:：]\s*(?:\(\s*(?:공란|미기재|빈칸|없음)\s*\)|공란|미기재|누락|빈칸)"
)
# 축 4: 내용 일부의 판독·식별 불가 자인 또는 일부 장·면 누락 + 증명 주장 (CONTRADICTED · B)
_EVI_FORM_UNIDENTIFIABLE_RE = re.compile(
    # 어순 1: 대상 명사 + 훼손 상태 + 불능 술어
    r"(?:금액|숫자|글자|문구|스캔|사본|화면|(?:위\s*|이\s*|해당\s*|동\s*)(?:내용|항목|부분|칸|하단|상단))"
    r"[^\n.]{0,25}?"
    r"(?:잘리|잘려|절단|흐리|흐려|어두워|번지|번져|번짐|지워|삭제|훼손|얼룩|깨져|불명확)"
    r"[^\n.]{0,25}?"
    r"(?:"
    r"(?:판독|식별|확인|읽|알)(?:하기|할|을|기|어보기|아보기)?(?:\s*(?:이|가|은|는|도|을|를))?\s*(?:수\s*없|불가|불가능|어렵|곤란|힘들|못)"
    r"|보이지\s*(?:않|못|아니)|확인되지\s*(?:않|못|아니)|나타나지\s*(?:않|못|아니)|나오지\s*(?:않|못|아니)"
    r")"
    # 어순 2: 훼손 상태 + 대상 명사 + 불능 술어 (예: 잉크 번짐으로 인해 금액 판독이 곤란)
    r"|(?:잘리|잘려|절단|흐리|흐려|어두워|번지|번져|번짐|지워|삭제|훼손|얼룩|깨져|불명확)"
    r"[^\n.]{0,25}?"
    r"(?:금액|숫자|글자|문구|스캔|사본|화면|(?:위\s*|이\s*|해당\s*|동\s*)(?:내용|항목|부분|칸|하단|상단))"
    r"[^\n.]{0,25}?"
    r"(?:"
    r"(?:판독|식별|확인|읽|알)(?:하기|할|을|기|어보기|아보기)?(?:\s*(?:이|가|은|는|도|을|를))?\s*(?:수\s*없|불가|불가능|어렵|곤란|힘들|못)"
    r"|보이지\s*(?:않|못|아니)|확인되지\s*(?:않|못|아니)|나타나지\s*(?:않|못|아니)|나오지\s*(?:않|못|아니)"
    r")"
    # 어순 3: 식별 불가 / 판독 불가 직결
    r"|(?:금액|숫자|글자|문구|스캔|사본|화면|(?:위\s*|이\s*|해당\s*|동\s*)(?:내용|항목|부분|칸))[^\n.]{0,15}?(?:식별\s*불가|판독\s*불가)"
    # 어순 4: 일부 장·면·쪽 누락
    r"|(?:일부|앞\s*면|뒷\s*면|마지막\s*(?:쪽|면|장|페이지)|특정\s*(?:쪽|면|장|페이지)|하단|상단|중간)\s*(?:쪽|면|장|페이지|내용)?\s*(?:이|가|은|는)?\s*(?:누락|빠져|잘려|결손)"
    r"|(?:쪽|면|장|페이지|매수)\s*(?:중\s*일부가?|가)?\s*(?:누락|빠져|잘려|부족)"
)
# 상대방 증거 탄핵 배제 (결함 제외)
_EVI_FORM_OPPONENT_CHALLENGE_RE = re.compile(
    r"(?:피고|원고|상대방|피고인|고소인)(?:가|는|이|의|를|을)?\s*(?:제출|주장|인용|원용|작성)"
    r"|신빙성(?:이|은)?\s*(?:없|의심|떨어|배척)|진정성립(?:이|은)?\s*(?:인정될\s*수\s*없|부인|다투)|입증하기에?\s*부족"
)
EXHIBIT_LABEL_RE = re.compile(r"(?:갑|을|병|정|소갑|소을)\s*제?\s*\d+\s*호증(?:의\s*\d+)?")


def _has_defect_suffix_from_refutation(
    sentence: str, match: re.Match, my_party_chars: Sequence[str]
) -> bool:
    """반박 절 매칭 뒤(연결어미 -며·-고·-나·-지만 등 뒤)에 자기 측 원본 분실·미제출 자인 등 진짜 결함이 있는지 확인."""
    suffix = sentence[match.end():].strip()
    if suffix and len(suffix) >= 4:
        if (
            _EVI_FORM_UNSUBMITTED_RE.search(suffix)
            or _EVI_FORM_EXHIBIT_UNSUBMITTED_RE.search(suffix)
            or _EVI_FORM_BLANK_RE.search(suffix)
            or _EVI_FORM_UNIDENTIFIABLE_RE.search(suffix)
        ):
            refs = parse_exhibits(suffix) or parse_exhibits(sentence)
            if refs and any(r.get("party") in my_party_chars for r in refs):
                return True
    return False


def check_evidence_form_defects(
    doc: NormalizedDocument, exhibits: Optional[Sequence[Dict[str, Any]]] = None
) -> List[Finding]:
    """서면이 자기 증거로 원용하는 서증의 소송법상 형식적 결함을 구조적으로 판별한다 (EVI-FORM).

    1. 축 1: 서증 자리표시 기호/마크업 또는 내용 없이 파일명 단독 (SUSPICIOUS · B)
       - 정상 물리 매체(USB, CD 등) 별도 제출 표기는 보호(제외)
       - 추후 제출/보완 예정 등 입증 계획 서술문은 보호(제외)
    2. 축 2: 서면 스스로 실물/원본/파일 부재 또는 호증 자체 미제출 자인 (CONTRADICTED · B)
    3. 축 3: 필수 기재사항(작성자, 서명, 날짜) 공란/누락 양식 (SUSPICIOUS · B)
       - 본안 서면 자체의 전자서명 생략은 보호(제외)
       - 결손의 부존재(부정의 부정) 진술은 보호(제외)
    4. 축 4: 중요 내용(금액, 글자 등) 식별 불가/잘림 자인 + 증명 주장 (CONTRADICTED · B)

    * 주체 구분 및 정상 실무 보호:
      - 서면의 증거목록에 실린 자기 호증만 판단.
      - 상대방 증거 탄핵 주장(신빙성, 진정성립 다툼 등)은 결함에서 원천 배제.
      - 결함 해소·추완 진술, 이중 부정 반박, 상대방 주장 인용 반박, 부정의 부정은 결함에서 원천 제외.
      - 단락 내 선행 호증 인접 문장 결속 및 목록 행 괄호 첨부 예정 검사 지원.
    """
    if exhibits is None:
        exhibits = exhibit_rows(doc)
    out: List[Finding] = []
    seen_exhibits = set()

    # 1. 서면의 작성 당사자 및 자기 증거 부호 집합 식별
    author_party, my_party_chars = _detect_author_party(doc, exhibits)

    # 2. 증거목록(exhibits) 행 자체의 괄호 속 자리표시 검사 (피드백 5-4)
    for r in exhibits:
        party = r.get("party")
        if party not in my_party_chars:
            continue
        num = r.get("number")
        lbl = f"{party} 제{num}호증"
        if lbl in seen_exhibits:
            continue
        r_name = r.get("name") or ""
        if _EVI_FORM_PLACEHOLDER_RE.search(r_name) and not _EVI_FORM_SEPARATE_MEDIA_RE.search(r_name):
            seen_exhibits.add(lbl)
            out.append(
                _finding(
                    doc,
                    FindingType.EVIDENCE_FORM_DEFECT,
                    EvidenceGrade.B,
                    Severity.MEDIUM,
                    f"서증 형식 결함: 자리표시 또는 미제출 파일명만 기재 — {lbl}",
                    f"{lbl}의 증거목록에 실제 내용 없이 자리표시 또는 첨부 예정 표기만 기재된 형식적 흠결이 있다.",
                    f"{lbl} {r_name}"[:250],
                    status=VerificationStatus.SUSPICIOUS,
                    rule_id="EVI.EXHIBIT_PLACEHOLDER_ONLY",
                    features={
                        "rule_id": "EVI.EXHIBIT_PLACEHOLDER_ONLY",
                        "defect_code": "EXHIBIT_PLACEHOLDER_ONLY",
                        "exhibit": lbl,
                    },
                )
            )

    # 3. 단락별 순회 및 문장 단위 검사 (인접 문장 결속 및 첨부자료 검사 지원)
    blocks = [b for b in doc.body_blocks() if b.block_type != "running_head"]
    if not blocks:
        rtext = build_reading_text(doc).text
        paragraphs = [p.strip() for p in re.split(r"\n\s*\n+", rtext) if p.strip()]
    else:
        paragraphs = [b.text.strip() for b in blocks if b.text.strip()]

    for para in paragraphs:
        # 단락 전체가 절차 사유(추가 제출 없음, 중복 생략, 공적 전산 확인, 촉탁·제출명령 사유)인 경우 정상 실무이므로 제외 (전달문 16)
        if _EVI_FORM_PROCEDURAL_JUSTIFICATION_RE.search(para):
            continue

        # 단락 내 문장 순회 (인접 문장 결속 지원)
        sentences = [s.strip() for s in re.split(r"(?<=[다습음죠치시오!?.])\s+|\n+", para) if s.strip()]
        pending_ref = None  # 인접 문장 결속용

        for sentence in sentences:
            if not sentence or len(sentence) < 4:
                continue

            # 정상 실무 보호 1: 추후 제출/보완 예정(입증 계획) 및 기일 지참 서술문은 결함 제외
            if _NORMAL_FUTURE_SUBMISSION_RE.search(sentence):
                pending_ref = None
                continue

            # 정상 실무 보호 2: 물리 매체(USB, CD 등) 별도 제출 표기는 정상 실무이므로 제외
            if _EVI_FORM_SEPARATE_MEDIA_RE.search(sentence):
                pending_ref = None
                continue

            # 정상 실무 보호 3: 결함 해소·추완 진술, 이중 부정 반박, 상대방 주장 인용 반박, 부정의 부정 제외 (피드백 1)
            ref_match = _EVI_FORM_NON_DEFECT_CONTEXT_RE.search(sentence)
            if ref_match:
                # TK-81 잔여 보완: 제외 범위를 반박 절로 한정.
                # 복문에서 반박 절 뒤(연결어미 -며·-고·-나·-지만 등 뒤)에 진짜 서증 결함(미제출 자인 등)이 있으면 제외하지 않고 결함 검사를 계속한다.
                if not _has_defect_suffix_from_refutation(sentence, ref_match, my_party_chars):
                    pending_ref = None
                    continue

            # 정상 실무 보호 4: 절차 사유 (추가 제출 부존재, 중복 첨부 생략, 공적 전산 확인, 촉탁·제출명령 사유) 결함 제외 (전달문 16)
            if _EVI_FORM_PROCEDURAL_JUSTIFICATION_RE.search(sentence):
                pending_ref = None
                continue

            # 상대방 주어에 의한 서술/탄핵 배제 및 상대방 주장 인용 반박 배제 (전달문 17 조건 2)
            opp_words = None
            if author_party == "원고":
                opp_words = r"(?:피고|상대방|피신청인|채무자|피고인)"
            elif author_party == "피고":
                opp_words = r"(?:원고|상대방|신청인|채권자|고소인)"
            else:
                opp_words = r"(?:상대방|상대측)"

            if opp_words:
                # 1) 상대방 주어 + 제출/주장/인용/원용/작성/서증/호증
                if re.search(opp_words + r"\b[^\n.]{0,30}(?:제출|주장|인용|원용|작성|서증|호증)", sentence):
                    pending_ref = None
                    continue
                # 2) 전달문 17 조건 2: 상대방 주어 + 인용 어미(-다고/-라고) + 역접(-지만/-나/-였으나)
                if re.search(opp_words + r"(?:는|가|은|이|의|측은|측이)?\s*[^\n.]{0,60}?(?:다고|라고)\s*(?:주장하|다투|말하|강변하|지적하|언급하|하)?(?:지만|나\b|였으나|었으나|나마|되\b)", sentence):
                    pending_ref = None
                    continue
                # 3) 전달문 19·20·26 TK-81: 상대방 주어 + 관형형(-다는/-라는) + 주장/지적 + 부정 평가 반박
                opp_match = re.search(
                    opp_words + r"(?:는|가|은|이|의|측은|측이)?\s*[^\n.]{0,60}?(?:다는|라는)\s*(?:주장|지적|항변|진술|의견|의혹)[^\n.]{0,30}?"
                    r"(?:"
                    r"사실과\s*(?:다르|다릅|달라|달랐)(?!\s*(?:지\s*(?:않|아니)|않|아니|아닙))"
                    r"|사실이\s*(?:아닙|아니|아님)(?!\s*(?:지\s*(?:않|아니)|않|아니))"
                    r"|(?:사실과\s*)?(?:틀립[니시]|틀렸[다습음으]|틀려[서야도]|틀리다|틀린\s*(?:것|주장|지적)(?:이|입|으))(?!\s*(?:지\s*(?:않|아니)|않|아니|아닙|없))"
                    r"|(?:명백한\s*)?잘못(?:입니다|이다|임|되었[다습음으]|되어\b|된\s*(?:것|주장|지적|판단)(?:이|입|으)|(?:\s*(?:알|파악|이해|해석|판단)(?:하고|한|하였)))(?!\s*(?:지\s*(?:않|아니)|않|아니|아닙|없))"
                    r"|그릇된"
                    r"|착오에\s*기인"
                    r"|이유\s*(?:없|아닙|아니)(?!\s*(?:지\s*않|지\s*아니))"
                    r"|근거\s*(?:없|부족)(?!\s*(?:지\s*않|지\s*아니))"
                    r"|부당"
                    r"|터무니\s*없"
                    r"|어불성설"
                    r")",
                    sentence,
                )
                if opp_match:
                    if not _has_defect_suffix_from_refutation(sentence, opp_match, my_party_chars):
                        pending_ref = None
                        continue

            # 일반 탄핵 키워드 (신빙성 배척, 진정성립 다툼, 입증 부족 등) 배제
            if re.search(r"신빙성(?:이|은)?\s*(?:없|의심|떨어|배척)|진정성립(?:이|은)?\s*(?:인정될\s*수\s*없|부인|다투)|입증하기에?\s*부족", sentence):
                pending_ref = None
                continue

            # 본안 서면 자체의 제출/접수/법원 표기 단락(전자서명 생략 등) 제외
            if re.search(r"(?:귀\s*중|법원\s*귀중|소송대리인|제출인)", sentence):
                pending_ref = None
                continue

            refs = parse_exhibits(sentence)
            target_ref = None

            if refs:
                my_refs = [r for r in refs if r.get("party") in my_party_chars]
                if my_refs:
                    target_ref = my_refs[0]
                    pending_ref = target_ref  # 다음 인접 문장을 위해 기억
                else:
                    pending_ref = None
                    continue
            elif pending_ref is not None:
                # 피드백 3: 인접 문장 결속 (앞 문장에 자기 호증이 있고 결함 진술이 이어지는 경우)
                target_ref = pending_ref
                pending_ref = None
            else:
                continue

            if target_ref is None:
                continue

            lbl = target_ref.get("label") or f"{target_ref.get('party')} 제{target_ref.get('number')}호증"
            if lbl in seen_exhibits:
                continue

            defect = None

            # 축 1: 서증 자리표시 기호/마크업 또는 내용 없이 파일명 단독 -> SUSPICIOUS · B
            if _EVI_FORM_PLACEHOLDER_RE.search(sentence):
                defect = (
                    VerificationStatus.SUSPICIOUS,
                    EvidenceGrade.B,
                    Severity.MEDIUM,
                    f"서증 형식 결함: 자리표시 또는 미제출 파일명만 기재 — {lbl}",
                    f"{lbl}에 대해 실제 내용이나 사본 없이 자리표시 또는 미제출 파일명만 기재된 형식적 흠결이 있다.",
                    "EXHIBIT_PLACEHOLDER_ONLY",
                    "EVI.EXHIBIT_PLACEHOLDER_ONLY",
                )

            # 축 2: 서면 자체의 부제출 자인 (문서 내 진술 모순) -> CONTRADICTED · B
            elif _EVI_FORM_UNSUBMITTED_RE.search(sentence) or _EVI_FORM_EXHIBIT_UNSUBMITTED_RE.search(sentence):
                defect = (
                    VerificationStatus.CONTRADICTED,
                    EvidenceGrade.B,
                    Severity.MEDIUM,
                    f"서증 형식 결함: 서증 미제출 자인 — {lbl}",
                    f"{lbl}을 입증자료로 원용하면서도 서면 스스로 해당 문서나 원본이 제출되지 않았음을 자인하는 모순이 있다.",
                    "UNSUBMITTED_EVIDENCE_ADMISSION",
                    "EVI.UNSUBMITTED_EVIDENCE_ADMISSION",
                )

            # 축 3: 필수 기재사항(서명·작성자·날짜) 공란 양식 -> SUSPICIOUS · B
            elif _EVI_FORM_BLANK_RE.search(sentence):
                defect = (
                    VerificationStatus.SUSPICIOUS,
                    EvidenceGrade.B,
                    Severity.MEDIUM,
                    f"서증 형식 결함: 작성자 성명 또는 서명·날인 공란 — {lbl}",
                    f"{lbl}의 작성자 성명이나 서명·날인란이 공란인 채로 제출되어 진정성립을 인정할 수 없는 형식적 흠결이 있다.",
                    "BLANK_FORM_DEFECT",
                    "EVI.BLANK_FORM_DEFECT",
                )

            # 축 4: 중요 내용 식별 불가 자인 + 증명력 주장 -> CONTRADICTED · B
            elif _EVI_FORM_UNIDENTIFIABLE_RE.search(sentence):
                defect = (
                    VerificationStatus.CONTRADICTED,
                    EvidenceGrade.B,
                    Severity.MEDIUM,
                    f"서증 형식 결함: 중요 기재사항 잘림 또는 식별 불가 자인 — {lbl}",
                    f"{lbl}의 중요 내용(금액, 글자 등)이 잘리거나 식별 불가능함을 자인하면서도 이를 입증자료로 원용한 모순이 있다.",
                    "UNIDENTIFIABLE_CONTENT_TRUNCATED",
                    "EVI.UNIDENTIFIABLE_CONTENT_TRUNCATED",
                )

            if defect:
                seen_exhibits.add(lbl)
                status, grade, sev, title, detail, dcode, rule_id = defect
                out.append(
                    _finding(
                        doc,
                        FindingType.EVIDENCE_FORM_DEFECT,
                        grade,
                        sev,
                        title,
                        detail,
                        sentence[:250],
                        status=status,
                        rule_id=rule_id,
                        features={
                            "rule_id": rule_id,
                            "defect_code": dcode,
                            "exhibit": lbl,
                        },
                    )
                )

    return out


# --- TK-76 3주기 EVI-FORM 구조 규칙(평가 측 시안 + M3·M6·C1·C2) -------------------
_HANGUL_CH = re.compile(r"[가-힣]")
_LATIN_CH = re.compile(r"[A-Za-z]")
_CJK_CH = re.compile(r"[\u3040-\u30ff\u4e00-\u9fff]")
_TRANSLATION_RE = re.compile(r"번\s{0,3}역")
_TRAIL_DATE_RE = re.compile(r" ?(?:\d{4}|20○○) ?\.[\s\d○.]*$")
_NAME_PAREN_RE = re.compile(r"[(（][^()（）]{0,200}[)）]")


def _is_address_token(tok: str) -> bool:
    """주소·도메인·전자우편 표기(점·@로 이은 영숫자 덩어리, 한글 없음)는 문서의 언어가 아니다. 정규식 없이 본다(ReDoS 방지)."""
    core = tok.strip(".,;:")
    return ("." in core or "@" in core) and any(c.isascii() and c.isalpha() for c in core) and not _HANGUL_CH.search(core)


def _foreign_script_name(name: str) -> bool:
    """서증명이 국어 아닌 문자로 되어 있는가(규칙 106조 2항). 한글 글자 수와 외국 문자 수만 본다."""
    norm = " ".join((name or "").split())
    norm = _TRAIL_DATE_RE.sub("", norm)
    # 괄호 속 부연(약어 풀이·발행처 등)은 서증명 본체가 아니므로 비율에서 뺀다. 괄호 밖이 비면 원래 이름으로 본다.
    outside = " ".join(t for t in _NAME_PAREN_RE.sub(" ", norm).split() if not _is_address_token(t))
    norm = outside or norm
    h = len(_HANGUL_CH.findall(norm))
    lat = len(_LATIN_CH.findall(norm))
    cjk = len(_CJK_CH.findall(norm))
    if lat >= 8 and lat > 2 * h:
        return True
    # 한자만으로 된 이름은 국한문 국내 문서일 수 있다: 가나가 있거나 KS X 1001(EUC-KR) 한자 집합 밖 글자가 있을 때만 외국 문자로 본다.
    if h == 0 and cjk >= 3:
        for ch in norm:
            if "\u3040" <= ch <= "\u30ff":
                return True
            if "\u4e00" <= ch <= "\u9fff":
                try:
                    ch.encode("euc-kr")
                except UnicodeEncodeError:
                    return True
    return False


# 빈칸(밑줄 묶음·공백 두 칸 이상)을 먼저 표지 하나로 접고(선형), 접힌 줄을 단일 수량자 정규식으로 본다(ReDoS 방지)
_BLANK_RUN_RE = re.compile(r"[_\s]+")
_SIGN_BLANK_LINE_RE = re.compile(
    r"(?:성 ?명|확 ?인 ?자|진 ?술 ?인|작 ?성 ?자|서 ?명 ?인|명 ?의 ?인)(?: ?성 ?명)? ?[:：]? ?□? ?"
    r"\( ?(?:서 ?명|인|날 ?인|서 ?명 ?(?:또는|및) ?날 ?인|기 ?명 ?날 ?인) ?\) ?$"
)
_DATE_BLANK_LINE_RE = re.compile(r"^ ?(?:\d{4}|20○○|(?:19|20) ?□) ?년? ?\.? ?□ ?\.? ?월? ?□ ?\.? ?일? ?\.? ?$")


def _fold_blanks(line: str) -> str:
    """밑줄이 섞이거나 두 칸 이상인 빈칸 덩어리(연속된 것 전체)를 '□' 하나로 접는다. 한 칸 띄어쓰기는 그대로 둔다."""
    return _BLANK_RUN_RE.sub(lambda m: "□" if ("_" in m.group(0) or len(m.group(0)) >= 2) else " ", line.strip())


_STATEMENT_TITLE_RE = re.compile(r"^(?:사 ?실 ?)?(?:확 ?인 ?서|진 ?술 ?서|각 ?서|경 ?위 ?서)$")
# 서증 형식 요소(법 355조·358조, 규칙 105조 1항·3항)와 그 요소의 부재·불능 자인
# ㄹ 받침 음절(관형형 '-ㄹ' 꼴: 알·할·읽을·찾을 …) — 유니코드 조합 규칙으로 만든다(낱말 목록 아님)
_RIEUL_FINAL = "".join(chr(c) for c in range(0xAC00, 0xD7A4) if (c - 0xAC00) % 28 == 8)
_FORM_ELEMENT_RE = re.compile(
    r"(?:작성자|작성인|명의인|서명자|확인자|진술인|누가 ?(?:작성|썼|만들)|(?:작성|확인|진술|서명|날인)(?:한|하는|할) ?사람(?:의)? ?(?:이름|성명)?|작성일|날짜|일자|언제 ?(?:작성|썼|만들)|"
    r"서명|날인|도장|인영|무인|지장|원본|원래 ?(?:문서|서류)|정본|실물|파일|링크|경로|음성|녹음)"
)
# 판독성 요소: 기재 대상 명사는 지각 동사(판독·식별·해독·알아보·읽)와 함께일 때만 형식 요소로 본다
_LEGIBILITY_RE = re.compile(r"(?:글씨|글자|숫자|금액|기재 ?내용|화면|음성|내용)[^,.]{0,15}?(?:판독|식별|해독|알아보|읽|청취|재생|접근|열람)")
_INABILITY_RE = re.compile(
    r"(?:[" + _RIEUL_FINAL + r"] ?수 ?(?:가 |는 )?없"
    r"|[가-힣]기 ?(?:가 |는 )?(?:어렵|어려|힘들|힘드|곤란)"
    r"|(?:판독|식별|확인|해독|접근|열람|재생|청취|복원)(?:이|은|도)? ?(?:곤란|불가|어렵|어려|힘들|힘드)"
    r"|(?:파일명|제목|표지|목록)만 ?남"
    r"|남아 ?있지 ?(?:않|아니)|(?:가지고|갖고|보관하고|소지하고) ?있지 ?(?:않|못|아니)|잃어버|분실|없어(?:졌|져|지)|사라(?:졌|져)|(?:되어|적혀|찍혀) ?있지 ?(?:않|아니)|"
    r"(?:이|가) ?없(?:고|으며|으나|지만|는데|어))"
)
_CONCESSIVE_RE = re.compile(r"(?:[가-힣]나|지만|더라도|는데도|음에도)[\s,]")
_PROOF_CLAIM_RE = re.compile(r"(?:증명|입증|보여 ?(?:줍|준|주)|분명|명백|확인됩니다|드러납|알 ?수 ?있습)")
_FORM_SECTION_HEAD_RE = re.compile(r"^(?:입 ?증|증 ?거|소 ?명) ?방 ?법$|^증 ?거 ?목 ?록$|^첨 ?부 ?서 ?류$")
_FORM_LIST_LINE_RE = re.compile(r"^(?:\d{1,2} ?[.)] ?)?((?:갑|을|병|소갑|소을) ?제? ?(\d+) ?호증)")
_CORE_STRIP_RE = re.compile(r"\([^()]{0,200}\)|사본|원본|출력본|출력물|캡처|사진|\s|(?:19|20)\d{2}[^\n]*$|20○○[^\n]*$")


def _form_section_rows(blocks, exhibits):
    """입증방법·증거방법·증거목록 머리 뒤 목록 줄의 호증 행만 고른다(공용 exhibit_rows 결과는 바꾸지 않고 복사본에서 거른다)."""
    rows = [r for r in exhibits if r.get("in_section")]
    lines = [ln for b in blocks for ln in (b.text or "").splitlines()]
    head = max((i for i, ln in enumerate(lines) if _FORM_SECTION_HEAD_RE.match(" ".join(ln.split()))), default=None)
    if head is None:
        return rows
    keys = set()
    so_rows = []
    for ln in lines[head + 1:]:
        norm_ln = " ".join(ln.split())
        m = _FORM_LIST_LINE_RE.match(norm_ln)
        if m:
            p_str = re.sub(r"\s|제|\d|호증", "", m.group(1))
            num = int(m.group(2))
            keys.add((p_str, num))
            if p_str in ("소갑", "소을"):
                so_rows.append({"party": p_str, "number": num, "name": norm_ln[m.end():].strip(), "branches": [], "in_section": True, "from_lines": True})
    extra = [r for r in exhibits if not r.get("in_section") and (r.get("party"), r.get("number")) in keys
             and r.get("from_lines") and not any(x is not r and x.get("party") == r.get("party") and x.get("number") == r.get("number") and x.get("in_section") for x in exhibits)]
    # 본문 서술에서 뽑힌 같은 번호 행은 빼고, 목록 줄에서 온 마지막 행만 남긴다
    seen = {}
    for r in extra:
        seen[(r.get("party"), r.get("number"), tuple(r.get("branches") or []))] = r
    for r in so_rows:
        seen[(r["party"], r["number"], ())] = r
    # TK-149: 공용 행도 이제 '소갑·소을' 목록 줄을 행으로 만든다(당사자 키 '갑·을', 표기 '소…'). 이 검사의 자체 보충 행(당사자 '소갑·소을')과
    # 같은 서증이 두 번 세이지 않도록, 자체 보충과 키가 겹치는 공용 '소' 행은 뺀다
    so_keys = {(r["party"][-1], r["number"]) for r in so_rows}
    rows = [r for r in rows if not (str(r.get("id") or "").startswith("소") and (r.get("party"), r.get("number")) in so_keys)]
    return rows + list(seen.values())


_APPLICANT_SIGN_RE = re.compile(r"^(?:위 ?)?(채 ?권 ?자|신 ?청 ?인|채 ?무 ?자|피 ?신 ?청 ?인)(?: |$)")


def _form_author(doc: NormalizedDocument, exhibits, blocks):
    """공용 _detect_author_party 결과를 먼저 쓰고, 정하지 못하면 끝 15블록의 신청 사건 서명 줄로만 정한다(새 검사 안에서만)."""
    author_party, my_party_chars = _detect_author_party(doc, exhibits)
    if author_party:
        return author_party, my_party_chars
    for b in reversed(blocks[-15:]):
        for ln in reversed((b.text or "").splitlines()):
            m = _APPLICANT_SIGN_RE.match(" ".join(ln.split()))
            if m:
                side = m.group(1).replace(" ", "")
                if side in ("채권자", "신청인"):
                    return "원고", {"갑", "소갑"}
                return "피고", {"을", "소을"}
    return author_party, my_party_chars


def check_evidence_form_structure(doc: NormalizedDocument, exhibits: Sequence[Dict[str, Any]] = ()) -> List[Finding]:
    out: List[Finding] = []
    blocks = [b for b in doc.body_blocks() if b.block_type != "running_head"]
    author_party, my_party_chars = _form_author(doc, exhibits, blocks)
    rows = _form_section_rows(blocks, exhibits)
    full = "\n".join((b.text or "") for b in blocks)
    # G1 번역문 미첨부(법 277조, 규칙 106조 2항·109조 3호)
    for r in rows:
        if r.get("party") not in my_party_chars:
            continue
        name = r.get("name") or ""
        if not _foreign_script_name(name) or _TRANSLATION_RE.search(name):
            continue
        siblings = [x for x in exhibits if x.get("party") == r.get("party") and x.get("number") == r.get("number") and x is not r]
        if any(_TRANSLATION_RE.search(x.get("name") or "") for x in siblings) or _TRANSLATION_RE.search(full):
            continue
        lbl = f"{r.get('party')} 제{r.get('number')}호증" + (f"의 {r['branches'][0]}" if r.get("branches") else "")
        out.append(_finding(doc, FindingType.EVIDENCE_FORM_DEFECT, EvidenceGrade.B, Severity.MEDIUM,
                            f"서증 형식 결함: 외국어 문서 번역문 미첨부 — {lbl}",
                            "국어 아닌 문자로 된 서증에 번역문이 붙어 있지 않다(민사소송법 제277조, 민사소송규칙 제106조 제2항).",
                            f"{lbl} {name}"[:250], status=VerificationStatus.SUSPICIOUS,
                            rule_id="EVI.TRANSLATION_MISSING",
                            features={"rule_id": "EVI.TRANSLATION_MISSING", "defect_code": "TRANSLATION_MISSING", "exhibit": lbl}))
    # G2 자기 입증방법의 부호 불일치(규칙 107조 2항)
    if author_party in ("원고", "피고") and rows:
        parties = {r.get("party") for r in rows}
        other = {"을", "소을"} if author_party == "원고" else {"갑", "소갑"}
        if parties and parties <= other:
            out.append(_finding(doc, FindingType.EVIDENCE_FORM_DEFECT, EvidenceGrade.B, Severity.MEDIUM,
                                f"서증 형식 결함: {author_party} 서면 입증방법에 상대방 부호",
                                f"{author_party}가 낸 서면의 입증방법 서증이 모두 상대방 부호로 적혀 있다(민사소송규칙 제107조 제2항).",
                                "; ".join(f"{r.get('party')} 제{r.get('number')}호증" for r in rows)[:250],
                                status=VerificationStatus.SUSPICIOUS,
                                rule_id="EVI.PARTY_MARK_MISMATCH",
                                features={"rule_id": "EVI.PARTY_MARK_MISMATCH", "defect_code": "PARTY_MARK_MISMATCH"}))
    # G3 진술·확인 문서의 서명·작성일 공란(법 358조, 규칙 105조 1항)
    lines = [ln for b in blocks for ln in (b.text or "").splitlines()]
    if any(_STATEMENT_TITLE_RE.match(" ".join(ln.split())) for ln in lines[:5]):
        blank = [ln.strip() for ln in lines if _SIGN_BLANK_LINE_RE.search(_fold_blanks(ln)) or _DATE_BLANK_LINE_RE.match(_fold_blanks(ln))]
        if blank:
            out.append(_finding(doc, FindingType.EVIDENCE_FORM_DEFECT, EvidenceGrade.B, Severity.MEDIUM,
                                "서증 형식 결함: 진술·확인 문서의 작성자 서명 또는 작성일 공란",
                                "작성 명의인의 서명·날인 또는 작성일 칸이 비어 있어 진정성립 추정(민사소송법 제358조)을 받지 못한다.",
                                " / ".join(blank)[:250], status=VerificationStatus.SUSPICIOUS,
                                rule_id="EVI.SIGNATURE_DATE_BLANK",
                                features={"rule_id": "EVI.SIGNATURE_DATE_BLANK", "defect_code": "SIGNATURE_DATE_BLANK"}))
    # G4 형식 요소 부재·불능 자인 + 증명 주장(양보 구조)
    text = build_reading_text(doc, blocks).text
    for start, end in sentence_bounds(text):
        sent = text[start:end]
        refs = parse_exhibits(sent)
        if not refs or not any(x.get("party") in my_party_chars for x in refs):
            continue
        if _EVI_FORM_OPPONENT_CHALLENGE_RE.search(sent):
            continue
        c = _CONCESSIVE_RE.search(sent)
        if not c:
            continue
        pre, post = sent[:c.end()], sent[c.end():]
        pre_norm = " ".join(pre.split())
        post_norm = " ".join(post.split())
        mine = [x for x in refs if x.get("party") in my_party_chars]
        owned = any(EXHIBIT_LABEL_RE.search(pre) and x.get("party") in pre for x in mine)
        if not owned:
            for x in mine:
                row = next((r for r in exhibits if r.get("party") == x.get("party") and r.get("number") == x.get("number") and r.get("in_section")), None)
                core = _CORE_STRIP_RE.sub("", (row or {}).get("name") or "")
                if len(core) >= 2 and core in re.sub(r"\s", "", pre):
                    owned = True
        if owned and (_FORM_ELEMENT_RE.search(pre_norm) or _LEGIBILITY_RE.search(pre_norm)) and _INABILITY_RE.search(pre_norm) and _PROOF_CLAIM_RE.search(post_norm):
            lbl = next(x for x in refs if x.get("party") in my_party_chars)
            l = f"{lbl.get('party')} 제{lbl.get('number')}호증"
            out.append(_finding(doc, FindingType.EVIDENCE_FORM_DEFECT, EvidenceGrade.B, Severity.MEDIUM,
                                f"서증 형식 결함: 형식 요소 부재를 자인하며 증명력 주장 — {l}",
                                f"{l}의 작성 명의·작성일·원본·판독 가능성 가운데 하나가 없거나 불능임을 스스로 밝히면서 그 서증으로 증명된다고 한다.",
                                sent.strip()[:250], status=VerificationStatus.SUSPICIOUS,
                                rule_id="EVI.FORM_ELEMENT_ADMITTED",
                                features={"rule_id": "EVI.FORM_ELEMENT_ADMITTED", "defect_code": "FORM_ELEMENT_ADMITTED", "exhibit": l}))

    # G5 인라인 자료·별첨·사본의 형식 요소 결여/미첨부 자인 + 원용 (C등급, SUSPICIOUS)
    _INLINE_MEDIA_NOUN_RE = re.compile(
        r"(?:(?:별첨|별지|붙임)\s*\d+|(?:음성|녹음|영상|화면|기술\s*검토|제출)\s*(?:자료|파일|사본|내역)|화면\s*사본|원본\s*(?:링크|파일|접근))"
    )
    for start, end in sentence_bounds(text):
        sent = " ".join(text[start:end].split()).strip()
        if len(sent) < 12 or _EVI_FORM_OPPONENT_CHALLENGE_RE.search(sent):
            continue
        if re.search(r"(?:않는다|않았다|아니다|사실과\s*다르|(?:라고|다고)\s*주장)", sent):
            continue
        m_media = _INLINE_MEDIA_NOUN_RE.search(sent)
        if not m_media:
            continue
        has_form_admit = (
            ((_FORM_ELEMENT_RE.search(sent) or _LEGIBILITY_RE.search(sent)) and _INABILITY_RE.search(sent) and _PROOF_CLAIM_RE.search(sent))
            or bool(re.search(r"(?:첨부(?:한다고|하였다고|함)|등재하였으나)[^.\n]{0,40}?(?:미첨부|첨부되어\s*있지\s*않|누락)", sent))
        )
        if has_form_admit:
            m_lbl = m_media.group(0).strip()
            out.append(_finding(
                doc, FindingType.EVIDENCE_FORM_DEFECT, EvidenceGrade.C, Severity.MEDIUM,
                f"서증 형식 결함: 자료 형식 결여 또는 미첨부 자인 — {m_lbl}",
                f"'{m_lbl}'에 관하여 원본·판독성·작성 명의 등 형식 요소의 결여나 미첨부를 스스로 드러내면서 증거로 원용하고 있다.",
                sent[:250], status=VerificationStatus.SUSPICIOUS,
                rule_id="EVI.INLINE_FORM_DEFECT",
                features={"rule_id": "EVI.INLINE_FORM_DEFECT", "defect_code": "INLINE_FORM_DEFECT", "exhibit": m_lbl, "human_review": True},
            ))
    return out
