"""문서 간 복사 — 서로 다른 작성자의 글이 같은 문장을 되풀이하는지.

`claim_engine.evidence_consistency`에 있던 정의를 글자 그대로 옮겼다.
"""
from __future__ import annotations

import re
from typing import Dict, Iterable, List, Optional, Set, Tuple
from packages.common.enums import EvidenceGrade, FindingType, Severity, VerificationStatus
from packages.common.schemas import Finding, NormalizedDocument
from packages.document_engine.reading_text import build_reading_text, sentence_bounds
from packages.document_facts.bundle import common_to_bundle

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


_PARTICLE_END_RE = re.compile(
    r"(?:하였습니다|했습니다|하였다|했다|입니다|이다|습니다|ㅂ니다|었다|았다|였다|"
    r"에서|으로|에게|까지|부터|에도|만은|과는|와는|은|는|이|가|을|를|에|로|와|과|도|만|의)$"
)
_STATEMENT_SIDE = (DOC_KIND_STATEMENT, DOC_KIND_FACT_CONFIRMATION)
_COUNSEL_SIDE = (DOC_KIND_PLEADING, DOC_KIND_EVIDENCE_EXPLANATION)
_COPY_OWNER_KINDS = (DOC_KIND_STATEMENT, DOC_KIND_PLEADING, DOC_KIND_EVIDENCE_EXPLANATION)
_COPY_SOURCE_KINDS = (DOC_KIND_FACT_CONFIRMATION, DOC_KIND_EVIDENCE_ORIGINAL)
Pair = Tuple[str, str, float]


def _content_shingles(sentence: str) -> set:
    tokens = [_PARTICLE_END_RE.sub("", t) for t in _EOJEOL_RE.findall(_QUOTED_RE.sub("", sentence))]
    tokens = [t for t in tokens if len(t) >= 2]
    if len(tokens) < 3:
        return set()
    return {tuple(tokens[i:i + 3]) for i in range(len(tokens) - 2)}


class _Bundle:
    """한 묶음의 문서들에서 복사 판정이 함께 읽는 것: 문장, 같은 문장이 나오는 자리, 어미만 바꾼 문장."""

    def __init__(self, docs: List[NormalizedDocument]) -> None:
        self.docs = docs
        self.by_id = {d.document_id: d for d in docs}
        self.order = {d.document_id: i for i, d in enumerate(docs)}
        self.texts = {d.document_id: build_reading_text(d).text for d in docs}
        self.kinds = {d.document_id: _document_title_kind(d, self.texts[d.document_id]) for d in docs}
        self.prepared: Dict[str, List[Tuple[str, str]]] = {}
        self._index: Dict[str, set] = {}
        self._near: Dict[Tuple[str, int], List[Tuple[str, int, float]]] = {}
        self._stems: Dict[str, List[str]] = {}
        self._content: Dict[str, set] = {}
        self._reworded: Dict[Tuple[str, str], Optional[Pair]] = {}
        self._common: Dict[Tuple[str, int], bool] = {}

    def kind(self, document_id: str) -> str:
        return self.kinds[document_id][0]

    def voice(self, document_id: str) -> str:
        kind = self.kind(document_id)
        if kind in _STATEMENT_SIDE:
            return "진술·확인 문서"
        if kind in _COUNSEL_SIDE:
            return "대리인 서면"
        return document_id

    def prepare(self) -> None:
        self.prepared = {d.document_id: _sentences_for_copy(d) for d in self.docs}
        for d in self.docs:
            for position, (_, key) in enumerate(self.prepared[d.document_id]):
                for gram in _shingles(key, 8):
                    self._index.setdefault(gram, set()).add((d.document_id, position))

    def near(self, document_id: str, position: int) -> List[Tuple[str, int, float]]:
        """다른 문서에서 이 문장과 거의 같은(겹침 0.9 이상) 문장의 자리. 문서 순서·문장 순서로 준다."""
        spot = (document_id, position)
        if spot not in self._near:
            key = self.prepared[document_id][position][1]
            hits: Dict[Tuple[str, int], int] = {}
            for gram in _shingles(key, 8):
                for hit in self._index.get(gram, ()):
                    if hit[0] != document_id:
                        hits[hit] = hits.get(hit, 0) + 1
            grams = _shingles(key)
            found = []
            for (other_id, other_position), count in hits.items():
                if count < 3:
                    continue
                other_grams = _shingles(self.prepared[other_id][other_position][1])
                overlap = len(grams & other_grams) / max(1, min(len(grams), len(other_grams)))
                if overlap >= COPY_SIMILARITY:
                    found.append((other_id, other_position, round(overlap, 2)))
            self._near[spot] = sorted(found, key=lambda m: (self.order[m[0]], m[1]))
        return self._near[spot]

    def stems(self, sentence: str) -> List[str]:
        if sentence not in self._stems:
            self._stems[sentence] = _stem_seq(sentence)
        return self._stems[sentence]

    def reworded(self, sentence: str, other_id: str) -> Optional[Pair]:
        """어미·조사만 바꿔 옮긴 문장이 other 문서에 있으면 (문장, 그 문장, 비율).

        어절 어간(앞 두 글자) LCS와, 조사·어미를 뗀 내용어 세 마디 겹침으로 본다.
        """
        spot = (sentence, other_id)
        if spot not in self._reworded:
            self._reworded[spot] = self._find_reworded(sentence, other_id)
        return self._reworded[spot]

    def _find_reworded(self, sentence: str, other_id: str) -> Optional[Pair]:
        seq = self.stems(sentence)
        if len(seq) < 8:
            return None
        own_content = self._content.setdefault(sentence, _content_shingles(sentence))
        for other_sentence, _ in self.prepared[other_id]:
            other_seq = self.stems(other_sentence)
            if len(other_seq) < 8:
                continue
            floor = min(len(seq), len(other_seq))
            ratio = 0.0
            if own_content:
                other_content = self._content.setdefault(other_sentence, _content_shingles(other_sentence))
                if other_content:
                    shared = len(own_content & other_content) / max(1, min(len(own_content), len(other_content)))
                    if shared >= 0.72:
                        ratio = shared
            if ratio == 0.0 and sum(min(seq.count(t), other_seq.count(t))
                                    for t in set(seq) & set(other_seq)) >= 0.85 * floor:
                lcs = _lcs_len(seq, other_seq) / floor
                if lcs >= 0.85:
                    ratio = lcs
            if ratio > 0.0:
                return (sentence, other_sentence, round(ratio, 2))
        return None

    def common(self, document_id: str, position: int) -> bool:
        """이 문장이 묶음에 두루 나오는 글인가 — 거의 같은 문장과 어미만 바꾼 문장이 있는 문서를 모두 센다."""
        spot = (document_id, position)
        if spot not in self._common:
            holders: Set[str] = {document_id} | {other_id for other_id, _, _ in self.near(document_id, position)}
            sentence = self.prepared[document_id][position][0]
            for other in self.docs:
                if other.document_id not in holders and self.reworded(sentence, other.document_id):
                    holders.add(other.document_id)
            self._common[spot] = common_to_bundle(holders, self.voice)
        return self._common[spot]


def _pairs_with_others(bundle: _Bundle, owner: NormalizedDocument) -> Dict[str, List[Pair]]:
    """owner의 문장마다 나머지 문서에서 겹치는 문장을 찾는다 — 상대 문서별 (문장, 상대 문장, 겹침) 목록."""
    owner_id = owner.document_id
    owner_kind, start = bundle.kinds[owner_id]
    text = bundle.texts[owner_id]
    pairs: Dict[str, List[Pair]] = {}
    sentences = bundle.prepared[owner_id]

    def source_allowed(other_id: str) -> bool:
        other_kind = bundle.kind(other_id)
        # 7순위: 소송서면 간 정상 재진술(소장 ↔ 준비서면)은 제외
        if owner_kind == DOC_KIND_PLEADING and other_kind == DOC_KIND_PLEADING:
            return False
        # 5순위: 소송서면(PLEADING)·증거설명서(EVIDENCE_EXPLANATION)는 other가 서증 원본일 때만 통복제로
        # 판정한다. 원문 범위는 사실경위서와 서술형 원본 서증(TK-76 E)뿐이며, 표제로 적극 판별되지 않은
        # 문서(OTHER)는 들어오지 않는다.
        return owner_kind == DOC_KIND_STATEMENT or other_kind in _COPY_SOURCE_KINDS

    for position, (sentence, _) in enumerate(sentences):
        # 진술서인 경우 진술 본문 시작 오프셋 이후 문장만 비교
        if owner_kind == DOC_KIND_STATEMENT and start is not None and text.find(sentence, start) == -1:
            continue
        # 소송서면인 경우 정식 서증 원용 문맥("갑 제1호증 사실경위서에 의하면...")은 제외
        if owner_kind == DOC_KIND_PLEADING and _EXHIBIT_REFERENCE_RE.search(sentence):
            continue
        # 증거설명서인 경우 정규 호증 설명란(입증취지 등) 내부 문장은 제외 (승인 조건 1)
        if owner_kind == DOC_KIND_EVIDENCE_EXPLANATION and _is_in_corresponding_exhibit_entry(sentence, owner, text):
            continue
        for other_id, other_position, overlap in bundle.near(owner_id, position):
            # 묶음에 두루 나오는 글(양식·머리말·맺음말)은 두 문서 사이의 흔적이 아니다.
            if source_allowed(other_id) and not bundle.common(owner_id, position):
                pairs.setdefault(other_id, []).append((sentence, bundle.prepared[other_id][other_position][0], overlap))

    # C1: 어미·조사만 바꿔 옮긴 경우. 진술서뿐 아니라 소송서면/증거설명서 ↔ 사실경위서/원본서증 간에도 같은 기준을 쓴다.
    own = [(position, sentence) for position, (sentence, _) in enumerate(sentences)
           if start is None or text.find(sentence, start) != -1]
    for other in bundle.docs:
        other_id = other.document_id
        if other_id == owner_id:
            continue
        if owner_kind != DOC_KIND_STATEMENT and bundle.kind(other_id) not in _COPY_SOURCE_KINDS:
            continue
        found = {a for a, _, _ in pairs.get(other_id, [])}
        extra = []
        for position, sentence in own:
            if sentence in found:
                continue
            match = bundle.reworded(sentence, other_id)
            if match and not bundle.common(owner_id, position):
                extra.append(match)
        if len(extra) + len(pairs.get(other_id, [])) >= 2 and extra:
            pairs.setdefault(other_id, []).extend(extra)
    return pairs


def _statement_copy_finding(bundle: _Bundle, owner: NormalizedDocument, pairs: Dict[str, List[Pair]]) -> Finding:
    """4순위: 진술서 문서 대필·작출 의심 (EvidenceGrade.B 고정).

    한 진술서의 대필 의심은 한 건이다. 같은 문장이 있는 다른 문서들은 그 한 건의 근거로 나열한다
    (상대 문서마다 따로 내면 같은 문장 하나로 지적이 문서 수만큼 늘어난다).
    상대 문서가 하나일 때의 제목·칸은 그대로다.
    """
    first_id, matched = next(iter(pairs.items()))
    features = {"other_document_id": first_id, "similarity": matched[0][2],
                "pairs": [{"statement": a[:200], "other": b[:200], "similarity": s} for a, b, s in matched[:5]]}
    title = f"진술 문서에 다른 서면({bundle.by_id[first_id].filename})과 같은 문장이 {len(matched)}건 있다"
    detail = ("진술인 명의의 문서에 대리인 서면 등 다른 문서의 문장이 그대로 있으면 대필·작출을 "
              "의심할 단서가 된다. 작성 경위는 사람이 확인한다.")
    if len(pairs) > 1:
        names = [bundle.by_id[other_id].filename for other_id in pairs]
        sentences = len({a for found in pairs.values() for a, _, _ in found})
        title = f"진술 문서에 다른 서면 {len(pairs)}건({', '.join(names)})과 같은 문장이 {sentences}건 있다"
        features["other_document_ids"] = list(pairs)
        features["pairs"] = [{"statement": a[:200], "other": b[:200], "similarity": s, "other_document_id": other_id}
                             for other_id, found in pairs.items() for a, b, s in found][:5 * len(pairs)]
    return _finding(owner, FindingType.CROSS_DOC_COPY, EvidenceGrade.B, Severity.MEDIUM, title, detail,
                    matched[0][0], status=VerificationStatus.SUSPICIOUS, rule_id="EVI.CROSS_DOC_COPY",
                    features=features)


def _source_copy_finding(bundle: _Bundle, owner: NormalizedDocument, other_id: str,
                         matched: List[Pair]) -> Optional[Finding]:
    owner_kind = bundle.kind(owner.document_id)
    other = bundle.by_id[other_id]
    other_kind = bundle.kind(other_id)
    shown = [{"statement": a[:200], "other": b[:200], "similarity": s} for a, b, s in matched[:5]]
    if other_kind not in _COPY_SOURCE_KINDS:
        return None
    # 5순위: 서증 원본(사실경위서) 통문단 복제 검출 (조건 2: EvidenceGrade.C 고정, 증거설명서는 호증 항목 밖만)
    doc_title = "소송 서면" if owner_kind == DOC_KIND_PLEADING else "증거설명서"
    return _finding(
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
                  "copy_category": ("FACT_CONFIRMATION_REPLICATION" if other_kind == DOC_KIND_FACT_CONFIRMATION
                                    else "EVIDENCE_ORIGINAL_REPLICATION"),
                  "rule_id": ("EVI.COPY_FACT_CONFIRMATION" if other_kind == DOC_KIND_FACT_CONFIRMATION
                              else "EVI.COPY_EVIDENCE_ORIGINAL"),
                  "human_review": True, "pairs": shown},
    )


def _other_pleading_copies(bundle: _Bundle, already: List[Finding]) -> List[Finding]:
    """6순위: 표제 분류가 OTHER인 서증/증거설명서와 소송서면(PLEADING) 간 비정형·비상투 문장 2건 이상 중복 복제 검출."""
    docs, prepared, texts = bundle.docs, bundle.prepared, bundle.texts
    out: List[Finding] = []
    already_pairs = {(f.document_id, other_id) for f in already
                     for other_id in ((f.confidence_features or {}).get("other_document_ids")
                                      or [(f.confidence_features or {}).get("other_document_id")])}
    # 이 갈래의 두 문서는 모두 대리인 쪽 글이라 목소리 수로는 가를 수 없다. 셋째 문서에도 있는 문장을 뺀다.
    key_doc_freq: Dict[str, int] = {}
    for d in docs:
        for k in {k for _, k in prepared[d.document_id]}:
            key_doc_freq[k] = key_doc_freq.get(k, 0) + 1

    for d_other in docs:
        d_kind = bundle.kind(d_other.document_id)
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
            if d_plead.document_id == d_other.document_id or bundle.kind(d_plead.document_id) != DOC_KIND_PLEADING:
                continue
            owner_doc, target_doc = d_other, d_plead
            if (owner_doc.document_id, target_doc.document_id) in already_pairs or (target_doc.document_id, owner_doc.document_id) in already_pairs:
                continue
            matched_po: List[Pair] = []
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


def cross_document_copies(documents: Iterable[NormalizedDocument]) -> List[Finding]:
    """진술서 대필 의심 및 서증 원본(사실경위서) 통복제 결함을 탐지한다.

    1. 진술서·확인서 계열 문서(4순위): 다른 서면 문장과 일치 시 B등급(SUSPICIOUS) — 진술서 한 통에 한 건
    2. 소송서면·증거설명서가 사실경위서 원본 문단을 통복제한 경우(5순위): C등급(SUSPICIOUS)
       - 민사소송규칙 제106조 예외: 증거설명서 내 정규 호증 설명(입증취지) 항목은 제외(SKIP)
       - 서증 정식 원용 표기가 포함된 문장 제외(SKIP)
       - 원본이 사실경위서(서증 원본)일 때만 판정
    3. 소송서면 간 정상적인 변론 요지 재진술(7순위): 정상 보호(SKIP)
    4. 묶음에 두루 나오는 글(`document_facts.bundle`)은 어느 갈래에서도 복사로 보지 않는다.
    """
    bundle = _Bundle(list(documents))
    kinds = [kind for kind, _ in bundle.kinds.values()]
    # 진술서나 원본 서증이 포함되어 있지 않고 소송서면-기타문서 간에도 검사 대상이 없으면 종료
    has_statements = DOC_KIND_STATEMENT in kinds
    has_facts = any(kind in _COPY_SOURCE_KINDS for kind in kinds)
    has_pleading_other = (DOC_KIND_PLEADING in kinds
                          and any(kind in (DOC_KIND_OTHER, DOC_KIND_EVIDENCE_EXPLANATION) for kind in kinds))
    if not has_statements and not has_facts and not has_pleading_other:
        return []

    bundle.prepare()
    out: List[Finding] = []
    for owner in bundle.docs:
        if bundle.kind(owner.document_id) not in _COPY_OWNER_KINDS:
            continue
        pairs = _pairs_with_others(bundle, owner)
        if pairs and bundle.kind(owner.document_id) == DOC_KIND_STATEMENT:
            out.append(_statement_copy_finding(bundle, owner, pairs))
            continue
        for other_id, matched in pairs.items():
            finding = _source_copy_finding(bundle, owner, other_id, matched)
            if finding is not None:
                out.append(finding)
    if has_pleading_other:
        out.extend(_other_pleading_copies(bundle, out))
    return out
