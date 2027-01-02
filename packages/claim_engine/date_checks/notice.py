"""통지 — 사전통지 제외 꼴, 처분과 통지의 대상 맞추기, 발송·통지일 선후 역전.

`claim_engine.date_verifier`에 있던 정의를 글자 그대로 옮겼다.
발송·통지일 선후 역전은 `verify_dates_in_document`의 넷째 덩어리를 글자 그대로 옮겨 함수로 묶었다.
"""
from __future__ import annotations

import re
from typing import List

from packages.common.enums import EvidenceGrade, FindingType, Severity, VerificationStatus
from packages.common.schemas import Evidence, Finding, NormalizedDocument

from .vocabulary import ENGINE_NAME
from .reading import _find_effective_heading, _parse_valid_date

# 사전통지·예고·출석요구 제외 정규식 (행정절차법 제21조, 근로기준법 제26조) (T2, D1)
PRIOR_NOTICE_EXCLUDE_RE = re.compile(
    r"(?:사전\s?(?:통지|고지|예고|안내)|예고\s?통지|해고\s?예고|출석\s?(?:통지|요구)|"
    r"소명\s?기회|의견\s?(?:제출|진술)\s?(?:통지|기회)|청문\s?(?:통지|절차))"
)

# F1·F2: 처분 → 통지 대상 맞추기 보조 — 대상 문자열과 사건 표면형의 접두 명사에서 사건 낱말을 떼어 핵심 명사로 비교한다
_ORDINAL_RE = re.compile(r"(\d+)\s?차(?!량|선|원|례)")
_DISP_EVENT_TAIL_RE = re.compile(r"(?:처분|결정|의결|결의|명령|판정|통지서|통지|통보|고지|발송|송부)+$")
_NOTICE_OBJECT_RE = re.compile(r"^(?:을|를)\s?(?:[가-힣0-9]+\s){0,2}?(?:원고|피고|신청인|피신청인|상대방)?(?:에게)?\s?(?:[가-힣0-9]+\s){0,1}?(?:통지|통보|발송|송부|송달|고지)")


def _disp_cores(slot, extra: str = "") -> set:
    cores = set()
    for raw in (slot.target or "", slot.surface_form or "", extra):
        core = _DISP_EVENT_TAIL_RE.sub("", re.sub(r"\s", "", raw))
        if len(core) >= 2:
            cores.add(core)
    return cores


def _disposition_notice_target_match(cause_slot, effect_slot, effect_target: str = "") -> bool:
    """처분 대상과 통지 대상이 같은 핵심 명사(2자 이상)를 한쪽이 다른 쪽에 담는지 본다. 통지 쪽은 지시어나 같은 핵심 명사가 있어야 한다."""
    a, b = _disp_cores(cause_slot), _disp_cores(effect_slot, effect_target)
    # 차수(1차·2차)가 서로 다르면 다른 처분이다
    oc = set(_ORDINAL_RE.findall(cause_slot.clause_text or ""))
    oe = set(_ORDINAL_RE.findall(effect_slot.clause_text or ""))
    if oc and oe and not (oc & oe):
        return False

    def bigrams(t):
        t = re.sub(r"\d+", "", t)
        return {t[i:i + 2] for i in range(len(t) - 1)}

    for x in a:
        for y in b:
            if x in y or y in x:
                return True
            bx, by = bigrams(x), bigrams(y)
            if bx and by and len(bx & by) / min(len(bx), len(by)) >= 0.6:
                return True
    return False


_PRECEDING_NP_RE = re.compile(r"((?:[가-힣0-9]{2,}\s?){1,2})$")


def _preceding_np_target(slot) -> str:
    """F6: '○○ 통지는'처럼 대상 표지 없이 사건 낱말 바로 앞 명사로만 대상을 적은 꼴의 대상을 얻는다."""
    text = slot.clause_text or ""
    i = text.find(slot.surface_form or "\0")
    if i <= 0:
        return ""
    m = _PRECEDING_NP_RE.search(text[:i].rstrip()[-40:])
    if not m:
        return ""
    core = re.sub(r"\s", "", m.group(1))
    return "" if re.search(r"(?:은|는|이|가|을|를|에게|에서|으로|로|와|과)$", core) else core


def _is_notice_object(slot) -> bool:
    text = slot.clause_text or ""
    i = text.find(slot.surface_form or "\0")
    return i >= 0 and bool(_NOTICE_OBJECT_RE.match(text[i + len(slot.surface_form):]))


def _check_send_date_inversion(doc: NormalizedDocument, findings: List[Finding]) -> None:
    """발송·통지일보다 뒤 날짜의 일을 이미 있었던 일로 적은 곳을 찾아 `findings`에 더한다."""
    # 4. 문서/통지 발송일시와 본문 과거 의결/사유일 선후 역전 검증 (DATE-INVERSION / TEMPORAL)
    # 예: 발송일시보다 뒤 날짜의 회의·의결을 "…에 개최된 …의 의결에 따라"처럼 이미 있었던 일로 인용하는 모순
    SEND_HEADER_RE = re.compile(
        r"(?:발송일시|발신일시|통지일시|작성일시|발송일|통지일|작성일)\s*[:\s]?\s*(?P<year>\d{4})[.\s년/-]+(?P<month>\d{1,2})[.\s월/-]+(?P<day>\d{1,2})"
    )
    PAST_EVENT_RE = re.compile(
        r"(?P<year>\d{4})[.\s년/-]+(?P<month>\d{1,2})[.\s월/-]+(?P<day>\d{1,2})[일\s.]*(?:개최된|열린|이루어진|의결에\s*따라|결의에\s*따라|처분에\s*따라|결정에\s*따라|실시된|자인한)"
    )

    for page in doc.pages:
        blocks = [b for b in page.blocks if b.visible and b.text.strip()]
        # 단일 블록 또는 인접 블록 결합 검사
        for i in range(len(blocks)):
            # 윈도우 텍스트 (현재 블록 + 다음 블록 최대 2개)
            window_blocks = blocks[i:min(i + 3, len(blocks))]
            window_text = " ".join(b.text for b in window_blocks)

            m_send = SEND_HEADER_RE.search(window_text)
            if m_send:
                sy, sm, sd = int(m_send.group("year")), int(m_send.group("month")), int(m_send.group("day"))
                send_date = _parse_valid_date(sy, sm, sd)

                if send_date:
                    for m_evt in PAST_EVENT_RE.finditer(window_text):
                        ey, em, ed = int(m_evt.group("year")), int(m_evt.group("month")), int(m_evt.group("day"))
                        evt_date = _parse_valid_date(ey, em, ed)

                        if evt_date and evt_date > send_date:
                            matched_send = m_send.group(0)
                            matched_evt = m_evt.group(0)
                            eff_h = _find_effective_heading(window_text, m_evt.start(), None)

                            features = {
                                "deterministic_rule": True,
                                "send_date": str(send_date),
                                "event_date": str(evt_date),
                                "rule_id": "claim_engine.date_verifier:DATE_INVERSION_EVENT_AFTER_SEND",
                            }
                            if eff_h:
                                features["heading"] = eff_h

                            h_prefix = f"[{eff_h}] " if eff_h else ""

                            # 중복 방지
                            if not any(
                                f.title.startswith("발송/통지일 선후 역전")
                                and f.page == window_blocks[0].page
                                and (f.confidence_features or {}).get("send_date") == str(send_date)
                                and (f.confidence_features or {}).get("event_date") == str(evt_date)
                                for f in findings
                            ):
                                findings.append(
                                    Finding.create(
                                        type=FindingType.TIMELINE_CONTRADICTION,
                                        status=VerificationStatus.CONTRADICTED,
                                        severity=Severity.HIGH,
                                        evidence_grade=EvidenceGrade.A,
                                        title=f"발송/통지일 선후 역전: 발송일({send_date})보다 미래의 사유·의결({evt_date})을 과거 사실로 인용",
                                        detail=(
                                            f"{h_prefix}발송/통지일시({send_date}) 시점에 아직 발생하지 않은 미래 일자({evt_date})를 "
                                            f"'{matched_evt}'와 같이 과거 완료된 사유로 인용하여 인과적 선후 관계가 모순된다."
                                        ),
                                        confidence=1.0,
                                        confidence_features=features,
                                        document_id=doc.document_id,
                                        block_id=window_blocks[0].block_id,
                                        page=window_blocks[0].page,
                                        engine=ENGINE_NAME,
                                        rule_id="DATE.INVERSION_EVENT_AFTER_SEND",
                                        tags=["TIMELINE", "DATE-INVERSION", "TEMPORAL"],
                                        evidence=[
                                            Evidence.create(
                                                description=f"{h_prefix}발송일시 및 미래 의결 인용 선후 역전 구간".strip(),
                                                grade=EvidenceGrade.A,
                                                document_id=doc.document_id,
                                                block_id=window_blocks[0].block_id,
                                                page=window_blocks[0].page,
                                                excerpt=f"{matched_send} <-> {matched_evt}",
                                                supports=True,
                                            )
                                        ],
                                    )
                                )
