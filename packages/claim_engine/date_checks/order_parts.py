"""선후 규칙의 부품 — 배제 표지, 인과·근거 연결구의 꼴, 순서 연결어 읽기.

`claim_engine.date_verifier`에 있던 정의를 글자 그대로 옮겼다.
"""
from __future__ import annotations

import re

from .reading import _DATE_PAT

# 장래/예정/약정 배제 표지 (~할 예정, ~까지 변제하기로, 이행기 등)
FUTURE_EXCLUDE_RE = re.compile(
    r"(?:예정(?:입|이|으|된)|변제하기로|지급하기로|이행기|약정기한|추후|향후|계획(?:입|이|으)|기한을\s*[0-9가-힣\s.]+로|도래할)"
)

# 판례/법령 인용 배제 표지 (선고, 공포, 시행 등)
AUTHORITY_EXCLUDE_RE = re.compile(
    r"(?:선고|판결|공포|시행|법률|조례|규칙|대법원|헌법재판소)"
)

# 별개 주체 대립 표지 (원고와 피고가 각각 다른 절에서 분리된 행위를 할 때)
DIFFERENT_SUBJECTS_RE = re.compile(
    r"(?:원고(?:는|가|의)|신청인(?:은|이|의))\s*.*?(?:피고(?:는|가|의)|피신청인(?:은|이|의))|"
    r"(?:피고(?:는|가|의)|피신청인(?:은|이|의))\s*.*?(?:원고(?:는|가|의)|신청인(?:은|이|의))"
)

# 앞선 사건을 대상·근거·첨부로 삼는 정상 회고 서술 배제 표지
# (나중 서면이 앞선 처분을 다툼, '~에 따라' 참조, 나중 청구의 대상이 앞선 결정, 앞선 회신 첨부, '~를 거쳐' 회고 등)
RETROSPECTIVE_OBJECT_EXCLUDE_RE = re.compile(
    r"(?:취소를\s*구|무효(?:확인)?를\s*구|위법(?:성|함)?을\s*다투|다투(?:고자|며|는|었)|"
    r"대상으로\s*(?:하|삼|한)|별지로\s*첨부|첨부(?:하여|하였|했|함)|"
    r"거쳐\s*(?:제기|청구|신청|소송)|에\s*따라\s*(?:제출|청구|신청|첨부))"
)

# 재입사·별개 기간·선행 계약 예외 표지
SEPARATE_PERIOD_EXCLUDE_RE = re.compile(
    r"(?:재입사|별개(?:의)?\s*(?:기간|근로|계약)|이전\s*(?:근로)?계약과\s*별도)"
)

# T3: 명시적 인과·근거 연결구 일자 역전(EXPLICIT_CAUSAL_BASIS_INVERSION) 정규식 (D3)
_CAUSAL_BASIS_REV_RE = re.compile(
    r"(?:그|위|이\s?사건|이|해당|본건|동)(?:\s?[가-힣]{1,12})?(?:의|\s)?\s?"
    r"(?:사유|근거|원인|배경|계기|발단)(?:(?:가|이)\s?(?:된|되었던|되는|됐던)|인\b)"
)

_CAUSAL_NP_WITH_DATE_RE = re.compile(
    rf"(?P<dy>{_DATE_PAT})\s*"
    r"(?:자\s+|(?P<adv>(?:[가-힣0-9]{1,12}\s+){0,2})"
    r"(?P<mod>(?<!에\s)(?<!로\s)(?:(?<!대)(?<!관)(?<!인)(?<!기)[가-힣]{1,10}(?:된|한|진|린|던|났던|았던|었던|였던)|"
    r"맺은|받은|보낸|거친|마친|끝난|일어난|드러난|나타난|열린|내린)\s+))"
    r"(?P<np_head>(?:[가-힣0-9]{1,12}\s+){0,3}[가-힣0-9]{1,12}?)"
    r"(?:\s*\([^)\n]{2,40}\))?\s*"
    r"(?P<link>"
    r"에\s?(?:따라|따른|근거하여|근거한|기하여|기해|기한|기초하여|기초한|터잡아|의거하여|의거한)"
    r"|(?:을|를)\s?(?:사유로|근거로|원인으로|이유로|전제로|바탕으로)(?:\s?한)?"
    r"|의\s?결과로|(?:으)?로\s?인하여"
    r")"
)

_CAUSAL_NP_CLAUSE_BOUNDARY_RE = re.compile(
    r"[,;]|(?:\s+(?:그리고|그러나|하지만|그런데|한편|또한)\s+)|"
    r"(?<=[가-힣])(?:고|며|면서|으나|지만|는데|더니|자마자|므로|아서|어서|여서|니까|더라도|거든|건대)\s*,?\s+"
)

_CAUSAL_STATUTE_NORM_EXCLUDE_RE = re.compile(
    r"제\s*\d+\s*[조항호]|"
    r"(?:시행|개정|제정|공포)(?:되는|된|될|한)|"
    r"(?:법률|법령|시행령|시행규칙|조례|규칙|규정|지침|고시|훈령|예규|정관|약관|기준|제도)\s*$"
)

_CAUSAL_FUTURE_EXCLUDE_RE = re.compile(
    r"(?:예정|장래|향후|추후|앞으로|될\s|할\s|개최될|체결될|이루어질|시행될|발령될|있을\s)"
)

_CAUSAL_RATIFICATION_EXCLUDE_RE = re.compile(
    r"(?:추인|소급\s?(?:적용|효|인정|확인)|사후\s?(?:승인|추인|동의|결의|의결|확인|보고))"
)

_CAUSAL_APPEAL_EXCLUDE_RE = re.compile(
    r"(?:불복|행정심판|취소소송|무효확인|이의신청|재심청구|구제신청|항소|상고|항고|"
    r"대상으로\s*(?:한다|삼고|삼는다|삼아|하고|지정한다)|(?:취소|위법|무효)[를을]?\s*(?:구하|구한|구합|다투|다툽|다퉜))"
)

# U1: 순서 연결어 정규식 및 헬퍼
SUBSEQUENT_ORDER_RE = re.compile(r"(?:그\s*후|이후|그\s*뒤|뒤이어|다음에)")
# P1d: 기준 패턴의 탐욕적 연결어 선택 및 왼쪽 우선 탐색 의미를 보존한다.
# 한글 run 시작점 또는 직전 일치 끝에서 .match()를 수행하여 긴 비공백 한글열의 이차 시간 재스캔을 방지한다.
CONJUGATED_ORDER_RE = re.compile(r"(?P<verb>[가-힣]+)\s*(?P<conn>뒤|후|다음)|다가")


def _has_jongseong_nieun(ch: str) -> bool:
    """한글 음절의 종성이 'ㄴ'인지 검사한다 (U1: -ㄴ 뒤, -ㄴ 후, -ㄴ 다음)."""
    if len(ch) != 1 or not ('가' <= ch <= '힣'):
        return False
    return (ord(ch) - 0xAC00) % 28 == 4


def _has_narrative_order_connective(text: str) -> bool:
    """두 슬롯 사이 또는 절에 순서 연결어(-ㄴ 뒤|-ㄴ 후|-ㄴ 다음|-다가|이후|그 후)가 있는지 검사한다 (U1)."""
    if SUBSEQUENT_ORDER_RE.search(text):
        return True
    pos = 0
    n = len(text)
    while pos < n:
        while pos < n and not ("가" <= text[pos] <= "힣"):
            pos += 1
        if pos >= n:
            break
        m = CONJUGATED_ORDER_RE.match(text, pos)
        if m:
            if "다가" in m.group(0):
                return True
            verb = m.group("verb")
            if verb:
                if verb.endswith(("은", "는", "던", "후", "뒤", "다음")):
                    return True
                if _has_jongseong_nieun(verb[-1]):
                    return True
            pos = m.end()
        else:
            run_end = pos + 1
            while run_end < n and "가" <= text[run_end] <= "힣":
                run_end += 1
            if text.find("다가", pos, run_end) != -1:
                return True
            pos = run_end
    return False


_SENTENCE_BREAK_RE = re.compile(r"(?<=[다음함임]\.)\s+")
_LEADING_ORDER_RE = re.compile(r"(?:[가-힣]+(?:은|는|이|가)\s+)?(?:그\s*후|이후|그\s*뒤|뒤이어|다음에)(?![가-힣])")


def _order_links_events(between: str) -> bool:
    """순서를 나타내는 말이 두 사건을 실제로 잇는가. 한 문장 안이거나, 바로 다음 문장이 '그 후'로 시작할 때만 그렇다."""
    parts = _SENTENCE_BREAK_RE.split(between)
    return len(parts) == 1 or (len(parts) == 2 and bool(_LEADING_ORDER_RE.match(parts[1])))
