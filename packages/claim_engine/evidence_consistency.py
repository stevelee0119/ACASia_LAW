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

# 나눈 부품을 다시 들여온다. 이 모듈의 이름으로 쓰던 곳(제품 코드·시험)이 그대로 듣는다.
from packages.document_facts.exhibit_zone import LOOSE_ITEM, MENTION, mention_name, particle_led, same_exhibit_name
from .evidence.shared import (  # noqa: F401
    COMPLETION_PREDICATE_RE,
    DATE_RE,
    DOC_KIND_EVIDENCE_EXPLANATION,
    DOC_KIND_EVIDENCE_ORIGINAL,
    DOC_KIND_FACT_CONFIRMATION,
    DOC_KIND_OTHER,
    DOC_KIND_PLEADING,
    DOC_KIND_STATEMENT,
    ENGINE_NAME,
    EVIDENCE_KIND_CATEGORIES,
    _ADVERB_I,
    _COMPLETION_VERB_STEMS,
    _DERIVED_DOC_NAME_RE,
    _DIRECT_RE,
    _EXHIBIT_REF_SENTENCE_RE,
    _FIRST_PERSON_RE,
    _HEADING_LIST_ITEM_RE,
    _MEDIATED_RE,
    _OTHER_SUBJECT_RE,
    _PARTY_NAME_PAT,
    _PERCEPTION_PATTERNS,
    _PERC_RE,
    _PRIOR_SUBMISSION_RE,
    _REPORTED_RE,
    _detect_author_party,
    _finding,
)
from .evidence.perception import (  # noqa: F401
    _ACCESS_EXP_NEG_RE,
    _ACCESS_NEG_RE,
    _AUDITORY_CLAIM_RE,
    _CLOSED_RE,
    _CONCESSIVE,
    _ELSEWHERE_RE,
    _EVENT_PLACE_RE,
    _FORGET_RE,
    _HEARD_OBJECT_RE,
    _HIDDEN_INSIDE_RE,
    _INCAP_RE,
    _INSIDE_RE,
    _INSIDE_REF_RE,
    _LATER_CONCESSIVE_RE,
    _NEVER_THERE_RE,
    _OPENED_RE,
    _POST_EVENT_ARRIVAL_RE,
    _SAME_TIME_RE,
    _SEE_THROUGH_RE,
    _SOUND_ONLY_RE,
    _STAY_LINK_RE,
    _THEN_LOOKED_RE,
    _VISUAL_BLOCKED_RE,
    _VISUAL_CLAIM_RE,
    _VISUAL_FINE_DETAIL_RE,
    _VISUAL_ONLY_RE,
    _VISUAL_PERC_RE,
    perception_conflict,
)
from .evidence.exhibit_list import (  # noqa: F401
    HEADER_KEYS,
    MIN_ID_SHARE,
    SIGNATURE_LINE_RE,
    STANDALONE_DATE_RE,
    _EXHIBIT_SECTION_HEAD_RE,
    _NOT_CONTINUATION_RE,
    _all_dates,
    _cell,
    _columns_by_content,
    _exhibit_lines,
    _k,
    _row,
    calendar_date,
    document_date,
    exhibit_rows,
)
from .evidence.titles import (  # noqa: F401
    PREAMBLE_HEADING_RE,
    STATEMENT_HEADING_RE,
    _COMPLAINT_CAUSE_RE,
    _COMPLAINT_PARTY_RE,
    _COMPLAINT_PURPORT_RE,
    _EVIDENCE_EXPLANATION_TITLE_RE,
    _EVIDENCE_ORIGINAL_TITLE_RE,
    _FACT_CONFIRMATION_TITLE_RE,
    _HEADING_JOB_TITLE_RE,
    _MODIFIED_SOJANG_TITLE_RE,
    _PLEADING_TITLE_RE,
    _document_title_kind,
    _has_complaint_elements_in_head,
    _statement_start,
)
from .evidence.overreach_parts import (  # noqa: F401
    _CONDITIONAL_RE,
    _DISMISSAL_VERBS_PAT,
    _FORMATION_EFFECT_PAT,
    _FORMATION_NOTICE_PAT,
    _FORMATION_RIGHT_PAT,
    _NEGATED_PREDICATE_RE,
    _NOUN_FOLLOWERS_PAT,
    _OPPONENT_CLAIM_VERBS_PAT,
    _OTHER_ACTION_VERBS_PAT,
    _OVR_SO_CITE_RE,
    _QUESTION_RE,
    _SO_EXHIBIT_LINE_RE,
    _SPECIFIC_AMOUNT_NOUN_SUFFIX_RE,
    _completion_structure_found,
    _detect_exhibit_sender,
    _find_clause_subject,
    _get_opponent_party_pattern,
    _is_formation_right_exercise,
    _is_impeachment_context,
    _is_opponent_claim,
    _is_scope_excluded,
    _is_specific_amount_debt,
    _match_predicate_word,
    _ovr_amount,
    _ovr_debt_amount,
    _ovr_parse_exhibits,
    _ovr_row_category,
    _ovr_so_exhibit_rows,
)
from .evidence.overreach import (  # noqa: F401
    CLAIM_PREDICATE_CATEGORIES,
    EVIDENCE_CAPABILITY_MATRIX,
    INTENT_STATE_RE,
    TOTAL_AMOUNT_MODIFIER_RE,
    UNIVERSAL_NEGATION_RE,
    _AMOUNT_NOUN_PAT,
    _DIRECT_PROOF_STRUCTURE_RE,
    _OVR_AMOUNT_RE,
    _OVR_SIDE_OF,
    _PAYMENT_RECEIPT_NOTE_RE,
    _PROOF_VERB_RE,
    check_evidence_overreach,
)
from .evidence.numbering import (  # noqa: F401
    _COMPLETE_DECLARATION_RE,
    _CONTINUOUS_KEYWORD_RE,
    _CONTINUOUS_RANGE_RE,
    _COUNT_DECLARATION_RE,
    check_evidence_numbering_mismatches,
)
from .evidence.statements import (  # noqa: F401
    AFFILIATION_FIELD_RE,
    CERTAINTY_RE,
    DISTANCE_RE,
    LIMITATION_RE,
    NAME_FIELD_RE,
    PERSON_NAME_RE,
    PROXIMITY_RE,
    RANKS,
    RANK_RE,
    SIGNATURE_OMITTED_RE,
    UNIT_RE,
    _statement_fields,
    _surname_conflict,
    check_statements,
)
from .evidence.forms import (  # noqa: F401
    EXHIBIT_LABEL_RE,
    _APPLICANT_SIGN_RE,
    _BLANK_RUN_RE,
    _CJK_CH,
    _CONCESSIVE_RE,
    _CORE_STRIP_RE,
    _DATE_BLANK_LINE_RE,
    _EVI_FORM_BLANK_RE,
    _EVI_FORM_EXHIBIT_UNSUBMITTED_RE,
    _EVI_FORM_NON_DEFECT_CONTEXT_RE,
    _EVI_FORM_OPPONENT_CHALLENGE_RE,
    _EVI_FORM_PLACEHOLDER_RE,
    _EVI_FORM_PROCEDURAL_JUSTIFICATION_RE,
    _EVI_FORM_SEPARATE_MEDIA_RE,
    _EVI_FORM_UNIDENTIFIABLE_RE,
    _EVI_FORM_UNSUBMITTED_RE,
    _FORM_ELEMENT_RE,
    _FORM_LIST_LINE_RE,
    _FORM_SECTION_HEAD_RE,
    _HANGUL_CH,
    _INABILITY_RE,
    _LATIN_CH,
    _LEGIBILITY_RE,
    _NAME_PAREN_RE,
    _NORMAL_FUTURE_SUBMISSION_RE,
    _PROOF_CLAIM_RE,
    _RIEUL_FINAL,
    _SIGN_BLANK_LINE_RE,
    _STATEMENT_TITLE_RE,
    _TRAIL_DATE_RE,
    _TRANSLATION_RE,
    _fold_blanks,
    _foreign_script_name,
    _form_author,
    _form_section_rows,
    _has_defect_suffix_from_refutation,
    _is_address_token,
    check_evidence_form_defects,
    check_evidence_form_structure,
)
from .evidence.reasoning import (  # noqa: F401
    _L1_COLOC_RE,
    _L1_EXPLICIT_ABSENCE_RE,
    _L1_INLINE_RE,
    _L1_MOVE_RE,
    _L1_OTHER_TIME_RE,
    _L1_STAY_RE,
    _L1_TIME_RE,
    _L2_ALWAYS_RE,
    _L2_CAUSE_RE,
    _L2_PAST_RE,
    _L2_SINGLE_RE,
    _L3_CONDUCT_RE,
    _L3_CONSENT_RE,
    _L3_EXCUSE_RE,
    _L3_SILENCE_RE,
    _LOGIC_REBUT_RE,
    _POSSESSED_SUBJECT_RE,
    _l1_elsewhere_stay,
    _l1_enabled,
    _l1_explicit_absence_author,
    check_reasoning_structure,
)
from .evidence.copies import (  # noqa: F401
    _BOILERPLATE_RE,
    _Bundle,
    _content_shingles,
    COPY_MIN_CHARS,
    _COPY_OWNER_KINDS,
    COPY_SIMILARITY,
    _COPY_SOURCE_KINDS,
    _COUNSEL_SIDE,
    cross_document_copies,
    _EOJEOL_RE,
    _EXHIBIT_REFERENCE_RE,
    _is_in_corresponding_exhibit_entry,
    _lcs_len,
    _NORMALIZE_RE,
    _other_pleading_copies,
    Pair,
    _pairs_with_others,
    _PARTICLE_END_RE,
    _QUOTED_RE,
    _sentences_for_copy,
    _shingles,
    _source_copy_finding,
    _statement_copy_finding,
    _STATEMENT_SIDE,
    _stem_seq,
)


# 사건 이후에 작성될 수밖에 없는 자료(그 사건을 분석·보고·진술한 문서)
AFTER_EVENT_KINDS = re.compile(r"분석|보고서|감정|진술|확인서|소견|조사")
MEDICAL_KINDS = re.compile(r"진단서|소견서|의무기록|진료기록")
MEDICAL_TERMS = re.compile(r"상해|부상|질병|질환|진단|치료|증상|건강|병명|장애|수술|통증|정신|심리|입원|외상")
# 서증 형식 결함(EVI-FORM) 구조 기반 검출 정규식 (4대 축 및 정상 실무 보호)
# 서증 형식 결함(EVI-FORM) 구조 기반 검출 정규식 (4대 축 및 정상 실무 보호)
# 정상 실무 보호 1: 추후 제출/보완 예정(입증 계획) 및 기일 지참 서술문은 결함 제외
# 추후 제출 예고(E1): '추후·향후·다음 기일에 … 제출하겠다/낼 예정' 또는 '제출할 예정'
_FUTURE_SUBMISSION_RE = re.compile(r"(?:추후|향후|다음 ?기일에|나중에|보완하여)[^.\n]{0,30}?(?:제출하겠|내겠|제출할|낼 ?예정|제출 ?예정)|제출할 ?예정|제출하겠습니다")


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
        # 날짜 뒤에 전달 낱말이 붙은 줄('… 발송, … 수령')의 날짜는 보내거나 받은 날이지 작성일이 아니다.
        if EVENT_RECORD_KINDS.search(row.get("name", "")) and not row.get("date_role"):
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
    # 구역 밖이라도 목록 꼴인 줄(이름씨로 끝나는 호증 줄)이 있는 번호. 그 번호를 서술하는 본문 문장
    # ('서증명 + 조사 + 서술')은 목록의 줄과 견주지 않는다 — 문장의 나머지는 서증명이 아니다.
    loose_keys = {(r["party"], r["number"]) for r in rows if r.get("role") == LOOSE_ITEM}

    def is_narrative(r: Dict[str, Any]) -> bool:
        return r.get("role") == MENTION and bool(mention_name(r.get("name") or ""))

    seen: Dict[tuple, List[Dict[str, Any]]] = {}
    for row in rows:
        is_in_section = bool(row.get("in_section", not row.get("from_lines", False)))
        if is_narrative(row) and (row["party"], row["number"]) in loose_keys:
            continue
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
            if particle_led(name):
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
        # 본문 문장끼리 견줄 때는 문장 전체가 아니라 서증명만 견준다. 같은 서증을 두 번 풀이한 것은 중복이 아니다
        if all(is_narrative(r) for r in same) \
                and same_exhibit_name([mention_name(r.get("name") or "") for r in same]):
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
