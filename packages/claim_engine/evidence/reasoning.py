"""추론 구조 — 진술 내용에서 결론으로 넘어가는 자리의 빈틈.

`claim_engine.evidence_consistency`에 있던 정의를 글자 그대로 옮겼다.
"""
from __future__ import annotations

import re
from typing import List
from packages.common.config import rule_switch
from packages.common.enums import EvidenceGrade, FindingType, Severity, VerificationStatus
from packages.common.schemas import Finding, NormalizedDocument
from packages.document_engine.reading_text import build_reading_text, sentence_bounds

from .shared import (
    _ADVERB_I,
    _DIRECT_RE,
    _FIRST_PERSON_RE,
    _MEDIATED_RE,
    _OTHER_SUBJECT_RE,
    _PERCEPTION_PATTERNS,
    _PERC_RE,
    _REPORTED_RE,
    _finding,
)
from .perception import perception_conflict
from .titles import _statement_start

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
