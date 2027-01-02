"""진술서 — 인적사항·작성 형식·지각 충돌.

`claim_engine.evidence_consistency`에 있던 정의를 글자 그대로 옮겼다.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Sequence
from packages.document_facts.attribution import about_third_parties, cut_to_sentence
from packages.common.enums import EvidenceGrade, FindingType, Severity, VerificationStatus
from packages.common.schemas import Finding, NormalizedDocument
from packages.document_engine.reading_text import build_reading_text, sentence_bounds
from packages.document_facts.exhibits import parse_exhibits

from .shared import DOC_KIND_PLEADING, _PERCEPTION_PATTERNS, _PERC_RE, _detect_author_party, _finding
from .perception import perception_conflict
from .titles import _document_title_kind, _statement_start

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
# 진술인의 위치: 가까이 있었다는 표현과 떨어져 있었다는 표현
PROXIMITY_RE = re.compile(r"같은\s*테이블|바로\s*옆|옆\s*자리|함께\s*앉|맞은\s*편|곁에")
DISTANCE_RE = re.compile(r"\d+\s*(?:미터|m|M)\s*(?:가량|정도|쯤)?\s*떨어진|다른\s*테이블|멀리\s*떨어")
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
        inner = _INNER_STATE_RE.search(sentence)
        if (
            (statement_start is None or start >= statement_start)
            and inner
            and not _ATTR_QUOTE_RE.search(sentence)
            and not _POSITION_CELL_RE.search(text[max(0, start - 600):start + inner.start()])
            # 펴낸 자료를 옮기거나 셈한 집단을 말한 문장은 상대방의 내심을 단정한 것이 아니다
            and not about_third_parties(sentence, inner.start())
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
                                cut_to_sentence(shown, sent_stripped), status=VerificationStatus.SUSPICIOUS,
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
