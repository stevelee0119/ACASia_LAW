"""선후 규칙 검사 — 같은 주체·같은 대상 사건의 일시·기간 선후 역전, 인과·근거 연결구의 일자 역전.

`claim_engine.date_verifier.verify_dates_in_document`의 다섯째 덩어리를 글자 그대로 옮겨 함수로 묶었다.
"""
from __future__ import annotations

import datetime
import re
from typing import Any, Dict, List, Optional, Tuple

from packages.common.enums import EvidenceGrade, FindingType, Severity, VerificationStatus
from packages.common.schemas import Evidence, Finding, NormalizedDocument
from packages.document_facts.exhibit_zone import is_exhibit_list_heading

from .vocabulary import ENGINE_NAME, EVENT_ORDER_RULES
from .reading import SENTENCE_DELIM_RE, _DATE_PAT, _find_effective_heading, _parse_date_str
from .slot_parts import (
    CORRECTION_MARKER_RE,
    EXCLUDE_CASE_LAW_RE,
    EXCLUDE_NEGATION_RE,
    EXCLUDE_OPPONENT_CLAIM_RE,
    EventSlot,
    _extract_target_modifier,
    _same_object_noun,
)
from .slots import _extract_clause_slots
from .notice import (
    PRIOR_NOTICE_EXCLUDE_RE,
    _DISP_EVENT_TAIL_RE,
    _disposition_notice_target_match,
    _is_notice_object,
    _preceding_np_target,
)
from .order_parts import (
    _CAUSAL_APPEAL_EXCLUDE_RE,
    _CAUSAL_BASIS_REV_RE,
    _CAUSAL_FUTURE_EXCLUDE_RE,
    _CAUSAL_NP_CLAUSE_BOUNDARY_RE,
    _CAUSAL_NP_WITH_DATE_RE,
    _CAUSAL_RATIFICATION_EXCLUDE_RE,
    _CAUSAL_STATUTE_NORM_EXCLUDE_RE,
    _has_narrative_order_connective,
    _order_links_events,
)


def _check_event_order(doc: NormalizedDocument, findings: List[Finding], current_heading: Optional[str]) -> None:
    """사건 슬롯 쌍의 선후 규칙과 인과·근거 연결구의 일자 역전을 보고 `findings`에 더한다."""
    # 5. 동일 주체·동일 대상 결합 기반 사건 일시·기간 선후 역전 검증 (TEMPORAL_EVENT_INVERSION, B/C등급) (R1~R9 전면 반영)

    def _emit_temporal_inversion(
        *,
        block_obj: Any,
        heading: Optional[str],
        rule_sub_id: str,
        title: str,
        detail_body: str,
        excerpt_text: str,
        extra_features: Dict[str, Any],
        evidence_grade: EvidenceGrade = EvidenceGrade.B,
    ) -> None:
        """인과·시간 선후 역전 Finding을 중복 없이 추가한다 (B/C등급 지원)."""
        for existing_f in findings:
            if (
                existing_f.type == FindingType.TIMELINE_CONTRADICTION
                and existing_f.page == block_obj.page
                and (
                    (
                        existing_f.confidence_features.get("cause_date") == extra_features.get("cause_date")
                        and existing_f.confidence_features.get("effect_date") == extra_features.get("effect_date")
                        and existing_f.confidence_features.get("cause_time") == extra_features.get("cause_time")
                        and existing_f.confidence_features.get("effect_time") == extra_features.get("effect_time")
                    )
                    or (
                        existing_f.confidence_features.get("send_date") == extra_features.get("effect_date")
                        and existing_f.confidence_features.get("event_date") == extra_features.get("cause_date")
                    )
                    or (
                        existing_f.confidence_features.get("sub_rule") == rule_sub_id
                        and existing_f.confidence_features.get("excerpt_key") == excerpt_text[:80]
                    )
                )
            ):
                return
        h_pref = f"[{heading}] " if heading else ""
        features = {
            "deterministic_rule": True,
            "rule_id": "claim_engine.date_verifier:TEMPORAL_EVENT_INVERSION",
            "sub_rule": rule_sub_id,
            "excerpt_key": excerpt_text[:80],
            **extra_features,
        }
        if heading:
            features["heading"] = heading
        findings.append(
            Finding.create(
                type=FindingType.TIMELINE_CONTRADICTION,
                status=VerificationStatus.CONTRADICTED,
                severity=Severity.HIGH if evidence_grade == EvidenceGrade.B else Severity.MEDIUM,
                evidence_grade=evidence_grade,
                title=title,
                detail=f"{h_pref}{detail_body}",
                confidence=0.9 if evidence_grade == EvidenceGrade.B else 0.8,
                confidence_features=features,
                document_id=doc.document_id,
                block_id=block_obj.block_id,
                page=block_obj.page,
                engine=ENGINE_NAME,
                rule_id=f"DATE.ORDER.{rule_sub_id}",
                tags=["TIMELINE", "DATE-INVERSION", "TEMPORAL"],
                evidence=[
                    Evidence.create(
                        description=f"{h_pref}동일 주체·대상 사건의 일시·기간 선후 역전".strip(),
                        grade=evidence_grade,
                        document_id=doc.document_id,
                        block_id=block_obj.block_id,
                        page=block_obj.page,
                        excerpt=excerpt_text[:240],
                        supports=True,
                    )
                ],
            )
        )

    for block in doc.body_blocks():
        if block.block_type in ("table", "table_line", "running_head"):
            continue

        text = block.text
        if not text:
            continue

        eff_h = _find_effective_heading(text, 0, current_heading)
        # 증거 목록 구역(머리글 아래, 또는 머리글로 시작하는 블록)은 사건 서술이 아니다
        if eff_h and is_exhibit_list_heading(eff_h):
            continue
        if is_exhibit_list_heading(text.split("\n", 1)[0]):
            continue

        norm_block = " ".join(text.split())
        if len(norm_block) < 15:
            continue

        # R6: 블록 전체 건너뛰기 완전 삭제 (절 단위 필터링으로 이전됨)

        # 5. A-4: 결정적 슬롯 추출 및 선후 관계 쌍 기반 인과적 선후 역전 검증 (O(N) 묶음 비교)
        slots = _extract_clause_slots(norm_block)
        n_slots = len(slots)

        for i in range(n_slots):
            for j in range(i + 1, n_slots):
                if n_slots > 30 and j - i > 4:
                    break
                s1, s2 = slots[i], slots[j]

                # U1: 두 슬롯 사이에 순서 연결어('-ㄴ 뒤|-ㄴ 후|-ㄴ 다음|-다가|이후|그 후')가 있으면,
                # 글이 밝힌 순서(앞 절 s1 -> 뒤 절 s2)를 먼저 판정한다.
                between_text = norm_block[s1.span_in_block[0]:s2.span_in_block[1]]
                has_narrative_order = (
                    s2.has_subsequent_order
                    or _has_narrative_order_connective(between_text)
                    or _has_narrative_order_connective(s1.clause_text)
                    or _has_narrative_order_connective(s2.clause_text[:25])
                )

                same_day_narrative_inversion = False
                if has_narrative_order and s1.date_obj and s2.date_obj:
                    if s2.date_obj < s1.date_obj and _order_links_events(between_text):
                        _emit_temporal_inversion(
                            block_obj=block,
                            heading=eff_h,
                            rule_sub_id="NARRATIVE_TEMPORAL_ORDER_INVERSION",
                            evidence_grade=EvidenceGrade.B,
                            title=f"서술 순서와 일자 역전: 선행 사건({s1.date_raw}) 후속 서술이나 일자는 앞선 {s2.date_raw} 기재",
                            detail_body=(
                                f"선행 '{s1.surface_form}({s1.date_raw})' 이후의 후속 행위로 적으면서 "
                                f"일자는 그보다 앞선 {s2.date_raw}('{s2.surface_form}')로 기재하여 시간 선후 관계가 모순된다."
                            ),
                            excerpt_text=f"{s1.clause_text} ... {s2.clause_text}",
                            extra_features={
                                "cause_date": str(s1.date_obj),
                                "effect_date": str(s2.date_obj),
                            },
                        )
                        continue
                    elif s2.date_obj < s1.date_obj:
                        pass  # 순서가 이어지지 않는 두 사건은 아래의 법률상 선후 관계로만 본다
                    elif (
                        s2.date_obj == s1.date_obj
                        and s1.time_min is not None
                        and s2.time_min is not None
                        and s2.time_min < s1.time_min
                    ):
                        same_day_narrative_inversion = True
                    else:
                        # 날짜가 그 순서와 맞으면(s2.date_obj >= s1.date_obj),
                        # 법률상 선후 사전의 역방향(결과→원인, 예: 퇴직한 뒤 새로 입사)이라도 새 주기로 보고 내지 않는다 (오탐 0).
                        continue

                # R7, U1: 새 주기 사건(다시/새로/새로운)은 이전 주기 사건과 비교하지 않음
                if s2.is_new_cycle:
                    continue

                # 1) 상대 일자 계산 불일치 검사 (민법 제157조 초일 불산입 기준 익일 불일치, C등급)
                cause_date_slot = s1 if (not s1.is_next_day and s1.date_obj) else (s2 if (not s2.is_next_day and s2.date_obj) else None)
                next_day_slot = s2 if s2.is_next_day else (s1 if s1.is_next_day else None)
                if cause_date_slot and next_day_slot and cause_date_slot != next_day_slot and cause_date_slot.date_obj:
                    d_stated = next_day_slot.date_obj
                    if not d_stated:
                        m_st = re.search(_DATE_PAT, next_day_slot.clause_text)
                        if m_st:
                            d_stated = _parse_date_str(m_st.group(0))
                    if d_stated:
                        expected_d = cause_date_slot.date_obj + datetime.timedelta(days=1)
                        if d_stated != expected_d:
                            _emit_temporal_inversion(
                                block_obj=block,
                                heading=eff_h,
                                rule_sub_id="RELATIVE_NEXT_DAY_INVERSION",
                                evidence_grade=EvidenceGrade.C,
                                title=f"상대 일자 계산·선후 모순: {cause_date_slot.surface_form}({cause_date_slot.date_raw})의 다음 날이 {d_stated}로 기재",
                                detail_body=(
                                    f"{cause_date_slot.date_raw} '{cause_date_slot.surface_form}'의 다음 날(민법 제157조 초일 불산입 기준 {expected_d})을 "
                                    f"불일치하는 {d_stated}로 기재하여 달력 계산과 충돌한다."
                                ),
                                excerpt_text=f"{cause_date_slot.clause_text} ... {next_day_slot.clause_text}",
                                extra_features={
                                    "cause_date": str(cause_date_slot.date_obj),
                                    "effect_date": str(d_stated),
                                    "expected_date": str(expected_d),
                                },
                            )

                # 2) 각 선후 규칙 검사 (절대 일자 2개 역전 또는 같은 날 시각 역전, B등급)
                rule_emitted = False
                for rule in EVENT_ORDER_RULES:
                    c_kind = rule["cause_kind"]
                    e_kinds = rule["effect_kinds"]

                    cause_slot: Optional[EventSlot] = None
                    effect_slot: Optional[EventSlot] = None

                    s2_matches_e = s2.kind in e_kinds or (
                        rule["rule_id"] == "DISPOSITION_BEFORE_NOTICE" and s2.kind == "퇴사" and "통지" in s2.surface_form
                    )
                    s1_matches_e = s1.kind in e_kinds or (
                        rule["rule_id"] == "DISPOSITION_BEFORE_NOTICE" and s1.kind == "퇴사" and "통지" in s1.surface_form
                    )

                    if s1.kind == c_kind and s2_matches_e:
                        cause_slot, effect_slot = s1, s2
                    elif s2.kind == c_kind and s1_matches_e:
                        cause_slot, effect_slot = s2, s1

                    if not cause_slot or not effect_slot:
                        continue

                    # T2, D1: 사전통지·해고예고·출석요구·의견제출 통지는 처분 전 절차가 정상이므로 제외
                    if rule["rule_id"] == "DISPOSITION_BEFORE_NOTICE":
                        pair_scope_notice = f"{cause_slot.clause_text} {effect_slot.clause_text}"
                        if PRIOR_NOTICE_EXCLUDE_RE.search(pair_scope_notice):
                            continue

                    # R8: 기간 비교는 같은 기간 안에서만!
                    if rule["rule_id"] == "PERIOD_START_BEFORE_END":
                        if cause_slot.period_group_id is not None and effect_slot.period_group_id is not None:
                            if cause_slot.period_group_id != effect_slot.period_group_id:
                                continue
                        elif cause_slot.period_group_id is not None or effect_slot.period_group_id is not None:
                            continue
                        else:
                            c_t = cause_slot.target or ""
                            e_t = effect_slot.target or ""
                            if not c_t or not e_t or not _same_object_noun(c_t, e_t):
                                continue

                    # R5: 동일 주체 요구 검증 (입사 -> 퇴사 생애주기 등)
                    if rule.get("require_same_subject"):
                        if cause_slot.subject and effect_slot.subject and cause_slot.subject != effect_slot.subject:
                            continue

                    # R5: 상대방 관계 주체 상이 검증 (신청->처분, 발송->도달 등에서 동일 주체이면 오탐 제외)
                    if rule.get("require_different_subject"):
                        if cause_slot.subject and effect_slot.subject and cause_slot.subject == effect_slot.subject:
                            continue

                    # R4: 대상 엄격 일치 요구 검증 (Z1, Z4)
                    if rule.get("require_target_match"):
                        c_target = cause_slot.target or ""
                        e_target = effect_slot.target or ""

                        # F6: 처분 → 통지 규칙에서 통지 쪽 대상이 비면 사건 낱말 바로 앞 명사를 대상으로 쓴다
                        # (대상이 '통지서'처럼 사건 낱말뿐인 경우 포함)
                        e_extra = ""
                        if rule["rule_id"] == "DISPOSITION_BEFORE_NOTICE" and c_target and not _DISP_EVENT_TAIL_RE.sub("", re.sub(r"\s", "", e_target)):
                            e_extra = _preceding_np_target(effect_slot)
                            e_target = e_target or e_extra

                        # Z1: 대상이 빈 슬롯끼리는 비교하지 않는다
                        if not c_target or not e_target:
                            continue

                        # 수식어(1차 vs 2차, A vs B)가 다르면 서로 다른 사건이므로 무조건 제외 (R4)
                        mod_c = _extract_target_modifier(c_target)
                        mod_e = _extract_target_modifier(e_target)
                        if (mod_c or mod_e) and mod_c != mod_e:
                            continue

                        # 대상 일치는 _same_object_noun(엄격 일치) 하나로만 정한다 (Z1)
                        # Z2-③: 발생->청구/신고 규칙은 발생 대상과 청구의 원인 대상(cause_target)을 비교한다
                        eff_comp_target = (
                            effect_slot.cause_target
                            if (rule["rule_id"] == "OCCURRENCE_BEFORE_CLAIM" and effect_slot.cause_target)
                            else e_target
                        )
                        matched_target = _same_object_noun(
                            c_target,
                            eff_comp_target,
                            left_has_anaphora=cause_slot.has_anaphora,
                            right_has_anaphora=effect_slot.has_anaphora,
                        )

                        if not matched_target and rule["rule_id"] == "DISPOSITION_BEFORE_NOTICE":
                            matched_target = _disposition_notice_target_match(cause_slot, effect_slot, e_extra)
                        if not matched_target:
                            continue

                    # F3: 통지 절의 목적어로 쓰인 처분 명사(예: '그 ○○처분을 통지')는 처분 사건이 아니다
                    if rule["rule_id"] == "DISPOSITION_BEFORE_NOTICE" and _is_notice_object(cause_slot):
                        continue

                    # AA5: 사후 불복/소송/심판 청구가 과거 결정을 대상으로 삼는 정상 회고 서술은 문장 안의 쌍 단위로 역전 판정에서 제외
                    if rule["rule_id"] in ("TARGET_BOUND_DISPOSITION", "RECEIPT_BEFORE_AMENDMENT"):
                        pair_scope = f"{cause_slot.clause_text} {effect_slot.clause_text}"
                        if re.search(r"(?:대상으로\s*(?:한다|삼고|삼는다|삼아|하고|지정한다)|(?:취소|위법|무효)[를을]?\s*(?:구하|구한|구합|다투|다툽|다퉜))", pair_scope):
                            continue
                        if cause_slot.target in ("소", "소송", "행정소송", "취소소송") or cause_slot.surface_form == "소송제기":
                            continue

                    # 두 슬롯 모두 절대 일자(date_obj)를 가진 경우 B등급 판정 (일자 역전 또는 같은 날 시각 역전)
                    if cause_slot.date_obj and effect_slot.date_obj:
                        d_cause = cause_slot.date_obj
                        d_effect = effect_slot.date_obj

                        if d_effect < d_cause:
                            excerpt = f"{cause_slot.surface_form}({cause_slot.date_raw}) <-> {effect_slot.surface_form}({effect_slot.date_raw}) — {cause_slot.clause_text} ... {effect_slot.clause_text}"
                            sub_id = rule["rule_id"]

                            _emit_temporal_inversion(
                                block_obj=block,
                                heading=eff_h,
                                rule_sub_id=sub_id,
                                evidence_grade=EvidenceGrade.B,
                                title=f"사건 일자 선후 모순: {cause_slot.surface_form}({cause_slot.date_raw})보다 {effect_slot.surface_form}({effect_slot.date_raw})이 앞섬",
                                detail_body=(
                                    f"선행 '{cause_slot.surface_form}({cause_slot.date_raw})'보다 후행 "
                                    f"'{effect_slot.surface_form}({effect_slot.date_raw})'이 시간상 앞서 기재되어 "
                                    f"인과적 선후 관계가 모순된다 ({rule['statute']})."
                                ),
                                excerpt_text=excerpt,
                                extra_features={
                                    "cause_date": str(d_cause),
                                    "effect_date": str(d_effect),
                                    "statute": rule["statute"],
                                },
                            )
                            rule_emitted = True
                        elif (
                            d_effect == d_cause
                            and cause_slot.time_min is not None
                            and effect_slot.time_min is not None
                            and effect_slot.time_min < cause_slot.time_min
                        ):
                            c_ts = cause_slot.time_str or f"{cause_slot.time_min // 60:02d}:{cause_slot.time_min % 60:02d}"
                            e_ts = effect_slot.time_str or f"{effect_slot.time_min // 60:02d}:{effect_slot.time_min % 60:02d}"
                            excerpt = (
                                f"{cause_slot.surface_form}({cause_slot.date_raw} {c_ts}) <-> "
                                f"{effect_slot.surface_form}({effect_slot.date_raw} {e_ts}) — {cause_slot.clause_text} ... {effect_slot.clause_text}"
                            )
                            sub_id = rule["rule_id"]

                            _emit_temporal_inversion(
                                block_obj=block,
                                heading=eff_h,
                                rule_sub_id=sub_id,
                                evidence_grade=EvidenceGrade.B,
                                title=(
                                    f"사건 일시 선후 모순: 같은 날({d_cause}) {cause_slot.surface_form}({c_ts})보다 "
                                    f"{effect_slot.surface_form}({e_ts}) 시각이 앞섬"
                                ),
                                detail_body=(
                                    f"동일 일자({d_cause})에 선행 '{cause_slot.surface_form}({c_ts})'보다 후행 "
                                    f"'{effect_slot.surface_form}({e_ts})'의 시각이 앞서 기재되어 "
                                    f"인과적 선후 관계가 모순된다 ({rule['statute']})."
                                ),
                                excerpt_text=excerpt,
                                extra_features={
                                    "cause_date": str(d_cause),
                                    "effect_date": str(d_effect),
                                    "cause_time": c_ts,
                                    "effect_time": e_ts,
                                    "statute": rule["statute"],
                                },
                            )
                            rule_emitted = True

                # T2: 같은 날 서술 순서 연결어('-ㄴ 뒤', '그 후', '이후' 등) 시각 역전 보충 판정
                if same_day_narrative_inversion and not rule_emitted and s1.date_obj and s2.date_obj:
                    c_ts = s1.time_str or f"{(s1.time_min or 0) // 60:02d}:{(s1.time_min or 0) % 60:02d}"
                    e_ts = s2.time_str or f"{(s2.time_min or 0) // 60:02d}:{(s2.time_min or 0) % 60:02d}"
                    _emit_temporal_inversion(
                        block_obj=block,
                        heading=eff_h,
                        rule_sub_id="SAME_DAY_TIME_INVERSION",
                        evidence_grade=EvidenceGrade.B,
                        title=f"같은 날 서술 순서와 시각 역전: 선행 사건({s1.date_raw} {c_ts}) 후속 서술이나 시각은 앞선 {e_ts} 기재",
                        detail_body=(
                            f"동일 일자({s1.date_obj})에 선행 '{s1.surface_form}({c_ts})' 이후의 후속 행위로 적으면서 "
                            f"시각은 그보다 앞선 {e_ts}('{s2.surface_form}')로 기재하여 시간 선후 관계가 모순된다."
                        ),
                        excerpt_text=f"{s1.clause_text} ... {s2.clause_text}",
                        extra_features={
                            "cause_date": str(s1.date_obj),
                            "effect_date": str(s2.date_obj),
                            "cause_time": c_ts,
                            "effect_time": e_ts,
                        },
                    )

        # 5-3. T3: 명시적 인과·근거 연결구 일자 역전 검증 (EXPLICIT_CAUSAL_BASIS_INVERSION, D3 반영)
        sent_list: List[Tuple[int, int, str]] = []
        last_sp = 0
        for m_s in SENTENCE_DELIM_RE.finditer(norm_block):
            s_part = norm_block[last_sp:m_s.end()].strip()
            if s_part:
                sent_list.append((last_sp, m_s.end(), s_part))
            last_sp = m_s.end()
        if last_sp < len(norm_block):
            s_rem = norm_block[last_sp:].strip()
            if s_rem:
                sent_list.append((last_sp, len(norm_block), s_rem))

        for s_idx, (_, _, sent_text) in enumerate(sent_list):
            if (
                EXCLUDE_CASE_LAW_RE.search(sent_text)
                or EXCLUDE_OPPONENT_CLAIM_RE.search(sent_text)
                or EXCLUDE_NEGATION_RE.search(sent_text)
                or CORRECTION_MARKER_RE.search(sent_text)
                or _CAUSAL_FUTURE_EXCLUDE_RE.search(sent_text)
                or _CAUSAL_RATIFICATION_EXCLUDE_RE.search(sent_text)
                or _CAUSAL_APPEAL_EXCLUDE_RE.search(sent_text)
            ):
                continue

            # (B) 역행 인과: 결과(d_X) 선행 후 '그/위/이 사건 [명사]의 사유·근거·원인·배경·계기가 된 ... 원인(d_Y)'
            for m_rev in _CAUSAL_BASIS_REV_RE.finditer(sent_text):
                post_rev = sent_text[m_rev.end():]
                m_dy_rev = re.search(_DATE_PAT, post_rev)
                if not m_dy_rev:
                    continue
                dy_raw = m_dy_rev.group(0).strip()
                d_y = _parse_date_str(dy_raw)
                if not d_y:
                    continue

                pre_rev = sent_text[:m_rev.start()]
                pre_dates_rev = list(re.finditer(_DATE_PAT, pre_rev))
                dx_raw = ""
                d_x: Optional[datetime.date] = None
                if pre_dates_rev:
                    dx_raw = pre_dates_rev[-1].group(0).strip()
                    d_x = _parse_date_str(dx_raw)
                elif m_rev.start() <= 25 and s_idx > 0:
                    prev_sent = sent_list[s_idx - 1][2]
                    if not (
                        EXCLUDE_CASE_LAW_RE.search(prev_sent)
                        or EXCLUDE_OPPONENT_CLAIM_RE.search(prev_sent)
                        or EXCLUDE_NEGATION_RE.search(prev_sent)
                        or CORRECTION_MARKER_RE.search(prev_sent)
                    ):
                        prev_dates = list(re.finditer(_DATE_PAT, prev_sent))
                        if prev_dates:
                            dx_raw = prev_dates[-1].group(0).strip()
                            d_x = _parse_date_str(dx_raw)

                if d_x and d_y > d_x:
                    _emit_temporal_inversion(
                        block_obj=block,
                        heading=eff_h,
                        rule_sub_id="EXPLICIT_CAUSAL_BASIS_INVERSION",
                        evidence_grade=EvidenceGrade.B,
                        title=f"인과·근거 일자 선후 모순: 결과 행위({dx_raw})의 사유·근거가 된 사건 일자({dy_raw})가 결과보다 뒤임",
                        detail_body=(
                            f"선행 결과({dx_raw})의 원인·근거로 지목된 사건('{m_rev.group(0).strip()}')의 일자({dy_raw})가 "
                            f"결과 일자({dx_raw})보다 미래로 기재되어 인과적 선후 관계가 모순된다."
                        ),
                        excerpt_text=sent_text,
                        extra_features={
                            "cause_date": str(d_y),
                            "effect_date": str(d_x),
                            "causal_marker": m_rev.group(0).strip(),
                        },
                    )

            # (A) 순행·수식 인과 (D3): '날짜(d_Y) + 과거 관형형 + 명사 + 인과 연결 표지' 직접 결합 (절 경계·법령 조문·규범 시행 제외)
            for m_np in _CAUSAL_NP_WITH_DATE_RE.finditer(sent_text):
                mid_text = sent_text[m_np.end("dy"):m_np.start("link")]
                # D3: 날짜와 인과 연결 표지 사이에 절 경계(쉼표·세미콜론·연결 어미)가 있으면 제외
                if _CAUSAL_NP_CLAUSE_BOUNDARY_RE.search(mid_text):
                    continue
                # D3: 법령·조문('제N조') 인용 또는 규범 시행일('시행되는/시행된 규정') 제외
                if _CAUSAL_STATUTE_NORM_EXCLUDE_RE.search(mid_text):
                    continue

                dy_raw = m_np.group("dy").strip()
                d_y = _parse_date_str(dy_raw)
                if not d_y:
                    continue

                # 결과 일자(d_X) 탐색:
                # 1) 인과 연결 표지 뒤(post_seg) 결과 절에 날짜가 있으면 그 날짜를 결과 일자로 채택
                post_seg = re.sub(r"^\s*,\s*", "", sent_text[m_np.end():])
                m_coord_post = _CAUSAL_NP_CLAUSE_BOUNDARY_RE.search(post_seg)
                post_clause = post_seg[:m_coord_post.start()] if m_coord_post else post_seg
                m_dx_post = re.search(_DATE_PAT, post_clause)

                dx_raw = ""
                d_x = None
                if m_dx_post:
                    dx_raw = m_dx_post.group(0).strip()
                    d_x = _parse_date_str(dx_raw)
                else:
                    # 2) 결과절에 날짜가 없고 문장 앞쪽 주어구/선행절에 결과 일자가 있는 경우
                    pre_seg = sent_text[:m_np.start()]
                    coord_matches = list(_CAUSAL_NP_CLAUSE_BOUNDARY_RE.finditer(pre_seg))
                    if not coord_matches:
                        m_dx_pre = re.search(_DATE_PAT, pre_seg)
                        if m_dx_pre:
                            dx_raw = m_dx_pre.group(0).strip()
                            d_x = _parse_date_str(dx_raw)
                    else:
                        last_cm = coord_matches[-1]
                        after_coord = pre_seg[last_cm.end():]
                        m_dx_after = re.search(_DATE_PAT, after_coord)
                        if m_dx_after:
                            dx_raw = m_dx_after.group(0).strip()
                            d_x = _parse_date_str(dx_raw)
                        elif re.search(
                            r"^\s*(?:이는|이\s?처분은|위\s?[가-힣]{1,12}[은는]|그\s?[가-힣]{1,12}[은는]|"
                            r"해당\s?[가-힣]{1,12}[은는]|이\s?사건\s?[가-힣]{1,12}[은는])",
                            after_coord,
                        ):
                            before_coord = pre_seg[:last_cm.start()]
                            pre_dates_all = list(re.finditer(_DATE_PAT, before_coord))
                            if pre_dates_all:
                                dx_raw = pre_dates_all[-1].group(0).strip()
                                d_x = _parse_date_str(dx_raw)

                if d_x and d_y > d_x:
                    _emit_temporal_inversion(
                        block_obj=block,
                        heading=eff_h,
                        rule_sub_id="EXPLICIT_CAUSAL_BASIS_INVERSION",
                        evidence_grade=EvidenceGrade.B,
                        title=f"인과·근거 일자 선후 모순: 원인 사건({dy_raw})이 그에 따른 결과 행위({dx_raw})보다 뒤임",
                        detail_body=(
                            f"인과·근거 구문('{m_np.group(0).strip()}')의 원인 일자({dy_raw})가 "
                            f"그에 따른 결과 행위 일자({dx_raw})보다 미래로 기재되어 인과적 선후 관계가 모순된다."
                        ),
                        excerpt_text=sent_text,
                        extra_features={
                            "cause_date": str(d_y),
                            "effect_date": str(d_x),
                            "causal_marker": m_np.group("link").strip(),
                        },
                    )
