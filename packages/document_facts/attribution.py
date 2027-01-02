"""말의 임자 — 문장이 누구에 관해, 누구의 말로 적혔는가.

구조 개편 계획 2B 개념 4. 내심·고의를 단정했다는 지적은 '작성자가 상대방에 관해 제 말로 단정했을 때'만 성립한다.
낱말 하나('고의로')가 문장에 있다는 것만으로는 알 수 없다. 이 부품은 그 전제를 가리는 두 사실을 낸다.

- 펴낸 자료를 옮긴 문장인가: '〈기관〉 보고서에 따르면 …', '… 통계에 의하면 …'. 그 말의 임자는 자료다.
  (서증·진술서·당사자의 말을 옮긴 문장은 여기에 넣지 않는다 — 그것을 근거로 한 단정은 작성자의 단정이다.)
- 주어가 셈한 집단인가: '업체의 61.5%가', '열 곳 중 일곱 곳이', '대다수는'. 집단의 경향이지 특정인의 내심이 아니다.

지적을 내지 않는다.
"""
from __future__ import annotations

import re

_PUBLICATION = (r"(?:보고서|보고|통계|조사|연구|논문|백서|기사|보도|발표|설문|실태조사|자료|연감|지침서|해설서"
                r"|분석|집계|공시)")
# 자료 이름 + '에 따르면·의하면·따를 때·나타난 바', '에서는 … 밝히고·보고하고 있다'
PUBLICATION_RELAY_RE = re.compile(
    rf"{_PUBLICATION}(?:\s*결과)?\s*(?:에|에서)\s*(?:따르면|의하면|따를\s*때|비추어\s*보면|나타난\s*바|의할\s*때)"
)
_EVIDENCE_SOURCES = ("호증", "진술서", "확인서", "녹취", "증언", "신문조서")
_PARTY = r"(?:원고|피고|신청인|피신청인|채권자|채무자|상대방|피고인|청구인|피청구인|항소인|피항소인|상고인|피상고인)"
PARTY_SUBJECT_RE = re.compile(rf"(?<![가-힣]){_PARTY}(?:들|\s*측|\s*회사|\s*본인)?\s*(?:은|는|이|가|께서|도)(?=\s|$)")
# 셈한 집단이 주어: '…의 61.5%가', '… 중 7곳이', '대다수는', '상당수가', '열에 아홉은'
_COUNT = r"(?:\d+|[일이삼사오육칠팔구십백천]+|한|두|세|네|다섯|여섯|일곱|여덟|아홉|열)"
_UNIT = r"(?:곳|명|개|건|개사|업체|개소|가구|사람)"
POPULATION_SUBJECT_RE = re.compile(
    rf"(?:\d+(?:\.\d+)?\s*(?:%|퍼센트|프로|할)"
    rf"|{_COUNT}\s*{_UNIT}\s*(?:중|가운데)\s*{_COUNT}\s*{_UNIT}"
    r"|대다수|대부분|상당수|과반수?|절반\s*(?:이상|가량|정도)?|다수|일부)\s*(?:은|는|이|가)(?=\s)"
)


def relays_publication(sentence: str) -> bool:
    """펴낸 자료(보고서·통계·기사 …)의 말을 옮긴 문장인가. 서증·진술을 옮긴 문장은 아니다."""
    found = PUBLICATION_RELAY_RE.search(sentence or "")
    if not found:
        return False
    around = sentence[max(0, found.start() - 30):found.end()]
    return not any(word in around for word in _EVIDENCE_SOURCES)


def party_is_subject(text: str) -> bool:
    """당사자 호칭이 주어로 적혀 있는가."""
    return bool(PARTY_SUBJECT_RE.search(text or ""))


def population_is_subject(text: str) -> bool:
    """셈한 집단(비율·다수)이 주어로 적혀 있는가."""
    return bool(POPULATION_SUBJECT_RE.search(text or ""))


def about_third_parties(sentence: str, upto: int) -> bool:
    """`upto` 자리의 서술이 상대방이 아닌 남들에 관한 것인가.

    그 자리 앞에 당사자 주어가 없고, (셈한 집단이 주어이거나 펴낸 자료를 옮긴 문장)일 때다.
    """
    before = (sentence or "")[:upto]
    if party_is_subject(before):
        return False
    return population_is_subject(before) or relays_publication(sentence)


def cut_to_sentence(shown: str, sentence: str) -> str:
    """줄을 이어 붙인 발췌(`shown`)에서 그 문장만 잘라 낸다. 빈칸을 빼고 맞춰 보며, 못 찾으면 문장을 그대로 낸다.

    발췌가 문단 전체이면 지적과 상관없는 옆 문장이 근거로 실린다.
    """
    target = "".join((sentence or "").split())
    if not target:
        return (shown or "").strip()
    compact, index = [], []
    for position, char in enumerate(shown or ""):
        if not char.isspace():
            compact.append(char)
            index.append(position)
    at = "".join(compact).find(target)
    if at < 0:
        return sentence.strip()
    return shown[index[at]:index[at + len(target) - 1] + 1]
