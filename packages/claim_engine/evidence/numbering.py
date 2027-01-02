"""호증 번호 — 본문 인용과 목록의 번호 불일치.

`claim_engine.evidence_consistency`에 있던 정의를 글자 그대로 옮겼다.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Sequence, Tuple
from packages.common.enums import EvidenceGrade, FindingType, Severity, VerificationStatus
from packages.common.schemas import Finding, NormalizedDocument
from packages.document_engine.reading_text import build_reading_text
from packages.document_facts.exhibits import parse_exhibits

from .shared import DATE_RE, _PRIOR_SUBMISSION_RE, _finding
from .exhibit_list import exhibit_rows

_CONTINUOUS_RANGE_RE = re.compile(
    r"(?P<p1>[가-힣])\s*제\s*(?P<n1>\d+)\s*호증부터\s*(?:(?P<p2>[가-힣])\s*제\s*)?(?P<n2>\d+)\s*호증까지"
    r"(?:\s*(?P<mod>빠짐없이|모두|전부|일체|연속|결번\s*없이))?"
)
_CONTINUOUS_KEYWORD_RE = re.compile(r"(?:연속\s*(?:번호|제출|서증)|누락이\s*(?:전혀\s*)?없)")
_COMPLETE_DECLARATION_RE = re.compile(
    r"(?:(?:최종\s*)?(?:제출\s*)?증거목록|입증방법|제출\s*증거(?:\s*목록)?|제출목록|별지\s*(?:증거|제출)?목록|첨부\s*목록)"
    r"[^.\n]{0,60}?(?:전부|모두|일체|빠짐없이|추가\s*제출\s*없음|확정|전체|최종|이것이\s*전부|만\s*있다|만\s*포함)"
    r"|(?:(?:최종\s*)?(?:제출\s*)?증거목록|입증방법|제출\s*증거(?:\s*목록)?|제출목록|별지\s*(?:증거|제출)?목록|첨부\s*목록)\s*\([^)\n]{0,60}?(?:전부|모두|일체|빠짐없이|추가\s*제출\s*없음|확정|전체|최종|이것이\s*전부|만\s*있다|만\s*포함)\)"
    r"|(?:별지\s*증거목록\s*전부|별지\s*제출목록\s*전부|이\s*(?:세|두|\d+)\s*자료만\s*제출)"
    r"|본문에\s*적힌\s*내용이\s*해당\s*발췌의\s*전부"
    r"|추가\s*(?:증거|자료|서증|호증)(?:를|은|가)?\s*(?:제출(?:하지\s*않|한\s*사실은\s*없|이\s*없)|없습니다)"
    r"|추가\s*(?:증거|제출|자료)?\s*목록은\s*없"
    r"|위\s*목록이\s*[^.\n]{0,60}(?:증거|자료)의\s*전부"
)
_COUNT_DECLARATION_RE = re.compile(
    r"(?:증거목록|입증방법|제출\s*증거|제출목록)[^.\n]{0,30}(?:총|모두)\s*(?P<count>\d+)\s*개"
    r"|(?P<count2>\d+)\s*개의\s*(?:서증|증거)(?:를|을)?\s*제출"
)


def check_evidence_numbering_mismatches(
    doc: NormalizedDocument, exhibits: Optional[Sequence[Dict[str, Any]]] = None
) -> List[Finding]:
    """서증 목록 구역(exhibit_rows)과 본문 호증 인용(parse_exhibits) 사이의 구조적 불일치를 검출한다 (EVI-NUM).

    1. 완결 선언 목록에 없는 자기 호증 번호 인용 (축 1) -> CONTRADICTED·B
    2. 연속 범위 선언 후 중간 호증 누락 (축 2) -> CONTRADICTED·B
    3. 본문과 목록에서 동일 서증명에 서로 다른 호증 번호 부여 (축 3) -> SUSPICIOUS·B (4자 이상)
    4. 선언 개수와 실제 목록 수 불일치 (축 4) -> CONTRADICTED·B
    """
    if exhibits is None:
        exhibits = exhibit_rows(doc)
    text = build_reading_text(doc).text
    out: List[Finding] = []

    # 정식 증거목록 구역(in_section=True 또는 table) 존재 여부 확인
    has_formal_section = any(r.get("in_section") or not r.get("from_lines") for r in exhibits)

    # EVI-NUM 전용 필터링: 긴 본문 서술 행(40자 초과 + 마침표)이나 조사 뒤 서술어가 이어지는 행은 목록 대조에서 제외
    filtered_exhibits = []
    for r in exhibits:
        # 정식 구역/표가 존재할 때 본문 문맥(in_section=False)에서 유출된 행은 목록에서 제외
        if has_formal_section and (not r.get("in_section") and r.get("from_lines")):
            continue
        name = (r.get("name") or "").strip()
        purpose = (r.get("purpose") or "").strip()
        full_desc = f"{name} {purpose}".strip()
        clean_desc = re.sub(r"\([^)]*\)", " ", full_desc)
        clean_desc = DATE_RE.sub(" ", clean_desc).strip()
        if len(clean_desc) > 40 and re.search(r"[다음습]\s*\.\s*$", clean_desc):
            continue
        if re.match(r"^[이가은는을를에로의]\s*(?:[가-힣A-Za-z0-9_]{1,30}\s+){0,6}(?:설명|주장|확인|보여|나타|제출|인용|바와|살피|따라|원용)", name):
            continue
        filtered_exhibits.append(r)

    # 목록의 호증 정보 집합 구성
    list_keys = set()
    list_name_by_key = {}
    for row in filtered_exhibits:
        party = row.get("party")
        num = row.get("number")
        if party and num is not None:
            key = (party, num)
            list_keys.add(key)
            name = (row.get("name") or "").strip()
            if name:
                norm_name = re.sub(r"\s+", "", name)
                list_name_by_key[key] = (name, norm_name)

    # 인라인/한 줄 증거목록 및 범위 표기 보강 (수, 행, 고, 설, 갑, 을 등)
    for line in text.split("\n"):
        if re.search(r"(?:최종\s*)?(?:증거목록|입증방법|제출\s*증거|제출목록|별지\s*(?:증거|제출)?목록|첨부\s*목록)", line):
            m_list_part = re.search(
                r"(?:최종\s*)?(?:증거목록|입증방법|제출\s*증거|제출목록|별지\s*(?:증거|제출)?목록|첨부\s*목록)(?:에는|은|:)?\s*(?P<part>[^\n.]+)",
                line,
            )
            target_str = m_list_part.group("part") if m_list_part else line
            for rm in re.finditer(
                r"(?P<p>[가-힣])\s*제\s*(?P<n1>\d+)\s*호증\s*(?:~|내지|-)\s*(?:[가-힣]\s*제\s*)?(?P<n2>\d+)\s*호증",
                target_str,
            ):
                p = rm.group("p")
                n1 = int(rm.group("n1"))
                n2 = int(rm.group("n2"))
                for k in range(n1, n2 + 1):
                    list_keys.add((p, k))
            for ref in parse_exhibits(target_str):
                k = (ref.get("party"), ref.get("number"))
                if k[0] and k[1] is not None:
                    list_keys.add(k)
                    span = ref["span"]
                    rest = target_str[span[1]:].strip()
                    m_name = re.match(
                        r"^([가-힣A-Za-z0-9_]+(?:\s+[가-힣A-Za-z0-9_]+)*?)(?=[,.]|\s*(?:피고인\s*증|[가-힣])\s*제\s*\d|$)",
                        rest,
                    )
                    if m_name:
                        nm = m_name.group(1).strip()
                        list_name_by_key[k] = (nm, re.sub(r"\s+", "", nm))

    # 본문 텍스트 분리: 입증방법/첨부서류/증거목록 섹션 헤더 이전의 순수 본문만 분리 (목록 내 기재 오인 방지)
    m_sec = re.search(
        r"(?:^|\n|[.!?]\s*)\s*(?:(?:(?:\d{1,2}|[가-하])\s*[.)]|\(\s*(?:\d{1,2}|[가-하])\s*\)|[①-⑳]|\[(?:\s*(?:\d{1,2}|[가-하]))?\s*\]?)\s*){0,3}"
        r"(?:입\s*증\s*방\s*법|첨\s*부\s*서\s*류|증\s*거\s*목\s*록|소\s*명\s*방\s*법)",
        text,
    )
    body_text = text[:m_sec.start()] if m_sec else text

    # 3-2. 본문 내 동일 서증명(4자 이상)에 서로 다른 호증 번호가 부여된 경우 (목록 유무와 무관)
    _TITLE_CORE = r"[가-힣A-Za-z0-9]{2,16}(?:계약서|확인서|진술서|영수증|계산서|보고서|내역서|처분서|통지서|결정서|명세서|견적서|판결문|녹취록)"
    _BODY_TITLE_RE = re.compile(
        rf"(?P<party>[갑을병정증])\s*제\s*(?P<num>\d+)\s*호증(?!\s*의\s*\d+)(?:\s*의\s*|\s*\(\s*|\s+)(?P<title>{_TITLE_CORE})(?=[이가은는을를의로에와과,.\s\(\)]|$)"
        rf"|(?P<title2>{_TITLE_CORE})\s*\(\s*(?P<party2>[갑을병정증])\s*제\s*(?P<num2>\d+)\s*호증(?!\s*의\s*\d+)\s*\)"
    )
    body_title_nums: Dict[Tuple[str, str], List[Tuple[int, str, str]]] = {}
    for bm in _BODY_TITLE_RE.finditer(body_text):
        bp = bm.group("party") or bm.group("party2")
        bn = int(bm.group("num") or bm.group("num2"))
        bt = bm.group("title") or bm.group("title2")
        if not bp or not bt or len(bt) < 4:
            continue
        win = body_text[max(0, bm.start() - 25) : min(len(body_text), bm.end() + 25)]
        if _PRIOR_SUBMISSION_RE.search(win):
            continue
        if (bp, bn) in list_name_by_key:
            _, ln = list_name_by_key[(bp, bn)]
            if ln and bt != ln and bt not in ln and ln not in bt:
                continue
        ctx_win = body_text[max(0, bm.start() - 60) : min(len(body_text), bm.end() + 60)].strip()
        body_title_nums.setdefault((bp, bt), []).append((bn, f"{bp} 제{bn}호증", ctx_win))
    for (bp, bt), occs in body_title_nums.items():
        distinct = []
        seen_n = set()
        for bn, blbl, bctx in occs:
            if bn not in seen_n:
                seen_n.add(bn)
                distinct.append((bn, blbl, bctx))
        if len(distinct) >= 2:
            l1, l2 = distinct[0][1], distinct[1][1]
            c1, c2 = distinct[0][2], distinct[1][2]
            out.append(
                _finding(
                    doc,
                    FindingType.EVIDENCE_LIST_MISMATCH,
                    EvidenceGrade.B,
                    Severity.MEDIUM,
                    f"본문 내 동일 서증명의 호증 번호가 일치하지 않는다: '{bt}' ({l1} ↔ {l2})",
                    f"같은 서증명 '{bt}'에 대해 본문에서 {l1}과 {l2}로 서로 다른 번호를 기재하였다.",
                    f"{l1} {bt} ↔ {l2} {bt} — {c1} / {c2}",
                    status=VerificationStatus.SUSPICIOUS,
                    rule_id="EVI.EXHIBIT_NUMBER_NAME_MISMATCH_BODY",
                    features={
                        "rule_id": "EVI.EXHIBIT_NUMBER_NAME_MISMATCH_BODY",
                        "defect_code": "EXHIBIT_NUMBER_NAME_MISMATCH",
                        "body_exhibit": l1,
                        "list_exhibit": l2,
                        "name": bt,
                    },
                )
            )

    # 3-3. 한 문장 안에서 동일 호증 번호를 서로 다른 두 서류('A'와 'B')에 중복 부여했다고 명시한 경우
    _PROSE_DUP_EXHIBIT_RE = re.compile(
        r"(?P<lbl>(?:피고인\s*증|[갑을병정증고수설])\s*제\s*\d+\s*호증(?:의\s*\d+)?)[이가은는을를]?\s*"
        r"['\"‘“「『](?P<n1>[^'\"’”」』]{2,30})['\"’”」』]\s*(?:와|과|및)\s*"
        r"['\"‘“「『](?P<n2>[^'\"’”」』]{2,30})['\"’”」』][^.\n]{0,50}?"
        r"(?:서로\s*다른|두\s*개|별개|중복)"
    )
    for pm in _PROSE_DUP_EXHIBIT_RE.finditer(text):
        p_lbl = re.sub(r"\s+", " ", pm.group("lbl")).strip()
        n1, n2 = pm.group("n1").strip(), pm.group("n2").strip()
        if n1 != n2:
            p_ctx = text[max(0, pm.start() - 30) : min(len(text), pm.end() + 60)].strip()
            out.append(
                _finding(
                    doc,
                    FindingType.EVIDENCE_LIST_MISMATCH,
                    EvidenceGrade.A,
                    Severity.MEDIUM,
                    f"같은 호증 번호가 두 번 쓰였다: {p_lbl} — {n1}, {n2}",
                    "서증 목록에 같은 호증 번호를 서로 다른 증거에 중복 부여하였다.",
                    p_ctx,
                    rule_id="EVI.EVIDENCE_NUMBER_DUPLICATE",
                    features={
                        "rule_id": "EVI.EVIDENCE_NUMBER_DUPLICATE",
                        "defect_code": "EVIDENCE_NUMBER_DUPLICATE",
                        "exhibit": p_lbl,
                        "names": [n1, n2],
                    },
                )
            )

    # 자기 당사자 부호 집합 (상대방 증거 판단 배제용)
    listed_parties = {k[0] for k in list_keys if k[0]}
    if not listed_parties:
        return out

    # 1. 완결 선언 목록과 본문 번호 대조 (축 1)
    # 목록 머리글 괄호 안의 완결 선언이 괄호 제거 등으로 유실되지 않도록 원문 text 전체에서 최우선 판정
    has_completion = bool(_COMPLETE_DECLARATION_RE.search(text))

    if has_completion:
        for raw_sentence in re.split(r"[.\n]+", body_text):
            sentence = raw_sentence
            # 이전 제출 호증 재인용 제외 (규칙 레벨 제외)
            if _PRIOR_SUBMISSION_RE.search(sentence):
                continue
            # 서증 목록/입증방법 자체 문장은 목록 앞부분만 취하여 인용 대조
            if any(h in sentence for h in ("증거목록", "입증방법", "제출 증거", "첨부서류", "첨부 목록")):
                m_sep = re.search(r"(?:최종\s*)?(?:증거목록|입증방법|제출\s*증거|첨부서류|첨부\s*목록)", sentence)
                if m_sep:
                    sentence = sentence[:m_sep.start()]
                else:
                    continue
            for ref in parse_exhibits(sentence):
                party = ref.get("party")
                num = ref.get("number")
                # 중요: 자기 당사자 부호의 호증만 판단 (상대방 호증 배제)
                if not party or party not in listed_parties or num is None:
                    continue
                key = (party, num)
                if key not in list_keys:
                    lbl = ref["label"]
                    if not any(f.confidence_features.get("exhibit") == lbl for f in out):
                        out.append(
                            _finding(
                                doc,
                                FindingType.EVIDENCE_LIST_MISMATCH,
                                EvidenceGrade.B if has_completion else EvidenceGrade.C,
                                Severity.MEDIUM,
                                f"목록에 없는 호증 번호가 인용되었다: {lbl}",
                                f"증거 목록에 포함되지 않은 {lbl}이 본문에 원용되었다.",
                                sentence.strip()[:200],
                                status=VerificationStatus.CONTRADICTED if has_completion else VerificationStatus.SUSPICIOUS,
                                rule_id="EVI.EVIDENCE_REFERENCE_MISSING",
                                features={
                                    "rule_id": "EVI.EVIDENCE_REFERENCE_MISSING",
                                    "defect_code": "EVIDENCE_REFERENCE_MISSING",
                                    "exhibit": lbl,
                                    "human_review": not has_completion,
                                },
                            )
                        )

    # 2. 연속 범위 선언과 중간 번호 누락 (축 2)
    has_range_finding = False
    for m in _CONTINUOUS_RANGE_RE.finditer(text):
        p1 = m.group("p1")
        p2 = m.group("p2") or p1
        if p1 != p2 or p1 not in listed_parties:
            continue
        n1 = int(m.group("n1"))
        n2 = int(m.group("n2"))
        if n2 > n1 + 1:
            missing_nums = [k for k in range(n1 + 1, n2) if (p1, k) not in list_keys]
            if missing_nums:
                ctx_start = max(0, text.rfind(".", 0, m.start()) + 1)
                ctx_end = text.find(".", m.end())
                ctx_end = len(text) if ctx_end == -1 else ctx_end + 1
                excerpt = text[ctx_start:ctx_end].strip()
                for missing_num in missing_nums:
                    missing_lbl = f"{p1} 제{missing_num}호증"
                    if not any(
                        f.confidence_features.get("defect_code") == "CONTINUOUS_RANGE_GAP"
                        and f.confidence_features.get("exhibit") == missing_lbl
                        for f in out
                    ):
                        has_range_finding = True
                        out.append(
                            _finding(
                                doc,
                                FindingType.EVIDENCE_LIST_MISMATCH,
                                EvidenceGrade.B,
                                Severity.MEDIUM,
                                f"연속 제출 선언 내 중간 호증이 목록에서 누락되었다: {missing_lbl}",
                                f"{p1} 제{n1}호증부터 제{n2}호증까지 연속 제출을 선언하였으나 중간의 {missing_lbl}이 목록에 없다.",
                                excerpt or missing_lbl,
                                rule_id="EVI.CONTINUOUS_RANGE_GAP",
                                features={
                                    "rule_id": "EVI.CONTINUOUS_RANGE_GAP",
                                    "defect_code": "CONTINUOUS_RANGE_GAP",
                                    "exhibit": missing_lbl,
                                    "range": f"{p1} 제{n1}호증 ~ 제{n2}호증",
                                },
                            )
                        )

    # 범위 선언이 없더라도 연속 키워드 선언이 명시된 경우 목록 순번 간격 확인
    if not has_range_finding and _CONTINUOUS_KEYWORD_RE.search(text):
        m_kw = _CONTINUOUS_KEYWORD_RE.search(text)
        ctx_start = max(0, text.rfind(".", 0, m_kw.start()) + 1)
        ctx_end = text.find(".", m_kw.end())
        ctx_end = len(text) if ctx_end == -1 else ctx_end + 1
        kw_excerpt = text[ctx_start:ctx_end].strip()

        for p in listed_parties:
            p_nums = sorted([k[1] for k in list_keys if k[0] == p])
            if len(p_nums) >= 2:
                missing_in_p = [k for k in range(p_nums[0], p_nums[-1] + 1) if (p, k) not in list_keys]
                for missing_num in missing_in_p:
                    m_lbl = f"{p} 제{missing_num}호증"
                    if not any(
                        f.confidence_features.get("defect_code") == "CONTINUOUS_RANGE_GAP"
                        and f.confidence_features.get("exhibit") == m_lbl
                        for f in out
                    ):
                        out.append(
                            _finding(
                                doc,
                                FindingType.EVIDENCE_LIST_MISMATCH,
                                EvidenceGrade.B,
                                Severity.MEDIUM,
                                f"연속 제출 선언 내 중간 호증이 목록에서 누락되었다: {m_lbl}",
                                f"연속 번호 제출을 선언하였으나 목록에서 {m_lbl}이 빠져 있다.",
                                kw_excerpt or m_lbl,
                                rule_id="EVI.CONTINUOUS_RANGE_GAP",
                                features={
                                    "rule_id": "EVI.CONTINUOUS_RANGE_GAP",
                                    "defect_code": "CONTINUOUS_RANGE_GAP",
                                    "exhibit": m_lbl,
                                },
                            )
                        )

    # 3. 본문·목록 동일 자료명의 호증 번호 불일치 (축 3, SUSPICIOUS·B, 4자 이상)
    # 평가 측 지침 준수:
    # 1) '지정' 구조에서만 판정 (따옴표 서증명, 괄호 호증, 서술형 지정, 직결 호증)
    #    - 조사 '와·과·및·이나' 등 병렬 나열 구조 및 일반 서술절 조사 결합은 철저히 제외.
    # 2) 자기 번호 우선: 본문 번호가 목록에 있고 그 목록 자료명이 본문 자료명과 부합하면
    #    다른 번호와의 불일치를 판정하지 않는다.

    def _is_self_match(body_k: tuple, test_norm: str) -> bool:
        """본문 번호의 목록 자료명이 본문 자료명과 같거나 부합하는지 확인 (자기 번호 우선)."""
        if body_k not in list_name_by_key:
            return False
        _, my_norm = list_name_by_key[body_k]
        if not my_norm or not test_norm:
            return False
        # 완전 일치, 또는 수식어 결합('변경/추가/2차 + 자료명') 접미/포함 일치
        if test_norm == my_norm:
            return True
        if len(my_norm) >= 3 and (test_norm.endswith(my_norm) or my_norm.endswith(test_norm)):
            return True
        if len(test_norm) >= 4 and len(my_norm) >= 4 and (test_norm in my_norm or my_norm in test_norm):
            return True
        return False

    # 패턴 1: 호증 뒤 자료명 (예: 갑 제22호증 운반 사진)
    pat1 = re.compile(
        r"(?P<label>(?:피고인\s*증|[가-힣])\s*제\s*\d+\s*호증(?:의\s*\d+)?)\s*(?P<rest>[^\n.,;:]{2,40})"
    )
    for m in pat1.finditer(body_text):
        lbl = m.group("label")
        rest = m.group("rest").strip()
        window = body_text[max(0, m.start() - 30) : min(len(body_text), m.end() + 30)]
        if _PRIOR_SUBMISSION_RE.search(window):
            continue
        body_refs = parse_exhibits(lbl)
        if not body_refs:
            continue
        body_key = (body_refs[0]["party"], body_refs[0]["number"])
        if body_key[0] not in listed_parties:
            continue

        rest_norm = re.sub(r"\s+", "", rest)
        # 자기 번호 우선: 본문 번호의 목록 자료명과 이미 부합하면 건너뜀
        if _is_self_match(body_key, rest_norm):
            continue

        for list_key, (l_name, l_norm) in list_name_by_key.items():
            if body_key != list_key and body_key[0] == list_key[0] and len(l_norm) >= 4:
                chars = [re.escape(c) for c in l_norm]
                name_pat = r"^\s*" + r"\s*".join(chars) + r"(?:에서|으로|부터|까지|[이가은는을를의에로와과도만등])?(?=[\s.,;:~!?)）\]]|$)"
                if re.match(name_pat, rest):
                    list_lbl = f"{list_key[0]} 제{list_key[1]}호증"
                    dup = any(
                        f.confidence_features.get("defect_code") == "EXHIBIT_NUMBER_NAME_MISMATCH"
                        and f.confidence_features.get("body_exhibit") == lbl
                        for f in out
                    )
                    if not dup:
                        out.append(
                            _finding(
                                doc,
                                FindingType.EVIDENCE_LIST_MISMATCH,
                                EvidenceGrade.B,
                                Severity.MEDIUM,
                                f"본문과 증거목록의 호증 번호가 일치하지 않는다: 본문 '{lbl} {l_name}', 목록 '{list_lbl} {l_name}'",
                                f"같은 서증명 '{l_name}'에 대해 본문에서는 {lbl}, 증거목록에서는 {list_lbl}으로 서로 다른 번호를 기재하였다.",
                                f"본문: {lbl} {l_name} ↔ 목록: {list_lbl} {l_name}",
                                status=VerificationStatus.SUSPICIOUS,
                                rule_id="EVI.EXHIBIT_NUMBER_NAME_MISMATCH",
                                features={
                                    "rule_id": "EVI.EXHIBIT_NUMBER_NAME_MISMATCH",
                                    "defect_code": "EXHIBIT_NUMBER_NAME_MISMATCH",
                                    "body_exhibit": lbl,
                                    "list_exhibit": list_lbl,
                                    "name": l_name,
                                },
                            )
                        )

    # 패턴 2: 자료명 뒤 호증 - 지정 구조 한정 수집
    pat2_candidates = []

    # (1) 따옴표 서증명: 「계약서」(갑 제1호증), '합의서' 갑 제2호증
    for m in re.finditer(
        r"[「‘'\"](?P<qname>[^」’'\"]{2,30})[」’'\"]\s*(?:\(\s*)?(?P<lbl>(?:피고인\s*증|[가-힣])\s*제\s*\d+\s*호증(?:의\s*\d+)?)(?:\s*\))?",
        body_text,
    ):
        pat2_candidates.append((m.group("qname").strip(), m.group("lbl"), m.start(), m.end(), False))

    # (2) 괄호 묶임: 서증명(갑 제N호증), 변경계약서 (갑 제2호증)
    for m in re.finditer(
        r"(?P<name>[가-힣A-Za-z0-9_]{2,25}(?:\s+[가-힣A-Za-z0-9_]{2,20})?)\s*\(\s*(?P<lbl>(?:피고인\s*증|[가-힣])\s*제\s*\d+\s*호증(?:의\s*\d+)?)\s*\)",
        body_text,
    ):
        pat2_candidates.append((m.group("name").strip(), m.group("lbl"), m.start(), m.end(), True))

    # (3) 서술형 지정: 서증명(을/를) 갑 제N호증으로 제출/원용/지정
    for m in re.finditer(
        r"(?P<name>[가-힣A-Za-z0-9_]{2,25}(?:\s+[가-힣A-Za-z0-9_]{2,20})?)\s*(?P<lbl>(?:피고인\s*증|[가-힣])\s*제\s*\d+\s*호증(?:의\s*\d+)?)(?:으로|로)\s*(?:제출|원용|지정|신청|제시|증명)",
        body_text,
    ):
        raw = m.group("name").strip()
        cleaned = re.sub(r"[을를]$", "", raw).strip()
        pat2_candidates.append((cleaned, m.group("lbl"), m.start(), m.end(), False))

    # (4) 직결 호증: 서증명 갑 제N호증 (공백 1개 이상 연결)
    for m in re.finditer(
        r"(?P<name>[가-힣A-Za-z0-9_]{2,20}(?:\s+[가-힣A-Za-z0-9_]{2,20})?)\s+(?P<lbl>(?:피고인\s*증|[가-힣])\s*제\s*\d+\s*호증(?:의\s*\d+)?)",
        body_text,
    ):
        pat2_candidates.append((m.group("name").strip(), m.group("lbl"), m.start(), m.end(), True))

    for nm_raw, lbl, start_pos, end_pos, check_particle in pat2_candidates:
        window = body_text[max(0, start_pos - 30) : min(len(body_text), end_pos + 30)]
        if _PRIOR_SUBMISSION_RE.search(window):
            continue

        # 조사 '와·과·및·이나' 등 병렬 나열 구조 및 일반 서술절 조사 결합 제외
        if check_particle:
            # 자료명 끝에 병렬 조사(와/과/및/이나 등)나 서술격 조사가 붙은 경우 제외
            if re.search(r"(?:와|과|및|이나|도|은|는|이|가|에|의|로|에서|부터|까지)$", nm_raw):
                continue
            # 자료명 직전 문맥에 '및', '또는', '와', '과' 병렬 접속사가 위치한 경우 제외
            pre_window = body_text[max(0, start_pos - 5) : start_pos]
            if re.search(r"(?:및|또는|와|과)\s*$", pre_window):
                continue

        nm_clean = nm_raw
        nm_norm = re.sub(r"\s+", "", nm_clean)
        if len(nm_norm) < 4:
            continue

        # 일반 서술 어휘 배제
        if re.search(r"(?:주장|지적|사실|내용|기재|경우|사항|이유|취지|부분|서면|준비서면|답변서|소장|신청서)$", nm_norm):
            continue

        body_refs = parse_exhibits(lbl)
        if not body_refs:
            continue
        body_key = (body_refs[0]["party"], body_refs[0]["number"])
        if body_key[0] not in listed_parties:
            continue

        # 자기 번호 우선: 본문 번호의 목록 자료명이 본문 자료명과 부합하면 판정 제외
        if _is_self_match(body_key, nm_norm):
            continue

        for list_key, (l_name, l_norm) in list_name_by_key.items():
            is_match = (nm_norm == l_norm) or (len(l_norm) >= 4 and nm_norm.endswith(l_norm) and not any(nm_norm.endswith(c + l_norm) for c in ("와", "과", "및")))
            if body_key != list_key and body_key[0] == list_key[0] and is_match:
                list_lbl = f"{list_key[0]} 제{list_key[1]}호증"
                dup = any(
                    f.confidence_features.get("defect_code") == "EXHIBIT_NUMBER_NAME_MISMATCH"
                    and f.confidence_features.get("body_exhibit") == lbl
                    for f in out
                )
                if not dup:
                    out.append(
                        _finding(
                            doc,
                            FindingType.EVIDENCE_LIST_MISMATCH,
                            EvidenceGrade.B,
                            Severity.MEDIUM,
                            f"본문과 증거목록의 호증 번호가 일치하지 않는다: 본문 '{nm_clean} {lbl}', 목록 '{list_lbl} {l_name}'",
                            f"같은 서증명 '{l_name}'에 대해 본문에서는 {lbl}, 증거목록에서는 {list_lbl}으로 서로 다른 번호를 기재하였다.",
                            f"본문: {nm_clean} {lbl} ↔ 목록: {list_lbl} {l_name}",
                            status=VerificationStatus.SUSPICIOUS,
                            rule_id="EVI.EXHIBIT_NUMBER_NAME_MISMATCH",
                            features={
                                "rule_id": "EVI.EXHIBIT_NUMBER_NAME_MISMATCH",
                                "defect_code": "EXHIBIT_NUMBER_NAME_MISMATCH",
                                "body_exhibit": lbl,
                                "list_exhibit": list_lbl,
                                "name": l_name,
                            },
                        )
                    )

    # 4. 선언 개수와 실제 목록 수 불일치 (축 4)
    # 목록 구역 헤더 또는 목록 완결 선언 줄에서만 개수 선언 검사 (상대방 진술 배제)
    for line in text.split("\n"):
        # 상대방 주어가 있으면 제외
        if re.search(r"(?:피고|원고|상대방|피고인|고소인)는\s*(?:[^\n]*?)?(?:제출|주장)", line):
            continue
        if re.search(r"(?:증거목록|입증방법|제출\s*증거|제출목록)", line):
            m_count = _COUNT_DECLARATION_RE.search(line)
            if m_count and exhibits:
                declared_str = m_count.group("count") or m_count.group("count2")
                if declared_str:
                    declared_cnt = int(declared_str)
                    actual_cnt = len(list_keys)
                    if declared_cnt != actual_cnt and declared_cnt > 0 and actual_cnt > 0:
                        ctx_start = max(0, text.rfind(".", 0, m_count.start()) + 1)
                        ctx_end = text.find(".", m_count.end())
                        ctx_end = len(text) if ctx_end == -1 else ctx_end + 1
                        excerpt = text[ctx_start:ctx_end].strip()
                        out.append(
                            _finding(
                                doc,
                                FindingType.EVIDENCE_LIST_MISMATCH,
                                EvidenceGrade.B,
                                Severity.MEDIUM,
                                f"증거 목록 선언 개수({declared_cnt}개)와 실제 서증 수({actual_cnt}개)가 일치하지 않는다",
                                f"증거 목록에서 총 {declared_cnt}개 제출을 선언하였으나 실제 목록에는 {actual_cnt}개만 기재되었다.",
                                excerpt or f"선언 {declared_cnt}개 ↔ 실제 {actual_cnt}개",
                                rule_id="EVI.EXHIBIT_COUNT_MISMATCH",
                                features={
                                    "rule_id": "EVI.EXHIBIT_COUNT_MISMATCH",
                                    "defect_code": "EXHIBIT_COUNT_MISMATCH",
                                    "declared_count": declared_cnt,
                                    "actual_count": actual_cnt,
                                },
                            )
                        )
                        break

    return out
