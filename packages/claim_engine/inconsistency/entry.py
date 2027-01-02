"""진입 함수 — 본문을 문장·절로 돌며 일곱 종류의 진술을 모으고, 같은 대상의 진술끼리 견준다.

모으기와 견주기가 한 함수 안에서 지역 변수(직전 날짜·주어·수량 대상)를 함께 쓰므로 통째로 둔다.
`claim_engine.internal_inconsistency`에 있던 정의를 글자 그대로 옮겼다.
"""
from __future__ import annotations

import re
from collections import defaultdict
from decimal import Decimal, InvalidOperation
from typing import List, Optional, Tuple, Dict

from packages.common.enums import EvidenceGrade, FindingType, Severity, VerificationStatus
from packages.common.schemas import Finding, NormalizedDocument
from packages.document_engine.reading_text import build_reading_text, sentence_bounds

from .shared import (
    _CLAUSE_SPLIT_RE,
    _DATE_RE,
    _LEGITIMATE_EXCEPTION_RE,
    _RELATIVE_DATE_RE,
    _VAT_RE,
    _contract_category,
    _detect_author_party,
    _is_opponent_claim_sentence,
    _make_incons_finding,
)
from .amount import (
    CONTRACT_AMOUNT_NOUNS,
    _AmountStatement,
    _DEFINITIVE_PREDICATE_MATCH_RE,
    _DISCHARGE_PREDICATE_RE,
    _EXPLICIT_TOTAL_KEYWORD_RE,
    _KOREAN_MONEY_RE,
    _PARTIAL_PREFIX_RE,
    _normalize_amount_noun,
    _parse_korean_amount,
)
from .event_date import EVENT_PREDICATE_MAP, _DateStatement, _TEMPORAL_SEQUENCE_WORDS_RE, _happens_to
from .role import PARTY_ROLE_PAIRS, _ROLE_EXCLUDE_RE, _RoleStatement
from .clause import _CLAUSE_EXEMPTION_RE, _CLAUSE_IMPOSITION_RE, _EXHIBIT_CLAUSE_RE, _ExhibitClauseStatement
from .location import _EXCLUSIVE_LIMITER_RE, _LocationStatement, _STAY_PREDICATE_RE
from .signer import (
    _EXHIBIT_TARGET_RE,
    _PARTY_TITLE_NAME_RE,
    _SIGNER_DEMONSTRATIVE_RE,
    _SIGNER_DOC_SUFFIXES,
    _SIGNER_NEGATION_RE,
    _SIGNER_PREDICATE_RE,
    _SOLE_SIGNER_RE,
    _SignerStatement,
)
from .quantity import (
    _EXCLUDED_QUANTITY_UNITS_RE,
    _QUANTITY_APPROX_RE,
    _QUANTITY_ARITHMETIC_EXCLUDE_RE,
    _QUANTITY_DEFINITIVE_MATCH_RE,
    _QUANTITY_FUTURE_RE,
    _QUANTITY_NEGATION_RE,
    _QUANTITY_PARTIAL_RE,
    _QUANTITY_RE,
    _QuantityStatement,
    _classify_quantity_stage,
    _extract_quantity_target,
)
from .same_event import _check_same_event_datetime_inconsistency
from .anchored import _check_anchored_scalar_inconsistency


def check_internal_inconsistency(doc: NormalizedDocument) -> List[Finding]:
    """소송 서면 본문 안의 진술 간 구조적 모순(EVI-INCONS)을 탐지한다."""
    findings: List[Finding] = []
    reading = build_reading_text(doc, [b for b in doc.body_blocks() if b.block_type != "running_head"])
    text = reading.text

    amount_stmts: List[_AmountStatement] = []
    date_stmts: List[_DateStatement] = []
    role_stmts: List[_RoleStatement] = []
    clause_stmts: List[_ExhibitClauseStatement] = []
    location_stmts: List[_LocationStatement] = []
    signer_stmts: List[_SignerStatement] = []
    quantity_stmts: List[_QuantityStatement] = []

    # Y4: 서면 작성 당사자 식별
    author_party = _detect_author_party(doc)

    # 서증 목록 사전 구축 (서증명/번호 -> 작성자 속성, 유일한 괄호 문서명 포함)
    exhibit_author_map: Dict[str, str] = {}
    title_author_candidates: Dict[str, List[str]] = defaultdict(list)
    for block in doc.body_blocks():
        btext = block.text or ""
        ex_m = re.search(
            r"(?P<ex>(?:소)?(?:갑|을|병)\s*제?\s*\d+\s*호증(?:의\s*\d+)?)"
            r"(?:\s*[(（](?P<title>[가-힣\s]{2,15})[)）])?",
            btext,
        )
        if ex_m:
            ex_key = re.sub(r"\s+", "", ex_m.group("ex"))
            author_m = re.search(r"(?:작성자|발신인|작성인|명의인)(?:\s*(?:은|는))?\s*[:：]?\s*(?P<author>[가-힣]{2,4})", btext)
            if author_m:
                author_val = author_m.group("author")
                exhibit_author_map[ex_key] = author_val
                if ex_m.group("title"):
                    raw_t = _SIGNER_DEMONSTRATIVE_RE.sub("", ex_m.group("title").strip())
                    t_key = re.sub(r"\s+", "", raw_t)
                    if t_key:
                        title_author_candidates[t_key].append(author_val)
    for t_key, authors in title_author_candidates.items():
        if len(set(authors)) == 1:
            exhibit_author_map.setdefault(t_key, authors[0])

    # T6, Y8, Q2: 단락(block) 단위 직전 절대 일자, 직전 단락 일자, 주어 및 수량 대상 유지 변수
    current_block_id: Optional[str] = None
    block_last_date: Optional[Tuple[int, int, int]] = None
    prev_block_last_date: Optional[Tuple[int, int, int]] = None
    block_last_subject: str = "당사자"
    block_last_quantity_target: Optional[str] = None
    is_first_sentence_in_block = True

    # 문장 단위로 순회
    for start, end in sentence_bounds(text):
        sentence = text[start:end].strip()
        if len(sentence) < 10:
            continue

        # T2, Y4: 정당한 차이 및 상대방 주장 인용 필터링
        if _LEGITIMATE_EXCEPTION_RE.search(sentence) or _is_opponent_claim_sentence(sentence, author_party):
            continue

        page = 1
        blocks = reading.blocks_between(start, end)
        if blocks:
            b_obj = blocks[0]
            page = getattr(b_obj, "page_no", 1) or 1
            b_id = getattr(b_obj, "block_id", None)
            if b_id != current_block_id:
                current_block_id = b_id
                prev_block_last_date = block_last_date
                block_last_date = None
                is_first_sentence_in_block = True
                block_last_subject = "당사자"
                block_last_quantity_target = None

        # T8, Y5: 당사자 지위 3항 구조 (계약 분류 코드 통일 및 계약명 선행/후행/생략 매칭)
        if not _ROLE_EXCLUDE_RE.search(sentence):
            party_m = re.search(r"(?P<party>원고|피고(?:인)?|신청인|피신청인)(?:는|은|이|가)", sentence)
            role_m = re.search(r"(?P<role>임대인|임차인|매도인|매수인|도급인|수급인|대주|차주|위임인|수임인)(?:이다|입니다|(?:으)?로서|인|이며|이고|에\s*해당)", sentence)
            if party_m and role_m:
                party_val = party_m.group("party")
                role_val = role_m.group("role")
                raw_contract = _contract_category(sentence)
                role_default = {
                    "임대인": "LEASE", "임차인": "LEASE",
                    "매도인": "SALE", "매수인": "SALE",
                    "도급인": "CONSTRUCTION", "수급인": "CONSTRUCTION",
                    "대주": "LOAN", "차주": "LOAN",
                    "위임인": "MANDATE", "수임인": "MANDATE",
                }
                contract_code = raw_contract if raw_contract != "CONTRACT" else role_default.get(role_val, "CONTRACT")
                key = f"{party_val}_{contract_code}"
                role_stmts.append(_RoleStatement(key, party_val, contract_code, role_val, sentence, page))

        # 서증 조항 상반 원용 (문장 내 모든 출현 탐색)
        clause_matches = list(_EXHIBIT_CLAUSE_RE.finditer(sentence))
        if clause_matches:
            for idx, c_m in enumerate(clause_matches):
                exhibit_raw = c_m.group("exhibit")
                exhibit_norm = re.sub(r"\s+", "", exhibit_raw)
                clause_clean = re.sub(r"\s+", "", c_m.group("clause"))
                key = f"{exhibit_norm}_{clause_clean}"
                next_start = clause_matches[idx + 1].start() if idx + 1 < len(clause_matches) else len(sentence)
                scope = sentence[c_m.start():next_start]
                if _CLAUSE_EXEMPTION_RE.search(scope):
                    clause_stmts.append(_ExhibitClauseStatement(key, "EXEMPTION", scope, page))
                elif _CLAUSE_IMPOSITION_RE.search(scope):
                    clause_stmts.append(_ExhibitClauseStatement(key, "IMPOSITION", scope, page))
                elif _CLAUSE_EXEMPTION_RE.search(sentence) and len(clause_matches) == 1:
                    clause_stmts.append(_ExhibitClauseStatement(key, "EXEMPTION", sentence, page))
                elif _CLAUSE_IMPOSITION_RE.search(sentence) and len(clause_matches) == 1:
                    clause_stmts.append(_ExhibitClauseStatement(key, "IMPOSITION", sentence, page))

        # 절 분리 기반 결정적 슬롯 추출 (조건 2)
        clauses = [c.strip() for c in _CLAUSE_SPLIT_RE.split(sentence) if len(c.strip()) >= 3]
        if not clauses:
            clauses = [sentence]

        last_subject = block_last_subject
        subj_m_sent = _PARTY_TITLE_NAME_RE.search(sentence)
        if subj_m_sent:
            last_subject = (
                subj_m_sent.group("party_name")
                or subj_m_sent.group("role")
                or subj_m_sent.group("name")
                or subj_m_sent.group("name2")
                or subj_m_sent.group("alias")
                or last_subject
            )
            block_last_subject = last_subject

        # T6, Y8: 날짜 해소 (절대 날짜 우선, 상대 날짜 표현 시 단락 내 직전 절대 날짜 또는 직전 단락 마지막 날짜 승계)
        last_date: Optional[Tuple[int, int, int]] = None
        date_m_sent = _DATE_RE.search(sentence)
        if date_m_sent:
            last_date = (int(date_m_sent.group("y")), int(date_m_sent.group("m")), int(date_m_sent.group("d")))
            block_last_date = last_date
        elif _RELATIVE_DATE_RE.search(sentence):
            if block_last_date:
                last_date = block_last_date
            elif is_first_sentence_in_block and prev_block_last_date:
                last_date = prev_block_last_date
                block_last_date = prev_block_last_date
        is_first_sentence_in_block = False

        # A-4 선후 관계 키워드 2개 이상 교차 시 일시 슬롯 배제 가드
        seq_words = _TEMPORAL_SEQUENCE_WORDS_RE.findall(sentence)
        is_cross_event_sequence = len(set(seq_words)) >= 2

        # Q2: 수량 대상 명사 유지 변수
        last_quantity_target: Optional[str] = block_last_quantity_target

        for clause in clauses:
            # (3-1) 주체 업데이트
            subj_m = _PARTY_TITLE_NAME_RE.search(clause)
            if subj_m:
                last_subject = (
                    subj_m.group("party_name")
                    or subj_m.group("role")
                    or subj_m.group("name")
                    or subj_m.group("name2")
                    or subj_m.group("alias")
                    or last_subject
                )
                block_last_subject = last_subject

            # (3-2) 날짜 업데이트
            date_m = _DATE_RE.search(clause)
            if date_m:
                last_date = (int(date_m.group("y")), int(date_m.group("m")), int(date_m.group("d")))
                block_last_date = last_date
            elif _RELATIVE_DATE_RE.search(clause):
                if block_last_date:
                    last_date = block_last_date
                elif prev_block_last_date:
                    last_date = prev_block_last_date
                    block_last_date = prev_block_last_date

            # (3-3) 금액 슬롯 추출 (Y1, Y2: 명시 총액 표지 분리, 확정 서술 결합, 지급/변제 배제, 키 정규형)
            if not _VAT_RE.search(clause):
                has_contract_amt = any(n in clause for n in CONTRACT_AMOUNT_NOUNS)
                has_total_kw = bool(_EXPLICIT_TOTAL_KEYWORD_RE.search(clause))
                if has_contract_amt or has_total_kw:
                    amt_match = _KOREAN_MONEY_RE.search(clause)
                    if amt_match:
                        raw_amt = amt_match.group(0)
                        preceding = clause[max(0, amt_match.start() - 15):amt_match.start()]
                        following = clause[amt_match.end():min(len(clause), amt_match.end() + 20)]

                        # Y1: 부분 금액 표지 확인 (금액 앞 '중/가운데/의 일부' 또는 부분 접두어)
                        has_partial = bool(_PARTIAL_PREFIX_RE.search(preceding)) or bool(re.search(r"(?:중|가운데|의\s*일부)$", preceding.strip()))
                        has_discharge = bool(_DISCHARGE_PREDICATE_RE.search(following))

                        # 확정 서술 확인:
                        # 1) 명시 총액 표지가 있는 경우 (단, 지급/변제 술어나 부분 표지가 없어야 함)
                        # 2) 명시 총액 표지가 없으면 확정 서술 결합 필수 (-이다/-으로 정하 등, QQ2: re.match) 및 지급/변제 술어 배제
                        is_definitive = False
                        if not has_partial and not has_discharge:
                            if has_total_kw:
                                is_definitive = True
                            elif bool(_DEFINITIVE_PREDICATE_MATCH_RE.match(following)):
                                is_definitive = True

                        if is_definitive:
                            amount_val = _parse_korean_amount(raw_amt)
                            if amount_val:
                                cat = _contract_category(clause) if re.search(r"매매|공사|도급|대여|임대차|위임", clause) else _contract_category(sentence)
                                norm_amt = _normalize_amount_noun(clause)
                                period = "월" if re.search(r"(?:매월|월\s*|월\b)", clause) else ("연" if re.search(r"(?:매년|연\s*|연\b)", clause) else "")
                                key = f"total_amount_{cat}_{norm_amt}_{period}" if period else f"total_amount_{cat}_{norm_amt}"
                                amount_stmts.append(_AmountStatement(key, amount_val, raw_amt, clause, page))

            # (3-4) 일자 슬롯 추출 (Y3: 대상 핵심 명사 + 사건 술어 닫힌 사전 결합)
            if not is_cross_event_sequence:
                for target_kind, pred_re in EVENT_PREDICATE_MAP.items():
                    target_pat = rf"(?:위|이\s*사건|본건|해당|동)?\s*(?:[가-힣]{{0,6}})?{target_kind}"
                    if re.search(target_pat, clause) and _happens_to(clause, target_kind, pred_re):
                        # 대상 명사가 단순 부사어로만 쓰였는지 확인 (사고에 관하여/대하여 청구/지급 등 배제)
                        if re.search(rf"{target_kind}(?:에\s*관하여|에\s*대하여|에\s*따른|으로\s*인한)\s*[^,]+?(?:청구|인도|지급|이행|치료|입원|보상)", clause):
                            continue
                        # 그 술어가 있는 절의 날짜(date_m)이거나 상대 날짜일 때만 승계
                        d_tuple = (int(date_m.group("y")), int(date_m.group("m")), int(date_m.group("d"))) if date_m else (last_date if _RELATIVE_DATE_RE.search(clause) else None)
                        if d_tuple:
                            target_key = f"event_{target_kind}"
                            date_stmts.append(_DateStatement(target_key, d_tuple, f"{d_tuple[0]}. {d_tuple[1]}. {d_tuple[2]}.", clause, page))

            # (3-5) 장소 슬롯 추출 (조건 3 & T6)
            if _STAY_PREDICATE_RE.search(clause) and last_date:
                is_excl = bool(_EXCLUSIVE_LIMITER_RE.search(clause) or _EXCLUSIVE_LIMITER_RE.search(sentence))
                loc_matches = re.findall(r"([가-힣a-zA-Z0-9]{2,15})(?:에만|에|에서)", clause)
                for raw_loc in loc_matches:
                    loc = re.sub(r"^(?:오직|내내|줄곧|당일인)\s*", "", raw_loc)
                    if not re.search(r"법원|청|위원회|기준|당시|관련|사건|원고|피고|이유|오직|내내", loc):
                        location_stmts.append(_LocationStatement(last_subject, last_date, loc, is_excl, clause, page))

            # (3-6) 서명자 슬롯 추출 (조건 4 & T7: 호칭+이름 및 단독 표지 확장, 부정 서술 제외)
            if _SIGNER_PREDICATE_RE.search(clause) and not _SIGNER_NEGATION_RE.search(clause):
                ex_m = _EXHIBIT_TARGET_RE.search(clause) or _EXHIBIT_TARGET_RE.search(sentence)
                if ex_m:
                    raw_target = ex_m.group("ex").strip()
                    is_anaphora = bool(_SIGNER_DEMONSTRATIVE_RE.match(raw_target))
                    stripped_target = _SIGNER_DEMONSTRATIVE_RE.sub("", raw_target)
                    ex_target = re.sub(r"\s+", "", stripped_target)
                    is_sole = bool(_SOLE_SIGNER_RE.search(clause) or _SOLE_SIGNER_RE.search(sentence))
                    for nm_match in _PARTY_TITLE_NAME_RE.finditer(clause):
                        s_name = nm_match.group("party_name") or nm_match.group("name") or nm_match.group("name2") or nm_match.group("alias")
                        if s_name and s_name not in ("피고", "원고", "피고인", "작성", "서명", "확인", "사건"):
                            signer_stmts.append(_SignerStatement(ex_target, s_name, is_sole, clause, page, is_anaphora=is_anaphora))

            # (3-7) 수량 슬롯 추출 (Y6, Q1~Q3, QQ1~QQ3: 구조적 대상·단위 추출, 단위 조사 축소, 값 직후 확정 서술 매칭)
            if (
                not _QUANTITY_PARTIAL_RE.search(clause)
                and not _QUANTITY_APPROX_RE.search(clause)
                and not _QUANTITY_NEGATION_RE.search(clause)
                and not _QUANTITY_FUTURE_RE.search(clause)
                and not _QUANTITY_ARITHMETIC_EXCLUDE_RE.search(sentence)
                and not _QUANTITY_ARITHMETIC_EXCLUDE_RE.search(clause)
            ):
                for q_m in _QUANTITY_RE.finditer(clause):
                    u = q_m.group("unit")
                    q_end = q_m.end()
                    # QQ1: 단위 토큰의 두 번째 글자가 조사이면 한 글자 단위로 축소하고 나머지를 뒤 조건으로 넘김
                    if len(u) == 2 and u[1] in ("과", "와", "을", "를", "이", "가", "은", "는", "에", "의", "로", "도", "만"):
                        u = u[0]
                        q_end -= 1

                    # Q1: 금액·일시·조문·비율 단위 제외
                    if _EXCLUDED_QUANTITY_UNITS_RE.search(u):
                        continue
                    following_q = clause[q_end:min(len(clause), q_end + 30)]
                    if _QUANTITY_DEFINITIVE_MATCH_RE.match(following_q) or _EXPLICIT_TOTAL_KEYWORD_RE.search(clause):
                        try:
                            q_val = Decimal(q_m.group("num").replace(",", ""))
                            if q_val > 0:
                                target_noun = _extract_quantity_target(
                                    clause, q_m.start(), sentence, last_quantity_target
                                )
                                if not target_noun:
                                    continue
                                last_quantity_target = target_noun
                                block_last_quantity_target = target_noun
                                q_key = f"quantity_{target_noun}_{u}"
                                q_stage = _classify_quantity_stage(following_q)
                                quantity_stmts.append(_QuantityStatement(q_key, target_noun, q_val, u, clause, page, stage=q_stage))
                        except InvalidOperation:
                            pass

    # --- 4. 버킷 기반 비교 및 모순 판정 ---

    # (1) 금액 모순 판정 (C등급 / UNVERIFIED)
    amount_by_key = defaultdict(list)
    for s in amount_stmts:
        amount_by_key[s.target_key].append(s)

    for key, stmts in amount_by_key.items():
        if len(stmts) < 2:
            continue
        first = stmts[0]
        for other in stmts[1:]:
            if first.amount != other.amount:
                title = f"문서 내 동일 계약 총액 진술 불일치: {first.amount:,}원 ↔ {other.amount:,}원"
                detail = (
                    f"동일한 계약/채무에 대해 문서 내 서로 다른 진술에서 총액을 서로 다르게 기재하였습니다. "
                    f"단순 오기이거나 주장 변경인지 사람이 확인해야 합니다."
                )
                excerpt = f"[{first.page}쪽] {first.sentence[:120]} ↔ [{other.page}쪽] {other.sentence[:120]}"
                findings.append(_make_incons_finding(
                    doc=doc,
                    kind=FindingType.FACT_CONTRADICTION,
                    grade=EvidenceGrade.C,
                    severity=Severity.MEDIUM,
                    status=VerificationStatus.UNVERIFIED,
                    title=title,
                    detail=detail,
                    excerpt=excerpt,
                    page=first.page,
                    rule_id="EVI.INCONS_INTERNAL_AMOUNT",
                    features={
                        "rule_id": "EVI.INCONS_INTERNAL_AMOUNT",
                        "inconsistency_type": "AMOUNT",
                        "statements": [first.sentence[:200], other.sentence[:200]],
                        "human_review": True,
                    },
                ))
                break

    # (2) 일자 모순 판정 (동일 사건 복수 일자 - C등급 / UNVERIFIED)
    date_by_key = defaultdict(list)
    for s in date_stmts:
        date_by_key[s.target_key].append(s)

    for key, stmts in date_by_key.items():
        if len(stmts) < 2:
            continue
        first = stmts[0]
        for other in stmts[1:]:
            if first.date_val != other.date_val:
                d1_str = f"{first.date_val[0]}. {first.date_val[1]}. {first.date_val[2]}."
                d2_str = f"{other.date_val[0]}. {other.date_val[1]}. {other.date_val[2]}."
                title = f"문서 내 동일 사건 발생일 진술 불일치: {d1_str} ↔ {d2_str}"
                detail = (
                    f"동일한 사고/사건에 대해 발생 일자를 서로 다르게 진술하였습니다. "
                    f"어느 쪽 일자가 정확한지 확인이 필요합니다."
                )
                excerpt = f"[{first.page}쪽] {first.sentence[:120]} ↔ [{other.page}쪽] {other.sentence[:120]}"
                findings.append(_make_incons_finding(
                    doc=doc,
                    kind=FindingType.FACT_CONTRADICTION,
                    grade=EvidenceGrade.C,
                    severity=Severity.MEDIUM,
                    status=VerificationStatus.UNVERIFIED,
                    title=title,
                    detail=detail,
                    excerpt=excerpt,
                    page=first.page,
                    rule_id="EVI.INCONS_INTERNAL_DATE",
                    features={
                        "rule_id": "EVI.INCONS_INTERNAL_DATE",
                        "inconsistency_type": "DATE",
                        "statements": [first.sentence[:200], other.sentence[:200]],
                        "human_review": True,
                    },
                ))
                break

    # (3) 당사자 역할 역전 모순 판정 (T8: 3항 구조 및 닫힌 짝 사전 상반 지위 검출)
    role_by_key = defaultdict(list)
    for s in role_stmts:
        role_by_key[s.target_key].append(s)

    for key, stmts in role_by_key.items():
        if len(stmts) < 2:
            continue
        first = stmts[0]
        for other in stmts[1:]:
            # 닫힌 짝 사전(PARTY_ROLE_PAIRS)에서 서로 상반된 지위인 경우
            if PARTY_ROLE_PAIRS.get(first.role) == other.role:
                title = f"문서 내 동일 계약상 당사자 지위({first.role} ↔ {other.role}) 역전 모순"
                detail = (
                    f"동일한 {first.contract} 계약 관계에서 {first.party}의 지위를 한 곳에서는 {first.role}(으)로, "
                    f"다른 곳에서는 {other.role}(으)로 상반되게 진술하였습니다. 당사자 지위의 오기 여부를 확인해야 합니다."
                )
                excerpt = f"[{first.page}쪽] {first.sentence[:120]} ↔ [{other.page}쪽] {other.sentence[:120]}"
                findings.append(_make_incons_finding(
                    doc=doc,
                    kind=FindingType.FACT_CONTRADICTION,
                    grade=EvidenceGrade.B,
                    severity=Severity.HIGH,
                    status=VerificationStatus.CONTRADICTED,
                    title=title,
                    detail=detail,
                    excerpt=excerpt,
                    page=first.page,
                    rule_id="EVI.INCONS_INTERNAL_ROLE",
                    features={
                        "rule_id": "EVI.INCONS_INTERNAL_ROLE",
                        "inconsistency_type": "ROLE",
                        "statements": [first.sentence[:200], other.sentence[:200]],
                        "party": first.party,
                        "contract": first.contract,
                        "role1": first.role,
                        "role2": other.role,
                    },
                ))
                break

    # (4) 동일 서증 조항 상반 원용 판정 (B등급 / CONTRADICTED)
    clause_by_key = defaultdict(list)
    for s in clause_stmts:
        clause_by_key[s.exhibit_clause_key].append(s)

    for key, stmts in clause_by_key.items():
        if len(stmts) < 2:
            continue
        first = stmts[0]
        for other in stmts[1:]:
            if first.effect != other.effect:
                title = f"동일 서증 조항 원용 상반 단정: {first.exhibit_clause_key} (면제 ↔ 부과/청구)"
                detail = (
                    f"동일한 서증 번호 및 조항({first.exhibit_clause_key})을 명시적으로 원용하면서 "
                    f"객관적으로 상반된 법적 효과(면제 ↔ 부과)를 단정하여 모순이 명백합니다."
                )
                excerpt = f"[{first.page}쪽] {first.sentence[:120]} ↔ [{other.page}쪽] {other.sentence[:120]}"
                findings.append(_make_incons_finding(
                    doc=doc,
                    kind=FindingType.FACT_CONTRADICTION,
                    grade=EvidenceGrade.B,
                    severity=Severity.MEDIUM,
                    status=VerificationStatus.CONTRADICTED,
                    title=title,
                    detail=detail,
                    excerpt=excerpt,
                    page=first.page,
                    rule_id="EVI.INCONS_INTERNAL_CLAUSE",
                    features={
                        "rule_id": "EVI.INCONS_INTERNAL_CLAUSE",
                        "inconsistency_type": "CLAUSE_CONTRADICTION",
                        "statements": [first.sentence[:200], other.sentence[:200]],
                    },
                ))
                break

    # (5) 장소 모순 판정 (조건 3 & T6: 동일 주체 + 겹치는 시간 + 한정 표지 결합 상이 장소)
    loc_by_key = defaultdict(list)
    for loc_s in location_stmts:
        k = f"{loc_s.subject}_{loc_s.time_window[0]}.{loc_s.time_window[1]}.{loc_s.time_window[2]}"
        loc_by_key[k].append(loc_s)

    for k, stmts in loc_by_key.items():
        if len(stmts) < 2:
            continue
        # 한 쪽이라도 배타적 한정(is_exclusive)이 있는 경우에만 장소 비교
        if not any(s.is_exclusive for s in stmts):
            continue
        first = stmts[0]
        for other in stmts[1:]:
            if first.location != other.location:
                dt_str = f"{first.time_window[0]}. {first.time_window[1]}. {first.time_window[2]}."
                title = f"동일 일시 상호배타적 장소 체류 모순: '{first.location}' ↔ '{other.location}'"
                detail = f"동일한 일시/기간({dt_str})에 배타적으로 서로 다른 장소에 체류·근무하였다고 진술하여 모순됩니다."
                excerpt = f"[{first.page}쪽] {first.sentence[:120]} ↔ [{other.page}쪽] {other.sentence[:120]}"
                findings.append(_make_incons_finding(
                    doc=doc,
                    kind=FindingType.FACT_CONTRADICTION,
                    grade=EvidenceGrade.C,
                    severity=Severity.MEDIUM,
                    status=VerificationStatus.SUSPICIOUS,
                    title=title,
                    detail=detail,
                    excerpt=excerpt,
                    page=first.page,
                    rule_id="EVI.INCONS_LOC_EXCLUSIVE",
                    features={
                        "rule_id": "EVI.INCONS_LOC_EXCLUSIVE",
                        "inconsistency_type": "LOCATION",
                        "statements": [first.sentence[:200], other.sentence[:200]],
                    },
                ))
                break

    # (6) 서명자 모순 판정 (조건 4 & T7)
    # 지시어('위 계약서' 등)로 단독 접미 문서명을 가리킬 때 앞서 나온 유일한 복합 문서명('금전소비대차계약서' 등)에 결속
    seen_compound_signer_targets: List[str] = []
    for s in signer_stmts:
        if s.exhibit_or_target not in _SIGNER_DOC_SUFFIXES:
            if s.exhibit_or_target not in seen_compound_signer_targets:
                seen_compound_signer_targets.append(s.exhibit_or_target)
        elif s.is_anaphora:
            cands = [t for t in seen_compound_signer_targets if t.endswith(s.exhibit_or_target)]
            if len(cands) == 1:
                s.exhibit_or_target = cands[0]

    # (6-1) 서증 목록 작성자 vs 본문 서술 불일치 (B등급 / CONTRADICTED)
    for s in signer_stmts:
        norm_key = re.sub(r"\s+", "", s.exhibit_or_target)
        if norm_key in exhibit_author_map:
            doc_author = exhibit_author_map[norm_key]
            if doc_author and s.signer_name and doc_author != s.signer_name:
                title = f"서증 기재 작성자·서명자 진술 불일치: 서증({doc_author}) ↔ 본문 주장({s.signer_name})"
                detail = f"서증({s.exhibit_or_target})의 기재상 작성자({doc_author})와 본문 서술상의 서명·작성자({s.signer_name})가 상반됩니다."
                findings.append(_make_incons_finding(
                    doc=doc,
                    kind=FindingType.FACT_CONTRADICTION,
                    grade=EvidenceGrade.B,
                    severity=Severity.HIGH,
                    status=VerificationStatus.CONTRADICTED,
                    title=title,
                    detail=detail,
                    excerpt=f"[{s.page}쪽] {s.sentence[:150]} (서증 기재: {doc_author})",
                    page=s.page,
                    rule_id="EVI.INCONS_SIGNER_DOC_MISMATCH",
                    features={
                        "rule_id": "EVI.INCONS_SIGNER_DOC_MISMATCH",
                        "inconsistency_type": "SIGNER",
                        "doc_author": doc_author,
                        "stmt_author": s.signer_name,
                    },
                ))

    # (6-2) 본문 내 동일 서증/문서에 대한 상이한 단독 서명자 진술 (C등급 / SUSPICIOUS)
    signer_by_target = defaultdict(list)
    for s in signer_stmts:
        signer_by_target[s.exhibit_or_target].append(s)

    for target, stmts in signer_by_target.items():
        if len(stmts) < 2:
            continue
        # 한쪽이라도 단독/유일 서명자(is_sole) 주장이 있는 경우에만 상호 모순 판정 (공동 서명자 오탐 방지)
        if not any(s.is_sole for s in stmts):
            continue
        first = stmts[0]
        for other in stmts[1:]:
            if first.signer_name != other.signer_name:
                title = f"동일 문서 서명자 진술 상반 모순: '{first.signer_name}' ↔ '{other.signer_name}'"
                detail = f"동일 문서({target})의 서명·작성자에 관하여 서로 다른 인물을 지정하여 모순됩니다."
                excerpt = f"[{first.page}쪽] {first.sentence[:120]} ↔ [{other.page}쪽] {other.sentence[:120]}"
                findings.append(_make_incons_finding(
                    doc=doc,
                    kind=FindingType.FACT_CONTRADICTION,
                    grade=EvidenceGrade.C,
                    severity=Severity.MEDIUM,
                    status=VerificationStatus.SUSPICIOUS,
                    title=title,
                    detail=detail,
                    excerpt=excerpt,
                    page=first.page,
                    rule_id="EVI.INCONS_SIGNER_INTERNAL",
                    features={
                        "rule_id": "EVI.INCONS_SIGNER_INTERNAL",
                        "inconsistency_type": "SIGNER",
                        "statements": [first.sentence[:200], other.sentence[:200]],
                    },
                ))
                break

    # (7) 수량 모순 판정 (Y6: C등급 / UNVERIFIED, 이행 단계 호환 시에만 대조)
    quantity_by_key = defaultdict(list)
    for qs in quantity_stmts:
        quantity_by_key[qs.target_key].append(qs)

    for key, stmts in quantity_by_key.items():
        if len(stmts) < 2:
            continue
        emitted_q = False
        for idx, first in enumerate(stmts):
            for other in stmts[idx + 1:]:
                if first.quantity != other.quantity and (
                    first.stage == other.stage or "GENERAL" in (first.stage, other.stage)
                ):
                    title = f"문서 내 동일 목적물 수량 진술 불일치: {first.quantity}{first.unit} ↔ {other.quantity}{other.unit}"
                    detail = (
                        f"동일한 {first.target_noun}에 관하여 확정 수량을 서로 다르게 진술하였습니다. "
                        f"단순 오기이거나 주장 변경인지 사람이 확인해야 합니다."
                    )
                    excerpt = f"[{first.page}쪽] {first.sentence[:120]} ↔ [{other.page}쪽] {other.sentence[:120]}"
                    findings.append(_make_incons_finding(
                        doc=doc,
                        kind=FindingType.FACT_CONTRADICTION,
                        grade=EvidenceGrade.C,
                        severity=Severity.MEDIUM,
                        status=VerificationStatus.UNVERIFIED,
                        title=title,
                        detail=detail,
                        excerpt=excerpt,
                        page=first.page,
                        rule_id="EVI.INCONS_INTERNAL_QUANTITY",
                        features={
                            "rule_id": "EVI.INCONS_INTERNAL_QUANTITY",
                            "inconsistency_type": "QUANTITY",
                            "statements": [first.sentence[:200], other.sentence[:200]],
                            "human_review": True,
                        },
                    ))
                    emitted_q = True
                    break
            if emitted_q:
                break

    # (8) TK-76 3주기 EVI-INCONS C: 문서 안 같은 대상(단일 사건)의 두 날짜·시각 모순 (C등급 / SUSPICIOUS)
    emitted_internal_date_kinds = {
        f.confidence_features.get("target_key", "").replace("event_", "")
        for f in findings
        if f.confidence_features.get("rule_id") == "EVI.INCONS_INTERNAL_DATE"
    }
    for key, stmts in date_by_key.items():
        if len(stmts) >= 2 and any(stmts[0].date_val != o.date_val for o in stmts[1:]):
            emitted_internal_date_kinds.add(key.replace("event_", ""))

    findings.extend(
        _check_same_event_datetime_inconsistency(
            doc=doc,
            reading=reading,
            author_party=author_party,
            emitted_internal_date_kinds=emitted_internal_date_kinds,
        )
    )
    findings.extend(
        _check_anchored_scalar_inconsistency(
            doc=doc,
            reading=reading,
            author_party=author_party,
            existing_findings=findings,
        )
    )

    return findings
