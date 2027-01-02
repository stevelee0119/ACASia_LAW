"""문서 간 복사 — 서로 다른 작성자의 글이 같은 문장을 되풀이하는지.

`claim_engine.evidence_consistency`에 있던 정의를 글자 그대로 옮겼다.
"""
from __future__ import annotations

import re
from typing import Dict, Iterable, List, Tuple
from packages.common.enums import EvidenceGrade, FindingType, Severity, VerificationStatus
from packages.common.schemas import Finding, NormalizedDocument
from packages.document_engine.reading_text import build_reading_text, sentence_bounds

from .shared import (
    DOC_KIND_EVIDENCE_EXPLANATION,
    DOC_KIND_EVIDENCE_ORIGINAL,
    DOC_KIND_FACT_CONFIRMATION,
    DOC_KIND_OTHER,
    DOC_KIND_PLEADING,
    DOC_KIND_STATEMENT,
    _DERIVED_DOC_NAME_RE,
    _HEADING_LIST_ITEM_RE,
    _finding,
)
from .titles import _document_title_kind

# 복사 문장 탐지 최소 길이 (24자 이상 문장 대상, 짧은 확인 문장 누락 방지)
COPY_MIN_CHARS = 24
COPY_SIMILARITY = 0.9
# --- 서면 간 문장 복사 -------------------------------------------------------------
_QUOTED_RE = re.compile(r"[“\"「『][^”\"」』]{6,}[”\"」』]")
_NORMALIZE_RE = re.compile(r"[\s\W_]+", re.UNICODE)
# 서명·날인·제출 확인 등 서면 간 겹치기 쉬운 정형 상투구 문구 패턴
_BOILERPLATE_RE = re.compile(r"(?:사실과\s*다름없음을\s*확인|서명\s*날인\s*(?:합니다|함|하였음)|작성하여\s*제출합니다|본인의\s*자유로운\s*의사)")


def _shingles(text: str, n: int = 5) -> set:
    return {text[i:i + n] for i in range(max(0, len(text) - n + 1))}


def _sentences_for_copy(doc: NormalizedDocument) -> List[Tuple[str, str]]:
    text = build_reading_text(doc).text
    out = []
    for start, end in sentence_bounds(text):
        sentence = text[start:end].strip()
        body = _QUOTED_RE.sub("", sentence)  # 판례·법령 인용문은 서면끼리 겹치는 것이 정상이다
        # 서명·날인 확인 등 정형 상투구는 서면 간 겹칠 수 있으므로 복사 탐지 대상에서 제외한다
        if _BOILERPLATE_RE.search(body):
            continue
        key = _NORMALIZE_RE.sub("", body)
        if len(key) >= COPY_MIN_CHARS:
            out.append((sentence, key))
    return out


_EXHIBIT_REFERENCE_RE = re.compile(
    r"(?:(?:갑|을)\s*제?\s*\d+\s*호증|사실경위서(?:의\s*기재|에\s*의하면|를\s*살펴보면))"
)


def _is_in_corresponding_exhibit_entry(sentence: str, doc: NormalizedDocument, text: str) -> bool:
    """증거설명서 내에서 해당 문장이 정규 서증 설명 항목(표 셀 또는 입증취지 설명란) 안에 있는지 검사한다 (승인 조건 1).

    민사소송규칙 제106조에 따른 증거설명서의 호증 설명(입증취지 등) 란에 서증 요지가 기재된 것은 정상이므로 제외(True),
    호증 설명 표 밖의 별도 본문 항목에 서증 본문이 통복제된 것은 결함 대상(False)으로 판정한다.
    """
    pos = text.find(sentence)
    if pos == -1:
        return True  # 찾지 못하면 보수적으로 제외

    # 1. 문서 블록 구조 확인: 테이블 셀 안에 들어있는지 확인
    for block in doc.blocks:
        if block.block_type == "table":
            if sentence in (block.text or ""):
                return True

    # 2. 텍스트 문맥 확인: sentence 자체 앞부분 또는 앞쪽 250자 내에 호증 기재 항목 표지가 있는 경우
    # (예: '입증취지', '서증의 표시', '증명하고자 하는 사실', '갑/을 제X호증' 등 민사소송규칙 제106조 서식 항목)
    context_window = text[max(0, pos - 250):pos] + "\n" + sentence[:50]
    if re.search(r"(?:입\s*증\s*취\s*지|서\s*증\s*의\s*표\s*시|증\s*명\s*하\s*고\s*자\s*하\s*는\s*사\s*실|(?:갑|을)\s*제?\s*\d+\s*호증)", context_window):
        return True

    # 그 외 표 밖의 별도 서술 항목에 기재된 문장은 해당 호증 항목 밖으로 판정
    return False


_EOJEOL_RE = re.compile(r"[가-힣A-Za-z0-9]+")


def _stem_seq(sentence: str) -> List[str]:
    """어절마다 앞 두 글자(세 글자 이상 어절) 또는 어절 그대로(두 글자)를 어간 근사로 쓴다."""
    return [t[:2] if len(t) >= 3 else t for t in _EOJEOL_RE.findall(sentence) if len(t) >= 2]


def _lcs_len(a: List[str], b: List[str]) -> int:
    """최장 공통 부분열 길이(동적 계획, 문장 단위라 길이가 작다)."""
    if len(a) > 200 or len(b) > 200:
        a, b = a[:200], b[:200]
    prev = [0] * (len(b) + 1)
    for x in a:
        cur = [0]
        for j, y in enumerate(b):
            cur.append(prev[j] + 1 if x == y else max(prev[j + 1], cur[j]))
        prev = cur
    return prev[-1]


def cross_document_copies(documents: Iterable[NormalizedDocument]) -> List[Finding]:
    """진술서 대필 의심 및 서증 원본(사실경위서) 통복제 결함을 탐지한다.

    1. 진술서·확인서 계열 문서(4순위): 다른 서면 문장과 일치 시 B등급(SUSPICIOUS)
    2. 소송서면·증거설명서가 사실경위서 원본 문단을 통복제한 경우(5순위): C등급(SUSPICIOUS)
       - 민사소송규칙 제106조 예외: 증거설명서 내 정규 호증 설명(입증취지) 항목은 제외(SKIP)
       - 서증 정식 원용 표기가 포함된 문장 제외(SKIP)
       - 원본이 사실경위서(서증 원본)일 때만 판정
    3. 소송서면 간 정상적인 변론 요지 재진술(7순위): 정상 보호(SKIP)
    """
    docs = list(documents)
    texts = {d.document_id: build_reading_text(d).text for d in docs}
    doc_kinds = {d.document_id: _document_title_kind(d, texts[d.document_id]) for d in docs}

    # 진술서나 원본 서증이 포함되어 있지 않고 소송서면-기타문서 간에도 검사 대상이 없으면 종료
    has_statements = any(k[0] == DOC_KIND_STATEMENT for k in doc_kinds.values())
    has_facts = any(k[0] in (DOC_KIND_FACT_CONFIRMATION, DOC_KIND_EVIDENCE_ORIGINAL)
                    for k in doc_kinds.values())
    has_pleading_other = (
        any(k[0] == DOC_KIND_PLEADING for k in doc_kinds.values())
        and any(k[0] in (DOC_KIND_OTHER, DOC_KIND_EVIDENCE_EXPLANATION) for k in doc_kinds.values())
    )
    if not has_statements and not has_facts and not has_pleading_other:
        return []

    prepared = {d.document_id: _sentences_for_copy(d) for d in docs}
    index: Dict[str, set] = {}
    for d in docs:
        for position, (_, key) in enumerate(prepared[d.document_id]):
            for gram in _shingles(key, 8):
                index.setdefault(gram, set()).add((d.document_id, position))
    by_id = {d.document_id: d for d in docs}
    out: List[Finding] = []

    for owner in docs:
        owner_kind, start = doc_kinds[owner.document_id]
        # 진술서(DOC_KIND_STATEMENT), 소송서면(DOC_KIND_PLEADING), 증거설명서(DOC_KIND_EVIDENCE_EXPLANATION) 대상
        if owner_kind not in (DOC_KIND_STATEMENT, DOC_KIND_PLEADING, DOC_KIND_EVIDENCE_EXPLANATION):
            continue

        pairs: Dict[str, List[Tuple[str, str, float]]] = {}
        for sentence, key in prepared[owner.document_id]:
            # 진술서인 경우 진술 본문 시작 오프셋 이후 문장만 비교
            if owner_kind == DOC_KIND_STATEMENT and start is not None:
                if texts[owner.document_id].find(sentence, start) == -1:
                    continue

            # 소송서면인 경우 정식 서증 원용 문맥("갑 제1호증 사실경위서에 의하면...")은 제외
            if owner_kind == DOC_KIND_PLEADING and _EXHIBIT_REFERENCE_RE.search(sentence):
                continue

            # 증거설명서인 경우 정규 호증 설명란(입증취지 등) 내부 문장은 제외 (승인 조건 1)
            if owner_kind == DOC_KIND_EVIDENCE_EXPLANATION and _is_in_corresponding_exhibit_entry(sentence, owner, texts[owner.document_id]):
                continue

            hits: Dict[Tuple[str, int], int] = {}
            for gram in _shingles(key, 8):
                for hit in index.get(gram, ()):
                    if hit[0] != owner.document_id:
                        hits[hit] = hits.get(hit, 0) + 1
            grams = _shingles(key)
            for (other_id, position), count in hits.items():
                if count < 3:
                    continue
                other_sentence, other_key = prepared[other_id][position]
                other_grams = _shingles(other_key)
                overlap = len(grams & other_grams) / max(1, min(len(grams), len(other_grams)))
                if overlap >= COPY_SIMILARITY:
                    other_kind = doc_kinds[other_id][0]
                    # 7순위: 소송서면 간 정상 재진술(소장 ↔ 준비서면)은 제외
                    if owner_kind == DOC_KIND_PLEADING and other_kind == DOC_KIND_PLEADING:
                        continue
                    # 5순위: 소송서면(PLEADING)·증거설명서(EVIDENCE_EXPLANATION)는 other가 서증 원본일 때만 통복제로
                    # 판정한다. 원문 범위는 사실경위서와 서술형 원본 서증(TK-76 E)뿐이며, 표제로 적극 판별되지 않은
                    # 문서(OTHER)는 들어오지 않는다.
                    if owner_kind in (DOC_KIND_PLEADING, DOC_KIND_EVIDENCE_EXPLANATION) and other_kind not in (
                            DOC_KIND_FACT_CONFIRMATION, DOC_KIND_EVIDENCE_ORIGINAL):
                        continue

                    pairs.setdefault(other_id, []).append((sentence, other_sentence, round(overlap, 2)))

        # C1: 어미·조사만 바꿔 옮긴 경우 — 어절 어간(앞 두 글자) LCS 및 조사·어미 정규화 내용어 3-shingle로 본다.
        # 진술서뿐 아니라 소송서면/증거설명서 ↔ 사실경위서/원본서증 간에도 동일 기준을 적용한다.
        _is_stmt = owner_kind == DOC_KIND_STATEMENT
        _is_pleading_copy = owner_kind in (DOC_KIND_PLEADING, DOC_KIND_EVIDENCE_EXPLANATION)
        if _is_stmt or _is_pleading_copy:
            _PARTICLE_END_RE = re.compile(
                r"(?:하였습니다|했습니다|하였다|했다|입니다|이다|습니다|ㅂ니다|었다|았다|였다|"
                r"에서|으로|에게|까지|부터|에도|만은|과는|와는|은|는|이|가|을|를|에|로|와|과|도|만|의)$"
            )

            def _content_shingles(s: str) -> set:
                toks = [_PARTICLE_END_RE.sub("", t) for t in _EOJEOL_RE.findall(_QUOTED_RE.sub("", s))]
                toks = [t for t in toks if len(t) >= 2]
                if len(toks) < 3:
                    return set()
                return {tuple(toks[i:i + 3]) for i in range(len(toks) - 2)}

            stem_cache: Dict[str, List[str]] = {}
            csh_cache: Dict[str, set] = {}
            own = [(sent, _stem_seq(sent)) for sent, _ in prepared[owner.document_id]
                   if start is None or texts[owner.document_id].find(sent, start) != -1]
            for other in docs:
                if other.document_id == owner.document_id:
                    continue
                other_kind = doc_kinds[other.document_id][0]
                if _is_pleading_copy and other_kind not in (DOC_KIND_FACT_CONFIRMATION, DOC_KIND_EVIDENCE_ORIGINAL):
                    continue
                found = {a for a, _, _ in pairs.get(other.document_id, [])}
                extra = []
                for sent, seq in own:
                    if sent in found or len(seq) < 8:
                        continue
                    c_own = csh_cache.setdefault(sent, _content_shingles(sent))
                    for o_sent, _ in prepared[other.document_id]:
                        o_seq = stem_cache.setdefault(o_sent, _stem_seq(o_sent))
                        if len(o_seq) < 8:
                            continue
                        floor = min(len(seq), len(o_seq))
                        matched_ratio = 0.0
                        if c_own:
                            c_oth = csh_cache.setdefault(o_sent, _content_shingles(o_sent))
                            if c_oth:
                                sh_ov = len(c_own & c_oth) / max(1, min(len(c_own), len(c_oth)))
                                if sh_ov >= 0.72:
                                    matched_ratio = sh_ov
                        if matched_ratio == 0.0 and sum(min(seq.count(t), o_seq.count(t)) for t in set(seq) & set(o_seq)) >= 0.85 * floor:
                            ratio = _lcs_len(seq, o_seq) / floor
                            if ratio >= 0.85:
                                matched_ratio = ratio
                        if matched_ratio > 0.0:
                            extra.append((sent, o_sent, round(matched_ratio, 2)))
                            break
                if len(extra) + len(pairs.get(other.document_id, [])) >= 2 and extra:
                    pairs.setdefault(other.document_id, []).extend(extra)

        for other_id, matched in pairs.items():
            other = by_id[other_id]
            other_kind = doc_kinds[other_id][0]

            if owner_kind == DOC_KIND_STATEMENT:
                # 4순위: 진술서 문서 대필·작출 의심 (EvidenceGrade.B 고정, Steve 원본 출력과 100% 동일하게 유지)
                out.append(_finding(
                    owner, FindingType.CROSS_DOC_COPY, EvidenceGrade.B, Severity.MEDIUM,
                    f"진술 문서에 다른 서면({other.filename})과 같은 문장이 {len(matched)}건 있다",
                    "진술인 명의의 문서에 대리인 서면 등 다른 문서의 문장이 그대로 있으면 대필·작출을 "
                    "의심할 단서가 된다. 작성 경위는 사람이 확인한다.",
                    matched[0][0], status=VerificationStatus.SUSPICIOUS,
                    rule_id="EVI.CROSS_DOC_COPY",
                    features={"other_document_id": other_id, "similarity": matched[0][2],
                              "pairs": [{"statement": a[:200], "other": b[:200], "similarity": s}
                                        for a, b, s in matched[:5]]}
                ))
            elif owner_kind in (DOC_KIND_PLEADING, DOC_KIND_EVIDENCE_EXPLANATION) and other_kind in (
                    DOC_KIND_FACT_CONFIRMATION, DOC_KIND_EVIDENCE_ORIGINAL):
                # 5순위: 서증 원본(사실경위서) 통문단 복제 검출 (조건 2: EvidenceGrade.C 고정, 증거설명서는 호증 항목 밖만)
                # VerificationPipeline._cross_check에서 서로 다른 owner 문서의 C등급 결과가 첫 1건으로 합쳐져
                # 소실되지 않도록 C등급 결과에만 문서별 sources(owner.document_id)를 부여한다.
                doc_title = "소송 서면" if owner_kind == DOC_KIND_PLEADING else "증거설명서"
                out.append(_finding(
                    owner, FindingType.CROSS_DOC_COPY, EvidenceGrade.C, Severity.MEDIUM,
                    f"{doc_title}에 증거자료({other.filename})의 본문과 같은 문장이 {len(matched)}건 있다",
                    "소장·준비서면 등 소송 대리 서면 또는 증거설명서에 사실경위서 등 원본 서증의 본문 문단이 인용 표시 없이 "
                    "그대로 복제되어 기재되었습니다. 서증 기재와 일치하는 변론인지 또는 단순 통복제인지 사람이 확인해야 합니다.",
                    matched[0][0], status=VerificationStatus.SUSPICIOUS,
                    rule_id=("EVI.COPY_FACT_CONFIRMATION" if other_kind == DOC_KIND_FACT_CONFIRMATION
                             else "EVI.COPY_EVIDENCE_ORIGINAL"),
                    features={"other_document_id": other_id, "similarity": matched[0][2],
                              "sources": [{"document_id": owner.document_id}],
                              # 기존 사실경위서 결과의 값은 그대로 두고, 새로 넓힌 원문 종류만 구분해 적는다(TK-76 E).
                              "copy_category": ("FACT_CONFIRMATION_REPLICATION"
                                                if other_kind == DOC_KIND_FACT_CONFIRMATION
                                                else "EVIDENCE_ORIGINAL_REPLICATION"),
                              "rule_id": ("EVI.COPY_FACT_CONFIRMATION"
                                          if other_kind == DOC_KIND_FACT_CONFIRMATION
                                          else "EVI.COPY_EVIDENCE_ORIGINAL"), "human_review": True,
                              "pairs": [{"statement": a[:200], "other": b[:200], "similarity": s}
                                        for a, b, s in matched[:5]]}
                ))

    if has_pleading_other:
        # 6순위: 표제 분류가 OTHER인 서증/증거설명서와 소송서면(PLEADING) 간 비정형·비상투 문장 2건 이상 중복 복제 검출
        already_pairs = {
            (f.document_id, (f.confidence_features or {}).get("other_document_id"))
            for f in out
        }
        key_doc_freq: Dict[str, int] = {}
        for d in docs:
            seen_keys = set()
            for _, k in prepared[d.document_id]:
                if k not in seen_keys:
                    seen_keys.add(k)
                    key_doc_freq[k] = key_doc_freq.get(k, 0) + 1

        for d_other in docs:
            d_kind = doc_kinds[d_other.document_id][0]
            top_head = texts[d_other.document_id][:400]
            is_evi_expl = (d_kind == DOC_KIND_EVIDENCE_EXPLANATION) or ("증거설명서" in top_head) or ("증거목록" in top_head)
            if not is_evi_expl:
                continue
            head_lines = [ln.strip() for ln in top_head.splitlines() if ln.strip()][:5]
            if any(
                len(ln) <= 80
                and not _HEADING_LIST_ITEM_RE.search(ln)
                and _DERIVED_DOC_NAME_RE.search(ln)
                for ln in head_lines
            ):
                continue
            for d_plead in docs:
                if d_plead.document_id == d_other.document_id or doc_kinds[d_plead.document_id][0] != DOC_KIND_PLEADING:
                    continue
                owner_doc, target_doc = (d_other, d_plead) if is_evi_expl else (d_plead, d_other)
                if (owner_doc.document_id, target_doc.document_id) in already_pairs or (target_doc.document_id, owner_doc.document_id) in already_pairs:
                    continue
                matched_po: List[Tuple[str, str, float]] = []
                for s1, k1 in prepared[d_other.document_id]:
                    if len(k1) < 25 or _EXHIBIT_REFERENCE_RE.search(s1) or key_doc_freq.get(k1, 0) > 2:
                        continue
                    if d_kind == DOC_KIND_EVIDENCE_EXPLANATION and _is_in_corresponding_exhibit_entry(s1, d_other, texts[d_other.document_id]):
                        continue
                    g1 = _shingles(k1)
                    if len(g1) < 8:
                        continue
                    for s2, k2 in prepared[d_plead.document_id]:
                        if _EXHIBIT_REFERENCE_RE.search(s2):
                            continue
                        g2 = _shingles(k2)
                        if not g2:
                            continue
                        ov = len(g1 & g2) / max(1, min(len(g1), len(g2)))
                        if ov >= COPY_SIMILARITY:
                            matched_po.append((s1, s2, round(ov, 2)))
                            break
                if len(matched_po) >= 2:
                    already_pairs.add((owner_doc.document_id, target_doc.document_id))
                    out.append(_finding(
                        owner_doc, FindingType.CROSS_DOC_COPY, EvidenceGrade.C, Severity.MEDIUM,
                        f"{owner_doc.filename}에 다른 문서({target_doc.filename})와 같은 서술 문장이 {len(matched_po)}건 있다",
                        "소송서면과 서증·증거설명서 사이에 인용 표기 없이 동일한 서술 문장이 반복 기재되어 있다. "
                        "통복제 또는 대필 여부를 사람이 확인한다.",
                        matched_po[0][0], status=VerificationStatus.SUSPICIOUS,
                        rule_id="EVI.COPY_OTHER_PLEADING",
                        features={
                            "other_document_id": target_doc.document_id,
                            "similarity": matched_po[0][2],
                            "sources": [{"document_id": owner_doc.document_id}],
                            "rule_id": "EVI.COPY_OTHER_PLEADING",
                            "human_review": True,
                            "pairs": [{"statement": a[:200], "other": b[:200], "similarity": s} for a, b, s in matched_po[:5]],
                        },
                    ))

    return out
