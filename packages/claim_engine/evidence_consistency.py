"""증거 정합성 점검(v2 R9·Phase 7).

증거설명서·입증방법의 호증 목록과 본문, 같은 사건의 다른 서면을 서로 대조한다. 모두 문서 자체만으로
확인되는 형식·논리 사항이며, 법률 판단(증명력·채부)은 하지 않는다.

- 작성일이 달력에 없는 날짜 → EVIDENCE_DATE_INVALID (A)
- 작성일이 제출 서면 작성일보다 뒤 → EVIDENCE_TIMELINE_INVERSION (A: 제출 시점에 있을 수 없는 문서)
- 분석·보고·진술 자료의 작성일이 그 대상 사건일보다 앞 → EVIDENCE_TIMELINE_INVERSION (B)
- 호증 번호 결번, 본문이 언급한 호증이 목록에 없음 → EVIDENCE_NUMBERING_GAP / EVIDENCE_LIST_MISMATCH (B)
- 같은 사람의 계급·소속 기재가 증거 목록과 진술서에서 다름 → EVIDENCE_PERSON_INCONSISTENT (B)
- 진술서 서명 생략 → EVIDENCE_FORM_DEFECT (B)
- 지각하지 못했다면서 단정하는 진술 → STATEMENT_BEYOND_PERCEPTION (C, 사람 확인)
- 진단서·소견서로 의료와 무관한 사실을 입증하려 함 → EVIDENCE_PURPOSE_MISMATCH (C, 사람 확인)
- 서로 다른 서면에 같은 문장(인용문 제외)이 그대로 있음 → CROSS_DOC_COPY (B)
"""
from __future__ import annotations

import re
from datetime import date
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from packages.common.config import rule_switch
from packages.common.enums import EvidenceGrade, FindingType, Severity, VerificationStatus
from packages.common.schemas import Evidence, Finding, NormalizedDocument
from packages.document_engine.reading_text import build_reading_text, join_separator, sentence_bounds
from packages.document_facts.dates import FULL_DATE_RE
from packages.document_facts.exhibits import exhibit_keys, parse_exhibits, split_items


ENGINE_NAME = "claim_engine.evidence_consistency"


DATE_RE = FULL_DATE_RE   # 옮긴 꼴의 옛 이름(packages.document_facts.dates)
STANDALONE_DATE_RE = re.compile(r"^\s*(?:19|20)\d{2}\s*\.\s*\d{1,2}\s*\.\s*\d{1,2}\s*\.?\s*$")
HEADER_KEYS = {
    "id": ("호증", "증거번호", "증번", "번호", "순번"),
    "name": ("서증명", "증거명", "자료명", "문서명", "표목", "증거방법", "제출자료", "자료"),
    "date": ("작성일", "작성일자", "발급일", "발행일", "일자", "날짜"),
    "author": ("작성자", "작성명의인", "발행", "발급기관", "발급처", "제출자"),
    "purpose": ("입증취지", "입증 취지", "증명취지", "입증사항", "요지"),
    "amount": ("금액", "액수"),
}
MIN_ID_SHARE = 0.6  # 열 내용으로 증거표를 찾을 때: 호증 참조가 있는 행의 비율
# 사건 이후에 작성될 수밖에 없는 자료(그 사건을 분석·보고·진술한 문서)
AFTER_EVENT_KINDS = re.compile(r"분석|보고서|감정|진술|확인서|소견|조사")
MEDICAL_KINDS = re.compile(r"진단서|소견서|의무기록|진료기록")
MEDICAL_TERMS = re.compile(r"상해|부상|질병|질환|진단|치료|증상|건강|병명|장애|수술|통증|정신|심리|입원|외상")
# 계급(군). 법률 사실이 아니라 직급 명칭 목록이다.
RANKS = ("이병", "일병", "상병", "병장", "하사", "중사", "상사", "원사", "준위", "소위", "중위", "대위",
         "소령", "중령", "대령", "준장", "소장", "중장", "대장")
RANK_RE = re.compile("|".join(RANKS))
UNIT_RE = re.compile(r"제\s*(\d+)\s*(대대|중대|연대|여단|소대)")
NAME_FIELD_RE = re.compile(r"성\s*명\s*[:：]?\s*(?P<name>[가-힣][가-힣○△□＊*]{1,4})")
AFFILIATION_FIELD_RE = re.compile(r"소\s*속\s*[·ㆍ・]?\s*(?:계\s*급)?\s*[:：]?\s*(?P<value>[^\n]{2,60})")
SIGNATURE_OMITTED_RE = re.compile(r"(서명|날인|기명날인)\s*(생략|없음|미기재)")
LIMITATION_RE = re.compile(r"(들을\s*수\s*(는\s*)?없|듣지\s*못|보지\s*못|볼\s*수\s*(는\s*)?없|알\s*수\s*(는\s*)?없|"
                           r"기억(하지|나지)\s*(못|않)|확인하지\s*못)")
CERTAINTY_RE = re.compile(r"확실|분명|틀림없|단언|명백|(?:음|것)이\s*확정(?:됩|된다|되었|적)")
# 지각 범위 구조(TK-76): 같은 문장이 지각할 수 없었던 조건을 스스로 밝히면서 직접 지각을 주장하는 꼴.
# 장면 낱말이 아니라 '접근 부정·닫힌 상태·부재·의식 없음·다른 장소 같은 시각·소리만' 구조와 지각 동사 범주로 본다.
_PERC_RE = re.compile(r"(?:보았|봤|목격(?:하였|했|한)|읽었|들었|확인(?:하였|했)|직접\s*(?:본|들은|읽은))"
                      r"(?!\S{0,3}\s*(?:바|적|일)(?:는|은|가|이)?\s*없)")
# 평가 측 후속 L1a: '[인칭 대명사] (두) 눈으로'도 직접 지각 표지다
_DIRECT_RE = re.compile(r"직접|똑똑히|분명히|생생히|육안으로|두\s*눈으로|(?:제|내|저의|나의|본인의|이)\s*(?:두\s*)?눈으로|귀로")
_MEDIATED_RE = re.compile(r"전해\s*들|(?:전화|통화|화상|영상|녹음|녹화|문자|메시지|사진|화면|카메라|CCTV|cctv)"
                          r"(?:으로|로|를\s*통해|을\s*통해)|보고(?:를)?\s*받|통해\s*(?:들|보|알)")
# 부정 뒤 양보·연결 어미: 않/못 + (았·었·했·하였)? + 지만·으나·는데(도)·음에도, 또는 -고(서)·-은/한 채
_CONCESSIVE = r"(?:(?:았|었|했|하였)?(?:지만|으나|는데(?:도)?|음에도)|고(?:서)?|은\s*채|한\s*채)"
_ACCESS_NEG_RE = re.compile(r"(?:열|뜯|펼치|열어\s*보|뜯어\s*보|펼쳐\s*보|들여다보|살펴보|꺼내\s*보|개봉하|열람하)지(?:도|는)?\s*(?:않|못)"
                            + _CONCESSIVE)
# EV-1 R2: '열어 본·살펴본·개봉한 … 적(일)이 없' 경험 부정 꼴도 접근 부정이다
_ACCESS_EXP_NEG_RE = re.compile(r"(?:(?<![가-힣])연|열어\s*본|뜯어\s*본|뜯은|펼쳐\s*본|들여다\s*본|살펴\s*본|꺼내\s*본|개봉한|열람한)"
                                r"\s*(?:적|일)(?:이|은|도)?\s*(?:전혀\s*)?없(?:었)?(?:지만|으나|는데(?:도)?|음에도|고)")
_INSIDE_RE = re.compile(r"(?:^|[\s,])(?:그\s*)?(?:[가-힣]{1,8}의\s*)?(?:안|속|안쪽|내부)"
                        r"(?:에|의|에서|에\s*있던|에\s*든|에\s*놓인)?\s")
_CLOSED_RE = re.compile(r"(?:닫힌|잠긴|잠겨\s*있던|봉인된|밀봉된|덮인|가려진|불투명한?)\s*(?:[가-힣]+\s*){0,2}?(?:안|속|내부)(?:의|에|에서)")
# EV-1 R3: 닫힌 상태를 서술어·연결형으로 밝히거나('잠겨 있어') 안이 보이지 않았다고 한 뒤 그 안의 일을 눈으로 보았다는 꼴
_HIDDEN_INSIDE_RE = re.compile(r"(?:(?:닫혀|잠겨|봉인되어|밀봉되어|가려져|덮여)\s*있(?:어|어서|었고|었으며|었지만|었으나|었는데(?:도)?|는데(?:도)?)"
                               r"|(?:안|속|안쪽|내부)(?:이|가|은|는|도)?\s*(?:전혀\s*|조금도\s*)?(?:보이지|드러나지|들여다보이지)\s*(?:않|못))")
_INSIDE_REF_RE = re.compile(r"(?:그\s*)?(?:안|속|안쪽|내부)(?:에서|의|에\s*있던|에\s*든)\s")
_SEE_THROUGH_RE = re.compile(r"유리|(?<!불)투명한|틈(?:새)?\s*(?:로|으로|사이로)|창(?:문)?\s*너머")
_VISUAL_PERC_RE = re.compile(r"보았|봤|목격(?:하였|했|한)|읽었|직접\s*본")
_OPENED_RE = re.compile(r"열(?:어|고)|개봉(?:하여|하고|한\s*뒤)|뜯(?:어|고)|꺼내")
_NEVER_THERE_RE = re.compile(r"(?:간|가\s*본|와\s*본|방문한|들어간|들어가\s*본|참석한|출입한|발을\s*(?:들인|디딘|들여놓은))\s*(?:적|일)(?:은|이|도)?\s*(?:없|전혀\s*없)(?:었)?(?:지만|으나|는데(?:도)?|음에도)")
_INCAP_RE = re.compile(r"잠든|잠들어\s*있|잠자(?:던|고\s*있)|자고\s*있|의식을\s*잃|의식이\s*없|정신을\s*잃|기절|"
                       r"깨어나지\s*(?:못|않)|깨지\s*(?:못|않)|의식이\s*돌아오지\s*(?:못|않)|의식을\s*되찾지\s*(?:못|않)|정신을\s*차리지\s*(?:못|않)")
# EV-1 R5: 남의 말을 옮긴 것(…다고 들었다)은 직접 지각 주장이 아니다
_REPORTED_RE = re.compile(r"(?:다|라)고\s*(?:[가-힣]+\s*){0,2}?(?:들었|들은|전해)")
_FIRST_PERSON_RE = re.compile(r"저는|제가|저도|본인은|진술인은|증인은|나는|내가")
# 다른 주어(…가·…이·…은·…는). '…이 아니라'(서술격)와 '-이'로 끝나는 부사(깊이·같이 등)는 주어가 아니다.
_OTHER_SUBJECT_RE = re.compile(r"([가-힣]{2,})(?:가|는|은|이)\s(?!아니)")
# '-이' 부사 가운데 이 정규식(앞 두 글자 이상)에 걸리는 것만 낱말 전체로 비교한다(끝 글자 비교는 '남편이'를 부사로 오판).
_ADVERB_I = ("일찍", "곰곰", "틈틈", "깨끗", "번번", "나날", "다달")
_FORGET_RE = re.compile(r"기억(?:나지|하지)\s*(?:않|못)|알지\s*못")
_ELSEWHERE_RE = re.compile(r"(?:에|에서)\s*(?:[가-힣]+\s+){0,3}?(?:있었|머물렀|지냈)(?:으나|지만|는데)")
# EV-1 R6: 머무름을 연결형('머물러·있으면서')으로 밝히고 뒤에서 양보로 잇는 꼴. 지각 장소(…에서)가 머문 곳과 달라야 한다
_STAY_LINK_RE = re.compile(r"(?P<place>[가-힣]+)(?:에|에서)\s*(?:[가-힣]+\s+){0,2}?(?:머물러|머무르며|머물면서|있으면서|있었고|머물렀고|지내며)\s")
_LATER_CONCESSIVE_RE = re.compile(r"(?:지만|으나|는데도|음에도)")
_EVENT_PLACE_RE = re.compile(r"([가-힣]+)에서\s")
_SAME_TIME_RE = re.compile(r"(?:같은|그)\s*시각|동시에")
_HEARD_OBJECT_RE = re.compile(r"(?:대화|발언|말|내용)(?:을|를)")
_SOUND_ONLY_RE = re.compile(r"(?:(?:들은|들린|들었던)\s*(?:[가-힣]+\s*){0,2}?)?[가-힣]*(?:소리|음)"
                            r"(?:만으로|만\s*(?:듣고|들었(?:지만|으나|는데)|들은\s*채|접했|들렸|들려\s*왔|전달되|났))")
# EV-1 R7: 소리 뒤에 다가가거나 연 다음 눈으로 확인한 것은 모순이 아니다
_THEN_LOOKED_RE = re.compile(r"이후|그\s*뒤|다음에|들어가|다가가|가\s*보니|문을\s*열|내다보")
_VISUAL_CLAIM_RE = re.compile(r"(?:직접|분명히|똑똑히|육안으로|눈으로)\s*(?:[가-힣]+\s*)?(?:확인(?:하였|했)|보았|봤|읽었)")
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
_VISUAL_BLOCKED_RE = re.compile(
    r"(?:정전|암흑|칠흑|완전한?\s*어둠|조명이\s*(?:꺼져|전혀\s*없)|안대를\s*(?:쓰|착용하)|시야가\s*(?:완전히\s*)?(?:가려|차단))"
    r"[^.。\n]{0,40}?" + _CONCESSIVE
)
_VISUAL_FINE_DETAIL_RE = re.compile(r"(?:글자|문구|서명|필적|표정|눈빛|얼굴색|색상|글씨)")
_VISUAL_ONLY_RE = re.compile(
    r"(?:소리(?:가)?\s*(?:전혀\s*)?없|무음(?:의|으로)?|음성이\s*(?:녹음되지\s*않|없)|정지\s*사진만으로)"
    r"[^.。\n]{0,35}?(?:CCTV|cctv|영상|녹화|사진)"
)
_AUDITORY_CLAIM_RE = re.compile(r"(?:대화|발언|말|욕설|협박)\s*(?:내용)?(?:을|를)\s*(?:직접\s*)?(?:들었|청취)")
_POST_EVENT_ARRIVAL_RE = re.compile(
    r"(?:사건|사고|범행|폭행|충돌)\s*(?:발생|종료)?\s*(?:\d+\s*(?:분|시간|일)\s*)?(?:후|뒤)에\s*(?:비로소\s*)?(?:현장에\s*)?도착"
    r"[^.。\n]{0,30}?" + _CONCESSIVE
)


def perception_conflict(sentence: str) -> Optional[str]:
    """같은 문장 안의 지각 불가능 조건 + 직접 지각 주장(TK-76). 매개 경로(전화·영상·사진 등)를 밝히면 보지 않는다."""
    m = _VISUAL_ONLY_RE.search(sentence)
    if m and _AUDITORY_CLAIM_RE.search(sentence[m.end():]):
        return "VISUAL_ONLY_AUDITORY"
    if _MEDIATED_RE.search(sentence):
        return None
    m = _ACCESS_NEG_RE.search(sentence)
    if m:
        rest = sentence[m.end():]
        inside = _INSIDE_RE.search(rest)
        if inside and _PERC_RE.search(rest[inside.end():]):
            return "UNOPENED_INSIDE"
    m = _ACCESS_EXP_NEG_RE.search(sentence)
    if m:
        rest = sentence[m.end():]
        inside = _INSIDE_RE.search(rest)
        if inside and _PERC_RE.search(rest[inside.end():]):
            return "UNOPENED_INSIDE"
    m = _CLOSED_RE.search(sentence)
    if m and not _OPENED_RE.search(sentence):
        rest = sentence[m.end():]
        if _PERC_RE.search(rest) and _DIRECT_RE.search(rest):
            return "CLOSED_INSIDE"
    m = _HIDDEN_INSIDE_RE.search(sentence)
    if m and not _OPENED_RE.search(sentence) and not _SEE_THROUGH_RE.search(sentence):
        rest = sentence[m.end():]
        inside = _INSIDE_REF_RE.search(rest)
        if inside and _VISUAL_PERC_RE.search(rest[inside.end():]) and _DIRECT_RE.search(rest):
            return "CLOSED_INSIDE"
    m = _NEVER_THERE_RE.search(sentence)
    if m and _DIRECT_RE.search(sentence[m.end():]) and _PERC_RE.search(sentence[m.end():]):
        return "NEVER_PRESENT"
    m = _INCAP_RE.search(sentence)
    if m:
        before = sentence[:m.start()]
        others = [m2 for m2 in _OTHER_SUBJECT_RE.finditer(before)
                  if not (m2.group(0).rstrip().endswith("이") and m2.group(1) in _ADVERB_I)]
        own = bool(_FIRST_PERSON_RE.search(before)) or not others
        if own and not _FORGET_RE.search(sentence) and not _REPORTED_RE.search(sentence[m.end():]) \
                and _PERC_RE.search(sentence[m.end():]):
            return "INCAPACITATED"
    m = _ELSEWHERE_RE.search(sentence)
    if m:
        rest = sentence[m.end():]
        same = _SAME_TIME_RE.search(rest)
        if same and (_PERC_RE.search(rest[same.end():]) or _HEARD_OBJECT_RE.search(rest[same.end():])):
            return "ELSEWHERE_SAME_TIME"
    m = _STAY_LINK_RE.search(sentence)
    if m:
        rest = sentence[m.end():]
        same = _SAME_TIME_RE.search(rest)
        if same and _LATER_CONCESSIVE_RE.search(rest[:same.start()]):
            after = rest[same.end():]
            event = _EVENT_PLACE_RE.search(after)
            if event and event.group(1) != m.group("place") and _PERC_RE.search(after) and _DIRECT_RE.search(after):
                return "ELSEWHERE_SAME_TIME"
    m = _SOUND_ONLY_RE.search(sentence)
    if m:
        claim = _VISUAL_CLAIM_RE.search(sentence, m.end())
        if claim and not _THEN_LOOKED_RE.search(sentence[m.end():claim.start()]):
            return "SOUND_ONLY_VISUAL"
    m = _VISUAL_BLOCKED_RE.search(sentence)
    if m:
        rest = sentence[m.end():]
        if _VISUAL_FINE_DETAIL_RE.search(rest) and (_VISUAL_PERC_RE.search(rest) or _DIRECT_RE.search(rest)):
            return "VISUAL_BLOCKED_DETAIL"
    m = _POST_EVENT_ARRIVAL_RE.search(sentence)
    if m:
        rest = sentence[m.end():]
        if _DIRECT_RE.search(rest) and _PERC_RE.search(rest) and not _REPORTED_RE.search(rest):
            return "ARRIVED_AFTER_EVENT"
    return None
# 진술인의 위치: 가까이 있었다는 표현과 떨어져 있었다는 표현
PROXIMITY_RE = re.compile(r"같은\s*테이블|바로\s*옆|옆\s*자리|함께\s*앉|맞은\s*편|곁에")
DISTANCE_RE = re.compile(r"\d+\s*(?:미터|m|M)\s*(?:가량|정도|쯤)?\s*떨어진|다른\s*테이블|멀리\s*떨어")
# 진술인 명의 문서의 제목 줄(문단 전체가 제목). 증거 목록 속 "각 진술서"는 제목이 아니다.
STATEMENT_HEADING_RE = re.compile(r"(?:^|\n)\s*(?:진\s*술\s*서|사\s*실\s*확\s*인\s*서|확\s*인\s*서)\s*(?:\n|$)")
# 복사 문장 탐지 최소 길이 (24자 이상 문장 대상, 짧은 확인 문장 누락 방지)
COPY_MIN_CHARS = 24
COPY_SIMILARITY = 0.9

# 서증 형식 결함(EVI-FORM) 구조 기반 검출 정규식 (4대 축 및 정상 실무 보호)
# 서증 형식 결함(EVI-FORM) 구조 기반 검출 정규식 (4대 축 및 정상 실무 보호)
# 정상 실무 보호 1: 추후 제출/보완 예정(입증 계획) 및 기일 지참 서술문은 결함 제외
# 추후 제출 예고(E1): '추후·향후·다음 기일에 … 제출하겠다/낼 예정' 또는 '제출할 예정'
_FUTURE_SUBMISSION_RE = re.compile(r"(?:추후|향후|다음 ?기일에|나중에|보완하여)[^.\n]{0,30}?(?:제출하겠|내겠|제출할|낼 ?예정|제출 ?예정)|제출할 ?예정|제출하겠습니다")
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


# --- 날짜 --------------------------------------------------------------------------
def _k(value: date) -> str:
    return f"{value.year}. {value.month}. {value.day}."


def calendar_date(text: str) -> Tuple[Optional[date], Optional[str]]:
    """문자열의 첫 날짜를 읽는다. 반환 (날짜, 오류). 달력에 없는 날짜면 (None, "2026. 4. 31.")."""
    m = DATE_RE.search(text or "")
    if not m:
        return None, None
    y, mo, d = int(m.group("y")), int(m.group("m")), int(m.group("d"))
    try:
        return date(y, mo, d), None
    except ValueError:
        return None, m.group(0).strip()


def _all_dates(text: str) -> List[date]:
    out = []
    for m in DATE_RE.finditer(text or ""):
        try:
            out.append(date(int(m.group("y")), int(m.group("m")), int(m.group("d"))))
        except ValueError:
            continue
    return out


SIGNATURE_LINE_RE = re.compile(r"\(\s*인\s*\)|귀\s*중|대\s*리\s*인|서\s*명|날\s*인")


def document_date(doc: NormalizedDocument) -> Optional[date]:
    """서면의 작성일: 날짜만 있는 줄 가운데 바로 뒤(3줄 안)에 서명·귀중 줄이 오는 첫 날짜.

    증거설명서 뒤에 진술서 등이 붙어 있으면 뒤쪽 날짜는 첨부 문서의 작성일이므로 첫 서명 날짜를 쓴다.
    서명 줄이 바닥글(대리인 표시)에만 있는 서면은 같은 쪽 바닥글까지 본다.
    """
    blocks = [b for b in doc.body_blocks(include_running_heads=True) if b.block_type not in ("table", "table_line")]
    for index, block in enumerate(blocks):
        if block.block_type == "running_head" or not STANDALONE_DATE_RE.match(block.text or ""):
            continue
        following = [b for b in blocks[index + 1:index + 6] if b.page == block.page]
        prose = [b for b in following if b.block_type != "running_head"][:3]
        heads = [b for b in following if b.block_type == "running_head"]
        if any(SIGNATURE_LINE_RE.search(b.text or "") for b in prose) or (
                len(prose) == 0 and any(SIGNATURE_LINE_RE.search(b.text or "") for b in heads)):
            parsed, _ = calendar_date(block.text)
            if parsed:
                return parsed
    return None


# --- 호증 목록 ---------------------------------------------------------------------
def _cell(value: Any) -> str:
    text = ""
    for line in str(value or "").splitlines():
        line = line.strip()
        if line:
            text = (text + join_separator(text, line) + line) if text else line
    return " ".join(text.split())


def _row(values: Dict[str, Any], ref: Dict[str, Any], **extra: Any) -> Dict[str, Any]:
    branches = ref.get("branches") or []
    return {**values, "party": ref["party"], "number": ref["number"], "branches": branches,
            "branch": str(branches[0]) if len(branches) == 1 else None,
            "label": f"{ref['party']} 제{ref['number']}호증" + (f"의 {branches[0]}" if len(branches) == 1 else
                                                              f"의 {branches[0]} 내지 {branches[-1]}" if branches else ""),
            **extra}


def exhibit_rows(doc: NormalizedDocument) -> List[Dict[str, Any]]:
    """문서의 호증 목록을 증거마다 한 행으로 읽는다: {id, party, number, branches, name, date, author, purpose}.

    표는 머리글 칸(호증·서증명·작성일…)으로 찾는다. 한 칸에 여러 증거가 묶인 표기('갑 제2, 3호증',
    '갑 제5호증의 1 내지 3')는 호증 문법(exhibits.py)으로 풀어 증거마다 행을 만든다(v5 3-1).
    """
    rows: List[Dict[str, Any]] = []
    for table in doc.structure.get("tables") or []:
        cells = table.get("cells") or []
        if len(cells) < 2:
            continue
        header = [_cell(h) for h in cells[0]]
        columns = {}
        for key, names in HEADER_KEYS.items():
            for index, title in enumerate(header):
                if any(name in title.replace(" ", "") for name in names) and index not in columns.values():
                    columns[key] = index
                    break
        body = cells[1:]
        if "id" not in columns or len(columns) < 3:
            # 표 제목·머리글이 표준과 달라도(양형자료 제출서 등) 열 내용으로 증거표를 알아본다(v5 3-3)
            columns, body = _columns_by_content(cells), cells
            if not columns:
                continue
        for row in body:
            values = {key: _cell(row[index]) if index < len(row) else "" for key, index in columns.items()}
            for ref in parse_exhibits(values.get("id", "")):
                rows.append(_row(values, ref, table_ref=table.get("table_ref"), page=table.get("page"), from_lines=False, in_section=True))
    return rows or _exhibit_lines(doc)


def _columns_by_content(cells: List[List[Any]]) -> Dict[str, int]:
    """머리글 없이 열 내용으로 증거표 열을 정한다. 호증 참조가 칸 첫머리에 오는 행이 60% 이상인 열을 번호 열로,
    날짜가 가장 많은 열을 작성일 열로, 번호 열 뒤 첫 글 열을 서증명, 마지막 글 열을 입증취지로 본다."""
    rows = [[_cell(c) for c in row] for row in cells if any(str(c or "").strip() for c in row)]
    if len(rows) < 2:
        return {}
    width = max(len(r) for r in rows)

    def share(index, test):
        values = [r[index] for r in rows if index < len(r) and r[index]]
        return (sum(1 for v in values if test(v)) / len(rows)) if values else 0.0

    def is_ref(value):
        refs = parse_exhibits(value)
        return bool(refs) and refs[0]["span"][0] == 0

    id_col = max(range(width), key=lambda i: share(i, is_ref))
    if share(id_col, is_ref) < MIN_ID_SHARE:
        return {}
    columns = {"id": id_col}
    dates = [(share(i, lambda v: bool(DATE_RE.search(v))), i) for i in range(width) if i != id_col]
    if dates and max(dates)[0] >= 0.5:
        columns["date"] = max(dates)[1]
    text_cols = [i for i in range(width) if i not in columns.values()
                 and share(i, lambda v: bool(re.search(r"[가-힣]{2,}", v))) >= 0.5]
    if not text_cols:
        return {}
    columns["name"] = text_cols[0]
    if len(text_cols) >= 2:
        columns["purpose"] = text_cols[-1]
    if len(text_cols) >= 3:
        columns["author"] = text_cols[1]
    amount = [i for i in range(width) if i not in columns.values() and share(i, lambda v: bool(re.search(r"\d[\d,]{3,}\s*원", v))) >= 0.5]
    if amount:
        columns["amount"] = amount[0]
    return columns


# 목록 줄이 아닌 것: 날짜만 있는 줄, 서명·첨부·당사자 줄, 번호 머리말로 시작하는 새 항목
_NOT_CONTINUATION_RE = re.compile(r"^\s*(?:(?:19|20)\d{2}\s*\.|첨\s*부|위\s|원\s*고|피\s*고|대\s*리\s*인|귀\s*중|"
                                  r"\d{1,2}\s*[.)]|[가-하]\s*[.)]|[①-⑳]|[■□▶-]|입\s*증\s*방\s*법|증\s*거\s*목\s*록)")

# 증거 목록 섹션 시작 헤더 (앞의 번호·기호 허용, 제목 뒤 괄호·쌍점 부연 허용, TK-64·TK-66 ReDoS 방지)
_EXHIBIT_SECTION_HEAD_RE = re.compile(
    r"^\s*(?:(?:(?:\d{1,2}|[가-하])\s*[.)]|\(\s*(?:\d{1,2}|[가-하])\s*\)|[①-⑳]|\[(?:\s*(?:\d{1,2}|[가-하]))?\s*\]?)\s*){0,3}"
    r"(?:입\s*증\s*방\s*법|첨\s*부\s*서\s*류|증\s*거\s*목\s*록|소\s*명\s*방\s*법)"
    r"(?:\s*(?:및|·|,)\s*(?:입\s*증\s*방\s*법|첨\s*부\s*서\s*류|증\s*거\s*목\s*록|소\s*명\s*방\s*법))?"
    r"(?:\s*\])?"
    r"(?:\s*\([^\)]*\))*"
    r"(?:\s*[:：\-–—]\s*.*)?\s*$"
)

# 본문 서술 문맥의 단순 인용·참조 표기 (예: '중 발췌하여', '참조바람', '보더라도' 등)
_EXHIBIT_REF_SENTENCE_RE = re.compile(
    r"(?:중\s*발췌(?:하여|한|해|하더라도)?|참조(?:\b|(?=[,.\s]))|\(참조\)|앞서\s*제출한|에서\s*확인되는|에\s*비추어)"
)


def _exhibit_lines(doc: NormalizedDocument) -> List[Dict[str, Any]]:
    """표가 없을 때: 문단 첫머리가 호증 번호인 목록(입증방법·증거설명 목록)을 행으로 읽는다.

    - 입증방법/첨부서류 구역(Section) 안의 항목은 제목에 '일부 발췌', '발췌본'이 있더라도
      정식 증거 목록으로 인정한다(FP-01 정밀화).
    - 본문 서술 구역에서 문장 중간에 참조되는 호증('중 발췌하여', '참조' 등)만 목록 정의에서 제외한다.
    """
    rows: List[Dict[str, Any]] = []
    reading = build_reading_text(doc)
    previous_was_item = False
    in_exhibit_section = False

    for paragraph_index, paragraph in enumerate(reading.text.split("\n")):
        stripped = paragraph.strip()
        if not stripped:
            continue

        # 입증방법 / 첨부서류 / 증거목록 섹션 진입 감지 (번호 붙은 제목 및 괄호·쌍점 부연 포함, TK-64)
        if _EXHIBIT_SECTION_HEAD_RE.search(stripped):
            in_exhibit_section = True
            previous_was_item = False
            continue

        # 앞머리의 번호/불릿(예: '1. ', '5. ', '- ', '가. ')을 정규화하여 호증 시작 판별
        bullet_m = re.match(r"^(\d{1,2}\s*[.)]|[-*•·]\s*|[가-하]\s*[.)]|[①-⑳]\s*)", stripped)
        cand_text = stripped[bullet_m.end():].strip() if bullet_m else stripped
        cand_refs = parse_exhibits(cand_text[:24]) if cand_text else []
        is_leading_exhibit = bool(cand_refs and cand_refs[0]["span"][0] == 0)

        raw_items = split_items(cand_text) if is_leading_exhibit else []
        items = []
        for ref, rest in raw_items:
            rest_s = rest.strip()
            if (
                not re.match(r"^의\s*\d+", rest_s)
                and re.match(r"^(?:[이가은는을를에와과도만]|에서|으로|부터|까지|보다)(?:\s|$)", rest_s)
                and (
                    _EXHIBIT_REF_SENTENCE_RE.search(rest_s)
                    or re.search(r"(?:나열되어|기재되어|제출되어|있으며|한다|하였다|였다|된다|되었다)[.,]?\s*$", rest_s)
                    or re.search(r"(?:나열되어|기재되어|제출되어)", rest_s)
                )
            ):
                continue
            # 입증방법 구역 안이면 제목에 '발췌'가 있어도 정식 목록으로 수용
            if in_exhibit_section:
                items.append((ref, rest))
            else:
                # 본문 서술 영역에서는 서술형 참조 표현이 있으면 목록 정의에서 제외
                if _EXHIBIT_REF_SENTENCE_RE.search(rest) or _EXHIBIT_REF_SENTENCE_RE.search(stripped):
                    continue
                # 날짜가 있거나 번호형 목록 구조(예: '1. 갑 제5호증')이면 본문 영역이라도 수용
                if DATE_RE.search(rest) or re.match(r"^\d+[\.\)]", stripped):
                    items.append((ref, rest))
                else:
                    # 명백한 서술 문장이 이어지는 경우 본문 참조로 간주
                    if len(rest) > 20 and any(v in rest for v in ("하였다", "바와 같이", "살피건대", "주장한다")):
                        continue
                    items.append((ref, rest))

        if not items:
            if (previous_was_item and rows and stripped and len(stripped) <= 40 and not DATE_RE.search(stripped)
                    and not _NOT_CONTINUATION_RE.match(stripped) and not parse_exhibits(stripped)):
                group = rows[-1].get("line_group")
                for row in rows:
                    if row.get("line_group") == group and not row.get("date"):
                        row["name"] = (row["name"] + join_separator(row["name"], stripped) + stripped).strip()
                continue
            previous_was_item = False
            continue
        previous_was_item = True
        for index, (ref, rest) in enumerate(items):
            found = DATE_RE.search(rest)
            name = rest[:found.start()].strip() if found else rest
            tail = rest[found.end():].strip() if found else ""
            rows.append(_row({"id": ref["label"], "name": name, "date": found.group(0) if found else "",
                              "author": tail, "purpose": tail}, ref, table_ref=None, page=None, from_lines=True,
                             in_section=in_exhibit_section,
                             line_group=(paragraph_index, ref["span"])))
    return rows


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


def check_exhibits(doc: NormalizedDocument) -> List[Finding]:
    rows = exhibit_rows(doc)
    if not rows:
        return []
    out: List[Finding] = []
    filed = document_date(doc)
    for row in rows:
        parsed, invalid = calendar_date(row.get("date", ""))
        where = f"{row['label']} {row.get('name', '')}".strip()
        if invalid:
            out.append(_finding(doc, FindingType.EVIDENCE_DATE_INVALID, EvidenceGrade.A, Severity.HIGH,
                                f"증거 작성일이 달력에 없는 날짜다: {where} 작성일 {invalid}",
                                "달력에 없는 날짜이므로 그 날짜로는 문서가 작성될 수 없다. 오기인지 원본을 확인해야 한다.",
                                f"{where} | {row.get('date')}", page=row.get("page"),
                                rule_id="EVI.EVIDENCE_DATE_INVALID",
                                features={"exhibit": row["label"], "written_date": invalid}))
            continue
        if parsed is None:
            continue
        if filed and parsed > filed:
            out.append(_finding(doc, FindingType.EVIDENCE_TIMELINE_INVERSION, EvidenceGrade.A, Severity.HIGH,
                                f"증거 작성일이 이 서면의 작성일보다 뒤다: {where} 작성일 {_k(parsed)} "
                                f"(서면 작성일 {_k(filed)})",
                                "서면을 작성·제출한 시점에는 존재할 수 없는 문서를 증거로 적었다.",
                                f"{where} | {row.get('date')}", page=row.get("page"),
                                rule_id="EVI.EVIDENCE_TIMELINE_INVERSION.AFTER_FILING",
                                features={"exhibit": row["label"], "written": parsed.isoformat(),
                                          "filed": filed.isoformat()}))
            continue
        described = f"{row.get('name', '')} {row.get('purpose', '')}"
        # 사건을 기록·증명하는 서증(분석·보고·진술·확인·의료·조서 등)은 그 사건보다 먼저 작성될 수 없다(G5).
        # 사건일은 입증취지·서증명의 날짜, 없으면 본문의 사고·사건 날짜를 쓴다.
        if EVENT_RECORD_KINDS.search(row.get("name", "")):
            later = [d for d in _all_dates(described) if d > parsed]
            if not later and EVENT_WORDS.search(described):
                later = [d for d in incident_dates(doc) if d > parsed]
            if later:
                event = max(later) if _all_dates(described) else min(later)
                out.append(_finding(doc, FindingType.EVIDENCE_TIMELINE_INVERSION, EvidenceGrade.B, Severity.HIGH,
                                    f"사건을 기록·증명하는 서증의 작성일이 그 사건보다 앞선다: {where} 작성일 "
                                    f"{_k(parsed)}, 대상 {_k(event)}",
                                    "입증하려는 사건이 일어나기 전에 그 사건을 기록·증명한 문서가 작성되었다고 적혀 있다.",
                                    f"{where} | {row.get('date')} | {row.get('purpose')}", page=row.get("page"),
                                    rule_id="EVI.EVIDENCE_TIMELINE_INVERSION.BEFORE_EVENT",
                                    features={"exhibit": row["label"], "written": parsed.isoformat(),
                                              "event": event.isoformat()}))
        if MEDICAL_KINDS.search(row.get("name", "")) and row.get("purpose") and not MEDICAL_TERMS.search(row["purpose"]):
            out.append(_finding(doc, FindingType.EVIDENCE_PURPOSE_MISMATCH, EvidenceGrade.C, Severity.MEDIUM,
                                f"입증취지가 서증 성격 범위를 벗어날 수 있다: {where} → '{row['purpose']}'",
                                "의료 문서로 의료와 무관한 사실을 입증하려 한다. 증명력은 법원이 판단하므로 사람이 확인한다.",
                                f"{where} | {row.get('purpose')}", page=row.get("page"),
                                status=VerificationStatus.SUSPICIOUS,
                                rule_id="EVI.EVIDENCE_PURPOSE_MISMATCH",
                                features={"exhibit": row["label"], "human_review": True}))
    out.extend(_numbering(doc, rows))
    out.extend(_attached_originals(doc, rows))
    out.extend(_attached_amounts(doc, rows))
    out.extend(check_evidence_overreach(doc, rows))
    return out


# --- TK-91 증거 과장 (EVI-OVR) 구조적 탐지 --------------------------------------------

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

# B-1 2. 4대 주장 술어 닫힌 범주 사전 (S1: '의사' 단독 삭제, '과실·불법행위' 법률 평가 삭제, 계약성립 술어 추가)
CLAIM_PREDICATE_CATEGORIES: Dict[str, Tuple[str, ...]] = {
    "전칭_전기간": (
        "항상", "매번", "모든", "계속", "내내", "줄곧", "일체", "전기간", "계속하여",
        "전 공정", "전 구간", "계속적으로", "상시", "항시",
    ),
    "내심의상태": (
        "고의", "고의적", "고의로", "악의", "인식", "공모", "통모", "기망", "편취",
    ),
    "완료_확정": (
        "완납", "완료", "변제", "이행완료", "지급완료", "정산완료", "시공완료", "준공", "완성",
        "확정", "확정되었", "확정적으로", "완공", "이행되었", "실제 지급", "실제 지출", "실제 시공",
        "송금완료", "이체완료", "계좌이체", "등기완료", "경료되었", "발령되었", "처분완료", "인허가완료",
    ),
    "상대방의사표시": (
        "승낙", "승인", "동의", "합의", "수락",
        "계약체결", "약정성립", "체결되었", "성립되었", "해지합의", "합의해지",
        "양해", "의사표시", "인정하였", "자백하였",
    ),
}

# S1: 내심의 의사 구조 정규식 (단독 '의사'가 아닌 주관적 의도 표현만 포착)
INTENT_STATE_RE = re.compile(
    r"(?:려는|할|ㄹ)\s*의사(?:로|를\s*가지고|가\s*있었)|"
    r"(?:가해|가해자|가해\s*행위|가해\s*사실|가한\s*사실)|"
    # 평가 측 OVR 잔여 O4: 'X임을/X음을/X라는 사실을 (이미·처음부터) 알고 있었다·알았다·알면서' — 상대방의 앎(인식) 단정
    r"(?<![가-힣])(?:[가-힣]{1,15}?(?:임|음)|사실|점|것)을\s*(?:[가-힣]{1,5}\s+)?(?:알(?:고\s*있|았)(?!었?(?:는지|는가|던가|던지|다면|더라도|으면|을지))|알면서|알고서)"
)

# 평가 측 OVR 잔여 O5: 전칭 부정('단 한 번도·한 차례도·전혀 … 한 적이/일이/바가 없다')은 전 기간 단정이다
UNIVERSAL_NEGATION_RE = re.compile(
    r"(?:(?:단\s*)?한\s*(?:번|차례)도|전혀|결코)\s*[^.!?]{0,30}?(?:적|일|바|사실)(?:이|가|은|는|도)?\s*없"
)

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

# 평가 측 보완 F2: 일반 동사 '받다'는 목적어가 금전(…금·…대금·…비·채무·돈·N원)일 때만 완료 술어로 센다
# (금전이 아닌 목적어의 '받다'는 변제·완료 단정이 아니다)


def _completion_structure_found(text: str) -> bool:
    for m in COMPLETION_PREDICATE_RE.finditer(text):
        tok = m.group(0)
        if not (tok.startswith("받았") or tok == "받은"):
            return True
        before = text[: m.start()].rstrip()
        m_obj = re.search(r"(?P<obj>[가-힣\d,]+?)(?:을|를)?\s*(?:(?:모두|전부|전액|이미|다)\s*)*$", before)
        obj = m_obj.group("obj") if m_obj else ""
        if re.search(r"(?:\d[\d,]*\s*원|돈|[가-힣]{0,8}(?:대금|금|비|채무)|차임|원리금)$", obj):
            return True
    return False


# V1, X1, BB1: 수량 전칭 정규식 (금전·채무·완료 대상 N과 전칭의 양방향 어순 결합 및 조사 허용)
# N: …대금|…금|…비|…채무|차임|원리금|공사|용역|업무
_AMOUNT_NOUN_PAT = r"(?:[가-힣]{0,10}(?:대금|금|비|채무)|차임|원리금|공사|용역|업무)"

TOTAL_AMOUNT_MODIFIER_RE = re.compile(
    rf"(?:(?<![가-힣])(?:전액|전부|모두|일체)(?:[을를이가은는의]|으로|로)?(?:의|\s+)(?P<noun1>{_AMOUNT_NOUN_PAT})(?![가-힣]))|"
    rf"(?:(?<![가-힣])(?P<noun2>{_AMOUNT_NOUN_PAT})(?:[을를이가의]|에\s*대한)?\s*(?:전액|전부|모두|일체)(?:[을를이가은는의]|으로|로)?(?![가-힣]))|"
    rf"(?:(?<![가-힣])(?:모든|일체(?:의)?)\s*(?P<noun3>{_AMOUNT_NOUN_PAT})(?:[을를이가은는의]|으로|로)?(?![가-힣]))"
)

# BB1: 특정 금액 명사 판정 보조 함수
_SPECIFIC_AMOUNT_NOUN_SUFFIX_RE = re.compile(r"(?:[가-힣]{0,8}(?:대금|금|비)|차임|원리금)$")
_PARTY_NAME_PAT = r"(?:원고|피고|신청인|피신청인|채권자|채무자|상대방)"


def _is_specific_amount_debt(noun: str, pre_text: str, full_match: str) -> bool:
    """N이 (가) '특정 채무의 금액 범위'인지, (나) '채무 전체'인지 판정한다 (BB1)."""
    n = noun.strip()
    # 1. '모든', '일체의'가 명사 앞에 오면 무조건 (나)
    if re.search(r"(?:모든|일체(?:의)?)\s*$", pre_text) or full_match.startswith(("모든", "일체의", "일체 ")):
        return False

    # 2. 맨 '채무'인 경우 (접두 금액 명사 없음)
    if n == "채무":
        m_spec = re.search(rf"([가-힣]{{1,8}}(?:대금|금|비)|차임|원리금)(?:의|\s+)?$", pre_text)
        if m_spec:
            spec_word = m_spec.group(1)
            if not re.search(rf"{_PARTY_NAME_PAT}(?:에\s*대한)?$", spec_word):
                return True
        return False

    # 3. 접미사가 '채무'인 복합어: 예) '공사대금채무', '대여금채무'
    if n.endswith("채무"):
        prefix = n[:-2]
        if _SPECIFIC_AMOUNT_NOUN_SUFFIX_RE.search(prefix):
            return True
        return False

    # 4. 특정 금액 명사: …대금|…금|…비|차임|원리금
    if _SPECIFIC_AMOUNT_NOUN_SUFFIX_RE.search(n):
        return True

    return False

# V1: 명사 수식 및 타 행동 서술어 패턴 (서술어 자리 판별용)
_NOUN_FOLLOWERS_PAT = r"(?:판결|선고|결정|명령|여부|취지|서면|문서|의사|존부|청구|소송)"
_OTHER_ACTION_VERBS_PAT = (
    r"(?:최고|촉구|요청|요구|청구|구하|묻|물었|질의|문의|통지|통보|발송|보내|주장|항변|진술|다투)"
    r"(?:하|했|하였|한|합|당|았|었|는|은|을|ㄹ|고|며|음|다|지)?"
)

# S1, V1: 술어 낱말 경계 및 서술어 자리 매칭 함수
def _match_predicate_word(pw: str, text: str, cat: Optional[str] = None) -> bool:
    """낱말 경계로 술어를 매칭한다.
    
    V1: CLAIM_PREDICATE_CATEGORIES의 낱말은 결론 절의 서술어 자리(마지막 서술)에서만 센다.
    '변제를 최고하였다', '확정판결', '승인 여부를 묻는' 등 명사구 언급은 세지 않는다.
    """
    if cat in ("전칭_전기간", "내심의상태"):
        # 전칭·내심 낱말은 부사(…로)나 동사 연결(…하여)로 쓰여도 단정이다. 뒤에 명사 수식(_NOUN_FOLLOWERS_PAT)이 오는 일치만 뺀다(평가 측 보완 F1)
        pat = rf"(?:^|[\s,.\(]|[은는이가을를의로에와과도])(?P<word>{re.escape(pw)})(?=[\s,.\)]|[은는이가을를의로에와과도]|하|적|$)"
        return any(not re.match(rf"^\s*{_NOUN_FOLLOWERS_PAT}", text[m.end("word"):]) for m in re.finditer(pat, text))

    # 평가 측 보완 F3: 합성 술어 명사('계약체결'·'약정성립')는 앞에 종류 명사가 붙어도 같은 술어다
    left = r"(?:^|[\s,.\(]|[은는이가을를의로에와과도]|[가-힣])" if (cat == "상대방의사표시" and len(pw) >= 4 and not pw.endswith("었")) else r"(?:^|[\s,.\(]|[은는이가을를의로에와과도])"
    matches = list(re.finditer(rf"{left}(?P<word>{re.escape(pw)})", text))
    if not matches:
        return False

    for m in matches:
        end_w = m.end("word")
        tail = text[end_w:]

        # 1. 명사 수식/결합 배제 (확정판결, 승인 여부 등)
        if re.match(rf"^\s*{_NOUN_FOLLOWERS_PAT}", tail):
            continue

        # '사실/점/술어가 입증/증명/확인/인정된다' 구조 (승낙 사실이 명백히 증명됩니다, 계약체결이 확인됩니다 등)
        if re.match(r"^\s*(?:사실|점)?(?:이|가|은|는|을|를|로)?\s*(?:[가-힣]{0,6}\s+)?(?:입증|인정|증명|확인|소명|밝)", tail):
            return True

        # 2. 목적격/관형격/부사격 조사 결합 후 다른 행동 동사가 오는 경우 배제 (변제를 최고하였다 등)
        if re.match(rf"^(?:[을를의]|에\s*(?:대해|대하여|대한)|(?:을|를)?\s*위해)\s*(?:[가-힣]{{1,8}}\s+)*?{_OTHER_ACTION_VERBS_PAT}", tail):
            continue

        # 3. 서술어 위치 매칭: 용언 활용 접미/어미 결합 또는 자체 활용형
        if re.match(r"^(?:(?:하|되|이|받)(?:시|였|었|았|했|한|된|다|는|은|을|ㄹ|고|며|면|음|기|지|시|합|겠|여|어|아)|(?:였|었|았|했|한|된|다|는|고|며|면|음|기|어|아|지|니|합))", tail):
            return True
        if pw in ("체결되었", "성립되었", "확정되었", "확정적으로"):
            return True

        # 복합 서술어 (변제 완료, 정산 완료 등): 뒤에 완료/정산/지급 등의 동사가 이어지는 경우
        if re.match(r"^\s*(?:완료|정산|지급|이행|상환)(?:(?:하|되|이|받)?(?:였|었|았|했|한|된|다|고|며|면)|[가-힣]*?한바)", tail):
            return True

        # 분리형 용언 접미 (승낙을 하였음이, 동의를 한 사실 등)
        if re.match(r"^\s*[을를]\s*(?:하|되|받)(?:시|였|었|았|했|한|된|다|는|은|을|ㄹ|고|며|면|음|기|지|시|합)", tail):
            return True

        # 주격 조사 + 완료 동사 연쇄 (시공완료가 모두 마쳐진바, 변제가 이루어진바 등)
        if re.match(r"^\s*[이가은는]\s*(?:모두|전부|이미|다)?\s*(?:마쳐|끝마쳐|끝내|완료|이루어|이루|끝나|이행|종료)(?:지|졌|진|었|았|했|한|된|다|는|은|고|며|면|음|기)", tail):
            return True

        # 평가 측 후속 O6: 명사형 의사표시의 존재 단정('피고의 동의가 있었다') — 의문·가정 어미는 제외
        if cat == "상대방의사표시" and re.match(r"^\s*[이가]\s*(?:있었|있다|있음|있는|있은|존재하였|존재했)(?!는지|는가|다면|더라도|으면|을지)", tail):
            return True

        # 4. 절 종결 위치 명사 종결
        if re.match(r"^\s*(?:[.!?,\)]|$)", tail):
            return True

    return False

# B-1 3. 능력 매트릭스 (7대 범주 × 4대 술어 범주, 조건 2: 칸마다 덮음/못 덮음 상수화)
EVIDENCE_CAPABILITY_MATRIX: Dict[str, Dict[str, bool]] = {
    "일방통지": {
        "전칭_전기간": False,
        "내심의상태": False,
        "완료_확정": False,
        "상대방의사표시": False,
    },
    "견적계획": {
        "전칭_전기간": False,
        "내심의상태": False,
        "완료_확정": False,
        "상대방의사표시": False,
    },
    "명의식별": {
        "전칭_전기간": False,
        "내심의상태": False,
        "완료_확정": False,
        "상대방의사표시": False,
    },
    "진단상태": {
        "전칭_전기간": False,
        "내심의상태": False,
        "완료_확정": False,
        "상대방의사표시": False,
    },
    "영상사진": {
        "전칭_전기간": False,
        "내심의상태": False,
        "완료_확정": False,
        "상대방의사표시": False,
    },
    "영수입금": {
        "전칭_전기간": False,  # 전액·모든 채무 등 전칭은 단독으로 못 덮음
        "내심의상태": False,
        "완료_확정": True,   # 그 금액 한도에서 변제·완료는 덮음
        "상대방의사표시": False,
    },
    "진술확인": {
        "전칭_전기간": False,
        "내심의상태": False,
        "완료_확정": False,
        "상대방의사표시": False,
    },
    "내부품의": {
        "전칭_전기간": False,
        "내심의상태": False,
        "완료_확정": False,
        "상대방의사표시": False,
    },
}

# B-1 S4: 직접 증명 구조 정규식 (표면형 5종: (으)로, 에 의하여/해/하면/한, 을/를 통해/통하여, 에 비추어, (으)로써)
_DIRECT_PROOF_STRUCTURE_RE = re.compile(
    r"(?:"
    r"(?:갑|을|소갑|소을|제)\s*(?:제\s*)?\d+호증[^\n.]{0,35}?"
    r"(?:(?:으로|로|으로써|로써)|에\s*의(?:하여|해|하면|한)|을\s*통(?:해|하여)|를\s*통(?:해|하여)|에\s*비추어|에\s*따라)[^\n.]{0,30}?"
    r"(?:입증|증명|확인|밝혀|드러나|인정|완납|변제|정산|완료|마쳤|끝마쳤)"
    r"|"
    r"(?:완납|변제|정산|결제|지급|완료|준공|인도|완성|동의|승낙|합의|승인|고의|악의|인식|공모|통모|직접\s*(?:확인|입증|증명))[^\n.]{0,20}?\((?:갑|을|소갑|소을|제)\s*(?:제\s*)?\d+호증\)"
    r"|"
    r"\((?:갑|을|소갑|소을|제)\s*(?:제\s*)?\d+호증\)[^\n.]{0,25}?"
    r"(?:에\s*따라|으로|로|으로써|로써|에\s*의(?:하여|해|하면|한)|을\s*통(?:해|하여)|를\s*통(?:해|하여)|에\s*비추어)?[^\n.]{0,30}?"
    r"(?:완납|변제|정산|결제|지급|완료|준공|인도|완성|동의|승낙|합의|승인|고의|악의|인식|공모|통모|입증|증명|확인|인정)"
    r")"
)

# B-1 5, X3, V2: 제외 가드 (부정된 술어, 상대방 주장, 가정·조건, 의문)
_NEGATED_PREDICATE_RE = re.compile(
    r"(?:볼\s*수\s*없|할\s*수\s*없|아니다|아닙니다|아니며|아니고|않았다|않았음|않는다|배제할\s*수\s*없|단정할\s*수\s*없|"
    r"(?:보|인정하|단정하|판단하)기\s*(?:어렵|힘들|곤란)|"
    r"(?:인정하|증명하)기에\s*부족|부족하다고\s*보)"
)

# X3, V3: 상대방 주장 술어 정규식 (종결형 및 활용형 어미 제한 없이 허용)
_OPPONENT_CLAIM_VERBS_PAT = (
    r"(?:(?:주장|진술|항변|번복)(?:하|합|했|하였|한)|"
    r"다(?:투|툽|퉜|퉈))"
)

def _get_opponent_party_pattern(author_party: Optional[str]) -> str:
    """서면 작성 당사자에 대응하는 상대 당사자 정규식 패턴을 반환한다 (X3)."""
    if author_party in ("원고", "신청인", "채권자"):
        return r"(?:피고|상대방|피신청인|채무자)"
    elif author_party in ("피고", "피신청인", "채무자"):
        return r"(?:원고|상대방|신청인|채권자)"
    else:
        return r"(?:피고|상대방|피신청인)"

def _is_opponent_claim(text: str, author_party: Optional[str] = None) -> bool:
    """상대방의 주장·진술·항변·번복·다툼인지 검사한다 (X3, V3).

    1) 작성 당사자의 상대 당사자가 주어이고 뒤에 주장·다툼 술어가 오는 경우 (30자 창 제한 없이 문장/절 끝까지)
    2) 인용절 뒤 반박 표지 ('...라고 주장하나/다투지만' 등)
    단, 작성자 본인이 주어인 진술('원고는 ... 진술합니다')은 제외하지 않는다.
    """
    cleaned = text.strip()
    my_pat = (
        r"(?:원고|신청인|채권자)"
        if author_party in ("원고", "신청인", "채권자")
        else r"(?:피고|피신청인|채무자)"
        if author_party in ("피고", "피신청인", "채무자")
        else None
    )
    # 문장의 주어가 작성자 본인인 경우 상대방 주장 아님 (V3)
    if my_pat and re.search(rf"^{my_pat}(?:는|은|가|이|측은)\b", cleaned):
        return False

    opp_pat = _get_opponent_party_pattern(author_party)
    if re.search(rf"{opp_pat}(?:는|은|가|이|측은)\s+.*{_OPPONENT_CLAIM_VERBS_PAT}", cleaned):
        return True

    # 반박 연결어미(-나, -지만, -는데, -으나, -며)가 붙은 인용절
    if re.search(r"(?:라고|다고|라며|다며)\s*(?:(?:주장|진술|항변|번복)(?:하|합|했|하였)?(?:나|지만|는데|으나|며)|다투(?:나|지만|는데|었으나|며))", cleaned):
        return True

    # 상대방이 언급된 문맥에서의 인용 종결
    if opp_pat and re.search(opp_pat, cleaned):
        if re.search(rf"(?:라고|다고|라며|다며)\s*{_OPPONENT_CLAIM_VERBS_PAT}", cleaned):
            return True

    return False

# V4: 가정·조건 표지 ('-었/였/았다면', '라면', '할 경우', '인 경우', '하더라도', '설령' 확장)
_CONDITIONAL_RE = re.compile(
    r"(?:(?:[었였았]?다면|라면|할\s*경우|인\s*경우|하더라도|더라도)(?:는|,|\s|$)|"
    r"설령)"
)
_QUESTION_RE = re.compile(r"(?:인가|인지\s*여부|일까)(?:\?|\.|\s|$)")

# S7, X3: 절 단위 제외 가드 검사
def _is_scope_excluded(clause_text: str, author_party: Optional[str] = None) -> bool:
    """술어가 위치한 절 단위로 부정, 상대방 주장, 가정·조건, 의문 가드를 검사한다 (S7, X3)."""
    if _NEGATED_PREDICATE_RE.search(clause_text):
        return True
    if _is_opponent_claim(clause_text, author_party):
        return True
    if _CONDITIONAL_RE.search(clause_text):
        return True
    if _QUESTION_RE.search(clause_text):
        return True
    return False

# R6: 형성권(해제, 해지, 취소, 상계, 철회) 행사 통지 및 효력 발생 정상 변론 판별식
_FORMATION_RIGHT_PAT = r"(?:해제|해지|취소|상계|철회)"
_FORMATION_NOTICE_PAT = r"(?:의사표시|통지|도달|최고|통고|발송|송부)"
_FORMATION_EFFECT_PAT = r"(?:해제(?:되었|되|하였|함|다)|해지(?:되었|되|하였|함|다)|취소(?:되었|되|하였|함|다)|상계(?:되었|되|하였|함|다)|철회(?:되었|되|하였|함|다)|소멸(?:되었|되|하였|함|다))"

def _is_formation_right_exercise(text: str) -> bool:
    """형성권(해제, 해지, 취소, 상계, 철회) 행사 통지 및 효력 발생 정상 변론인지 검사한다 (R6)."""
    # 상대방의 동의/승낙/합의 단정이 있는 경우는 형성권 행사가 아닌 합의 단정이므로 제외하지 않음
    if re.search(r"(?:동의|승낙|합의|수락)(?:하였|한|되었|된|함|다)", text):
        return False
    has_right = bool(re.search(_FORMATION_RIGHT_PAT, text))
    has_notice = bool(re.search(_FORMATION_NOTICE_PAT, text))
    has_effect = bool(re.search(_FORMATION_EFFECT_PAT, text))
    return has_right and (has_notice or has_effect)

# R7: 상대방 주장 탄핵·배척 문맥 판별식 (C3 대조군 보존)
_DISMISSAL_VERBS_PAT = r"(?:사실이\s*(?:아니|아닙)|사실과\s*다[른릅]|이유\s*(?:없|없습|없는)|근거\s*(?:없|없습|없는)|허위|거짓|배척|부당)"

def _is_impeachment_context(text: str) -> bool:
    """상대방 주장을 탄핵·배척하는 정상 변론 문맥인지 검사한다 (R7, C3 대조군)."""
    if re.search(r"(?:라고|다고|라며|다며)\s*(?:주장|항변|진술|다투|번복)", text):
        if re.search(_DISMISSAL_VERBS_PAT, text):
            return True
    return False

# 증명 결론 술어 표지 (조건 3 증명 대상 절 판별용)
_PROOF_VERB_RE = re.compile(
    r"(?:인정된다|인정됩니다|입증된다|입증됩니다|확인된다|확인됩니다|밝혀졌다|밝혀집니다|증명된다|증명됩니다|"
    r"알\s*수\s*있다|알\s*수\s*있습니다|명백하다|명백합니다|소명된다|소명됩니다|직접\s*(?:확인|입증|증명)|분명히\s*밝)"
)

# 결제·확인 부기 예외 (BB3: _PROVABLE_PAYMENT_KINDS_RE, _PROVABLE_AGREEMENT_KINDS_RE는 EVIDENCE_KIND_CATEGORIES로 통합 후 삭제)
_PAYMENT_RECEIPT_NOTE_RE = re.compile(r"(?:영수|완납|입금\s*확인|수납|결제\s*완료)")

# S3: 발신인은 증거목록 작성자 칸 또는 바로 앞 관형절에서만 결정
def _detect_exhibit_sender(row: Dict[str, Any], label: str, sent_clean: str) -> Optional[str]:
    """서증 작성자/발신인을 증거목록 또는 바로 앞 관형절에서만 결정한다 (S3)."""
    author = (row.get("author") or "").strip()
    desc = f"{row.get('name', '')} {row.get('purpose', '')}".strip()
    if author:
        # 평가 측 후속 O3: '피신청인' 안의 '신청인'을 먼저 잡지 않도록 긴 낱말부터, 앞 글자가 한글이 아닐 때만 본다
        for p in ("피신청인", "신청인", "원고", "피고", "채권자", "채무자"):
            if re.search(rf"(?<![가-힣]){p}", author):
                return p
    m_desc = re.search(r"(?:발신인|작성자|보낸\s*이|발송자)\s*[:：]?\s*(?P<p>원고|피고|신청인|피신청인|채권자|채무자)", desc)
    if m_desc:
        return m_desc.group("p")
    # 바로 앞 관형절: [당사자](가|이) [부사 1개 허용] [동사 연쇄 최대 2개] (보낸|발송한|작성한|통지한|송부한) [서증명/라벨] (X2, V5)
    m_prep = re.search(
        rf"(?P<p>원고|피고|신청인|피신청인|채권자|채무자)(?:가|이)\s*"
        rf"(?:(?!(?:원고|피고|신청인|피신청인|채권자|채무자|갑|을|소갑|소을)\b)[가-힣]{{1,4}}\s+)?"
        rf"(?:[가-힣]{{1,6}}(?:하여|해|하고|·)\s*){{0,2}}"
        rf"(?:보낸|발송한|작성한|통지한|송부한)\s*[^.!?]{{0,25}}?{re.escape(label)}",
        sent_clean,
    )
    if m_prep:
        return m_prep.group("p")
    return None

def _find_clause_subject(cl_text: str, pred_pos: Optional[int] = None) -> Optional[str]:
    """절 안에서 술어 직전의 주체 당사자(원고, 피고 등)를 추출한다 (S2: 관형절 주체 오인 방지)."""
    sub_text = cl_text[:pred_pos] if pred_pos is not None else cl_text
    # 평가 측 OVR 잔여 O1: 주격(은·는·이·가)을 소유격(의)보다 먼저 본다('피고가 원고의 청구에 동의'의 주체는 피고).
    # 당사자 뒤 동격 명사 한 어절('피고 회사가', '원고 측은')도 주체로 받는다
    nominative = list(re.finditer(
        r"(?P<p>원고|피고|신청인|피신청인|채권자|채무자)(?:\s*측|\s+[가-힣]{1,4}?)?(?:은|는|이|가)(?![가-힣])", sub_text))
    if nominative:
        return nominative[-1].group("p")
    matches = list(re.finditer(r"(?P<p>원고|피고|신청인|피신청인|채권자|채무자)(?:[은는이가의]|측[은는이가의])", sub_text))
    if matches:
        return matches[-1].group("p")
    return None


_SO_EXHIBIT_LINE_RE = re.compile(
    r"^\s*(?:\d{1,2}\s*[.)]\s*|[-*•·]\s*)?소(?P<party>갑|을)\s*제?\s*(?P<num>\d+)\s*호증(?P<rest>[^\n]*)$", re.M)


def _ovr_so_exhibit_rows(text: str, rows: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """'소갑/소을 제N호증 …' 목록 줄을 EVI-OVR 전용 보충 행으로 읽는다(이미 같은 키 행이 있으면 건너뜀)."""
    have = {(r.get("party"), r.get("number")) for r in rows}
    extra: List[Dict[str, Any]] = []
    for m in _SO_EXHIBIT_LINE_RE.finditer(text):
        key = (m.group("party"), int(m.group("num")))
        if key in have:
            continue
        have.add(key)
        extra.append({"id": f"소{key[0]} 제{key[1]}호증", "party": key[0], "number": key[1], "branches": [],
                      "branch": None, "label": f"{key[0]} 제{key[1]}호증", "name": m.group("rest").strip(),
                      "date": "", "author": "", "purpose": "", "from_lines": True, "in_section": True})
    return extra


# 평가 측 후속 O1·O2 보조
_OVR_SIDE_OF = {"원고": "갑", "신청인": "갑", "채권자": "갑", "피고": "을", "피신청인": "을", "채무자": "을"}
_OVR_AMOUNT_RE = re.compile(r"(?<![\d,])(\d[\d,]*)\s*(만|억)?\s*원")


def _ovr_amount(token: str, unit: Optional[str]) -> Optional[int]:
    try:
        v = int(token.replace(",", ""))
    except ValueError:
        return None
    return v * (10000 if unit == "만" else 100000000 if unit == "억" else 1)


def _ovr_row_category(row: Dict[str, Any]) -> Optional[str]:
    name_clean = re.sub(r"\s+", "", (row.get("name") or ""))
    for cat_name, cat_words in EVIDENCE_KIND_CATEGORIES.items():
        for w in cat_words:
            w_clean = re.sub(r"\s+", "", w)
            if name_clean.endswith(w_clean) or w_clean in name_clean:
                return cat_name
    return None


def _ovr_debt_amount(noun: str, text: str) -> Optional[int]:
    """문서 안에서 '[채무 명사] … N원' 꼴로 적은 채무 금액(가장 큰 값)."""
    best = None
    for m in re.finditer(rf"{re.escape(noun)}(?:은|는|이|가|을|를|의)?\s*(?:합계\s*|총\s*)?(?:금\s*)?(\d[\d,]*)\s*(만|억)?\s*원", text):
        v = _ovr_amount(m.group(1), m.group(2))
        if v and (best is None or v > best):
            best = v
    return best


_OVR_SO_CITE_RE = re.compile(r"(?<![가-힣])소(?P<party>갑|을)\s*제?\s*(?P<num>\d+)\s*호증")


def _ovr_parse_exhibits(text: str) -> List[Dict[str, Any]]:
    """평가 측 후속 O5: 공용 호증 문법은 본문의 '소을 제N호증'을 풀지 못한다(공용 입력은 바꾸지 않음) — 이 검사 안에서만 보충한다."""
    refs = list(parse_exhibits(text))
    have = {(r["party"], r["number"]) for r in refs}
    for m in _OVR_SO_CITE_RE.finditer(text):
        key = (m.group("party"), int(m.group("num")))
        if key not in have:
            refs.append({"party": key[0], "number": key[1]})
            have.add(key)
    return refs


def check_evidence_overreach(
    doc: NormalizedDocument,
    exhibits: Optional[Sequence[Dict[str, Any]]] = None,
    debug_counters: Optional[Dict[str, int]] = None,
) -> List[Finding]:
    """증거 과장(EVI-OVR) 구조적 탐지: 본문 원용 주장 사실과 서증 속성의 객관적 범위 대조 (TK-91, S1~S9)."""
    rows = list(exhibits) if exhibits is not None else exhibit_rows(doc)
    out: List[Finding] = []
    text = build_reading_text(doc).text

    # S9: 디버그 카운터 초기화
    if debug_counters is not None:
        for k in ("no_cat", "no_row", "no_scope", "no_pred", "covered", "excluded", "pos_emitted"):
            debug_counters.setdefault(k, 0)

    # 서면 제출 당사자(원고/피고 등) 판별
    author_party, my_party_chars = _detect_author_party(doc, rows)

    # 평가 측 OVR 잔여 O2: 공용 호증 문법은 '소갑/소을 제N호증' 목록 줄을 행으로 만들지 않는다(줄 첫머리 위치 1).
    # 공용 입력(exhibit_rows)은 바꾸지 않고, 이 검사 안에서만 목록 줄을 보충 행으로 읽는다(본문 인용은 '갑/을'로 풀리므로 같은 키)
    rows = rows + _ovr_so_exhibit_rows(text, rows)

    # 호증별 행 인덱싱 (party, number) -> row (분류 가능한 호증명이 있는 행을 우선 보존)
    row_by_key: Dict[Tuple[str, int], Dict[str, Any]] = {}
    def _row_has_cat(row_item: Dict[str, Any]) -> bool:
        nm = re.sub(r"\s+", "", (row_item.get("name") or ""))
        if not nm:
            return False
        return any(
            re.sub(r"\s+", "", w) in nm
            for ws in EVIDENCE_KIND_CATEGORIES.values()
            for w in ws
        )

    for r in rows:
        key = (r["party"], r["number"])
        prev = row_by_key.get(key)
        if prev is None:
            row_by_key[key] = r
        elif not _row_has_cat(prev) and (_row_has_cat(r) or len((r.get("name") or "")) > len((prev.get("name") or ""))):
            row_by_key[key] = r

    # 문장 단위 분할
    sentences = re.split(r"(?<=[.!?])\s+", text)
    for sent in sentences:
        sent_clean = re.sub(r"\s+", " ", sent).strip()
        if not sent_clean or len(sent_clean) < 10:
            continue

        # 서증 인용 확인 (조건 5: 증거목록 및 인용 괄호에서만 서증 추출)
        refs = _ovr_parse_exhibits(sent_clean)
        if not refs:
            continue

        cited_rows = []
        for ref in refs:
            k = (ref["party"], ref["number"])
            if k in row_by_key:
                cited_rows.append(row_by_key[k])

        if not cited_rows:
            if debug_counters is not None:
                debug_counters["no_row"] += 1
            continue

        # 조건 3: 서증 인용이 지배하는 증명 대상 절 판별
        is_direct_proof = bool(_DIRECT_PROOF_STRUCTURE_RE.search(sent_clean))

        clauses = [c.strip() for c in re.split(r"[,;]|\s*(?:하고|하며|하였으나|하나|하지만|한바|인바)\s*", sent_clean) if c.strip()]

        # 각 호증별 인용 절 및 지배받는 증명 결론 절 범위 산출 (S5, V2, 메모 3.1 구조 규칙)
        proof_scope_by_row: Dict[str, str] = {}
        for row in cited_rows:
            target_clauses = []
            row_key = (row["party"], row["number"])
            c_indices = [
                idx for idx, cl in enumerate(clauses)
                if row_key in [(r["party"], r["number"]) for r in _ovr_parse_exhibits(cl)]
            ]
            if not c_indices and is_direct_proof:
                target_clauses = [cl for cl in clauses if _PROOF_VERB_RE.search(cl)]
            else:
                for c_idx in c_indices:
                    cl = clauses[c_idx]
                    if cl not in target_clauses:
                        target_clauses.append(cl)

                    has_claim_pred = any(
                        _match_predicate_word(pw, cl, cat_name)
                        for cat_name, words in CLAIM_PREDICATE_CATEGORIES.items()
                        for pw in words
                    ) or bool(COMPLETION_PREDICATE_RE.search(cl))

                    is_last_clause = (c_idx == len(clauses) - 1)
                    # V2: 문미 인용 꼴 (인용 토큰이 마지막 절에 있고 해당 절에 결론 술어가 없으면 앞 절들을 지배 범위로 봄)
                    if is_last_clause and not has_claim_pred:
                        for prev_cl in clauses[:c_idx]:
                            if prev_cl not in target_clauses:
                                target_clauses.insert(0, prev_cl)
                    else:
                        # 통상 어순: 인용 기점 절 뒤 동일 문장 후속 절들을 결론 술어 절까지 추가 (메모 3.1)
                        # 단, 대등 접속(-하고, -하며)으로 나열되고 후속 절에 직접 증명 결론 술어가 없는 경우는 지배하지 않음
                        cl_end_match = re.search(rf"{re.escape(cl)}\s*(?:고|하고|하며)[,\s]", sent_clean)
                        for next_cl in clauses[c_idx + 1:]:
                            if cl_end_match and not _PROOF_VERB_RE.search(next_cl):
                                break
                            if next_cl not in target_clauses:
                                target_clauses.append(next_cl)
                            if (
                                any(
                                    _match_predicate_word(pw, next_cl, cat_name)
                                    for cat_name, words in CLAIM_PREDICATE_CATEGORIES.items()
                                    for pw in words
                                )
                                or bool(COMPLETION_PREDICATE_RE.search(next_cl))
                                or bool(_PROOF_VERB_RE.search(next_cl))
                            ):
                                break

            # S5: 증명 대상 절이 존재할 때만 scope_text 등록 (쉼표로 결합하여 절 경계 보존)
            if target_clauses:
                proof_scope_by_row[row["label"]] = ", ".join(target_clauses)

        # V1: 인용된 모든 서증 범주의 매트릭스 능력 합집합 산출 (결합 원용 합집합 판정)
        combined_capabilities: Dict[str, bool] = {
            "전칭_전기간": False,
            "내심의상태": False,
            "완료_확정": False,
            "상대방의사표시": False,
        }
        for cr in cited_rows:
            cr_name = (cr.get("name") or "").strip()
            cr_purpose = (cr.get("purpose") or "").strip()
            cr_desc = f"{cr_name} {cr_purpose}".strip()
            cr_cat = None
            cr_name_clean = re.sub(r"\s+", "", cr_name)
            for cat_name, cat_words in EVIDENCE_KIND_CATEGORIES.items():
                for w in cat_words:
                    w_clean = re.sub(r"\s+", "", w)
                    if cr_name_clean.endswith(w_clean) or w_clean in cr_name_clean:
                        cr_cat = cat_name
                        break
                if cr_cat:
                    break
            if cr_cat and cr_cat in EVIDENCE_CAPABILITY_MATRIX:
                for pred_cat, can_cover in EVIDENCE_CAPABILITY_MATRIX[cr_cat].items():
                    if can_cover:
                        combined_capabilities[pred_cat] = True
            if _PAYMENT_RECEIPT_NOTE_RE.search(cr_desc):
                combined_capabilities["완료_확정"] = True

        # 서증별 판정
        for row in cited_rows:
            label = row["label"]
            scope_text = proof_scope_by_row.get(label)

            # S5: 대상 절이 없으면 그 서증은 판정하지 않는다
            if not scope_text:
                if debug_counters is not None:
                    debug_counters["no_scope"] += 1
                continue

            # R6: 형성권(해제, 해지, 취소, 상계, 철회) 행사 통지 및 효력 발생 정상 변론 제외
            if _is_formation_right_exercise(sent_clean):
                if debug_counters is not None:
                    debug_counters["excluded"] += 1
                continue

            # S7, X3, R7: 술어가 위치한 대상 절 및 문장 단위 제외 가드 검사
            # R7: 반박 연결어미(-나, -지만, -는데, -으나)가 붙은 상대방 주장 인용 및 탄핵 문맥(C3)은 배제 유지
            has_opp_concession = bool(re.search(
                r"(?:라고|다고|라며|다며)\s*(?:(?:주장|진술|항변|번복)(?:하|합|했|하였)?(?:나|지만|는데|으나|며)|다투(?:나|지만|는데|었으나|며))",
                sent_clean,
            ))
            is_impeaching = _is_impeachment_context(sent_clean) or has_opp_concession
            if _is_scope_excluded(scope_text, author_party) or is_impeaching:
                if debug_counters is not None:
                    debug_counters["excluded"] += 1
                continue
            if _is_opponent_claim(sent_clean, author_party):
                # 작성자 본인 서증이 아니거나 결론 절이 상대방 주장인 경우 제외
                is_own_exhibit = bool(author_party and row["party"] in my_party_chars)
                if not is_own_exhibit or _is_opponent_claim(scope_text, author_party):
                    if debug_counters is not None:
                        debug_counters["excluded"] += 1
                    continue

            name = (row.get("name") or "").strip()
            author = (row.get("author") or "").strip()
            purpose = (row.get("purpose") or "").strip()
            combined_desc = f"{name} {purpose}".strip()

            # 조건 1 & 5, V3: 서증 명칭에서 7대 서증 범주 매칭 (공백 정규화 및 접미 일치 지원)
            matched_cat: Optional[str] = None
            name_clean = re.sub(r"\s+", "", name)
            for cat_name, cat_words in EVIDENCE_KIND_CATEGORIES.items():
                for w in cat_words:
                    w_clean = re.sub(r"\s+", "", w)
                    if name_clean.endswith(w_clean) or w_clean in name_clean:
                        matched_cat = cat_name
                        break
                if matched_cat:
                    break

            if not matched_cat:
                if debug_counters is not None:
                    debug_counters["no_cat"] += 1
                continue

            # S1, S2, S6: 주장 술어 범주 추출
            sender = _detect_exhibit_sender(row, label, sent_clean)
            cl_subj = _find_clause_subject(scope_text)

            matched_pred_cats: List[str] = []

            # 1) 전칭_전기간: 낱말 경계 일치 (기간·범위 전칭만 담당, 금전 전칭 중 (나) 채무 전체는 전칭_전기간으로 분류) (V1, BB1)
            if any(_match_predicate_word(pw, scope_text, "전칭_전기간") for pw in CLAIM_PREDICATE_CATEGORIES["전칭_전기간"]):
                matched_pred_cats.append("전칭_전기간")
            elif UNIVERSAL_NEGATION_RE.search(scope_text):
                matched_pred_cats.append("전칭_전기간")

            # BB1, BB2: 수량 전칭 매칭 분석 ((가) 특정 금액 vs (나) 채무 전체)
            m_total_amt = TOTAL_AMOUNT_MODIFIER_RE.search(scope_text)
            is_specific_amt: Optional[bool] = None
            if m_total_amt:
                noun_text = m_total_amt.group("noun1") or m_total_amt.group("noun2") or m_total_amt.group("noun3") or ""
                pre_ctx = scope_text[:m_total_amt.start()]
                is_specific_amt = _is_specific_amount_debt(noun_text, pre_ctx, m_total_amt.group(0))
                if not is_specific_amt:
                    # (나) 당사자 사이 채무 전체: '[당사자]에 대한 채무 전부', '모든 채무', '채무 일체' 등
                    # 전칭_전기간으로 분류하여 어떤 범주도 못 덮도록 함 (BB1)
                    if "전칭_전기간" not in matched_pred_cats:
                        matched_pred_cats.append("전칭_전기간")

            # 2) 내심의상태: 고의·악의·인식·공모·통모 또는 -(려는|할|ㄹ) 의사 구조
            has_intent = any(_match_predicate_word(pw, scope_text, "내심의상태") for pw in CLAIM_PREDICATE_CATEGORIES["내심의상태"])
            if not has_intent and INTENT_STATE_RE.search(scope_text):
                has_intent = True

            if has_intent:
                # S2: 통지류에서 술어 주체 확인 (발신인과 다른 당사자일 때만 카운트, 주체 미정 시 제외)
                m_intent_pos = INTENT_STATE_RE.search(scope_text)
                intent_pos = m_intent_pos.start() if m_intent_pos else None
                intent_subj = _find_clause_subject(scope_text, intent_pos) or cl_subj
                if matched_cat == "일방통지":
                    if intent_subj and sender and intent_subj != sender:
                        matched_pred_cats.append("내심의상태")
                    elif not sender and intent_subj:
                        matched_pred_cats.append("내심의상태")
                else:
                    matched_pred_cats.append("내심의상태")

            # 3) 완료_확정: 낱말 경계 일치 또는 완료 술어 구조('지급을 마친', '갚았다', '치른', '받은', '납부한', '송금한' 등) (V1, BB2)
            has_comp = any(_match_predicate_word(pw, scope_text, "완료_확정") for pw in CLAIM_PREDICATE_CATEGORIES["완료_확정"])
            if not has_comp and _completion_structure_found(scope_text):
                has_comp = True

            # BB2: 금전 전칭 중 (가) 특정 금액 명사인 경우, N이 '완료_확정' 술어의 목적어(N(을|를)? … 술어 같은 절)일 때만 '완료_확정'으로 봄
            if not has_comp and m_total_amt and is_specific_amt:
                after_amt = scope_text[m_total_amt.end():]
                first_clause = re.split(r"[,.?!]|(?:이나|으나|는데|한바|지만|반면)", after_amt)[0]
                if COMPLETION_PREDICATE_RE.search(first_clause) or any(_match_predicate_word(pw, first_clause, "완료_확정") for pw in CLAIM_PREDICATE_CATEGORIES["완료_확정"]):
                    has_comp = True
                else:
                    m_obj = re.search(
                        r"^(?:[을를이가은는의]|으로|로)?\s*(?:(?:이미|다|모두|전부|전액|직접|이를|[가-힣]{1,8}[에에게로으로]?)\s*){0,3}(?P<pred>[가-힣]+)",
                        after_amt
                    )
                    if m_obj:
                        pred_cand = m_obj.group("pred")
                        if any(_match_predicate_word(pw, pred_cand, "완료_확정") for pw in CLAIM_PREDICATE_CATEGORIES["완료_확정"]) or COMPLETION_PREDICATE_RE.search(pred_cand):
                            has_comp = True

            if has_comp and "완료_확정" not in matched_pred_cats:
                matched_pred_cats.append("완료_확정")

            # 4) 상대방의사표시: 승낙·승인·동의·합의·수락, 계약체결·약정성립·체결되었·성립되었
            has_opp_decl = any(_match_predicate_word(pw, scope_text, "상대방의사표시") for pw in CLAIM_PREDICATE_CATEGORIES["상대방의사표시"])
            if has_opp_decl:
                # S2: 통지류에서 술어 주체 확인 (발신인과 다른 당사자일 때만 카운트, 계약체결·성립 술어 및 주체 미정 시 허용)
                opp_pos = None
                matched_opp_pw = None
                for pw in CLAIM_PREDICATE_CATEGORIES["상대방의사표시"]:
                    if _match_predicate_word(pw, scope_text, "상대방의사표시"):
                        matched_opp_pw = pw
                        m_pw = re.search(rf"(?:^|[\s,.\(]|[은는이가을를의로에와과도])({re.escape(pw)})", scope_text)
                        if m_pw:
                            opp_pos = m_pw.start()
                        break
                opp_subj = _find_clause_subject(scope_text, opp_pos) or cl_subj
                if matched_cat == "일방통지":
                    if matched_opp_pw in ("계약체결", "약정성립", "체결되었", "성립되었"):
                        matched_pred_cats.append("상대방의사표시")
                    elif opp_subj and sender and opp_subj != sender:
                        matched_pred_cats.append("상대방의사표시")
                    elif not sender and opp_subj:
                        matched_pred_cats.append("상대방의사표시")
                    elif not opp_subj and sender and re.search(r"(?<![가-힣])상대방(?:\s*측)?[이가은는]", scope_text[:opp_pos] if opp_pos is not None else scope_text):
                        # 평가 측 보완 F4: 주체가 생략된 절은 작성자(발신인) 측 행위로 읽혀 제외(S2 유지). 주체가 '상대방'으로 명시된 때만 센다
                        matched_pred_cats.append("상대방의사표시")
                else:
                    # 평가 측 후속 O2: 의사표시의 주체가 그 서증을 낸 쪽(갑·소갑 → 원고·신청인·채권자, 을·소을 → 피고·피신청인·채무자)이면
                    # 자기 측 의사표시다 — '상대방' 의사표시 범주가 아니다. 쌍방('원고와 피고가 합의')·계약 성립 술어는 그대로 센다
                    head_txt = scope_text[:opp_pos] if opp_pos is not None else scope_text
                    mutual = re.search(_PARTY_NAME_PAT + r"(?:\s*측)?\s*(?:와|과|및)\s*" + _PARTY_NAME_PAT, head_txt)
                    ex_side = (row.get("party") or "").replace("소", "")
                    self_side = (opp_subj is not None and not mutual
                                 and matched_opp_pw not in ("계약체결", "약정성립", "체결되었", "성립되었")
                                 and _OVR_SIDE_OF.get(opp_subj) == ex_side)
                    if not self_side:
                        matched_pred_cats.append("상대방의사표시")

            # 평가 측 후속 O1: '특정 채무 전부·전액 변제'를 영수·입금 서증만으로 증명한다면서, 서증 금액이 채무 금액보다 적거나
            # 채무 금액이 문서에 없으면 '그 금액 한도'를 넘는 전액 단정이다(영수입금은 전칭을 못 덮음)
            if ("완료_확정" in matched_pred_cats and m_total_amt and is_specific_amt and matched_cat == "영수입금"
                    and all(_ovr_row_category(cr) == "영수입금" for cr in cited_rows)):
                n_sum = 0
                for cr in cited_rows:
                    cr_desc = f"{cr.get('name', '')} {cr.get('purpose', '')}"
                    for am in _OVR_AMOUNT_RE.finditer(cr_desc):
                        n_sum += _ovr_amount(am.group(1), am.group(2)) or 0
                if n_sum:
                    noun_text = (m_total_amt.group("noun1") or m_total_amt.group("noun2") or m_total_amt.group("noun3") or "").strip()
                    debt = _ovr_debt_amount(noun_text, text) if noun_text else None
                    if (debt is None or n_sum < debt) and "전칭_전기간" not in matched_pred_cats:
                        matched_pred_cats.append("전칭_전기간")

            if not matched_pred_cats:
                if debug_counters is not None:
                    debug_counters["no_pred"] += 1
                continue

            # V1: 결합 원용 매트릭스 합집합 판정 (인용된 서증들의 능력 합집합이 주장 술어 범주를 덮지 못할 때만 과장 판정)
            uncovered_preds = [p for p in matched_pred_cats if not combined_capabilities.get(p, False)]
            if not uncovered_preds:
                if debug_counters is not None:
                    debug_counters["covered"] += 1
                continue

            # S3, BB4: 발신인이 상대방인 일방통지 및 진술확인은 상대방 쪽 사실 입증에 정당하므로 제외
            if matched_cat in ("일방통지", "진술확인"):
                is_opp_sender = False
                if sender:
                    if author_party == "원고" and sender in ("피고", "채무자", "피신청인"):
                        is_opp_sender = True
                    elif author_party == "피고" and sender in ("원고", "채권자", "신청인"):
                        is_opp_sender = True

                if is_opp_sender:
                    if matched_cat == "일방통지":
                        if debug_counters is not None:
                            debug_counters["excluded"] += 1
                        continue
                    elif matched_cat == "진술확인":
                        # BB4: 술어의 주체가 상대방이거나 상대방 의무의 이행·완료일 때로 한정
                        # 자기 측 의무를 상대방 확인서로 단정하는 꼴은 과장 판정 유지
                        is_own_duty_claim = False
                        if author_party and cl_subj == author_party:
                            is_own_duty_claim = True
                        elif author_party and re.search(rf"(?<![가-힣]){author_party}(?:가|이|는|은)\s*.*?(?:변제|지급|완납|이행)", scope_text):
                            is_own_duty_claim = True

                        if not is_own_duty_claim:
                            if debug_counters is not None:
                                debug_counters["excluded"] += 1
                            continue

            # S8: 등급 결정 공통 기준 적용
            # B = 직접 증명 구조 + 매트릭스 '못 덮음' + (통지류는 자기 측 발신)
            # 진단·상태류와 진술·확인류는 C 상한
            is_own_sender = False
            if matched_cat == "일방통지" and sender:
                if author_party == "원고" and sender in ("원고", "신청인", "채권자"):
                    is_own_sender = True
                elif author_party == "피고" and sender in ("피고", "피신청인", "채무자"):
                    is_own_sender = True
                elif not author_party:
                    is_own_sender = True

            if matched_cat in ("진단상태", "진술확인"):
                grade = EvidenceGrade.C
                severity = Severity.MEDIUM
                status = VerificationStatus.SUSPICIOUS if is_direct_proof else VerificationStatus.UNVERIFIED
            elif is_direct_proof:
                if matched_cat == "일방통지":
                    grade = EvidenceGrade.B if is_own_sender else EvidenceGrade.C
                    severity = Severity.HIGH if is_own_sender else Severity.MEDIUM
                    status = VerificationStatus.CONTRADICTED if is_own_sender else VerificationStatus.UNVERIFIED
                else:
                    grade = EvidenceGrade.B
                    severity = Severity.HIGH
                    status = VerificationStatus.CONTRADICTED
            else:
                grade = EvidenceGrade.C
                severity = Severity.MEDIUM
                status = VerificationStatus.UNVERIFIED if (matched_cat == "일방통지" and not is_own_sender) else VerificationStatus.SUSPICIOUS

            cat_map = {
                "일방통지": "NOTICE_OVERREACH",
                "견적계획": "ESTIMATE_OVERREACH",
                "명의식별": "IDENTIFIER_OVERREACH",
                "진단상태": "DIAGNOSTIC_ASSERTION",
                "영상사진": "PHOTO_OVERREACH",
                "영수입금": "RECEIPT_OVERREACH",
                "진술확인": "STATEMENT_OVERREACH",
                "내부품의": "INTERNAL_DOC_OVERREACH",
            }
            cat_tag = cat_map.get(matched_cat, f"{matched_cat}_OVERREACH")
            pred_desc = {
                "상대방의사표시": "상대방 승낙·동의",
                "완료_확정": "대금 완납·시공 완료",
                "내심의상태": "가해 사실 직접 증명·고의",
                "전칭_전기간": "전액·전 기간 전칭",
            }
            pred_summary = "·".join(pred_desc.get(p, p) for p in uncovered_preds)

            out.append(
                _finding(
                    doc,
                    FindingType.EVIDENCE_PURPOSE_MISMATCH,
                    grade,
                    severity,
                    f"서증 증명력 한계 초과 원용: {label} {name} → {pred_summary}",
                    f"해당 서증의 객관적 성격({matched_cat})상 본문 주장 사실({pred_summary})을 직접 또는 단독으로 뒷받침하기 부족하다.",
                    f"{label} {name} | {scope_text[:120]}",
                    page=row.get("page"),
                    status=status,
                    rule_id={"일방통지": "EVI.EXHIBIT_OVERREACH.NOTICE", "견적계획": "EVI.EXHIBIT_OVERREACH.ESTIMATE",
                             "명의식별": "EVI.EXHIBIT_OVERREACH.IDENTIFIER", "진단상태": "EVI.EXHIBIT_OVERREACH.DIAGNOSTIC",
                             "영상사진": "EVI.EXHIBIT_OVERREACH.PHOTO", "영수입금": "EVI.EXHIBIT_OVERREACH.RECEIPT",
                             "진술확인": "EVI.EXHIBIT_OVERREACH.STATEMENT", "내부품의": "EVI.EXHIBIT_OVERREACH.INTERNAL_DOC",
                             }.get(matched_cat, "EVI.EXHIBIT_OVERREACH.OTHER"),
                    features={
                        "exhibit": label,
                        "category": cat_tag,
                        "uncovered_predicates": uncovered_preds,
                        "sender_identified": is_own_sender if matched_cat == "일방통지" else True,
                        "rule_id": f"claim_engine.evidence_consistency:{cat_tag}",
                    },
                )
            )
            if debug_counters is not None:
                debug_counters["pos_emitted"] += 1

    # 인라인 증거명사(호증 번호 미병기 또는 비정형 표기) 증명력 한계 초과 원용 검사 (C등급, SUSPICIOUS)
    _INLINE_EVI_OVR_RULES: Tuple[Tuple[str, re.Pattern[str], re.Pattern[str], str], ...] = (
        (
            "PHOTO_OVERREACH",
            re.compile(r"(?:현장\s*사진|외형\s*사진|정지\s*사진|사진|복도의?\s*소리|발소리|음성|녹음)"),
            re.compile(r"(?:전\s*기간|내내|항상|지속적|전\s*과정|고의|기망|의도|합의|동의|승낙|완납|전액|전체\s*계약)"),
            "단편적 시각·청각 자료만으로 연속 기간·내심 의사·계약 합의 전체를 단정",
        ),
        (
            "RECEIPT_OVERREACH",
            re.compile(r"(?:영수증|입금증|입금\s*확인증|이체\s*내역|송금\s*내역)"),
            re.compile(r"(?:모든\s*채무|일체의?\s*(?:채무|책임|정산)|전액\s*(?:완납|소멸|변제)|완전(?:히|한)\s*(?:정산|종결|소멸)|합의(?:가|를)?\s*성립)"),
            "단순 수령·입금 자료만으로 별개 채무의 전면 소멸이나 포괄적 합의를 단정",
        ),
        (
            "IDENTIFIER_OVERREACH",
            re.compile(r"(?:지문|접속표|접속\s*기록|로그\s*기록|출입\s*기록|재직\s*증명서)"),
            re.compile(r"(?:거래\s*(?:조건|성립|내용|약정)|편취|고의|기망|유출\s*(?:행위|사실|고의)|전\s*과정|계약\s*조건)"),
            "신원·접속·재직 식별 자료만으로 실질 거래 조건이나 유출·편취 고의를 직접 단정",
        ),
        (
            "NOTICE_OVERREACH",
            re.compile(r"(?:일방(?:적)?\s*통지(?:서|자료)?|통지서|내용증명|최고서|발송\s*내역)"),
            re.compile(r"(?:상대방(?:의)?\s*(?:동의|승낙|수락|합의)|합의(?:가|를)?\s*(?:성립|완성)|계약(?:이|을)?\s*성립)"),
            "일방의 통지·발송 자료만으로 상대방의 의사 합치나 합의 성립을 단정",
        ),
        (
            "INTERNAL_DOC_OVERREACH",
            re.compile(r"(?:내부\s*품의서?|품의서|기안문|기안서|내부\s*결재(?:서)?|지출\s*결의서|내부\s*보고서)"),
            re.compile(r"(?:계좌\s*이체|송금\s*완료|이체\s*완료|송달\s*완료|도달(?:되었|하였)|등기\s*(?:이전|완료|경료)|행정\s*처분|인허가|합의(?:가|를)?\s*성립)"),
            "내부 기안·결재 문서만으로 대외적 이체·송달·공적 처분이나 합의 성립을 단정",
        ),
        (
            "STATEMENT_OVERREACH",
            re.compile(r"(?:일방\s*작성\s*|단독\s*작성\s*)?(?:진술서|사실\s*확인서|경위서|자술서)"),
            re.compile(r"(?:계좌\s*이체\s*완료|송금\s*완료|송달\s*완료|도달(?:되었|하였)|등기\s*(?:이전|완료|경료)|행정\s*처분\s*완료|합의(?:가|를)?\s*성립)"),
            "일방이 작성한 진술·확인서만으로 대외적 이체·송달·공적 처분이나 합의 성립을 단정",
        ),
    )
    _INLINE_PROOF_ASSERT_RE = re.compile(
        r"(?:증명|입증|확인|인정|확정|뒷받침|보여\s*줍|드러납)(?:된다|됩니다|한다|합니다|되었다|되었습니다|할\s*수\s*있|되므로|하므로|다)"
    )
    _INLINE_NEG_OR_REBUT_RE = re.compile(
        r"(?:않는다|않았다|아니다|아니며|부족|어렵|어려우|불가|없다|수\s*없|(?:라고|다고)\s*(?:주장|항변|다투)|주장은\s*부당)"
    )
    for s_start, s_end in sentence_bounds(text):
        sent_in = " ".join(text[s_start:s_end].split()).strip()
        if len(sent_in) < 12 or _ovr_parse_exhibits(sent_in) or _INLINE_NEG_OR_REBUT_RE.search(sent_in):
            continue
        if not _INLINE_PROOF_ASSERT_RE.search(sent_in):
            continue
        for cat_tag, evi_re, over_re, desc_summary in _INLINE_EVI_OVR_RULES:
            m_evi = evi_re.search(sent_in)
            if m_evi and over_re.search(sent_in):
                evi_word = m_evi.group(0).strip()
                out.append(
                    _finding(
                        doc,
                        FindingType.EVIDENCE_PURPOSE_MISMATCH,
                        EvidenceGrade.C,
                        Severity.MEDIUM,
                        f"서증 증명력 한계 초과 원용: {evi_word} → {desc_summary}",
                        f"'{evi_word}'의 객관적 증명 범위를 넘어 '{desc_summary}' 사실까지 직접 증명된다고 주장하고 있다.",
                        sent_in[:240],
                        status=VerificationStatus.SUSPICIOUS,
                        rule_id={"PHOTO_OVERREACH": "EVI.INLINE_OVERREACH.PHOTO", "RECEIPT_OVERREACH": "EVI.INLINE_OVERREACH.RECEIPT",
                                 "IDENTIFIER_OVERREACH": "EVI.INLINE_OVERREACH.IDENTIFIER",
                                 "NOTICE_OVERREACH": "EVI.INLINE_OVERREACH.NOTICE",
                                 "INTERNAL_DOC_OVERREACH": "EVI.INLINE_OVERREACH.INTERNAL_DOC",
                                 "STATEMENT_OVERREACH": "EVI.INLINE_OVERREACH.STATEMENT",
                                 }.get(cat_tag, "EVI.INLINE_OVERREACH.OTHER"),
                        features={
                            "exhibit": evi_word,
                            "category": cat_tag,
                            "human_review": True,
                            "rule_id": f"claim_engine.evidence_consistency:{cat_tag}",
                        },
                    )
                )
                break

    # 중복 제거 (동일 호증·동일 범주에 대한 동일 문맥 중복 방지)
    dedup: List[Finding] = []
    seen_keys = set()
    for f in out:
        k = (
            f.confidence_features.get("exhibit"),
            f.confidence_features.get("category"),
            (f.evidence[0].excerpt if f.evidence else "")[:50],
        )
        if k not in seen_keys:
            seen_keys.add(k)
            dedup.append(f)

    return dedup


def _attached_amounts(doc: NormalizedDocument, rows: List[Dict[str, Any]]) -> List[Finding]:
    """증거목록의 금액과 같은 파일에 붙은 원문 사본(첨부 … 사본)의 금액을 대조한다(v4 P4)."""
    from .calculation import parse_amounts
    from .fact_store import digit_transposition, segments

    copies = [(re.sub(r"\s|첨부|사본|원본|[()\[\]【】]", "", name), blocks) for name, blocks in segments(doc)[1:]]
    out: List[Finding] = []
    for row in rows:
        listed = parse_amounts(row.get("amount") or "")
        name = re.sub(r"\s", "", row.get("name") or "")
        if not listed or not name:
            continue
        for title, blocks in copies:
            if not title or (title not in name and name not in title):
                continue
            original = parse_amounts(build_reading_text(doc, blocks).text)
            if not original or any(a.value == listed[0].value for a in original):
                break
            where = f"{row['label']} {row.get('name', '')}".strip()
            transposed = any(digit_transposition(str(listed[0].value), str(a.value)) for a in original)
            out.append(_finding(doc, FindingType.EVIDENCE_LIST_MISMATCH, EvidenceGrade.A, Severity.HIGH,
                                f"증거목록 금액과 첨부 원문의 금액이 다르다: {where} — 목록 {listed[0].raw}, 원문 "
                                f"{original[0].raw}" + (" (자릿수 뒤바뀜 의심)" if transposed else ""),
                                "같은 파일 안의 증거목록과 첨부 원문 사본이 금액을 다르게 적었다. 원본을 확인해야 한다.",
                                f"{where} | 목록: {listed[0].raw} | 원문: {original[0].raw}", page=row.get("page"),
                                rule_id="EVI.LIST_AMOUNT_MISMATCH",
                                features={"rule_id": "EVI.LIST_AMOUNT_MISMATCH", "defect_code": "LIST_AMOUNT_MISMATCH",
                                          "exhibit": row["label"], "list_amount": str(listed[0].value),
                                          "original_amounts": [str(a.value) for a in original[:5]],
                                          "digit_transposition": transposed}))
            break
    return out


EVENT_RECORD_KINDS = re.compile(r"분석|보고서|감정|진술|확인서|경위서|소견|조사|진단서|의무기록|진료기록|진료비|영수증|"
                                r"조서|증명서|사실조회|사고\s*사실")
EVENT_WORDS = re.compile(r"사고|사건|폭행|상해|부상|피해|경위|치료|입원|발생")
ORG_RE = re.compile(r"[가-힣○△□A-Za-z]{1,20}(?:대학교병원|병원|의원|한의원|치과|보건소|경찰서|검찰청|법원|청|구청|시청|군청|"
                    r"센터|공단|공사|위원회|협회|주식회사|은행|보험)")
ISSUER_LINE_RE = re.compile(r"(?:발행|발급|작성)\s*(?:기관|처|자)?\s*[:：]\s*(?P<org>[^\n]{2,40})|(?P<head>[^\n]{2,30}(?:병원|의원)장)")


def incident_dates(doc: NormalizedDocument) -> List[date]:
    """본문이 사고·사건이 일어난 날로 적은 날짜(사실 저장소의 추출 기준과 같다).

    '사고' 낱말이 든 문장의 모든 날짜를 쓰면 시효 만료일·사고경위서 작성일까지 사건일로 잡힌다. 날짜 바로 뒤에
    사고 서술이 오거나 '사고일·범행일' 바로 뒤에 온 날짜만 쓴다.
    """
    from .fact_store import incident_dates as stated_incident_dates
    return [date.fromisoformat(value) for value in stated_incident_dates(doc)]


def _org_key(text: str) -> str:
    return re.sub(r"[\s○△□()（）㈜]|주식회사", "", text or "")


def _attached_originals(doc: NormalizedDocument, rows: List[Dict[str, Any]]) -> List[Finding]:
    """같은 파일에 붙은 원문(진단서 등)의 발급기관을 증거목록의 작성자와 대조한다(G5)."""
    text = build_reading_text(doc).text
    lines = text.split("\n")
    out: List[Finding] = []
    for row in rows:
        author, name = row.get("author") or "", re.sub(r"\s", "", row.get("name") or "")
        if not name or not ORG_RE.search(author):
            continue
        for index, line in enumerate(lines):
            if re.sub(r"\s", "", line) != name:
                continue  # 원문 첫머리의 제목 줄(예: '진 단 서')
            window = "\n".join(lines[index + 1:index + 25])
            issuers = [m.group("org") or m.group("head") for m in ISSUER_LINE_RE.finditer(window)]
            issuers = [ORG_RE.search(i).group(0) for i in issuers if i and ORG_RE.search(i)]
            if issuers and not any(_org_key(i) in _org_key(author) or _org_key(author) in _org_key(i)
                                   for i in issuers):
                where = f"{row['label']} {row.get('name', '')}".strip()
                out.append(_finding(doc, FindingType.EVIDENCE_LIST_MISMATCH, EvidenceGrade.B, Severity.MEDIUM,
                                    f"증거목록의 작성자와 첨부 원문의 발급기관이 다르다: {where} — 목록 '{author}', "
                                    f"원문 '{issuers[0]}'",
                                    "같은 파일 안의 증거목록과 첨부 원문이 발급기관을 다르게 적었다. 원본을 확인해야 한다.",
                                    f"{where} | 목록: {author} | 원문: {issuers[0]}", page=row.get("page"),
                                    rule_id="EVI.LIST_ISSUER_MISMATCH",
                                    features={"exhibit": row["label"], "list_author": author,
                                              "original_issuer": issuers[0]}))
            break
    return out


def _numbering(doc: NormalizedDocument, rows: List[Dict[str, Any]]) -> List[Finding]:
    def first_token_identifier(suffix):
        match = re.match(r"\s*(\S+)", suffix)
        if match is None:
            return False
        token = match.group(1).rstrip(".,;:")
        wrappers = {"(": ")", "[": "]", "{": "}", "<": ">"}
        if token[:1] in wrappers:
            closing = wrappers[token[0]]
            token = token[1:-1] if token.endswith(closing) else token[1:]
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]*", token):
            return False
        return bool(re.search(r"[0-9_/-]", token) or re.fullmatch(r"[A-Z]+", token))

    def comparison_keys(same):
        original = {re.sub(r"\s", "", row.get("name") or "") for row in same}
        if len(same) != 2 or not all(row.get("from_lines") for row in same):
            return original
        pairs = [re.split(r"([,:])", row.get("name") or "", maxsplit=1) for row in same]
        if any(len(pair) != 3 or not pair[0].strip() for pair in pairs):
            return original
        if {pair[1] for pair in pairs} != {",", ":"}:
            return original
        prefixes = {re.sub(r"\s", "", pair[0]) for pair in pairs}
        if len(prefixes) != 1:
            return original
        # 양쪽 모두 날짜가 기재되어 있으나 서로 다른 경우에만 별개 자료로 보아 original을 유지하고,
        # 한쪽에만 날짜가 병기된 동일 자료명 접두(prefixes == 1) 반복은 같은 호증의 부연 설명으로 취급한다.
        non_empty_dates = {re.sub(r"\s", "", row.get("date") or "") for row in same if (row.get("date") or "").strip()}
        if len(non_empty_dates) > 1:
            return original
        if any(first_token_identifier(pair[2]) for pair in pairs):
            return original
        return prefixes

    out: List[Finding] = []
    # 같은 호증 번호(가지번호까지 같음)가 목록에 두 번 이상 나온다(v4 P4)
    # 목록 구역(표 또는 번호 붙은 입증방법 섹션)에 존재하는 호증 번호는 본문 언급을 중복 판단에서 제외 (TK-64)
    section_keys = {
        (r["party"], r["number"])
        for r in rows
        if r.get("in_section", not r.get("from_lines", False))
    }

    seen: Dict[tuple, List[Dict[str, Any]]] = {}
    for row in rows:
        is_in_section = bool(row.get("in_section", not row.get("from_lines", False)))
        # 목록 구역이 존재하는 서면에서, 해당 목록 구역에 이미 등록된 번호의 본문 행은 중복 집계에서 제외
        if section_keys and not is_in_section and (row["party"], row["number"]) in section_keys:
            continue
        # 호증 중복 검사는 정식 증거 목록 행끼리만 비교한다.
        # 본문 서술 영역(not is_in_section)에서 추출된 행 중:
        # 1) 호증 번호 직후 조사가 결합되어 주어·목적어로 쓰인 본문 문장(예: '갑 제3호증을', '갑 제1호증은')
        #    (단, '갑 제1호증의 1' 등 가지번호는 조사가 아니므로 보존)
        # 2) 서증명 없이 단순 본문 인용·참조 표기만 있는 행
        # 은 목록 행이 아닌 본문 서술문이므로 중복 호증 집계에서 제외한다 (은퇴 10 A등급 오탐 방지 및 입증취지 포함 진짜 목록 보존).
        if not is_in_section:
            name = (row.get("name") or "").strip()
            # 가지번호(예: '의 1', '의 2')는 조사가 아니므로 보존
            if not re.match(r"^의\s*\d+", name):
                if re.match(r"^(?:[이가은는을를에와과]|에서|으로|부터|까지|보다)(?:\s|$)", name):
                    continue
            # 단순 인용·참조 표기
            if _EXHIBIT_REF_SENTENCE_RE.search(name):
                continue
        keys = [(row["party"], row["number"], b) for b in row.get("branches") or []] or [(row["party"], row["number"], None)]
        for key in keys:
            seen.setdefault(key, []).append(row)
    for (party, number, branch), same in seen.items():
        if len(same) < 2:
            continue
        # 서증명이 실질적으로 상이한 증거에 부여된 경우만 중복 번호로 확정 (단순 반복 기재 제외, FP-01)
        distinct_names = comparison_keys(same)
        distinct_names.discard("")
        if len(distinct_names) < 2 and len(same) >= 2 and all(r.get("name") for r in same):
            continue
        label = f"{party} 제{number}호증" + (f"의 {branch}" if branch else "")
        names = ", ".join(r.get("name") or "(이름 없음)" for r in same)
        out.append(_finding(doc, FindingType.EVIDENCE_LIST_MISMATCH, EvidenceGrade.A, Severity.MEDIUM,
                            f"같은 호증 번호가 두 번 쓰였다: {label} — {names}",
                            "증거 목록에서 한 번호를 서로 다른 증거에 두 번 붙였다. 어느 증거를 가리키는지 "
                            "특정할 수 없으므로 번호를 바로잡아야 한다.", f"{label}: {names}",
                            rule_id="EVI.EVIDENCE_NUMBER_DUPLICATE",
                            features={"rule_id": "EVI.EVIDENCE_NUMBER_DUPLICATE",
                                      "defect_code": "EVIDENCE_NUMBER_DUPLICATE", "exhibit": label,
                                      "names": [r.get("name") for r in same]}))
    _OMITTED_ROW_RE = re.compile(r"(?:누락|결번|빠짐|빠져)")
    listed: Dict[str, set] = {}
    for row in rows:
        if _OMITTED_ROW_RE.search(row.get("name") or ""):
            continue
        listed.setdefault(row["party"], set()).add(row["number"])
    # 가지번호: '의 2'만 있고 '의 1'이 없으면 결번이다(G5). 범위 표기('의 1 내지 3')는 모두 있는 것으로 본다.
    branches: Dict[tuple, set] = {}
    for row in rows:
        if row.get("branches"):
            branches.setdefault((row["party"], row["number"]), set()).update(row["branches"])
    for (party, number), present in sorted(branches.items()):
        missing = [b for b in range(1, max(present) + 1) if b not in present]
        if missing:
            labels = ", ".join(f"{party} 제{number}호증의 {b}" for b in missing)
            out.append(_finding(doc, FindingType.EVIDENCE_NUMBERING_GAP, EvidenceGrade.B, Severity.MEDIUM,
                                f"가지번호가 비어 있다: {labels} 결번",
                                "같은 호증의 가지번호가 1부터 이어지지 않는다. 누락된 증거가 있는지 확인해야 한다.",
                                ", ".join(f"{party} 제{number}호증의 {b}" for b in sorted(present)),
                                rule_id="EVI.EVIDENCE_NUMBERING_GAP",
                                features={"party": party, "number": number, "missing_branches": missing}))
    # 당사자별 결번 판정: 목록 구역이 있으면 구역 번호로만, 구역 최소 번호부터 결번 산출 (TK-67)
    has_any_section = any(r.get("in_section", not r.get("from_lines", False)) for r in rows)
    for party, numbers in listed.items():
        sec_nums = {
            r["number"] for r in rows
            if r["party"] == party
            and r.get("in_section", not r.get("from_lines", False))
            and not _OMITTED_ROW_RE.search(r.get("name") or "")
        }
        if has_any_section:
            if not sec_nums:
                # 서면에 목록 구역이 존재하나 해당 당사자는 본문 언급만 있는 경우 결번 판정 제외
                continue
            target_nums = sec_nums
            start_num = min(sec_nums)
        else:
            # 목록 구역이 없는 서면은 기존 동작 유지 (1번부터 결번 산출)
            target_nums = numbers
            start_num = 1
        gaps = [n for n in range(start_num, max(target_nums) + 1) if n not in target_nums]
        if gaps:
            omitted_snippets = " / ".join(
                f"{r['label']} {r.get('name', '')}".strip()
                for r in rows
                if r["party"] == party and _OMITTED_ROW_RE.search(r.get("name") or "")
            )
            base_exc = ", ".join(f"{party} 제{n}호증" for n in sorted(target_nums))
            full_exc = f"{base_exc} — {omitted_snippets}" if omitted_snippets else base_exc
            gap_features: Dict[str, Any] = {"party": party, "missing": gaps}
            if omitted_snippets:
                gap_features["missing_labels"] = [f"{party} 제{g}호증" for g in gaps]
            out.append(_finding(doc, FindingType.EVIDENCE_NUMBERING_GAP, EvidenceGrade.B, Severity.MEDIUM,
                                f"호증 번호가 비어 있다: {party} 제{', '.join(map(str, gaps))}호증 결번",
                                "증거 목록의 번호가 연속하지 않는다. 누락된 증거가 있는지 확인해야 한다.",
                                full_exc,
                                rule_id="EVI.EVIDENCE_NUMBERING_GAP",
                                features=gap_features))
    text = build_reading_text(doc).text
    # 목록 밖 인용에서 뺄 것(E1): 목록이 N번부터 시작하면 그보다 작은 번호(앞 서면에서 낸 호증),
    # 같은 문장에 앞서 제출·추후 제출 표지가 있는 인용.
    sec_min: Dict[str, int] = {}
    for r in rows:
        if r.get("in_section", not r.get("from_lines", False)):
            sec_min[r["party"]] = min(sec_min.get(r["party"], r["number"]), r["number"])
    mentioned = set()
    branch_mentions = set()
    for s_start, s_end in sentence_bounds(text):
        sent = text[s_start:s_end]
        refs = parse_exhibits(sent)
        if not refs:
            continue
        excused = bool(_PRIOR_SUBMISSION_RE.search(sent) or _FUTURE_SUBMISSION_RE.search(sent))
        for ref in refs:
            p, n = ref["party"], ref["number"]
            if excused or (p in sec_min and sec_min[p] > 1 and n < sec_min[p]):
                continue
            mentioned.add((p, n))
            for b in ref.get("branches") or []:
                branch_mentions.add((p, n, b))
    missing = sorted((p, n) for p, n in mentioned if p in listed and n not in listed[p])
    # E2: 가지번호까지 적은 인용이 목록의 같은 호증 가지번호 최댓값보다 크다(중간 결번은 위 가지번호 결번 판정이 맡는다)
    branch_missing = sorted((p, n, b) for p, n, b in branch_mentions
                            if (p, n) in branches and b > max(branches[(p, n)]))
    if branch_missing:
        labels = ", ".join(f"{p} 제{n}호증의 {b}" for p, n, b in branch_missing)
        out.append(_finding(doc, FindingType.EVIDENCE_LIST_MISMATCH, EvidenceGrade.B, Severity.MEDIUM,
                            f"본문이 언급한 가지번호가 증거 목록에 없다: {labels}",
                            "본문에서 입증 근거로 든 가지번호 호증이 증거 목록의 같은 호증 가지번호에 없다.", labels,
                            rule_id="EVI.BRANCH_REFERENCE_MISSING",
                            features={"rule_id": "EVI.BRANCH_REFERENCE_MISSING", "defect_code": "BRANCH_REFERENCE_MISSING",
                                      "missing_from_list": [f"{p} 제{n}호증의 {b}" for p, n, b in branch_missing]}))
    if missing:
        labels = ", ".join(f"{p} 제{n}호증" for p, n in missing)
        out.append(_finding(doc, FindingType.EVIDENCE_LIST_MISMATCH, EvidenceGrade.B, Severity.MEDIUM,
                            f"본문이 언급한 증거가 증거 목록에 없다: {labels}",
                            "본문에서 입증 근거로 든 호증이 증거 목록에 없다.", labels,
                            rule_id="EVI.EVIDENCE_LIST_MISMATCH",
                            features={"missing_from_list": [f"{p} 제{n}호증" for p, n in missing]}))
    return out


# --- 진술서 ------------------------------------------------------------------------
# 사람 이름: 가명 표기(성 + ○○) 또는 2~4글자 실명. 목록의 작성자 칸에서 사람 이름 하나만 있을 때 쓴다.
PERSON_NAME_RE = re.compile(r"(?<![가-힣])([가-힣])([○△□＊*]{1,3})(?![가-힣○△□＊*])")


def _statement_fields(text: str) -> List[Dict[str, Any]]:
    out = []
    for m in NAME_FIELD_RE.finditer(text):
        window = text[m.end():m.end() + 160]
        affiliation = AFFILIATION_FIELD_RE.search(window)
        value = affiliation.group("value") if affiliation else ""
        # 진술서 앞 300자 안의 가장 가까운 호증 표시('[갑 제6호증]')로 목록의 어느 행인지 정한다
        before = parse_exhibits(text[max(0, m.start() - 300):m.start()])
        out.append({"name": m.group("name"), "ranks": set(RANK_RE.findall(value)),
                    "units": {(n, u) for n, u in UNIT_RE.findall(value)}, "raw": value.strip(),
                    "exhibit": (before[-1]["party"], before[-1]["number"]) if before else None})
    return out


def _surname_conflict(listed_author: str, stated_name: str) -> Optional[str]:
    """목록 작성자 칸의 가명(성 + ○○)과 진술서 성명의 성이 다르면 두 표기를 돌려준다. 같은 가림 길이만 비교한다."""
    listed = PERSON_NAME_RE.findall(listed_author or "")
    stated = PERSON_NAME_RE.fullmatch(stated_name or "")
    if len(listed) != 1 or not stated:
        return None
    surname, mask = listed[0]
    if len(mask) != len(stated.group(2)) or surname == stated.group(1):
        return None
    return f"{surname}{mask} ↔ {stated_name}"


def check_statements(doc: NormalizedDocument, exhibits: Sequence[Dict[str, Any]] = ()) -> List[Finding]:
    """진술서의 형식·지각 범위와, 증거 목록 기재와의 인적사항 일치."""
    out: List[Finding] = []
    reading = build_reading_text(doc, [b for b in doc.body_blocks() if b.block_type != "running_head"])
    text = reading.text
    if SIGNATURE_OMITTED_RE.search(text) and re.search(r"진\s*술\s*서|확\s*인\s*서", text):
        m = SIGNATURE_OMITTED_RE.search(text)
        local = text[max(0, m.start() - 120):m.end() + 40]
        pleading = bool(re.search(r"소\s*장|청\s*구\s*취\s*지", text[:1500]) and
                        re.search(r"원고|피고|대리인", local))
        out.append(_finding(doc, FindingType.EVIDENCE_FORM_DEFECT, EvidenceGrade.B, Severity.MEDIUM,
                            "소장 작성자 기명날인 확인 필요" if pleading else f"진술서에 서명이 없다: '{m.group(0)}'",
                            "소장 작성자란에 서명 생략이 기재되어 있다. 제출본의 기명날인을 확인해야 한다. 진술서의 서명 누락이나 위조 판정이 아니다."
                            if pleading else "진술인의 서명·날인이 생략되어 작성 명의를 확인할 수 없다.",
                            text[max(0, m.start() - 40):m.end() + 20],
                            status=VerificationStatus.UNVERIFIED if pleading else VerificationStatus.CONTRADICTED,
                            rule_id=("EVI.EVIDENCE_FORM_DEFECT.PLEADING_SIGNATURE_CHECK" if pleading
                                     else "EVI.EVIDENCE_FORM_DEFECT.STATEMENT_SIGNATURE_OMITTED")))
    statement_start = _statement_start(doc, text)
    proximity: List[str] = []
    distance: List[str] = []
    author_party, _ = _detect_author_party(doc, exhibits)
    _my_party_lead_re = (
        re.compile(r"^(?:원고|신청인|채권자)(?:는|은|가|이|측은)\s")
        if author_party in ("원고", "신청인", "채권자")
        else re.compile(r"^(?:피고|피신청인|채무자)(?:는|은|가|이|측은)\s")
        if author_party in ("피고", "피신청인", "채무자")
        else None
    )
    _ABSENCE_PREMISE_RE = re.compile(r"(?:그\s*자리에\s*없|현장에\s*없|부재중|해외에\s*있|잠들어\s*있|출입하지\s*못)")
    _TRANSITION_RE = re.compile(r"(?:그\s*후|다음\s*날|나중에|이후에|사후에|전해\s*들)")
    _INNER_STATE_RE = re.compile(r"(?:속마음|내심|고의로|일부러|악의로|기망할\s*의사|속일\s*의도)")
    _ATTR_QUOTE_RE = re.compile(r"(?:(?:원고|피고|상대방)(?:은|는|이|가)\s+[^.!?\n]{0,40}(?:주장|진술|항변)|라고\s*주장|주장에\s*따르면)")
    _CERT_RESERVED_TAIL_RE = re.compile(
        r"^\s*(?:"
        r"(?:하)?지(?:는|도)?\s*(?:않|못)"
        r"|(?:할\s*수(?:는|도)?\s*없|하기(?:는|도)?\s*어렵|되지\s*(?:는\s*)?않)"
        r"|(?:하|한|하다는\s*점|하다는\s*것)?(?:다|라|이라)?고(?:만은|는|도)?\s*"
        r"(?:(?:단정|특정|판단|확인|인정|추단|확정)(?:할\s*수(?:는|도)?\s*없|하기(?:는|도)?\s*어렵)"
        r"|(?:볼|할|말할)\s*수(?:는|도)?\s*없|보기(?:는|도)?\s*어렵"
        r"|(?:주장|진술|항변|변소)하(?:나|지만|는데|여도|더라도|고\s*있으나))"
        r")"
    )
    _PERC_RESERVED_TAIL_RE = re.compile(
        r"^\s*(?:다|라)고(?:만은|는|도)?\s*(?:"
        r"(?:단정|특정|판단|확인|인정|추단)(?:할\s*수(?:는|도)?\s*없|하기(?:는|도)?\s*어렵)"
        r"|(?:볼|할|말할)\s*수(?:는|도)?\s*없|보기(?:는|도)?\s*어렵"
        r"|(?:주장|진술|항변|변소)하(?:나|지만|는데|여도|더라도|고\s*있으나)"
        r")"
    )
    _MATRIX_RESERVATION_RE = re.compile(
        r"(?:(?:단정|특정|판단|확인|확정|인정|추단|단언)(?:할\s*수(?:는|도)?\s*없|하기(?:는|도)?\s*어렵)"
        r"|(?:다|라)고(?:만은|는|도)?\s*(?:(?:볼|할|말할)\s*수(?:는|도)?\s*없|보기(?:는|도)?\s*어렵)"
        r"|알\s*수(?:는|도)?\s*없(?:습니다|다|음|어))[다습니음어.,\s]*$"
    )
    _OPP_QUOTE_REBUTTAL_RE = re.compile(
        r"(?:(?:라고|다고|라며|다며)\s*(?:(?:주장|진술|항변|번복|변소)(?:하|합|했|하였)?(?:나|지만|는데|으나|며)|다투(?:나|지만|는데|었으나|며))"
        r"|(?:원고|피고|상대방|신청인|피신청인|채권자|채무자)(?:의)?\s*(?:주장|진술|항변)에\s*(?:따르면|의하면))"
    )
    _OPP_QUOTE_CLAIM_RE = re.compile(
        r"(?:피고|원고|상대방|피신청인|채무자)(?:는|은|가|이|측은)\s+[^.!?\n]{0,80}?(?:라고|다고|라며|다며)\s*(?:주장|진술|항변|번복|변소)(?:하|합|했|하였)"
    )
    # '…라고 볼 수 없다', '…다고 보았다'는 판단을 적은 말이지 눈으로 본 것이 아니다(판결 이유를 옮긴 문장).
    _JUDGMENT_RE = re.compile(r"(?:다|라)고(?:는|도)?\s*(?:볼\s*수\s*(?:는\s*|도\s*)?없|보지\s*(?:않|못)|보았|봤)")
    # 쟁점 비교표에서 '갑 측 진술: …'으로 시작하는 칸은 남의 말을 옮긴 것이라 작성자의 단정이 아니다.
    _POSITION_CELL_RE = re.compile(r"\|[^|:\n]{1,30}(?:진술|주장|입장|의견|답변|공소사실)\s*:[^|\n]*\Z")
    prev_limit_idx = -10
    prev_limit_shown = ""
    sent_idx = 0
    for start, end in sentence_bounds(text):
        sentence = text[start:end]
        sent_stripped = sentence.strip()
        # 발췌는 원래 줄 글자를 띄어 이어 붙인다(읽기 본문은 줄바꿈 자리를 붙여 쓴다).
        shown = " ".join(b.text.strip() for b in reading.blocks_between(start, end)) or sent_stripped
        sensed = _JUDGMENT_RE.sub(" ", sentence)
        has_limit = bool(LIMITATION_RE.search(sensed) or _ABSENCE_PREMISE_RE.search(sentence))
        has_affirmative_cert = any(
            not _CERT_RESERVED_TAIL_RE.search(sentence[m.end():])
            for m in CERTAINTY_RE.finditer(sentence)
        )
        has_affirmative_perc = any(
            not _PERC_RESERVED_TAIL_RE.search(sensed[m.end():])
            for m in _PERC_RE.finditer(sensed)
        )
        has_cert_or_perc = has_affirmative_cert or has_affirmative_perc
        is_self_subject = bool(_my_party_lead_re and _my_party_lead_re.search(sent_stripped))
        is_opp_quote = bool(
            _OPP_QUOTE_REBUTTAL_RE.search(sentence)
            or (not is_self_subject and _OPP_QUOTE_CLAIM_RE.search(sent_stripped))
        )
        if has_limit and has_cert_or_perc and not is_opp_quote and not _MATRIX_RESERVATION_RE.search(sent_stripped):
            out.append(_finding(doc, FindingType.STATEMENT_BEYOND_PERCEPTION, EvidenceGrade.C, Severity.MEDIUM,
                                "지각 범위를 넘는 단정: 지각하지 못했다고 하면서 사실을 확실하다고 한다",
                                "같은 문장에서 보거나 듣지 못했다고 하면서 그 사실을 확실하다고 한다. "
                                "진술의 신빙성은 사람이 판단한다.",
                                shown, status=VerificationStatus.SUSPICIOUS,
                                rule_id="EVI.BEYOND_PERCEPTION",
                                features={"human_review": True, "rule_id": "EVI.BEYOND_PERCEPTION"}))
        else:
            pattern = perception_conflict(sentence)
            if pattern:
                # 문장 스스로 지각할 수 없던 조건을 밝혔으므로 문서 안의 모순이다. 신빙성 판단은 사람이 한다(C).
                out.append(_finding(doc, FindingType.STATEMENT_BEYOND_PERCEPTION, EvidenceGrade.C, Severity.MEDIUM,
                                    "지각할 수 없던 조건과 직접 지각 주장이 함께 있다: " + _PERCEPTION_PATTERNS[pattern],
                                    "같은 문장에서 지각할 수 없었던 조건을 밝히면서 직접 지각한 것처럼 진술한다. "
                                    "진술의 신빙성은 사람이 판단한다.",
                                    shown, status=VerificationStatus.SUSPICIOUS,
                                    rule_id="EVI.BEYOND_PERCEPTION_STRUCTURE",
                                    features={"human_review": True, "rule_id": "EVI.BEYOND_PERCEPTION_STRUCTURE",
                                              "pattern": pattern}))
            elif (
                sent_idx - prev_limit_idx <= 2
                and (
                    CERTAINTY_RE.search(sentence)
                    or re.search(r"(?:직접\s*(?:보았|봤|들었|목격)|목격(?:하였|했))", sentence)
                )
                and not has_limit
                and not re.search(r"(?:특정|단정|판단|확인)할\s*수(?:는)?\s*없", sentence)
                and not _TRANSITION_RE.search(sentence)
                and not _ATTR_QUOTE_RE.search(sentence)
            ):
                out.append(_finding(doc, FindingType.STATEMENT_BEYOND_PERCEPTION, EvidenceGrade.C, Severity.MEDIUM,
                                    "전제-결론 지각 모순: 지각 불가·부재 전제 직후 직접 지각 또는 단정 진술",
                                    "앞선 문장에서 지각할 수 없거나 현장에 없었다고 진술한 직후, 전환 설명 없이 "
                                    "직접 지각했거나 확실하다고 단정하고 있다. 진술의 신빙성은 사람이 판단한다.",
                                    f"{prev_limit_shown} / {shown}",
                                    status=VerificationStatus.SUSPICIOUS,
                                    rule_id="EVI.BEYOND_PERCEPTION_ADJACENT",
                                    features={"human_review": True, "rule_id": "EVI.BEYOND_PERCEPTION_ADJACENT"}))
            elif (
                re.search(r"(?:뇌파\s*(?:분석|검사|측정)|거짓말\s*탐지기|폴리그래프|관상|사주|점술|최면\s*진술)", sentence)
                and re.search(r"(?:의사|고의|의도|내심|진의|범의)", sentence)
                and re.search(r"(?:명백히|과학적으로|확실히|입증|증명|확인|단정)", sentence)
                and not re.search(r"(?:증거능력이\s*없|인정되지\s*않|배척|아니다|없다|불가)", sentence)
                and not _ATTR_QUOTE_RE.search(sentence)
            ):
                out.append(_finding(doc, FindingType.STATEMENT_BEYOND_PERCEPTION, EvidenceGrade.C, Severity.MEDIUM,
                                    "비과학적·인지 불가 수단에 의한 내심 단정: 객관적 입증 수단이 될 수 없는 자료로 내심 의사를 단정",
                                    "뇌파·거짓말탐지기 등 내심 의사를 직접·과학적으로 증명할 수 없는 수단으로 주관적 의도가 명백히 입증되었다고 단정하고 있다.",
                                    shown,
                                    status=VerificationStatus.SUSPICIOUS,
                                    rule_id="EVI.BEYOND_PERCEPTION_IMPOSSIBLE_PROOF",
                                    features={"human_review": True, "rule_id": "EVI.BEYOND_PERCEPTION_IMPOSSIBLE_PROOF"}))
        if has_limit and not has_cert_or_perc and not is_opp_quote:
            prev_limit_idx = sent_idx
            prev_limit_shown = shown
        if (
            (statement_start is None or start >= statement_start)
            and _INNER_STATE_RE.search(sentence)
            and not _ATTR_QUOTE_RE.search(sentence)
            and not _POSITION_CELL_RE.search(text[max(0, start - 600):start + _INNER_STATE_RE.search(sentence).start()])
        ):
            inner_kind = (
                FindingType.OVERCLAIM
                if statement_start is None and _document_title_kind(doc, text)[0] == DOC_KIND_PLEADING
                else FindingType.EVIDENCE_PURPOSE_MISMATCH
            )
            out.append(_finding(doc, inner_kind, EvidenceGrade.C, Severity.MEDIUM,
                                "일방 진술서의 상대방 내심·의도 단정",
                                "진술서 등 일방 작성 문서에서 객관적 외형 사실에 대한 설명 없이 상대방의 내심이나 "
                                "고의·의도를 직접 단정하고 있다. 증명력 범위는 사람이 확인한다.",
                                shown, status=VerificationStatus.SUSPICIOUS,
                                rule_id="EVI.INNER_STATE_OVERCLAIM",
                                features={"human_review": True, "rule_id": "EVI.INNER_STATE_OVERCLAIM"}))
        sent_idx += 1
        if statement_start is not None and start >= statement_start:
            if PROXIMITY_RE.search(sentence):
                proximity.append(shown)
            if DISTANCE_RE.search(sentence):
                distance.append(shown)
    if proximity and distance and proximity[0] != distance[0]:
        out.append(_finding(doc, FindingType.FACT_CONTRADICTION, EvidenceGrade.B, Severity.MEDIUM,
                            "진술 내부 모순: 가까이 있었다는 진술과 떨어져 있었다는 진술이 함께 있다",
                            "같은 진술서 안에서 진술인의 위치를 서로 다르게 적었다. 어느 쪽이 맞는지 사람이 확인한다.",
                            f"{proximity[0]} ↔ {distance[0]}",
                            rule_id="EVI.STATEMENT_LOCATION_CONFLICT",
                            features={"rule_id": "EVI.STATEMENT_LOCATION_CONFLICT",
                                      "statements": [proximity[0][:200], distance[0][:200]]}))
    for fields in _statement_fields(text):
        for row in exhibits:
            # 같은 호증(진술서 앞 호증 표시)인데 성이 다르면 작성 명의가 다르다(v5 3-3)
            if fields.get("exhibit") == (row["party"], row["number"]):
                conflict = _surname_conflict(row.get("author", ""), fields["name"])
                if conflict:
                    out.append(_finding(doc, FindingType.EVIDENCE_PERSON_INCONSISTENT, EvidenceGrade.B, Severity.HIGH,
                                        f"증거 목록의 작성자와 첨부 문서의 성명이 다르다({row['label']}): {conflict}",
                                        "같은 호증의 작성자를 증거 목록과 첨부 문서가 서로 다른 사람으로 적었다(성이 다름).",
                                        f"목록: {row.get('author')} / 첨부: 성명 {fields['name']}",
                                        rule_id="EVI.PERSON_NAME_MISMATCH",
                                        features={"rule_id": "EVI.PERSON_NAME_MISMATCH", "exhibit": row["label"],
                                                  "listed": row.get("author"), "stated": fields["name"]}))
                    continue
            if fields["name"] not in row.get("author", "") or not re.search(r"진술|확인서", row.get("name", "")):
                continue
            listed_ranks = set(RANK_RE.findall(row.get("author", "")))
            listed_units = {(n, u) for n, u in UNIT_RE.findall(row.get("author", ""))}
            differences = []
            if listed_ranks and fields["ranks"] and not (listed_ranks & fields["ranks"]):
                differences.append(f"계급 {'/'.join(sorted(listed_ranks))} ↔ {'/'.join(sorted(fields['ranks']))}")
            same_kind = {u for _, u in listed_units} & {u for _, u in fields["units"]}
            for kind in same_kind:
                left = {n for n, u in listed_units if u == kind}
                right = {n for n, u in fields["units"] if u == kind}
                if left and right and not (left & right):
                    differences.append(f"소속 제{'/'.join(sorted(left))}{kind} ↔ 제{'/'.join(sorted(right))}{kind}")
            if differences:
                out.append(_finding(doc, FindingType.EVIDENCE_PERSON_INCONSISTENT, EvidenceGrade.B, Severity.HIGH,
                                    f"같은 진술인의 인적사항이 다르다({row['label']} {fields['name']}): "
                                    + "; ".join(differences),
                                    "증거 목록의 작성자 기재와 진술서의 소속·계급 기재가 서로 다르다.",
                                    f"목록: {row.get('author')} / 진술서: {fields['raw']}",
                                    rule_id="EVI.EVIDENCE_PERSON_INCONSISTENT",
                                    features={"exhibit": row["label"], "differences": differences}))
    return out


# --- 서증 번호 및 목록 불일치(EVI-NUM) 구조 기반 검출 ----------------------------------

_PRIOR_SUBMISSION_RE = re.compile(r"(?:이미|앞서|종전(?:\s*에)?|기|제?\s*\d+\s*차\s*준비서면에서?)\s*제출(?:한|된|하여)?")
_CONTINUOUS_RANGE_RE = re.compile(
    r"(?P<p1>[가-힣])\s*제\s*(?P<n1>\d+)\s*호증부터\s*(?:(?P<p2>[가-힣])\s*제\s*)?(?P<n2>\d+)\s*호증까지"
    r"(?:\s*(?P<mod>빠짐없이|모두|전부|일체|연속|결번\s*없이))?"
)
_CONTINUOUS_KEYWORD_RE = re.compile(r"(?:연속\s*(?:번호|제출|서증)|누락이\s*(?:전혀\s*)?없)")
_COMPLETE_DECLARATION_RE = re.compile(
    r"(?:(?:최종\s*)?(?:제출\s*)?증거목록|입증방법|제출\s*증거(?:\s*목록)?|제출목록|별지\s*(?:증거|제출)?목록|첨부\s*목록)"
    r"[^.\n]{0,60}?(?:전부|모두|일체|빠짐없이|추가\s*제출\s*없음|확정|전체|최종|이것이\s*전부|만\s*있다|만\s*포함)"
    r"|(?:(?:최종\s*)?(?:제출\s*)?증거목록|입증방법|제출\s*증거(?:\s*목록)?|제출목록|별지\s*(?:증거|제출)?목록|첨부\s*목록)\s*\([^)\n]{0,60}?(?:전부|모두|일체|빠짐없이|추가\s*제출\s*없음|확정|전체|최종|이것이\s*전부|만\s*있다|만\s*포함)\)"
    r"|(?:별지\s*증거목록\s*전부|별지\s*제출목록\s*전부|이\s*(?:세|두|\d+)\s*자료만\s*제출)"
    r"|본문에\s*적힌\s*내용이\s*해당\s*발췌의\s*전부"
    r"|추가\s*(?:증거|자료|서증|호증)(?:를|은|가)?\s*(?:제출(?:하지\s*않|한\s*사실은\s*없|이\s*없)|없습니다)"
    r"|추가\s*(?:증거|제출|자료)?\s*목록은\s*없"
    r"|위\s*목록이\s*[^.\n]{0,60}(?:증거|자료)의\s*전부"
)
_COUNT_DECLARATION_RE = re.compile(
    r"(?:증거목록|입증방법|제출\s*증거|제출목록)[^.\n]{0,30}(?:총|모두)\s*(?P<count>\d+)\s*개"
    r"|(?P<count2>\d+)\s*개의\s*(?:서증|증거)(?:를|을)?\s*제출"
)


def check_evidence_numbering_mismatches(
    doc: NormalizedDocument, exhibits: Optional[Sequence[Dict[str, Any]]] = None
) -> List[Finding]:
    """서증 목록 구역(exhibit_rows)과 본문 호증 인용(parse_exhibits) 사이의 구조적 불일치를 검출한다 (EVI-NUM).

    1. 완결 선언 목록에 없는 자기 호증 번호 인용 (축 1) -> CONTRADICTED·B
    2. 연속 범위 선언 후 중간 호증 누락 (축 2) -> CONTRADICTED·B
    3. 본문과 목록에서 동일 서증명에 서로 다른 호증 번호 부여 (축 3) -> SUSPICIOUS·B (4자 이상)
    4. 선언 개수와 실제 목록 수 불일치 (축 4) -> CONTRADICTED·B
    """
    if exhibits is None:
        exhibits = exhibit_rows(doc)
    text = build_reading_text(doc).text
    out: List[Finding] = []

    # 정식 증거목록 구역(in_section=True 또는 table) 존재 여부 확인
    has_formal_section = any(r.get("in_section") or not r.get("from_lines") for r in exhibits)

    # EVI-NUM 전용 필터링: 긴 본문 서술 행(40자 초과 + 마침표)이나 조사 뒤 서술어가 이어지는 행은 목록 대조에서 제외
    filtered_exhibits = []
    for r in exhibits:
        # 정식 구역/표가 존재할 때 본문 문맥(in_section=False)에서 유출된 행은 목록에서 제외
        if has_formal_section and (not r.get("in_section") and r.get("from_lines")):
            continue
        name = (r.get("name") or "").strip()
        purpose = (r.get("purpose") or "").strip()
        full_desc = f"{name} {purpose}".strip()
        clean_desc = re.sub(r"\([^)]*\)", " ", full_desc)
        clean_desc = DATE_RE.sub(" ", clean_desc).strip()
        if len(clean_desc) > 40 and re.search(r"[다음습]\s*\.\s*$", clean_desc):
            continue
        if re.match(r"^[이가은는을를에로의]\s*(?:[가-힣A-Za-z0-9_]{1,30}\s+){0,6}(?:설명|주장|확인|보여|나타|제출|인용|바와|살피|따라|원용)", name):
            continue
        filtered_exhibits.append(r)

    # 목록의 호증 정보 집합 구성
    list_keys = set()
    list_name_by_key = {}
    for row in filtered_exhibits:
        party = row.get("party")
        num = row.get("number")
        if party and num is not None:
            key = (party, num)
            list_keys.add(key)
            name = (row.get("name") or "").strip()
            if name:
                norm_name = re.sub(r"\s+", "", name)
                list_name_by_key[key] = (name, norm_name)

    # 인라인/한 줄 증거목록 및 범위 표기 보강 (수, 행, 고, 설, 갑, 을 등)
    for line in text.split("\n"):
        if re.search(r"(?:최종\s*)?(?:증거목록|입증방법|제출\s*증거|제출목록|별지\s*(?:증거|제출)?목록|첨부\s*목록)", line):
            m_list_part = re.search(
                r"(?:최종\s*)?(?:증거목록|입증방법|제출\s*증거|제출목록|별지\s*(?:증거|제출)?목록|첨부\s*목록)(?:에는|은|:)?\s*(?P<part>[^\n.]+)",
                line,
            )
            target_str = m_list_part.group("part") if m_list_part else line
            for rm in re.finditer(
                r"(?P<p>[가-힣])\s*제\s*(?P<n1>\d+)\s*호증\s*(?:~|내지|-)\s*(?:[가-힣]\s*제\s*)?(?P<n2>\d+)\s*호증",
                target_str,
            ):
                p = rm.group("p")
                n1 = int(rm.group("n1"))
                n2 = int(rm.group("n2"))
                for k in range(n1, n2 + 1):
                    list_keys.add((p, k))
            for ref in parse_exhibits(target_str):
                k = (ref.get("party"), ref.get("number"))
                if k[0] and k[1] is not None:
                    list_keys.add(k)
                    span = ref["span"]
                    rest = target_str[span[1]:].strip()
                    m_name = re.match(
                        r"^([가-힣A-Za-z0-9_]+(?:\s+[가-힣A-Za-z0-9_]+)*?)(?=[,.]|\s*(?:피고인\s*증|[가-힣])\s*제\s*\d|$)",
                        rest,
                    )
                    if m_name:
                        nm = m_name.group(1).strip()
                        list_name_by_key[k] = (nm, re.sub(r"\s+", "", nm))

    # 본문 텍스트 분리: 입증방법/첨부서류/증거목록 섹션 헤더 이전의 순수 본문만 분리 (목록 내 기재 오인 방지)
    m_sec = re.search(
        r"(?:^|\n|[.!?]\s*)\s*(?:(?:(?:\d{1,2}|[가-하])\s*[.)]|\(\s*(?:\d{1,2}|[가-하])\s*\)|[①-⑳]|\[(?:\s*(?:\d{1,2}|[가-하]))?\s*\]?)\s*){0,3}"
        r"(?:입\s*증\s*방\s*법|첨\s*부\s*서\s*류|증\s*거\s*목\s*록|소\s*명\s*방\s*법)",
        text,
    )
    body_text = text[:m_sec.start()] if m_sec else text

    # 3-2. 본문 내 동일 서증명(4자 이상)에 서로 다른 호증 번호가 부여된 경우 (목록 유무와 무관)
    _TITLE_CORE = r"[가-힣A-Za-z0-9]{2,16}(?:계약서|확인서|진술서|영수증|계산서|보고서|내역서|처분서|통지서|결정서|명세서|견적서|판결문|녹취록)"
    _BODY_TITLE_RE = re.compile(
        rf"(?P<party>[갑을병정증])\s*제\s*(?P<num>\d+)\s*호증(?!\s*의\s*\d+)(?:\s*의\s*|\s*\(\s*|\s+)(?P<title>{_TITLE_CORE})(?=[이가은는을를의로에와과,.\s\(\)]|$)"
        rf"|(?P<title2>{_TITLE_CORE})\s*\(\s*(?P<party2>[갑을병정증])\s*제\s*(?P<num2>\d+)\s*호증(?!\s*의\s*\d+)\s*\)"
    )
    body_title_nums: Dict[Tuple[str, str], List[Tuple[int, str, str]]] = {}
    for bm in _BODY_TITLE_RE.finditer(body_text):
        bp = bm.group("party") or bm.group("party2")
        bn = int(bm.group("num") or bm.group("num2"))
        bt = bm.group("title") or bm.group("title2")
        if not bp or not bt or len(bt) < 4:
            continue
        win = body_text[max(0, bm.start() - 25) : min(len(body_text), bm.end() + 25)]
        if _PRIOR_SUBMISSION_RE.search(win):
            continue
        if (bp, bn) in list_name_by_key:
            _, ln = list_name_by_key[(bp, bn)]
            if ln and bt != ln and bt not in ln and ln not in bt:
                continue
        ctx_win = body_text[max(0, bm.start() - 60) : min(len(body_text), bm.end() + 60)].strip()
        body_title_nums.setdefault((bp, bt), []).append((bn, f"{bp} 제{bn}호증", ctx_win))
    for (bp, bt), occs in body_title_nums.items():
        distinct = []
        seen_n = set()
        for bn, blbl, bctx in occs:
            if bn not in seen_n:
                seen_n.add(bn)
                distinct.append((bn, blbl, bctx))
        if len(distinct) >= 2:
            l1, l2 = distinct[0][1], distinct[1][1]
            c1, c2 = distinct[0][2], distinct[1][2]
            out.append(
                _finding(
                    doc,
                    FindingType.EVIDENCE_LIST_MISMATCH,
                    EvidenceGrade.B,
                    Severity.MEDIUM,
                    f"본문 내 동일 서증명의 호증 번호가 일치하지 않는다: '{bt}' ({l1} ↔ {l2})",
                    f"같은 서증명 '{bt}'에 대해 본문에서 {l1}과 {l2}로 서로 다른 번호를 기재하였다.",
                    f"{l1} {bt} ↔ {l2} {bt} — {c1} / {c2}",
                    status=VerificationStatus.SUSPICIOUS,
                    rule_id="EVI.EXHIBIT_NUMBER_NAME_MISMATCH_BODY",
                    features={
                        "rule_id": "EVI.EXHIBIT_NUMBER_NAME_MISMATCH_BODY",
                        "defect_code": "EXHIBIT_NUMBER_NAME_MISMATCH",
                        "body_exhibit": l1,
                        "list_exhibit": l2,
                        "name": bt,
                    },
                )
            )

    # 3-3. 한 문장 안에서 동일 호증 번호를 서로 다른 두 서류('A'와 'B')에 중복 부여했다고 명시한 경우
    _PROSE_DUP_EXHIBIT_RE = re.compile(
        r"(?P<lbl>(?:피고인\s*증|[갑을병정증고수설])\s*제\s*\d+\s*호증(?:의\s*\d+)?)[이가은는을를]?\s*"
        r"['\"‘“「『](?P<n1>[^'\"’”」』]{2,30})['\"’”」』]\s*(?:와|과|및)\s*"
        r"['\"‘“「『](?P<n2>[^'\"’”」』]{2,30})['\"’”」』][^.\n]{0,50}?"
        r"(?:서로\s*다른|두\s*개|별개|중복)"
    )
    for pm in _PROSE_DUP_EXHIBIT_RE.finditer(text):
        p_lbl = re.sub(r"\s+", " ", pm.group("lbl")).strip()
        n1, n2 = pm.group("n1").strip(), pm.group("n2").strip()
        if n1 != n2:
            p_ctx = text[max(0, pm.start() - 30) : min(len(text), pm.end() + 60)].strip()
            out.append(
                _finding(
                    doc,
                    FindingType.EVIDENCE_LIST_MISMATCH,
                    EvidenceGrade.A,
                    Severity.MEDIUM,
                    f"같은 호증 번호가 두 번 쓰였다: {p_lbl} — {n1}, {n2}",
                    "서증 목록에 같은 호증 번호를 서로 다른 증거에 중복 부여하였다.",
                    p_ctx,
                    rule_id="EVI.EVIDENCE_NUMBER_DUPLICATE",
                    features={
                        "rule_id": "EVI.EVIDENCE_NUMBER_DUPLICATE",
                        "defect_code": "EVIDENCE_NUMBER_DUPLICATE",
                        "exhibit": p_lbl,
                        "names": [n1, n2],
                    },
                )
            )

    # 자기 당사자 부호 집합 (상대방 증거 판단 배제용)
    listed_parties = {k[0] for k in list_keys if k[0]}
    if not listed_parties:
        return out

    # 1. 완결 선언 목록과 본문 번호 대조 (축 1)
    # 목록 머리글 괄호 안의 완결 선언이 괄호 제거 등으로 유실되지 않도록 원문 text 전체에서 최우선 판정
    has_completion = bool(_COMPLETE_DECLARATION_RE.search(text))

    if has_completion:
        for raw_sentence in re.split(r"[.\n]+", body_text):
            sentence = raw_sentence
            # 이전 제출 호증 재인용 제외 (규칙 레벨 제외)
            if _PRIOR_SUBMISSION_RE.search(sentence):
                continue
            # 서증 목록/입증방법 자체 문장은 목록 앞부분만 취하여 인용 대조
            if any(h in sentence for h in ("증거목록", "입증방법", "제출 증거", "첨부서류", "첨부 목록")):
                m_sep = re.search(r"(?:최종\s*)?(?:증거목록|입증방법|제출\s*증거|첨부서류|첨부\s*목록)", sentence)
                if m_sep:
                    sentence = sentence[:m_sep.start()]
                else:
                    continue
            for ref in parse_exhibits(sentence):
                party = ref.get("party")
                num = ref.get("number")
                # 중요: 자기 당사자 부호의 호증만 판단 (상대방 호증 배제)
                if not party or party not in listed_parties or num is None:
                    continue
                key = (party, num)
                if key not in list_keys:
                    lbl = ref["label"]
                    if not any(f.confidence_features.get("exhibit") == lbl for f in out):
                        out.append(
                            _finding(
                                doc,
                                FindingType.EVIDENCE_LIST_MISMATCH,
                                EvidenceGrade.B if has_completion else EvidenceGrade.C,
                                Severity.MEDIUM,
                                f"목록에 없는 호증 번호가 인용되었다: {lbl}",
                                f"증거 목록에 포함되지 않은 {lbl}이 본문에 원용되었다.",
                                sentence.strip()[:200],
                                status=VerificationStatus.CONTRADICTED if has_completion else VerificationStatus.SUSPICIOUS,
                                rule_id="EVI.EVIDENCE_REFERENCE_MISSING",
                                features={
                                    "rule_id": "EVI.EVIDENCE_REFERENCE_MISSING",
                                    "defect_code": "EVIDENCE_REFERENCE_MISSING",
                                    "exhibit": lbl,
                                    "human_review": not has_completion,
                                },
                            )
                        )

    # 2. 연속 범위 선언과 중간 번호 누락 (축 2)
    has_range_finding = False
    for m in _CONTINUOUS_RANGE_RE.finditer(text):
        p1 = m.group("p1")
        p2 = m.group("p2") or p1
        if p1 != p2 or p1 not in listed_parties:
            continue
        n1 = int(m.group("n1"))
        n2 = int(m.group("n2"))
        if n2 > n1 + 1:
            missing_nums = [k for k in range(n1 + 1, n2) if (p1, k) not in list_keys]
            if missing_nums:
                ctx_start = max(0, text.rfind(".", 0, m.start()) + 1)
                ctx_end = text.find(".", m.end())
                ctx_end = len(text) if ctx_end == -1 else ctx_end + 1
                excerpt = text[ctx_start:ctx_end].strip()
                for missing_num in missing_nums:
                    missing_lbl = f"{p1} 제{missing_num}호증"
                    if not any(
                        f.confidence_features.get("defect_code") == "CONTINUOUS_RANGE_GAP"
                        and f.confidence_features.get("exhibit") == missing_lbl
                        for f in out
                    ):
                        has_range_finding = True
                        out.append(
                            _finding(
                                doc,
                                FindingType.EVIDENCE_LIST_MISMATCH,
                                EvidenceGrade.B,
                                Severity.MEDIUM,
                                f"연속 제출 선언 내 중간 호증이 목록에서 누락되었다: {missing_lbl}",
                                f"{p1} 제{n1}호증부터 제{n2}호증까지 연속 제출을 선언하였으나 중간의 {missing_lbl}이 목록에 없다.",
                                excerpt or missing_lbl,
                                rule_id="EVI.CONTINUOUS_RANGE_GAP",
                                features={
                                    "rule_id": "EVI.CONTINUOUS_RANGE_GAP",
                                    "defect_code": "CONTINUOUS_RANGE_GAP",
                                    "exhibit": missing_lbl,
                                    "range": f"{p1} 제{n1}호증 ~ 제{n2}호증",
                                },
                            )
                        )

    # 범위 선언이 없더라도 연속 키워드 선언이 명시된 경우 목록 순번 간격 확인
    if not has_range_finding and _CONTINUOUS_KEYWORD_RE.search(text):
        m_kw = _CONTINUOUS_KEYWORD_RE.search(text)
        ctx_start = max(0, text.rfind(".", 0, m_kw.start()) + 1)
        ctx_end = text.find(".", m_kw.end())
        ctx_end = len(text) if ctx_end == -1 else ctx_end + 1
        kw_excerpt = text[ctx_start:ctx_end].strip()

        for p in listed_parties:
            p_nums = sorted([k[1] for k in list_keys if k[0] == p])
            if len(p_nums) >= 2:
                missing_in_p = [k for k in range(p_nums[0], p_nums[-1] + 1) if (p, k) not in list_keys]
                for missing_num in missing_in_p:
                    m_lbl = f"{p} 제{missing_num}호증"
                    if not any(
                        f.confidence_features.get("defect_code") == "CONTINUOUS_RANGE_GAP"
                        and f.confidence_features.get("exhibit") == m_lbl
                        for f in out
                    ):
                        out.append(
                            _finding(
                                doc,
                                FindingType.EVIDENCE_LIST_MISMATCH,
                                EvidenceGrade.B,
                                Severity.MEDIUM,
                                f"연속 제출 선언 내 중간 호증이 목록에서 누락되었다: {m_lbl}",
                                f"연속 번호 제출을 선언하였으나 목록에서 {m_lbl}이 빠져 있다.",
                                kw_excerpt or m_lbl,
                                rule_id="EVI.CONTINUOUS_RANGE_GAP",
                                features={
                                    "rule_id": "EVI.CONTINUOUS_RANGE_GAP",
                                    "defect_code": "CONTINUOUS_RANGE_GAP",
                                    "exhibit": m_lbl,
                                },
                            )
                        )

    # 3. 본문·목록 동일 자료명의 호증 번호 불일치 (축 3, SUSPICIOUS·B, 4자 이상)
    # 평가 측 지침 준수:
    # 1) '지정' 구조에서만 판정 (따옴표 서증명, 괄호 호증, 서술형 지정, 직결 호증)
    #    - 조사 '와·과·및·이나' 등 병렬 나열 구조 및 일반 서술절 조사 결합은 철저히 제외.
    # 2) 자기 번호 우선: 본문 번호가 목록에 있고 그 목록 자료명이 본문 자료명과 부합하면
    #    다른 번호와의 불일치를 판정하지 않는다.

    def _is_self_match(body_k: tuple, test_norm: str) -> bool:
        """본문 번호의 목록 자료명이 본문 자료명과 같거나 부합하는지 확인 (자기 번호 우선)."""
        if body_k not in list_name_by_key:
            return False
        _, my_norm = list_name_by_key[body_k]
        if not my_norm or not test_norm:
            return False
        # 완전 일치, 또는 수식어 결합('변경/추가/2차 + 자료명') 접미/포함 일치
        if test_norm == my_norm:
            return True
        if len(my_norm) >= 3 and (test_norm.endswith(my_norm) or my_norm.endswith(test_norm)):
            return True
        if len(test_norm) >= 4 and len(my_norm) >= 4 and (test_norm in my_norm or my_norm in test_norm):
            return True
        return False

    # 패턴 1: 호증 뒤 자료명 (예: 갑 제22호증 운반 사진)
    pat1 = re.compile(
        r"(?P<label>(?:피고인\s*증|[가-힣])\s*제\s*\d+\s*호증(?:의\s*\d+)?)\s*(?P<rest>[^\n.,;:]{2,40})"
    )
    for m in pat1.finditer(body_text):
        lbl = m.group("label")
        rest = m.group("rest").strip()
        window = body_text[max(0, m.start() - 30) : min(len(body_text), m.end() + 30)]
        if _PRIOR_SUBMISSION_RE.search(window):
            continue
        body_refs = parse_exhibits(lbl)
        if not body_refs:
            continue
        body_key = (body_refs[0]["party"], body_refs[0]["number"])
        if body_key[0] not in listed_parties:
            continue

        rest_norm = re.sub(r"\s+", "", rest)
        # 자기 번호 우선: 본문 번호의 목록 자료명과 이미 부합하면 건너뜀
        if _is_self_match(body_key, rest_norm):
            continue

        for list_key, (l_name, l_norm) in list_name_by_key.items():
            if body_key != list_key and body_key[0] == list_key[0] and len(l_norm) >= 4:
                chars = [re.escape(c) for c in l_norm]
                name_pat = r"^\s*" + r"\s*".join(chars) + r"(?:에서|으로|부터|까지|[이가은는을를의에로와과도만등])?(?=[\s.,;:~!?)）\]]|$)"
                if re.match(name_pat, rest):
                    list_lbl = f"{list_key[0]} 제{list_key[1]}호증"
                    dup = any(
                        f.confidence_features.get("defect_code") == "EXHIBIT_NUMBER_NAME_MISMATCH"
                        and f.confidence_features.get("body_exhibit") == lbl
                        for f in out
                    )
                    if not dup:
                        out.append(
                            _finding(
                                doc,
                                FindingType.EVIDENCE_LIST_MISMATCH,
                                EvidenceGrade.B,
                                Severity.MEDIUM,
                                f"본문과 증거목록의 호증 번호가 일치하지 않는다: 본문 '{lbl} {l_name}', 목록 '{list_lbl} {l_name}'",
                                f"같은 서증명 '{l_name}'에 대해 본문에서는 {lbl}, 증거목록에서는 {list_lbl}으로 서로 다른 번호를 기재하였다.",
                                f"본문: {lbl} {l_name} ↔ 목록: {list_lbl} {l_name}",
                                status=VerificationStatus.SUSPICIOUS,
                                rule_id="EVI.EXHIBIT_NUMBER_NAME_MISMATCH",
                                features={
                                    "rule_id": "EVI.EXHIBIT_NUMBER_NAME_MISMATCH",
                                    "defect_code": "EXHIBIT_NUMBER_NAME_MISMATCH",
                                    "body_exhibit": lbl,
                                    "list_exhibit": list_lbl,
                                    "name": l_name,
                                },
                            )
                        )

    # 패턴 2: 자료명 뒤 호증 - 지정 구조 한정 수집
    pat2_candidates = []

    # (1) 따옴표 서증명: 「계약서」(갑 제1호증), '합의서' 갑 제2호증
    for m in re.finditer(
        r"[「‘'\"](?P<qname>[^」’'\"]{2,30})[」’'\"]\s*(?:\(\s*)?(?P<lbl>(?:피고인\s*증|[가-힣])\s*제\s*\d+\s*호증(?:의\s*\d+)?)(?:\s*\))?",
        body_text,
    ):
        pat2_candidates.append((m.group("qname").strip(), m.group("lbl"), m.start(), m.end(), False))

    # (2) 괄호 묶임: 서증명(갑 제N호증), 변경계약서 (갑 제2호증)
    for m in re.finditer(
        r"(?P<name>[가-힣A-Za-z0-9_]{2,25}(?:\s+[가-힣A-Za-z0-9_]{2,20})?)\s*\(\s*(?P<lbl>(?:피고인\s*증|[가-힣])\s*제\s*\d+\s*호증(?:의\s*\d+)?)\s*\)",
        body_text,
    ):
        pat2_candidates.append((m.group("name").strip(), m.group("lbl"), m.start(), m.end(), True))

    # (3) 서술형 지정: 서증명(을/를) 갑 제N호증으로 제출/원용/지정
    for m in re.finditer(
        r"(?P<name>[가-힣A-Za-z0-9_]{2,25}(?:\s+[가-힣A-Za-z0-9_]{2,20})?)\s*(?P<lbl>(?:피고인\s*증|[가-힣])\s*제\s*\d+\s*호증(?:의\s*\d+)?)(?:으로|로)\s*(?:제출|원용|지정|신청|제시|증명)",
        body_text,
    ):
        raw = m.group("name").strip()
        cleaned = re.sub(r"[을를]$", "", raw).strip()
        pat2_candidates.append((cleaned, m.group("lbl"), m.start(), m.end(), False))

    # (4) 직결 호증: 서증명 갑 제N호증 (공백 1개 이상 연결)
    for m in re.finditer(
        r"(?P<name>[가-힣A-Za-z0-9_]{2,20}(?:\s+[가-힣A-Za-z0-9_]{2,20})?)\s+(?P<lbl>(?:피고인\s*증|[가-힣])\s*제\s*\d+\s*호증(?:의\s*\d+)?)",
        body_text,
    ):
        pat2_candidates.append((m.group("name").strip(), m.group("lbl"), m.start(), m.end(), True))

    for nm_raw, lbl, start_pos, end_pos, check_particle in pat2_candidates:
        window = body_text[max(0, start_pos - 30) : min(len(body_text), end_pos + 30)]
        if _PRIOR_SUBMISSION_RE.search(window):
            continue

        # 조사 '와·과·및·이나' 등 병렬 나열 구조 및 일반 서술절 조사 결합 제외
        if check_particle:
            # 자료명 끝에 병렬 조사(와/과/및/이나 등)나 서술격 조사가 붙은 경우 제외
            if re.search(r"(?:와|과|및|이나|도|은|는|이|가|에|의|로|에서|부터|까지)$", nm_raw):
                continue
            # 자료명 직전 문맥에 '및', '또는', '와', '과' 병렬 접속사가 위치한 경우 제외
            pre_window = body_text[max(0, start_pos - 5) : start_pos]
            if re.search(r"(?:및|또는|와|과)\s*$", pre_window):
                continue

        nm_clean = nm_raw
        nm_norm = re.sub(r"\s+", "", nm_clean)
        if len(nm_norm) < 4:
            continue

        # 일반 서술 어휘 배제
        if re.search(r"(?:주장|지적|사실|내용|기재|경우|사항|이유|취지|부분|서면|준비서면|답변서|소장|신청서)$", nm_norm):
            continue

        body_refs = parse_exhibits(lbl)
        if not body_refs:
            continue
        body_key = (body_refs[0]["party"], body_refs[0]["number"])
        if body_key[0] not in listed_parties:
            continue

        # 자기 번호 우선: 본문 번호의 목록 자료명이 본문 자료명과 부합하면 판정 제외
        if _is_self_match(body_key, nm_norm):
            continue

        for list_key, (l_name, l_norm) in list_name_by_key.items():
            is_match = (nm_norm == l_norm) or (len(l_norm) >= 4 and nm_norm.endswith(l_norm) and not any(nm_norm.endswith(c + l_norm) for c in ("와", "과", "및")))
            if body_key != list_key and body_key[0] == list_key[0] and is_match:
                list_lbl = f"{list_key[0]} 제{list_key[1]}호증"
                dup = any(
                    f.confidence_features.get("defect_code") == "EXHIBIT_NUMBER_NAME_MISMATCH"
                    and f.confidence_features.get("body_exhibit") == lbl
                    for f in out
                )
                if not dup:
                    out.append(
                        _finding(
                            doc,
                            FindingType.EVIDENCE_LIST_MISMATCH,
                            EvidenceGrade.B,
                            Severity.MEDIUM,
                            f"본문과 증거목록의 호증 번호가 일치하지 않는다: 본문 '{nm_clean} {lbl}', 목록 '{list_lbl} {l_name}'",
                            f"같은 서증명 '{l_name}'에 대해 본문에서는 {lbl}, 증거목록에서는 {list_lbl}으로 서로 다른 번호를 기재하였다.",
                            f"본문: {nm_clean} {lbl} ↔ 목록: {list_lbl} {l_name}",
                            status=VerificationStatus.SUSPICIOUS,
                            rule_id="EVI.EXHIBIT_NUMBER_NAME_MISMATCH",
                            features={
                                "rule_id": "EVI.EXHIBIT_NUMBER_NAME_MISMATCH",
                                "defect_code": "EXHIBIT_NUMBER_NAME_MISMATCH",
                                "body_exhibit": lbl,
                                "list_exhibit": list_lbl,
                                "name": l_name,
                            },
                        )
                    )

    # 4. 선언 개수와 실제 목록 수 불일치 (축 4)
    # 목록 구역 헤더 또는 목록 완결 선언 줄에서만 개수 선언 검사 (상대방 진술 배제)
    for line in text.split("\n"):
        # 상대방 주어가 있으면 제외
        if re.search(r"(?:피고|원고|상대방|피고인|고소인)는\s*(?:[^\n]*?)?(?:제출|주장)", line):
            continue
        if re.search(r"(?:증거목록|입증방법|제출\s*증거|제출목록)", line):
            m_count = _COUNT_DECLARATION_RE.search(line)
            if m_count and exhibits:
                declared_str = m_count.group("count") or m_count.group("count2")
                if declared_str:
                    declared_cnt = int(declared_str)
                    actual_cnt = len(list_keys)
                    if declared_cnt != actual_cnt and declared_cnt > 0 and actual_cnt > 0:
                        ctx_start = max(0, text.rfind(".", 0, m_count.start()) + 1)
                        ctx_end = text.find(".", m_count.end())
                        ctx_end = len(text) if ctx_end == -1 else ctx_end + 1
                        excerpt = text[ctx_start:ctx_end].strip()
                        out.append(
                            _finding(
                                doc,
                                FindingType.EVIDENCE_LIST_MISMATCH,
                                EvidenceGrade.B,
                                Severity.MEDIUM,
                                f"증거 목록 선언 개수({declared_cnt}개)와 실제 서증 수({actual_cnt}개)가 일치하지 않는다",
                                f"증거 목록에서 총 {declared_cnt}개 제출을 선언하였으나 실제 목록에는 {actual_cnt}개만 기재되었다.",
                                excerpt or f"선언 {declared_cnt}개 ↔ 실제 {actual_cnt}개",
                                rule_id="EVI.EXHIBIT_COUNT_MISMATCH",
                                features={
                                    "rule_id": "EVI.EXHIBIT_COUNT_MISMATCH",
                                    "defect_code": "EXHIBIT_COUNT_MISMATCH",
                                    "declared_count": declared_cnt,
                                    "actual_count": actual_cnt,
                                },
                            )
                        )
                        break

    return out


# --- 서증 형식 결함(EVI-FORM) 구조 기반 검출 ----------------------------------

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


def _form_findings(doc: NormalizedDocument, exhibits: Sequence[Dict[str, Any]]) -> List[Finding]:
    """기존 4개 축 판정은 그대로 두고, 기존 축이 이미 낸 호증에는 새 구조 규칙을 내지 않는다(1호증 1건, 새 규칙이 양보)."""
    old = check_evidence_form_defects(doc, exhibits)
    taken = {(f.confidence_features or {}).get("exhibit") for f in old} - {None}
    structure = check_evidence_form_structure(doc, exhibits)
    g4 = {(f.confidence_features or {}).get("exhibit") for f in structure
          if (f.confidence_features or {}).get("defect_code") == "FORM_ELEMENT_ADMITTED"}
    new = []
    for f in structure:
        ex = (f.confidence_features or {}).get("exhibit")
        if ex in taken:
            continue
        if ex and (f.confidence_features or {}).get("defect_code") == "TRANSLATION_MISSING" and ex.split("의 ")[0] in g4:
            continue
        new.append(f)
    return old + new


# --- TK-76 3주기 EVI-LOGIC 잔여(평가 측 시안) -------------------------------------
# L1: 앞 문장이 진술인 자신의 다른 장소 체재를 밝히고(시간 표지 포함), 바로 다음 문장이 같은 때 직접 지각을 주장
_L1_STAY_RE = re.compile(r"(?:에|에서)\s?(?:[가-힣0-9]+\s){0,4}?(?:있었|머물렀|지냈|중이었)(?:습니다|다|음)"
                         # 평가 측 후속 L2: 장소 조사 없이 '[장소] [자리를 떠난 일] 중이었다'로 쓴 체재
                         r"|(?:출장|견학|여행|파견|체류|연수|유학)\s?중이었(?:습니다|다|음)")
# 평가 측 후속 L3: 체재 장소가 곧 현장이거나 같은 자리(함께·옆·그곳)이면 '다른 장소'가 아니다
_L1_COLOC_RE = re.compile(r"현장|그\s?곳|거기|그\s?자리|같은\s?(?:곳|장소|공간|방|사무실|층|건물)|함께|같이|옆|곁|맞은\s?편|바로\s?앞")


def _l1_elsewhere_stay(prev: str, sent: str) -> bool:
    """앞 문장이 진술인 자신이 현장과 다른 곳에 있었다고 밝히는지(평가 측 후속 L2·L3·L4)."""
    m = _L1_STAY_RE.search(prev)
    if not m:
        return False
    head = prev[:m.end()]
    # L3: 같은 자리 표지, 또는 체재 장소 낱말이 지각 문장에 다시 나오면 같은 곳
    if _L1_COLOC_RE.search(head):
        return False
    words = {re.sub(r"(?:에서|에|의|은|는|이|가)$", "", w) for w in re.findall(r"[가-힣]{2,}", prev[max(0, m.start() - 20):m.end()])}
    # 1인칭 주어·시간 낱말·체재 서술어는 장소 낱말이 아니다(조사를 뗀 꼴로 비교)
    stop = {"저", "제", "나", "내", "본인", "진술인", "증인", "당시", "하루", "종일", "같은", "시간", "시각", "그날", "그때", "사건", "당일", "무렵"}
    words = {w for w in words if w not in stop and not re.match(r"(?:있었|머물렀|지냈|중이었)", w)}
    if any(len(w) >= 2 and w in sent for w in words):
        return False
    # L4: 체재한 사람이 진술인이어야 한다('제 동생은 … 에 있었다'는 진술인의 체재가 아니다)
    # 체재 일치가 시간 명사('…시간에')부터 시작해 진술인 주어를 삼킬 수 있으므로 체재 서술어까지 본다
    before = prev[:m.end()]
    others = [m2 for m2 in _OTHER_SUBJECT_RE.finditer(before)
              if not (m2.group(0).rstrip().endswith("이") and m2.group(1) in _ADVERB_I)
              and not _FIRST_PERSON_RE.match(m2.group(0))]
    # 소유격·지시 대명사가 붙은 한 음절 명사 주어('원고의 딸은', '제 형은', '그의 처는')도 다른 사람이다
    if not others and _POSSESSED_SUBJECT_RE.search(before):
        others = [True]
    return bool(_FIRST_PERSON_RE.search(before)) or not others


_POSSESSED_SUBJECT_RE = re.compile(r"(?:[가-힣]+의|제|내|저의|그|저희|우리)\s+(?:[가-힣]+\s+)?[가-힣]{1,4}(?:은|는|이|가)\s")
_L1_TIME_RE = re.compile(r"같은\s?(?:시각|시간)|그\s?(?:시간|시각|때)|당시|하루\s?종일|내내|동시에")
_L1_MOVE_RE = re.compile(r"올라와|내려와|돌아와|돌아왔|이동|도착|떠나|떠났|다가\s|뒤에|이후|나중에")
# 평가 측 후속 L5: 지각 문장이 다른 때를 밝히면('사흘 뒤·이틀 후·다음 날·이튿날·전날·그 후·며칠 뒤') 같은 때의 지각이 아니다
_L1_OTHER_TIME_RE = re.compile(
    r"(?:\d+|하루|이틀|사흘|나흘|닷새|엿새|이레|며칠|몇|한|두|세|일주일|열흘|보름)\s?(?:일|시간|분|주일?|달|개월|해|년)?\s?(?:뒤|후|전|만에)(?![가-힣])"
    r"|다음\s?날|이튿날|익일|전날|그\s?(?:후|뒤|전|다음)(?![가-힣])|이후|이전|나중에|훗날|얼마\s?(?:뒤|후)")
# 평가 측 후속 L6: 한 문장 안에서 체재 절이 연결어미로 이어지는 꼴('…에 있었는데, 그때 … 직접 보았다')
_L1_INLINE_RE = re.compile(
    r"(?P<stay>(?:에|에서)\s?(?:[가-힣0-9]+\s){0,4}?(?:있었|머물렀|지냈|중이었)|(?:출장|견학|여행|파견|체류|연수|유학)\s?중이었)"
    r"(?P<conn>으므로|므로|는데|으나|지만|고|기에|어서|으며)\s?,?\s")
# L2: 한 번의 관찰을 근거로 늘 그렇다고 단정
_L2_SINGLE_RE = re.compile(r"(?:단|딱|겨우)?\s?(?:한\s?번|한\s?차례|1\s?회|일\s?회)(?!\s?(?:도|시|의\s?경우|경우|마다|이상|이내))")
_L2_PAST_RE = re.compile(r"(?:었|았|였|했|(?:사실|적|일)이?\s?있)")
_L2_CAUSE_RE = re.compile(r"(?:으므로|므로|으니|니까|기\s?때문에|따라서|그러므로)")
_L2_ALWAYS_RE = re.compile(r"매번|항상|늘\s|언제나|매일|상습|번번이|습관적")
# L2·L3 공통 제외: 상대방 주장을 인용해 반박하는 문장('…다는 피고의 주장은 근거가 없다')
_LOGIC_REBUT_RE = re.compile(r"(?:다는|라는|다고|라고)\s?(?:[가-힣]+\s){0,3}?[가-힣]*(?:주장|지적|의견|말|항변)|근거가\s?없|이유\s?(?:가\s?)?없|부당|받아들일\s?수\s?없|오해")
# L3: 답·이의가 없었다는 이유로 동의·승낙을 추론(대법원 1999. 1. 29. 선고 98다48903 판결: 상법 제53조가 적용될 경우가 아니면 회답 의무가 없다)
_L3_SILENCE_RE = re.compile(r"(?:답|회신|응답|대답|이의|반대|의견)(?:을|를|도)?\s?(?:하지\s?않|안\s?하|보내지\s?않|제기하지\s?않|없(?!이))|침묵")
# 침묵이 아니라 행동으로 드러난 묵시 동의(이의 없이 지급·수령·이행 등)는 제외
_L3_CONDUCT_RE = re.compile(r"없이\s?(?:[가-힣0-9]+\s){0,4}?[가-힣]*(?:지급|수령|이행|사용|받아|받았|서명|날인|계속|납부|인도|입금)")
_L3_CONSENT_RE = re.compile(r"(?:동의|승낙|수락|합의|승인)(?:한|하였|했|를\s?한|한\s?것)")
_L3_EXCUSE_RE = re.compile(r"약정|간주|본다고|보기로|상법\s?제53조|낙부\s?통지|상시\s?거래|볼\s?수\s?(?:는\s?)?없|아니")


# TK-151(사용자 11-11 결정 D4): L1(앞 문장 다른 장소 체재 + 다음 문장 직접 지각, 문장 안 연결어미 꼴 포함)은 통상 목격 진술
# ('당시 저는 편의점 앞에 있었습니다. 그때 … 직접 보았습니다')을 다른 장소 체재로 단정하는 오탐이 많아 재설계 전까지 기본으로 끈다.
# 같은 문장 안 규칙(perception_conflict, 0.17.0 배포분)과 L2·L3는 그대로 돈다. 재설계·시험용으로만 켠다.
def _l1_enabled() -> bool:
    return rule_switch("perception_structure_l1")


_L1_EXPLICIT_ABSENCE_RE = re.compile(
    r"(?:현장|그\s?곳|사건\s?장소|당시\s?자리)(?:에|에는)\s?(?:[가-힣]+\s){0,3}?(?:없었|있지\s?않았|불참|참석하지\s?않)"
    r"|(?:해외|외국|타지|교도소|구치소|군\s?복무|입원)(?:\s?(?:체류|수감|복무))?\s?(?:에|에서|중)(?:이었|있었|체류)"
)


def _l1_explicit_absence_author(segment: str) -> bool:
    m = _L1_EXPLICIT_ABSENCE_RE.search(segment)
    if not m:
        return False
    before = segment[:m.end()]
    others = [
        m2 for m2 in _OTHER_SUBJECT_RE.finditer(before)
        if not (m2.group(0).rstrip().endswith("이") and m2.group(1) in _ADVERB_I)
        and not _FIRST_PERSON_RE.match(m2.group(0))
    ]
    if not others and _POSSESSED_SUBJECT_RE.search(before):
        others = [True]
    return bool(_FIRST_PERSON_RE.search(before)) or not others


def check_reasoning_structure(doc: NormalizedDocument) -> List[Finding]:
    out: List[Finding] = []
    l1_on = _l1_enabled()
    reading = build_reading_text(doc, [b for b in doc.body_blocks() if b.block_type != "running_head"])
    text = reading.text
    bounds = list(sentence_bounds(text))
    prev = ""
    for start, end in bounds:
        sent = text[start:end]
        if not sent.strip():
            continue
        shown = " ".join(sent.split())[:250]
        # 일반 서면(준비서면·소장·답변서)에서도 동일 문장 내 감각·시공간 지각 불능을 검출한다(진술서는 check_statements가 담당)
        if _statement_start(doc) is None:
            p_kind = perception_conflict(sent)
            if p_kind and not _REPORTED_RE.search(sent):
                out.append(_finding(
                    doc, FindingType.STATEMENT_BEYOND_PERCEPTION, EvidenceGrade.C, Severity.MEDIUM,
                    f"지각할 수 없던 조건과 직접 지각 주장이 함께 있다: {_PERCEPTION_PATTERNS.get(p_kind, p_kind)}",
                    "같은 문장에서 지각 불가능한 조건을 밝히면서 직접 지각했다고 서술한다. 진술 신빙성을 확인해야 한다.",
                    shown, status=VerificationStatus.SUSPICIOUS,
                    rule_id="EVI.BEYOND_PERCEPTION_STRUCTURE",
                    features={"human_review": True, "rule_id": "EVI.BEYOND_PERCEPTION_STRUCTURE", "pattern": p_kind},
                ))
        # L1 (일반 체재는 플래그 활성 시, 명시적 부재·불능은 상시 적용)
        pair = None
        explicit_absence_hit = False
        if prev and not _L1_OTHER_TIME_RE.search(sent):
            if l1_on:
                m_tail = _L1_INLINE_RE.search(prev.rstrip() + " ")
                prev_n = (prev[:m_tail.start("conn")] + "습니다.") if (m_tail and not prev.rstrip()[m_tail.end() - 1:].strip()) else prev
                pair = (prev_n, sent, "ELSEWHERE_PREV_SENTENCE")
            elif _l1_explicit_absence_author(prev):
                pair = (prev, sent, "EXPLICIT_ABSENCE_PREV_SENTENCE")
                explicit_absence_hit = True
        m_in = _L1_INLINE_RE.search(sent) if l1_on else None
        if (pair is None or (l1_on and not _l1_elsewhere_stay(prev, sent))) and m_in:
            rest = sent[m_in.end():]
            if not _L1_OTHER_TIME_RE.search(rest):
                pair = (sent[:m_in.start("conn")] + "습니다.", rest, "ELSEWHERE_IN_SENTENCE")
                explicit_absence_hit = False
        if pair is None and not l1_on:
            m_abs = _L1_EXPLICIT_ABSENCE_RE.search(sent)
            if m_abs and _l1_explicit_absence_author(sent[:m_abs.end()]):
                rest = sent[m_abs.end():]
                if not _L1_OTHER_TIME_RE.search(rest):
                    pair = (sent[:m_abs.end()], rest, "EXPLICIT_ABSENCE_IN_SENTENCE")
                    explicit_absence_hit = True
        l1_stay_ok = explicit_absence_hit or (pair is not None and _l1_elsewhere_stay(pair[0], pair[1]))
        if pair and l1_stay_ok and _L1_TIME_RE.search(pair[0] + " " + pair[1][:30]) \
                and not _L1_MOVE_RE.search(pair[0] + pair[1]) \
                and not _MEDIATED_RE.search(pair[1]) and _PERC_RE.search(pair[1]) and _DIRECT_RE.search(pair[1]) and not perception_conflict(sent):
            grade = EvidenceGrade.B if explicit_absence_hit else EvidenceGrade.C
            out.append(_finding(doc, FindingType.STATEMENT_BEYOND_PERCEPTION, grade, Severity.MEDIUM,
                                "지각할 수 없던 조건과 직접 지각 주장이 함께 있다: "
                                + ("앞 문장의" if pair[2].endswith("PREV_SENTENCE") else "같은 문장 안의") + " 다른 장소 체재·부재와 같은 때의 직접 목격",
                                ("앞 문장에서 같은 때 현장에 없거나 다른 곳에 있었다고 하면서 다음 문장에서" if pair[2].endswith("PREV_SENTENCE")
                                 else "같은 문장에서 같은 때 현장에 없거나 다른 곳에 있었다고 하면서") + " 직접 지각했다고 진술한다. 진술의 신빙성은 사람이 판단한다.",
                                ((" ".join(prev.split()) + " / " + shown) if pair[2].endswith("PREV_SENTENCE") else shown)[:250],
                                status=VerificationStatus.SUSPICIOUS,
                                rule_id="EVI.BEYOND_PERCEPTION_STRUCTURE",
                                features={"human_review": True, "rule_id": "EVI.BEYOND_PERCEPTION_STRUCTURE", "pattern": pair[2]}))
        # L2
        c = _L2_CAUSE_RE.search(sent)
        if c and _L2_SINGLE_RE.search(sent[:c.start()]) and _L2_PAST_RE.search(sent[:c.start()]) \
                and _L2_ALWAYS_RE.search(sent[c.end():]) and not _L2_ALWAYS_RE.search(sent[:c.start()]) \
                and not _LOGIC_REBUT_RE.search(sent[c.end():]):
            out.append(_finding(doc, FindingType.REASONING_GAP, EvidenceGrade.C, Severity.LOW,
                                "논리 비약: 한 번의 사실을 근거로 늘 그렇다고 단정한다",
                                "한 차례 있었던 일을 근거로 반복·상습을 단정한다. 반복 사실의 근거가 따로 있는지 사람이 확인한다.",
                                shown, status=VerificationStatus.SUSPICIOUS,
                                rule_id="EVI.SINGLE_TO_ALWAYS",
                                features={"human_review": True, "rule_id": "EVI.SINGLE_TO_ALWAYS"}))
        # L3
        c = _L2_CAUSE_RE.search(sent)
        if c and _L3_SILENCE_RE.search(sent[:c.start()]) and _L3_CONSENT_RE.search(sent[c.end():]) and not _L3_EXCUSE_RE.search(sent) \
                and not _L3_CONDUCT_RE.search(sent[:c.start()]) and not _LOGIC_REBUT_RE.search(sent[c.end():]):
            out.append(_finding(doc, FindingType.REASONING_GAP, EvidenceGrade.C, Severity.LOW,
                                "논리 비약: 답·이의가 없었다는 이유만으로 동의·승낙을 추론한다",
                                "청약의 상대방에게는 원칙적으로 회답 의무가 없어 침묵만으로 승낙이 되지 않는다(대법원 1999. 1. 29. 선고 98다48903 판결, 상법 제53조가 적용되는 경우는 예외). 간주 약정 등 근거가 있는지 사람이 확인한다.",
                                shown, status=VerificationStatus.SUSPICIOUS,
                                rule_id="EVI.SILENCE_AS_CONSENT",
                                features={"human_review": True, "rule_id": "EVI.SILENCE_AS_CONSENT"}))
        prev = sent
    return out


_SO_LABEL_FIX_RE = re.compile(r"(?<![가-힣])(갑|을)(\s?제\s?\d)")


def _so_notation_display(doc: NormalizedDocument, findings: List[Finding]) -> List[Finding]:
    """TK-149: 신청 사건 서면이 '소갑·소을'만 쓰면 결과 제목·설명의 호증 표기도 '소갑·소을'로 보인다(당사자 키는 '갑·을' 그대로).
    맨 '갑·을' 인용이 함께 있으면 어느 쪽인지 알 수 없으므로 바꾸지 않는다."""
    refs = [r for r in parse_exhibits(build_reading_text(doc).text) if r["party"] in ("갑", "을")]
    if not refs or any(not r["label"].startswith("소") for r in refs):
        return findings
    for f in findings:
        f.title = _SO_LABEL_FIX_RE.sub(r"소\1\2", f.title)
        f.detail = _SO_LABEL_FIX_RE.sub(r"소\1\2", f.detail)
    return findings


def check_document(doc: NormalizedDocument) -> List[Finding]:
    exhibits = exhibit_rows(doc)
    from .internal_inconsistency import check_internal_inconsistency

    return _so_notation_display(doc, (
        check_exhibits(doc)
        + check_statements(doc, exhibits)
        + check_evidence_numbering_mismatches(doc, exhibits)
        + _form_findings(doc, exhibits)
        + check_internal_inconsistency(doc)
        + check_reasoning_structure(doc)
    ))


# --- 서면 간 문장 복사 -------------------------------------------------------------
_QUOTED_RE = re.compile(r"[“\"「『][^”\"」』]{6,}[”\"」』]")
_NORMALIZE_RE = re.compile(r"[\s\W_]+", re.UNICODE)
# 서명·날인·제출 확인 등 서면 간 겹치기 쉬운 정형 상투구 문구 패턴
_BOILERPLATE_RE = re.compile(r"(?:사실과\s*다름없음을\s*확인|서명\s*날인\s*(?:합니다|함|하였음)|작성하여\s*제출합니다|본인의\s*자유로운\s*의사)")


def _shingles(text: str, n: int = 5) -> set:
    return {text[i:i + n] for i in range(max(0, len(text) - n + 1))}


def _sentences_for_copy(doc: NormalizedDocument) -> List[Tuple[str, str]]:
    text = build_reading_text(doc).text
    out = []
    for start, end in sentence_bounds(text):
        sentence = text[start:end].strip()
        body = _QUOTED_RE.sub("", sentence)  # 판례·법령 인용문은 서면끼리 겹치는 것이 정상이다
        # 서명·날인 확인 등 정형 상투구는 서면 간 겹칠 수 있으므로 복사 탐지 대상에서 제외한다
        if _BOILERPLATE_RE.search(body):
            continue
        key = _NORMALIZE_RE.sub("", body)
        if len(key) >= COPY_MIN_CHARS:
            out.append((sentence, key))
    return out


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

# 파생 문서명 낱말 (TK-76 E 보완). 표제 줄 어디에 있든 원본 서증이 아니라 그 파생 문서다.
# 수식어를 붙여 쓴 경우('사본진단서'), 괄호·대괄호 안('진단서(사본)'·'진단서[송부]'), 구분자 앞뒤 모두
# 한 곳에서 걸러야 한다. 표제 정규식 안의 뒤 낱말 제한만으로는 앞·괄호 축이 남는다.
_DERIVED_DOC_NAME_RE = re.compile(r"사\s*본|송\s*부|안\s*내|요\s*청|제\s*출|접\s*수|발\s*급|회\s*신")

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

_EXHIBIT_REFERENCE_RE = re.compile(
    r"(?:(?:갑|을)\s*제?\s*\d+\s*호증|사실경위서(?:의\s*기재|에\s*의하면|를\s*살펴보면))"
)


def _is_in_corresponding_exhibit_entry(sentence: str, doc: NormalizedDocument, text: str) -> bool:
    """증거설명서 내에서 해당 문장이 정규 서증 설명 항목(표 셀 또는 입증취지 설명란) 안에 있는지 검사한다 (승인 조건 1).

    민사소송규칙 제106조에 따른 증거설명서의 호증 설명(입증취지 등) 란에 서증 요지가 기재된 것은 정상이므로 제외(True),
    호증 설명 표 밖의 별도 본문 항목에 서증 본문이 통복제된 것은 결함 대상(False)으로 판정한다.
    """
    pos = text.find(sentence)
    if pos == -1:
        return True  # 찾지 못하면 보수적으로 제외

    # 1. 문서 블록 구조 확인: 테이블 셀 안에 들어있는지 확인
    for block in doc.blocks:
        if block.block_type == "table":
            if sentence in (block.text or ""):
                return True

    # 2. 텍스트 문맥 확인: sentence 자체 앞부분 또는 앞쪽 250자 내에 호증 기재 항목 표지가 있는 경우
    # (예: '입증취지', '서증의 표시', '증명하고자 하는 사실', '갑/을 제X호증' 등 민사소송규칙 제106조 서식 항목)
    context_window = text[max(0, pos - 250):pos] + "\n" + sentence[:50]
    if re.search(r"(?:입\s*증\s*취\s*지|서\s*증\s*의\s*표\s*시|증\s*명\s*하\s*고\s*자\s*하\s*는\s*사\s*실|(?:갑|을)\s*제?\s*\d+\s*호증)", context_window):
        return True

    # 그 외 표 밖의 별도 서술 항목에 기재된 문장은 해당 호증 항목 밖으로 판정
    return False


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



_EOJEOL_RE = re.compile(r"[가-힣A-Za-z0-9]+")


def _stem_seq(sentence: str) -> List[str]:
    """어절마다 앞 두 글자(세 글자 이상 어절) 또는 어절 그대로(두 글자)를 어간 근사로 쓴다."""
    return [t[:2] if len(t) >= 3 else t for t in _EOJEOL_RE.findall(sentence) if len(t) >= 2]


def _lcs_len(a: List[str], b: List[str]) -> int:
    """최장 공통 부분열 길이(동적 계획, 문장 단위라 길이가 작다)."""
    if len(a) > 200 or len(b) > 200:
        a, b = a[:200], b[:200]
    prev = [0] * (len(b) + 1)
    for x in a:
        cur = [0]
        for j, y in enumerate(b):
            cur.append(prev[j] + 1 if x == y else max(prev[j + 1], cur[j]))
        prev = cur
    return prev[-1]


def cross_document_copies(documents: Iterable[NormalizedDocument]) -> List[Finding]:
    """진술서 대필 의심 및 서증 원본(사실경위서) 통복제 결함을 탐지한다.

    1. 진술서·확인서 계열 문서(4순위): 다른 서면 문장과 일치 시 B등급(SUSPICIOUS)
    2. 소송서면·증거설명서가 사실경위서 원본 문단을 통복제한 경우(5순위): C등급(SUSPICIOUS)
       - 민사소송규칙 제106조 예외: 증거설명서 내 정규 호증 설명(입증취지) 항목은 제외(SKIP)
       - 서증 정식 원용 표기가 포함된 문장 제외(SKIP)
       - 원본이 사실경위서(서증 원본)일 때만 판정
    3. 소송서면 간 정상적인 변론 요지 재진술(7순위): 정상 보호(SKIP)
    """
    docs = list(documents)
    texts = {d.document_id: build_reading_text(d).text for d in docs}
    doc_kinds = {d.document_id: _document_title_kind(d, texts[d.document_id]) for d in docs}

    # 진술서나 원본 서증이 포함되어 있지 않고 소송서면-기타문서 간에도 검사 대상이 없으면 종료
    has_statements = any(k[0] == DOC_KIND_STATEMENT for k in doc_kinds.values())
    has_facts = any(k[0] in (DOC_KIND_FACT_CONFIRMATION, DOC_KIND_EVIDENCE_ORIGINAL)
                    for k in doc_kinds.values())
    has_pleading_other = (
        any(k[0] == DOC_KIND_PLEADING for k in doc_kinds.values())
        and any(k[0] in (DOC_KIND_OTHER, DOC_KIND_EVIDENCE_EXPLANATION) for k in doc_kinds.values())
    )
    if not has_statements and not has_facts and not has_pleading_other:
        return []

    prepared = {d.document_id: _sentences_for_copy(d) for d in docs}
    index: Dict[str, set] = {}
    for d in docs:
        for position, (_, key) in enumerate(prepared[d.document_id]):
            for gram in _shingles(key, 8):
                index.setdefault(gram, set()).add((d.document_id, position))
    by_id = {d.document_id: d for d in docs}
    out: List[Finding] = []

    for owner in docs:
        owner_kind, start = doc_kinds[owner.document_id]
        # 진술서(DOC_KIND_STATEMENT), 소송서면(DOC_KIND_PLEADING), 증거설명서(DOC_KIND_EVIDENCE_EXPLANATION) 대상
        if owner_kind not in (DOC_KIND_STATEMENT, DOC_KIND_PLEADING, DOC_KIND_EVIDENCE_EXPLANATION):
            continue

        pairs: Dict[str, List[Tuple[str, str, float]]] = {}
        for sentence, key in prepared[owner.document_id]:
            # 진술서인 경우 진술 본문 시작 오프셋 이후 문장만 비교
            if owner_kind == DOC_KIND_STATEMENT and start is not None:
                if texts[owner.document_id].find(sentence, start) == -1:
                    continue

            # 소송서면인 경우 정식 서증 원용 문맥("갑 제1호증 사실경위서에 의하면...")은 제외
            if owner_kind == DOC_KIND_PLEADING and _EXHIBIT_REFERENCE_RE.search(sentence):
                continue

            # 증거설명서인 경우 정규 호증 설명란(입증취지 등) 내부 문장은 제외 (승인 조건 1)
            if owner_kind == DOC_KIND_EVIDENCE_EXPLANATION and _is_in_corresponding_exhibit_entry(sentence, owner, texts[owner.document_id]):
                continue

            hits: Dict[Tuple[str, int], int] = {}
            for gram in _shingles(key, 8):
                for hit in index.get(gram, ()):
                    if hit[0] != owner.document_id:
                        hits[hit] = hits.get(hit, 0) + 1
            grams = _shingles(key)
            for (other_id, position), count in hits.items():
                if count < 3:
                    continue
                other_sentence, other_key = prepared[other_id][position]
                other_grams = _shingles(other_key)
                overlap = len(grams & other_grams) / max(1, min(len(grams), len(other_grams)))
                if overlap >= COPY_SIMILARITY:
                    other_kind = doc_kinds[other_id][0]
                    # 7순위: 소송서면 간 정상 재진술(소장 ↔ 준비서면)은 제외
                    if owner_kind == DOC_KIND_PLEADING and other_kind == DOC_KIND_PLEADING:
                        continue
                    # 5순위: 소송서면(PLEADING)·증거설명서(EVIDENCE_EXPLANATION)는 other가 서증 원본일 때만 통복제로
                    # 판정한다. 원문 범위는 사실경위서와 서술형 원본 서증(TK-76 E)뿐이며, 표제로 적극 판별되지 않은
                    # 문서(OTHER)는 들어오지 않는다.
                    if owner_kind in (DOC_KIND_PLEADING, DOC_KIND_EVIDENCE_EXPLANATION) and other_kind not in (
                            DOC_KIND_FACT_CONFIRMATION, DOC_KIND_EVIDENCE_ORIGINAL):
                        continue

                    pairs.setdefault(other_id, []).append((sentence, other_sentence, round(overlap, 2)))

        # C1: 어미·조사만 바꿔 옮긴 경우 — 어절 어간(앞 두 글자) LCS 및 조사·어미 정규화 내용어 3-shingle로 본다.
        # 진술서뿐 아니라 소송서면/증거설명서 ↔ 사실경위서/원본서증 간에도 동일 기준을 적용한다.
        _is_stmt = owner_kind == DOC_KIND_STATEMENT
        _is_pleading_copy = owner_kind in (DOC_KIND_PLEADING, DOC_KIND_EVIDENCE_EXPLANATION)
        if _is_stmt or _is_pleading_copy:
            _PARTICLE_END_RE = re.compile(
                r"(?:하였습니다|했습니다|하였다|했다|입니다|이다|습니다|ㅂ니다|었다|았다|였다|"
                r"에서|으로|에게|까지|부터|에도|만은|과는|와는|은|는|이|가|을|를|에|로|와|과|도|만|의)$"
            )

            def _content_shingles(s: str) -> set:
                toks = [_PARTICLE_END_RE.sub("", t) for t in _EOJEOL_RE.findall(_QUOTED_RE.sub("", s))]
                toks = [t for t in toks if len(t) >= 2]
                if len(toks) < 3:
                    return set()
                return {tuple(toks[i:i + 3]) for i in range(len(toks) - 2)}

            stem_cache: Dict[str, List[str]] = {}
            csh_cache: Dict[str, set] = {}
            own = [(sent, _stem_seq(sent)) for sent, _ in prepared[owner.document_id]
                   if start is None or texts[owner.document_id].find(sent, start) != -1]
            for other in docs:
                if other.document_id == owner.document_id:
                    continue
                other_kind = doc_kinds[other.document_id][0]
                if _is_pleading_copy and other_kind not in (DOC_KIND_FACT_CONFIRMATION, DOC_KIND_EVIDENCE_ORIGINAL):
                    continue
                found = {a for a, _, _ in pairs.get(other.document_id, [])}
                extra = []
                for sent, seq in own:
                    if sent in found or len(seq) < 8:
                        continue
                    c_own = csh_cache.setdefault(sent, _content_shingles(sent))
                    for o_sent, _ in prepared[other.document_id]:
                        o_seq = stem_cache.setdefault(o_sent, _stem_seq(o_sent))
                        if len(o_seq) < 8:
                            continue
                        floor = min(len(seq), len(o_seq))
                        matched_ratio = 0.0
                        if c_own:
                            c_oth = csh_cache.setdefault(o_sent, _content_shingles(o_sent))
                            if c_oth:
                                sh_ov = len(c_own & c_oth) / max(1, min(len(c_own), len(c_oth)))
                                if sh_ov >= 0.72:
                                    matched_ratio = sh_ov
                        if matched_ratio == 0.0 and sum(min(seq.count(t), o_seq.count(t)) for t in set(seq) & set(o_seq)) >= 0.85 * floor:
                            ratio = _lcs_len(seq, o_seq) / floor
                            if ratio >= 0.85:
                                matched_ratio = ratio
                        if matched_ratio > 0.0:
                            extra.append((sent, o_sent, round(matched_ratio, 2)))
                            break
                if len(extra) + len(pairs.get(other.document_id, [])) >= 2 and extra:
                    pairs.setdefault(other.document_id, []).extend(extra)

        for other_id, matched in pairs.items():
            other = by_id[other_id]
            other_kind = doc_kinds[other_id][0]

            if owner_kind == DOC_KIND_STATEMENT:
                # 4순위: 진술서 문서 대필·작출 의심 (EvidenceGrade.B 고정, Steve 원본 출력과 100% 동일하게 유지)
                out.append(_finding(
                    owner, FindingType.CROSS_DOC_COPY, EvidenceGrade.B, Severity.MEDIUM,
                    f"진술 문서에 다른 서면({other.filename})과 같은 문장이 {len(matched)}건 있다",
                    "진술인 명의의 문서에 대리인 서면 등 다른 문서의 문장이 그대로 있으면 대필·작출을 "
                    "의심할 단서가 된다. 작성 경위는 사람이 확인한다.",
                    matched[0][0], status=VerificationStatus.SUSPICIOUS,
                    rule_id="EVI.CROSS_DOC_COPY",
                    features={"other_document_id": other_id, "similarity": matched[0][2],
                              "pairs": [{"statement": a[:200], "other": b[:200], "similarity": s}
                                        for a, b, s in matched[:5]]}
                ))
            elif owner_kind in (DOC_KIND_PLEADING, DOC_KIND_EVIDENCE_EXPLANATION) and other_kind in (
                    DOC_KIND_FACT_CONFIRMATION, DOC_KIND_EVIDENCE_ORIGINAL):
                # 5순위: 서증 원본(사실경위서) 통문단 복제 검출 (조건 2: EvidenceGrade.C 고정, 증거설명서는 호증 항목 밖만)
                # VerificationPipeline._cross_check에서 서로 다른 owner 문서의 C등급 결과가 첫 1건으로 합쳐져
                # 소실되지 않도록 C등급 결과에만 문서별 sources(owner.document_id)를 부여한다.
                doc_title = "소송 서면" if owner_kind == DOC_KIND_PLEADING else "증거설명서"
                out.append(_finding(
                    owner, FindingType.CROSS_DOC_COPY, EvidenceGrade.C, Severity.MEDIUM,
                    f"{doc_title}에 증거자료({other.filename})의 본문과 같은 문장이 {len(matched)}건 있다",
                    "소장·준비서면 등 소송 대리 서면 또는 증거설명서에 사실경위서 등 원본 서증의 본문 문단이 인용 표시 없이 "
                    "그대로 복제되어 기재되었습니다. 서증 기재와 일치하는 변론인지 또는 단순 통복제인지 사람이 확인해야 합니다.",
                    matched[0][0], status=VerificationStatus.SUSPICIOUS,
                    rule_id=("EVI.COPY_FACT_CONFIRMATION" if other_kind == DOC_KIND_FACT_CONFIRMATION
                             else "EVI.COPY_EVIDENCE_ORIGINAL"),
                    features={"other_document_id": other_id, "similarity": matched[0][2],
                              "sources": [{"document_id": owner.document_id}],
                              # 기존 사실경위서 결과의 값은 그대로 두고, 새로 넓힌 원문 종류만 구분해 적는다(TK-76 E).
                              "copy_category": ("FACT_CONFIRMATION_REPLICATION"
                                                if other_kind == DOC_KIND_FACT_CONFIRMATION
                                                else "EVIDENCE_ORIGINAL_REPLICATION"),
                              "rule_id": ("EVI.COPY_FACT_CONFIRMATION"
                                          if other_kind == DOC_KIND_FACT_CONFIRMATION
                                          else "EVI.COPY_EVIDENCE_ORIGINAL"), "human_review": True,
                              "pairs": [{"statement": a[:200], "other": b[:200], "similarity": s}
                                        for a, b, s in matched[:5]]}
                ))

    if has_pleading_other:
        # 6순위: 표제 분류가 OTHER인 서증/증거설명서와 소송서면(PLEADING) 간 비정형·비상투 문장 2건 이상 중복 복제 검출
        already_pairs = {
            (f.document_id, (f.confidence_features or {}).get("other_document_id"))
            for f in out
        }
        key_doc_freq: Dict[str, int] = {}
        for d in docs:
            seen_keys = set()
            for _, k in prepared[d.document_id]:
                if k not in seen_keys:
                    seen_keys.add(k)
                    key_doc_freq[k] = key_doc_freq.get(k, 0) + 1

        for d_other in docs:
            d_kind = doc_kinds[d_other.document_id][0]
            top_head = texts[d_other.document_id][:400]
            is_evi_expl = (d_kind == DOC_KIND_EVIDENCE_EXPLANATION) or ("증거설명서" in top_head) or ("증거목록" in top_head)
            if not is_evi_expl:
                continue
            head_lines = [ln.strip() for ln in top_head.splitlines() if ln.strip()][:5]
            if any(
                len(ln) <= 80
                and not _HEADING_LIST_ITEM_RE.search(ln)
                and _DERIVED_DOC_NAME_RE.search(ln)
                for ln in head_lines
            ):
                continue
            for d_plead in docs:
                if d_plead.document_id == d_other.document_id or doc_kinds[d_plead.document_id][0] != DOC_KIND_PLEADING:
                    continue
                owner_doc, target_doc = (d_other, d_plead) if is_evi_expl else (d_plead, d_other)
                if (owner_doc.document_id, target_doc.document_id) in already_pairs or (target_doc.document_id, owner_doc.document_id) in already_pairs:
                    continue
                matched_po: List[Tuple[str, str, float]] = []
                for s1, k1 in prepared[d_other.document_id]:
                    if len(k1) < 25 or _EXHIBIT_REFERENCE_RE.search(s1) or key_doc_freq.get(k1, 0) > 2:
                        continue
                    if d_kind == DOC_KIND_EVIDENCE_EXPLANATION and _is_in_corresponding_exhibit_entry(s1, d_other, texts[d_other.document_id]):
                        continue
                    g1 = _shingles(k1)
                    if len(g1) < 8:
                        continue
                    for s2, k2 in prepared[d_plead.document_id]:
                        if _EXHIBIT_REFERENCE_RE.search(s2):
                            continue
                        g2 = _shingles(k2)
                        if not g2:
                            continue
                        ov = len(g1 & g2) / max(1, min(len(g1), len(g2)))
                        if ov >= COPY_SIMILARITY:
                            matched_po.append((s1, s2, round(ov, 2)))
                            break
                if len(matched_po) >= 2:
                    already_pairs.add((owner_doc.document_id, target_doc.document_id))
                    out.append(_finding(
                        owner_doc, FindingType.CROSS_DOC_COPY, EvidenceGrade.C, Severity.MEDIUM,
                        f"{owner_doc.filename}에 다른 문서({target_doc.filename})와 같은 서술 문장이 {len(matched_po)}건 있다",
                        "소송서면과 서증·증거설명서 사이에 인용 표기 없이 동일한 서술 문장이 반복 기재되어 있다. "
                        "통복제 또는 대필 여부를 사람이 확인한다.",
                        matched_po[0][0], status=VerificationStatus.SUSPICIOUS,
                        rule_id="EVI.COPY_OTHER_PLEADING",
                        features={
                            "other_document_id": target_doc.document_id,
                            "similarity": matched_po[0][2],
                            "sources": [{"document_id": owner_doc.document_id}],
                            "rule_id": "EVI.COPY_OTHER_PLEADING",
                            "human_review": True,
                            "pairs": [{"statement": a[:200], "other": b[:200], "similarity": s} for a, b, s in matched_po[:5]],
                        },
                    ))

    return out

