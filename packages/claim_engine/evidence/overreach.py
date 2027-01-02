"""증명력 과장 — 증거가 말하는 범위를 넘는 입증취지·주장.

`claim_engine.evidence_consistency`에 있던 정의를 글자 그대로 옮겼다.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Sequence, Tuple
from packages.common.enums import EvidenceGrade, FindingType, Severity, VerificationStatus
from packages.common.schemas import Finding, NormalizedDocument
from packages.document_engine.reading_text import build_reading_text, sentence_bounds

from .shared import COMPLETION_PREDICATE_RE, EVIDENCE_KIND_CATEGORIES, _PARTY_NAME_PAT, _detect_author_party, _finding
from .exhibit_list import exhibit_rows
from .overreach_parts import (
    _completion_structure_found,
    _detect_exhibit_sender,
    _find_clause_subject,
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
# V1, X1, BB1: 수량 전칭 정규식 (금전·채무·완료 대상 N과 전칭의 양방향 어순 결합 및 조사 허용)
# N: …대금|…금|…비|…채무|차임|원리금|공사|용역|업무
_AMOUNT_NOUN_PAT = r"(?:[가-힣]{0,10}(?:대금|금|비|채무)|차임|원리금|공사|용역|업무)"
TOTAL_AMOUNT_MODIFIER_RE = re.compile(
    rf"(?:(?<![가-힣])(?:전액|전부|모두|일체)(?:[을를이가은는의]|으로|로)?(?:의|\s+)(?P<noun1>{_AMOUNT_NOUN_PAT})(?![가-힣]))|"
    rf"(?:(?<![가-힣])(?P<noun2>{_AMOUNT_NOUN_PAT})(?:[을를이가의]|에\s*대한)?\s*(?:전액|전부|모두|일체)(?:[을를이가은는의]|으로|로)?(?![가-힣]))|"
    rf"(?:(?<![가-힣])(?:모든|일체(?:의)?)\s*(?P<noun3>{_AMOUNT_NOUN_PAT})(?:[을를이가은는의]|으로|로)?(?![가-힣]))"
)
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
# 증명 결론 술어 표지 (조건 3 증명 대상 절 판별용)
_PROOF_VERB_RE = re.compile(
    r"(?:인정된다|인정됩니다|입증된다|입증됩니다|확인된다|확인됩니다|밝혀졌다|밝혀집니다|증명된다|증명됩니다|"
    r"알\s*수\s*있다|알\s*수\s*있습니다|명백하다|명백합니다|소명된다|소명됩니다|직접\s*(?:확인|입증|증명)|분명히\s*밝)"
)
# 결제·확인 부기 예외 (BB3: _PROVABLE_PAYMENT_KINDS_RE, _PROVABLE_AGREEMENT_KINDS_RE는 EVIDENCE_KIND_CATEGORIES로 통합 후 삭제)
_PAYMENT_RECEIPT_NOTE_RE = re.compile(r"(?:영수|완납|입금\s*확인|수납|결제\s*완료)")
# 평가 측 후속 O1·O2 보조
_OVR_SIDE_OF = {"원고": "갑", "신청인": "갑", "채권자": "갑", "피고": "을", "피신청인": "을", "채무자": "을"}
_OVR_AMOUNT_RE = re.compile(r"(?<![\d,])(\d[\d,]*)\s*(만|억)?\s*원")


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
