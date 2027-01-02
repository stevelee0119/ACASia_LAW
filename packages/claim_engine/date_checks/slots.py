"""사건 슬롯 추출 — 블록 글을 절로 나누고 절마다 (주체, 사건 종류, 대상, 일시)를 읽는다.

`claim_engine.date_verifier`에 있던 정의를 글자 그대로 옮겼다.
"""
from __future__ import annotations

import datetime
import re
from typing import Dict, List, Optional, Tuple

from .vocabulary import (
    DOCUMENT_OBJECT_NOUNS,
    EVENT_KIND_SURFACE_FORMS,
    GENERIC_EVENT_NOUNS,
    ORGAN_ACTOR_END_RE,
    PARTY_TITLES_SET,
)
from .reading import (
    SENTENCE_DELIM_RE,
    TIME_RE,
    _DATE_NO_YEAR_RE,
    _DATE_PAT,
    _parse_date_str,
    _parse_time_match,
    _parse_valid_date,
)
from .slot_parts import (
    CLAUSE_DELIMITER_RE,
    EXCLUDE_OPPONENT_CLAIM_RE,
    RELATIVE_NEXT_DAY_RE,
    RELATIVE_SAME_DAY_RE,
    SUBJECT_RE,
    TARGET_PRE_RE,
    ZERO_HOUR_RE,
    EventSlot,
    _POST_TARGET_TAIL_RE,
    _TARGET_WINDOW,
    _apply_correction_slots,
    _check_target_anaphora,
    _clean_target_candidate,
    _has_own_object_marker,
    _is_clause_excluded,
    _is_passive_or_intransitive_event,
    _normalize_target,
)


def _extract_clause_slots(block_text: str) -> List[EventSlot]:
    """블록 텍스트를 절 단위로 결정적 분리하고 각 절마다 사건 슬롯을 추출한다 (R1~R9 전면 반영)."""
    slots: List[EventSlot] = []

    # 블록 내 기준 연도 추적 (기본값)
    m_yr_block = re.search(r"(?<!\d)(?:19|20)\d{2}(?!\d)", block_text)
    current_year = int(m_yr_block.group(0)) if m_yr_block else None

    # 절 분리
    clause_parts: List[Tuple[str, int, int, str]] = []
    last_end = 0
    for m_del in CLAUSE_DELIMITER_RE.finditer(block_text):
        part = block_text[last_end:m_del.start()].strip()
        if part:
            clause_parts.append((part, last_end, m_del.start(), m_del.group(0)))
        last_end = m_del.end()
    rem = block_text[last_end:].strip()
    if rem:
        clause_parts.append((rem, last_end, len(block_text), ""))

    last_subject: Optional[str] = None
    last_target: Optional[str] = None
    last_topic_target: Optional[str] = None
    last_clause_date_obj: Optional[datetime.date] = None
    last_clause_date_raw: str = ""
    last_date_clause_idx: int = -10
    last_clause_had_time: bool = False
    # F4: 사건 낱말 없이 날짜만 있는 절(예: '…일 ○○ 결과에 기초하여')의 날짜를 같은 문장 다음 절 사건에 넘긴다
    orphan_date: Optional[Tuple[datetime.date, str]] = None
    next_clause_has_anaphora = False
    period_counter = 0
    prev_delim = ""

    for clause_idx, (clause_text, start_pos, end_pos, delim_str) in enumerate(clause_parts):
        # R6: 5대 제외 문맥 절 단위 필터링 (구분자 결합 형태 포함 검사)
        if _is_clause_excluded(clause_text) or _is_clause_excluded(clause_text + delim_str):
            prev_delim = delim_str
            if "." in delim_str:
                last_clause_had_time = False
            continue

        # 연도 추적
        m_yr = re.search(r"(?<!\d)(?:19|20)\d{2}(?!\d)", clause_text)
        if m_yr:
            current_year = int(m_yr.group(0))

        # 주체 추출 (R5: 기관명 접미 규칙 적용, 피동형 아닌 경우 같은 문장 물려받기)
        subj = None
        subj_span: Optional[Tuple[int, int]] = None
        m_subj = SUBJECT_RE.search(clause_text)
        if m_subj:
            subj = (m_subj.group("party") or m_subj.group("organ") or "").strip()
            subj_span = m_subj.span()
            last_subject = subj
        else:
            is_passive = bool(
                re.search(
                    r"(?:내려진|내려졌|발령되|처분되|결정되|송달되|도달되|도달하|도달했|도달한|수령되|지급되|이루어졌)",
                    clause_text,
                )
            )
            if last_subject and not is_passive:
                subj = last_subject

        # 마침표가 있으면 문장 종결로 보아 주체 및 피동 주제 물려받기 초기화 (Z2-④)
        if "." in delim_str:
            last_subject = None
            last_topic_target = None

        # 기간 표현 (D1부터 D2까지) 검사: 기간시작 및 기간종료 슬롯 생성 (R8: period_group_id 부여)
        m_period = re.search(
            rf"(?P<d1>{_DATE_PAT})\s*(?:부터|~|∼)\s*(?P<d2>{_DATE_PAT})\s*까지",
            clause_text,
        )
        if m_period:
            period_counter += 1
            d1_raw = m_period.group("d1").strip()
            d2_raw = m_period.group("d2").strip()
            d1_obj = _parse_date_str(d1_raw)
            d2_obj = _parse_date_str(d2_raw)

            target_period = "기간"
            for comp in ("임대", "근로", "계약", "재직"):
                if comp in clause_text:
                    target_period = comp
                    break
            last_target = target_period

            slots.append(
                EventSlot(
                    clause_text=clause_text,
                    kind="기간시작",
                    surface_form="시작",
                    date_obj=d1_obj,
                    date_raw=d1_raw,
                    period_group_id=period_counter,
                    subject=subj,
                    target=target_period,
                    span_in_block=(start_pos, end_pos),
                )
            )
            slots.append(
                EventSlot(
                    clause_text=clause_text,
                    kind="기간종료",
                    surface_form="종료",
                    date_obj=d2_obj,
                    date_raw=d2_raw,
                    period_group_id=period_counter,
                    subject=subj,
                    target=target_period,
                    span_in_block=(start_pos, end_pos),
                )
            )
            continue

        # 절 내 날짜 수집 (절대 일자 및 연도 생략 일자 복원, R9)
        date_entries: List[Tuple[int, int, datetime.date, str]] = []
        for m_d in re.finditer(_DATE_PAT, clause_text):
            d_raw = m_d.group(0).strip()
            d_obj = _parse_date_str(d_raw)
            if d_obj:
                date_entries.append((m_d.start(), m_d.end(), d_obj, d_raw))

        if current_year:
            for m_ny in _DATE_NO_YEAR_RE.finditer(clause_text):
                if not any(d[0] <= m_ny.start() < d[1] for d in date_entries):
                    m_val = int(m_ny.group("m1") or m_ny.group("m2"))
                    d_val = int(m_ny.group("d1") or m_ny.group("d2"))
                    d_obj = _parse_valid_date(current_year, m_val, d_val)
                    if d_obj:
                        date_entries.append((m_ny.start(), m_ny.end(), d_obj, m_ny.group(0).strip()))

        # 절 내 시각 수집 (T2, D2)
        time_entries: List[Tuple[int, int, str, int]] = []
        for m_t in TIME_RE.finditer(clause_text):
            parsed_t = _parse_time_match(m_t)
            if parsed_t:
                time_entries.append((m_t.start(), m_t.end(), parsed_t[0], parsed_t[1]))

        # R7, U1: 새 주기 및 글쓴이가 밝힌 순서 표지 ('새로' 포괄)
        is_new_cycle = bool(re.search(r"(?:다시|재차|새로운|새로)", clause_text))
        has_subsequent_order = bool(re.search(r"(?:그\s*후|이후|뒤이어|다음에|그\s*뒤)", clause_text))

        # 상대 일자 표지
        is_next = bool(RELATIVE_NEXT_DAY_RE.search(clause_text))
        is_zero = bool(ZERO_HOUR_RE.search(clause_text))
        is_same_day = bool(RELATIVE_SAME_DAY_RE.search(clause_text))

        # T2: 같은 날('같은 날', '당일', '동일자', '그날') 또는 한 문장 내 연속 시각 절의 날짜 물려받기
        if not date_entries and orphan_date is not None:
            date_entries.append((0, 0, orphan_date[0], orphan_date[1]))
        orphan_date = None
        if date_entries:
            last_clause_date_obj = date_entries[-1][2]
            last_clause_date_raw = date_entries[-1][3]
            last_date_clause_idx = clause_idx
            last_clause_had_time = bool(time_entries)
        elif last_clause_date_obj is not None and not is_next:
            if is_same_day and ("." not in prev_delim or clause_idx == last_date_clause_idx + 1):
                date_entries.append((0, 0, last_clause_date_obj, last_clause_date_raw))
                last_date_clause_idx = clause_idx
            elif ("." not in prev_delim) and bool(time_entries) and last_clause_had_time:
                date_entries.append((0, 0, last_clause_date_obj, last_clause_date_raw))

        # 대상 수식어 구간(예: '위 인가 신청에 대하여', '이 사건 신청에 대한' 등) 수집
        target_prep_spans = []
        for m_tp in re.finditer(r"(?:[그위해당동본이]\s*)?[가-힣0-9]{1,10}\s*(?:에\s*(?:대한|대하여|대해|관한|관하여|관해))", clause_text):
            pre_part = clause_text[:m_tp.start()].rstrip()
            if pre_part.endswith(("한", "낸", "제출한", "신청한", "청구한", "받은", "내린")):
                continue
            target_prep_spans.append(m_tp.span())
        # T2: 통지·발송 절에서 목적어/주어로 쓰인 분리형 '처분/결정'('[수식어] 처분을 통지', '위 [수식어] 처분이 통보되' 등)이 중복 처분 슬롯이 되지 않도록 배제
        for m_obj in re.finditer(
            r"(?:(?:그|위|해당|동|본건|이\s*사건)\s*)?(?:[가-힣0-9]{2,12}\s+)(?P<obj>처분|결정|의결|명령|판정)[을를이가은는]\s*"
            r"(?=(?:[가-힣0-9]+\s+){0,2}(?:통지|발송|송부|송달|고지|통보))",
            clause_text,
        ):
            target_prep_spans.append(m_obj.span("obj"))

        # 절 안의 모든 사건 낱말 출현 위치 수집 (R2)
        event_matches: List[Tuple[int, int, str, str]] = []
        for kind, surfs in EVENT_KIND_SURFACE_FORMS.items():
            for s in surfs:
                idx = 0
                while True:
                    f_idx = clause_text.find(s, idx)
                    if f_idx == -1:
                        break
                    # 주체 매칭 구간(예: '신청인은'의 '신청')은 배제
                    if subj_span and subj_span[0] <= f_idx < subj_span[1]:
                        idx = f_idx + len(s)
                        continue
                    # 대상 수식어 구간(예: '인가 신청에 대하여') 안의 사건 낱말은 배제
                    if any(sp[0] <= f_idx < sp[1] for sp in target_prep_spans):
                        idx = f_idx + len(s)
                        continue
                    event_matches.append((f_idx, f_idx + len(s), kind, s))
                    idx = f_idx + len(s)

        # 겹치는 구간 중 가장 긴 표면형만 선택하여 정렬
        event_matches.sort(key=lambda x: (x[0], -(x[1] - x[0])))
        filtered_events: List[Tuple[int, int, str, str]] = []
        last_e = -1
        for start, end, kind, s in event_matches:
            if start >= last_e:
                filtered_events.append((start, end, kind, s))
                last_e = end

        # R1: 사건 낱말이 없는 절은 슬롯을 만들지 않는다 (기본값 분기 완전 삭제)
        if not filtered_events:
            if "." in delim_str:
                last_clause_had_time = False
            elif (
                date_entries
                and "\n" not in delim_str and "," not in delim_str and ";" not in delim_str
                # '…일자 ○○(문서)'처럼 날짜가 문서의 작성일을 가리키면 넘기지 않는다
                and not re.match(r"\s?자(?:\s|$)", clause_text[date_entries[-1][1]:])
            ):
                orphan_date = (date_entries[-1][2], date_entries[-1][3])
            prev_delim = delim_str
            continue

        # 각 사건 낱말마다 가장 가까운 날짜 및 주체 매칭 및 슬롯 생성 (R2, R5)
        clause_slots: List[EventSlot] = []
        for e_start, e_end, kind, surf in filtered_events:
            pre_text = clause_text[:e_start].strip()

            # 사건 낱말 단위 선행 주체 추출 (R5)
            evt_subj = None
            subj_matches = list(SUBJECT_RE.finditer(pre_text))
            if subj_matches:
                last_m_subj = subj_matches[-1]
                evt_subj = (last_m_subj.group("party") or last_m_subj.group("organ") or "").strip()
            elif subj:
                evt_subj = subj

            # 선행(수식) 날짜 최우선 매칭: 사건 낱말 앞선 날짜 중 가장 가까운 날짜
            matched_date_obj: Optional[datetime.date] = None
            matched_date_raw: str = ""
            if date_entries:
                pre_dates = [d for d in date_entries if d[1] <= e_start]
                if pre_dates:
                    best_date = min(pre_dates, key=lambda d: e_start - d[1])
                else:
                    best_date = min(date_entries, key=lambda d: abs(d[0] - e_start))
                matched_date_obj = best_date[2]
                matched_date_raw = best_date[3]

            # T2: 사건 낱말에 가장 가까운 시각 매칭 (선행 시각 우선)
            matched_time_str: Optional[str] = None
            matched_time_min: Optional[int] = None
            if time_entries:
                pre_times = [t for t in time_entries if t[1] <= e_start]
                if pre_times:
                    best_time = min(pre_times, key=lambda t: e_start - t[1])
                else:
                    best_time = min(time_entries, key=lambda t: abs(t[0] - e_start))
                matched_time_str = best_time[2]
                matched_time_min = best_time[3]

            # 대상(target) 추출 (R3: 문서 명사 우선, TARGET_PRE_RE, 지시어 해소, U3: 피동·자동사 대상 포착)
            target: Optional[str] = None
            has_anaphora = False
            following_evt = clause_text[e_end:]

            # 1) 사건 낱말 앞 문서 명사구 우선 채택 (R3)
            for doc_n in DOCUMENT_OBJECT_NOUNS:
                if doc_n in pre_text or doc_n in clause_text:
                    target = doc_n
                    if any(ana in (pre_text or clause_text) for ana in ("그 " + doc_n, "위 " + doc_n, "해당 " + doc_n, "동 " + doc_n, "본건 " + doc_n, "이 사건 " + doc_n, "위" + doc_n)):
                        has_anaphora = True
                    last_target = target
                    last_topic_target = target
                    break

            # 2) TARGET_PRE_RE 매칭 (Z2, AA2, AA3, AA4: 창 끊기, 지시어 독립 토큰, 기관 끝 고정)
            if not target:
                # 평가 측 후속 P1: TARGET_PRE_RE는 끝(\s*$)에 붙는 꼴이라 일치 길이가 짧다(공백 제외 약 150자). 사건마다 절 앞부분 전체를
                # 검색하면 한 절에 사건이 많을 때 이차 시간이 들므로 끝 _TARGET_WINDOW자 창에서만 찾는다(결과 같음)
                m_target = TARGET_PRE_RE.search(pre_text[-_TARGET_WINDOW:])
                if not m_target and kind in ("처분", "통지", "발송") and clause_text[e_end:e_end + 1] in ("을", "를"):
                    m_target = TARGET_PRE_RE.search(clause_text[:e_end + 1][-_TARGET_WINDOW:])
                if m_target:
                    t_raw = _clean_target_candidate(m_target.group("target").strip())
                    if t_raw:
                        is_actor = (
                            t_raw in PARTY_TITLES_SET
                            or bool(ORGAN_ACTOR_END_RE.search(t_raw))
                            or t_raw in ("관할청", "처분청", "행정청", "재판장", "법원", "회사", "담당 부서")
                        )
                        if not is_actor:
                            t_has_ana, t_core = _check_target_anaphora(t_raw)
                            cleaned = _normalize_target(t_core) if t_has_ana else _normalize_target(t_raw)
                            if t_has_ana:
                                has_anaphora = True
                                target = cleaned or last_target
                            else:
                                target = cleaned
                            if target:
                                last_target = target
                                last_topic_target = target

                # 지시어 대명사 '이에 대한', '그에 대한', '이를' 해소
                if not target and re.search(r"(?:(?:이|그|위)\s*에\s*(?:대한|대하여|대해|관한|관하여|관해)|(?:^|\s)(?:이를|그것을)\s*$)", pre_text):
                    has_anaphora = True
                    if last_target:
                        target = last_target
                        last_topic_target = target

            # 2-2) 후행 텍스트가 '...에 대한 것입니다/처분입니다' 꼴인 경우, 대상 신청을 찾아 target으로 채택 (W3, AA2)
            if not target and _POST_TARGET_TAIL_RE.search(following_evt):
                # 평가 측 후속 P1: 무거운 앞부분(대상 명사구) 없이 고정 꼴('…에 대한 것이다·처분')이 있을 때만 전체 정규식을 돌린다(결과 같음)
                m_post = re.search(
                    r"(?P<post_target>(?:[그위해당동이]\s*)?(?:(?:\d+차|[A-Za-z])\s+)?(?:[가-힣0-9]{1,15}\s+){0,2}[가-힣0-9]{1,15})"
                    r"(?:에\s*(?:대한|대하여|따른))\s*(?:것(?:이다|입니다)|처분|결정|명령)",
                    following_evt
                )
                if m_post:
                    pt_raw = _clean_target_candidate(m_post.group("post_target").strip())
                    if pt_raw:
                        pt_has_ana, pt_core = _check_target_anaphora(pt_raw)
                        pt_clean = _normalize_target(pt_core) if pt_has_ana else _normalize_target(pt_raw)
                        if pt_has_ana:
                            has_anaphora = True
                            target = pt_clean or last_target
                        else:
                            target = pt_clean
                        if target:
                            last_target = target
                            last_topic_target = target

            # 3) U3, AA2, AA3, AA4, AA6, DD1: 피동·자동사 사건 낱말일 때, 같은 절의 'X(은|는|이|가)'에서 X가 문서·계약·사건 명사이면 X를 대상으로 바인딩
            if not target and _is_passive_or_intransitive_event(kind, surf, clause_text, following_evt):
                for m_topic in re.finditer(r"(?:^|[\s,;])(?P<x>(?:[그위해당동본이]\s*)?(?:(?:\d+차|[A-Za-z])\s+)?[가-힣0-9]{1,15})(?P<p>은|는|이|가)(?!\S)", clause_text):
                    cand_raw = _clean_target_candidate(m_topic.group("x").strip())
                    if not cand_raw:
                        continue
                    is_actor = (
                        cand_raw in PARTY_TITLES_SET
                        or bool(ORGAN_ACTOR_END_RE.search(cand_raw))
                        or cand_raw in ("관할청", "처분청", "행정청", "재판장", "법원", "회사", "담당 부서")
                    )
                    if is_actor:
                        continue
                    cand_has_ana, cand_core = _check_target_anaphora(cand_raw)
                    cand_clean = _normalize_target(cand_core) if cand_has_ana else _normalize_target(cand_raw)
                    # DD1: 사건 낱말뿐이거나 처분 성격/종류 명사뿐인 주제는 대상에서 제외하여 응답 사건의 AA1 승계 허용
                    if cand_clean in (
                        "신청", "청구", "처분", "결정", "통지", "명령", "계약", "보정",
                        "거부", "불승인", "기각", "각하", "승인", "인용", "불허", "불허가", "반려",
                    ):
                        continue
                    # DD1: 대상 유효성 검사는 정규화 전 이름(_cand_full)으로 계약·문서 접미어 검사
                    _cand_full = re.sub(r"\s+", "", cand_core if cand_has_ana else cand_raw)
                    is_valid_object = (
                        cand_clean in DOCUMENT_OBJECT_NOUNS
                        or _cand_full in DOCUMENT_OBJECT_NOUNS
                        or any(_cand_full.endswith(k) for k in ("계약", "협약", "합의", "신청", "청구", "처분", "결정", "명령", "사건", "소장", "화재", "사고", "손해", "재해", "보정"))
                    )
                    if is_valid_object:
                        if cand_has_ana:
                            has_anaphora = True
                            target = cand_clean or last_target
                        else:
                            target = cand_clean
                        last_target = target
                        last_topic_target = target
                        break
                if not target and kind in ("통지", "발송"):
                    m_disp_topic = re.search(
                        r"(?P<dt>(?:[그위해당동본이]\s*)?[가-힣0-9]{2,12})\s+(?:처분|결정|명령|통지)(?:은|는|이|가)",
                        clause_text,
                    )
                    if m_disp_topic:
                        dt_raw = _clean_target_candidate(m_disp_topic.group("dt").strip())
                        if dt_raw and dt_raw not in PARTY_TITLES_SET and not ORGAN_ACTOR_END_RE.search(dt_raw):
                            dt_ana, dt_core = _check_target_anaphora(dt_raw)
                            has_anaphora = has_anaphora or dt_ana
                            target = _normalize_target(dt_core if dt_ana else dt_raw) or last_target
                            if target:
                                last_target = target
                                last_topic_target = target

            # 4) 사건 표면형(surf) 자체에 고유 대상 명사가 합성된 경우 (예: '허가신청' -> '허가', '변경신청' -> '변경', '재심청구' -> '재심', '공사계약' -> '공사')
            # 처분의 성격/종류 명사('거부', '불승인', '기각', '각하', '승인', '인용', '불허', '불허가', '보정')는 고유 대상이 아니므로 제외
            if not target:
                surf_core = _normalize_target(surf)
                if surf_core and surf_core != surf and surf_core not in (
                    "신청", "청구", "처분", "결정", "통지", "명령", "계약", "보정",
                    "거부", "불승인", "기각", "각하", "승인", "인용", "불허", "불허가",
                ):
                    target = surf_core
                    last_target = target
                    last_topic_target = target

            # 4-2) 수식어('1차', '2차', 'A', 'B' 등) + 사건 낱말인 경우 (예: 'A 신청' -> 'A 신청', 'B 처분' -> 'B 처분')
            if not target:
                m_mod = re.search(r"(?:(?:\d+차|[A-Za-z])\s*)$", pre_text)
                if m_mod:
                    target = f"{m_mod.group(0).strip()} {surf}".strip()
                    last_target = target
                    last_topic_target = target

            # AA8: 사건 낱말 자체뿐인 대상(정규화 시 빈 문자열 또는 사건 낱말)은 대상 없음으로 처리하여 AA1 승계를 허용
            if target:
                norm_t = _normalize_target(target)
                if not norm_t or norm_t in ("처분", "결정", "명령", "보정명령", "보정", "통지", "신청", "청구"):
                    target = None

            # 5) AA1: 같은 문장에서 피동·자동사이고 자기 목적어·대상 표지가 없는 경우에만 앞 절 대상 승계 (우회 분기 삭제)
            if not target and (last_topic_target or last_target):
                if (
                    ("." not in prev_delim)
                    and _is_passive_or_intransitive_event(kind, surf, clause_text, following_evt)
                    and not _has_own_object_marker(clause_text)
                ):
                    target = last_topic_target or last_target
                    has_anaphora = True

            # Z2-③, AA2, AA3: 청구·신고 사건의 원인 대상(cause_target) 추출
            cause_target: Optional[str] = None
            if kind in ("신청", "신고"):
                m_cause = re.search(
                    r"(?P<cx>(?:[그위해당동이]\s*)?(?:(?:\d+차|[A-Za-z])\s+)?(?:[가-힣0-9]{1,15}\s+){0,2}[가-힣0-9]{1,15})"
                    r"(?:으로\s*인한|로\s*인한|에\s*따른|에\s*관한)",
                    clause_text[:e_end]
                )
                if m_cause:
                    cx_raw = _clean_target_candidate(m_cause.group("cx").strip())
                    if cx_raw:
                        cx_has_ana, cx_core = _check_target_anaphora(cx_raw)
                        cx_clean = _normalize_target(cx_core) if cx_has_ana else _normalize_target(cx_raw)
                        if cx_has_ana:
                            has_anaphora = True
                            cause_target = cx_clean or last_target
                        else:
                            cause_target = cx_clean

            slot = EventSlot(
                clause_text=clause_text,
                kind=kind,
                surface_form=surf,
                date_obj=matched_date_obj,
                date_raw=matched_date_raw,
                time_str=matched_time_str,
                time_min=matched_time_min,
                is_next_day=is_next,
                is_zero_hour=is_zero,
                is_new_cycle=is_new_cycle,
                has_subsequent_order=has_subsequent_order,
                subject=evt_subj,
                target=target,
                cause_target=cause_target,
                has_anaphora=has_anaphora,
                span_in_block=(start_pos, end_pos),
            )
            clause_slots.append(slot)
        # 한 절 내 동일 kind & 동일 date_obj & 동일 time_min 중복 슬롯 제거 (대상이 있는 슬롯 우선, 가장 긴 표면형 유지)
        seen_clause_kinds: Dict[Tuple[str, Optional[datetime.date], Optional[int]], EventSlot] = {}
        for cs in clause_slots:
            k = (cs.kind, cs.date_obj, cs.time_min)
            if (
                k not in seen_clause_kinds
                or (bool(cs.target), len(cs.surface_form)) > (bool(seen_clause_kinds[k].target), len(seen_clause_kinds[k].surface_form))
            ):
                seen_clause_kinds[k] = cs
        slots.extend(seen_clause_kinds.values())
        for vcs in seen_clause_kinds.values():
            if vcs.target:
                last_target = vcs.target
                last_topic_target = vcs.target

        if "에 대한" in delim_str or "에 대하여" in delim_str or "에 관한" in delim_str or "에 관하여" in delim_str:
            next_clause_has_anaphora = True
        else:
            next_clause_has_anaphora = False
        if "." in delim_str:
            last_clause_had_time = False
        prev_delim = delim_str

    # 지시어 해소: 대상이 없거나 일반 사건 명사('그 계약', '위 처분' 등 구체적 대상 부재)인 경우 앞선 슬롯에서 해소 (R4, AA7, AA8)
    for i in range(len(slots)):
        tgt_norm = _normalize_target(slots[i].target) if slots[i].target else ""
        if slots[i].has_anaphora and (not slots[i].target or not tgt_norm or tgt_norm in GENERIC_EVENT_NOUNS):
            for j in range(i - 1, -1, -1):
                if slots[j].target:
                    slots[i].target = slots[j].target
                    break
            # T2: 앞선 처분/결정 슬롯도 구체적 대상이 없는 경우('처분을 결정하고 ... 해당 처분을 통지'), 지시 결합 공유 대상 부여
            if not slots[i].target and slots[i].kind in ("통지", "발송"):
                for j in range(i - 1, -1, -1):
                    if slots[j].kind == "처분":
                        shared_t = slots[j].target or "처분_지시결합"
                        slots[j].target = shared_t
                        slots[i].target = shared_t
                        break

    # U2: 정정 문장 안에서는 정정 전 값(표지 앞 값)의 슬롯을 지우고, 정정 후 값('…로 바로잡/정정')만 남긴다
    slots = _apply_correction_slots(block_text, slots)

    # W2: 상대방 주장 문장 내 모든 슬롯 제외
    sent_spans = []
    last_s = 0
    for m_s in SENTENCE_DELIM_RE.finditer(block_text):
        sent_spans.append((last_s, m_s.end(), block_text[last_s:m_s.end()]))
        last_s = m_s.end()
    if last_s < len(block_text):
        sent_spans.append((last_s, len(block_text), block_text[last_s:]))

    for s_start, s_end, s_text in sent_spans:
        if EXCLUDE_OPPONENT_CLAIM_RE.search(s_text):
            slots = [s for s in slots if not (s_start <= s.span_in_block[0] < s_end)]

    return slots
