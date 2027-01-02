"""Conservative comparison of explicit claim totals with itemized tables."""
import re
from decimal import Decimal
from typing import Dict, List, Optional, Tuple

from packages.common.enums import EvidenceGrade, FindingType, Severity, VerificationStatus
from packages.common.schemas import Evidence, Finding

_CLAIM_COL_RE = re.compile(r"주장액|손해액|청구\s*금?\s*액|청구액|합계\s*금액|합계액|총\s*액|미지급\s*(?:금|액)?|금액")
_PRIORITY_COL_RE = re.compile(r"청구\s*금?\s*액|합계\s*금액|총\s*청구\s*액|손해액|주장액")
_TOTAL_ROW_RE = re.compile(
    r"^(?:합\s*계|총\s*계|총\s*액|합\s*계\s*액|청\s*구\s*금?\s*액|총\s*청\s*구\s*금?\s*액"
    r"|미\s*지\s*급\s*(?:금|액)?\s*합\s*계|원\s*리\s*금\s*합\s*계|잔\s*액\s*합\s*계)$"
)
_SUBTOTAL_ROW_RE = re.compile(r"^(?:소\s*계|부분\s*합\s*계)$")
_PARTIAL_GUARD_RE = re.compile(
    r"일부\s*청구|청구\s*일부|별도\s*청구|예비적|공제|상계|확장\s*예정|추후\s*확장|신체감정|잠정|유보|나머지"
)
_EXPLICIT_CLAIM_RE = re.compile(
    r"(?:청구서\s*본문|청구취지)[^.。]{0,120}?(?:청구합니다|청구한다|지급하라|구합니다|구한다)"
)
_SUMMARY_CLAIM_RE = re.compile(
    r"(?:위|앞|상기|별지|표)[^.。]{0,50}?(?:합계|합산|총액|원금\s*합계|세부\s*합계)[^.。]{0,80}?"
    r"(?:청구합니다|청구한다|지급하라|지급할\s*의무가\s*있|반환할\s*의무가\s*있)"
)
_ACCESSORY_INTEREST_RE = re.compile(r"지연손해금|법정이자|약정이자|연\s*\d+(?:\.\d+)?\s*%")


def _extract_table_summary(cells: List[List[str]]) -> Optional[Tuple[List[str], Decimal, Decimal, Optional[Decimal]]]:
    """Return (labels, computed_sum, stated_total, principal_subtotal_or_none) if unambiguously itemized."""
    from .calculation import parse_cell_amount

    if len(cells) < 3 or not isinstance(cells[0], list):
        return None
    header = [str(c or "").strip() for c in cells[0]]
    columns = [i for i, cell in enumerate(header) if _CLAIM_COL_RE.search(cell)]
    if not columns:
        return None
    if len(columns) > 1:
        prio = [i for i in columns if _PRIORITY_COL_RE.search(header[i])]
        if len(prio) == 1:
            col = prio[0]
        else:
            return None
    else:
        col = columns[0]

    amounts: List[Decimal] = []
    labels: List[str] = []
    stated: Optional[Decimal] = None
    principal_row_val: Optional[Decimal] = None
    for row in cells[1:]:
        if len(row) <= col:
            return None
        label = str(row[0] or "").strip()
        if _SUBTOTAL_ROW_RE.match(label):
            continue
        amount = parse_cell_amount(str(row[col]))
        if amount is None:
            return None
        if _TOTAL_ROW_RE.match(label):
            if stated is not None:
                return None
            stated = amount.value
        else:
            labels.append(label)
            amounts.append(amount.value)
            if re.fullmatch(r"(?:원금|대여원금|미지급\s*원금|원금\s*합계)", re.sub(r"\s+", "", label)):
                principal_row_val = amount.value
    if stated is None or len(amounts) < 2:
        return None
    return labels, sum(amounts, Decimal(0)), stated, principal_row_val


def claim_amount_findings(doc):
    from .calculation import TOLERANCE, parse_amounts
    from .table_formulas import _iter_tables

    out = []
    seen_claims = set()

    raw_tables = _iter_tables(doc)
    summaries = []
    for raw in raw_tables:
        cells = [[str(c if c is not None else "").strip() for c in row] for row in (raw.get("cells") or [])]
        if not cells:
            continue
        if any(_CLAIM_COL_RE.search(str(c)) for c in cells[0]):
            summary = _extract_table_summary(cells)
            if summary is not None:
                summaries.append(summary)

    # 표가 2개 이상이면 어느 표가 청구취지 총액인지 단정하지 않는다(오탐 방지).
    if len(summaries) != 1:
        return out

    labels, computed, stated, principal_row_val = summaries[0]
    blocks = list(doc.prose_blocks())
    for index, block in enumerate(blocks):
        text = re.sub(r"\s+", " ", block.text).strip()
        if index + 1 < len(blocks) and blocks[index + 1].page == block.page and not re.search(r"[.!?。]$", text):
            text += " " + re.sub(r"\s+", " ", blocks[index + 1].text).strip()
        # 청구취지 단독 헤더 블록과 바로 다음 본문 블록을 이어서 확인
        if re.fullmatch(r"[\[\(【]?\s*청\s*구\s*취\s*지\s*[\]\)】]?", text) and index + 1 < len(blocks):
            text = text + " " + re.sub(r"\s+", " ", blocks[index + 1].text).strip()
        if _PARTIAL_GUARD_RE.search(text):
            continue

        matches: List[Tuple[re.Match, bool]] = []
        for m in _EXPLICIT_CLAIM_RE.finditer(text):
            matches.append((m, True))
        for m in _SUMMARY_CLAIM_RE.finditer(text):
            matches.append((m, False))

        for match, is_claim_section in matches:
            snippet = match.group()
            values = parse_amounts(snippet)
            if not values:
                continue
            has_explicit_link = bool(re.search(r"(?:위|앞|상기|별지|표)\s*(?:항목|내역|표)?.*(?:합산|합계|총액)|세부\s*합계", text))
            if is_claim_section:
                if len(values) != 1 and not _ACCESSORY_INTEREST_RE.search(snippet):
                    continue
                if len(values) == 1 and not has_explicit_link:
                    # 청구취지 단독 문장은 표의 세부 합산과 직접 모순(특히 표 합계 stated 자체와도 다른 경우)만 검사하되,
                    # 표 합계(stated)와 본문 청구액이 모두 다르고 부대청구가 아닌 단건 청구일 때만 허용.
                    if abs(values[0].value - stated) <= TOLERANCE or abs(values[0].value - computed) <= TOLERANCE:
                        continue
                claim = values[0].value
            else:
                if len(values) != 1 and not _ACCESSORY_INTEREST_RE.search(snippet):
                    continue
                claim = values[0].value

            # 원금 + 지연손해금 부대청구 시 표의 원금 항목이나 총합계 중 하나와 일치하면 정상
            if principal_row_val is not None and abs(claim - principal_row_val) <= TOLERANCE:
                continue
            if abs(claim - computed) <= TOLERANCE or claim in seen_claims:
                continue
            # 표 내부 합계(stated) 자체가 본문(claim)과 동일하고 표 내부 합산 오류만 있는 경우는 일반 표 합산 검사가 담당
            if abs(claim - stated) <= TOLERANCE and abs(stated - computed) > TOLERANCE:
                continue
            seen_claims.add(claim)
            out.append(Finding.create(
                type=FindingType.ARITHMETIC_MISMATCH, status=VerificationStatus.CONTRADICTED,
                severity=Severity.HIGH, evidence_grade=EvidenceGrade.A,
                title=f"청구 본문 {claim:,}원과 세부 합산 {computed:,}원이 다르다 (표 합계 {stated:,}원)",
                detail="문서가 같은 항목의 합산과 청구액으로 연결한 금액을 비교했다. 법적으로 인정되는 손해액의 판정은 아니다.",
                document_id=doc.document_id, block_id=block.block_id, page=block.page,
                engine="claim_engine.calculation", confidence=0.95, rule_id="CALC.CLAIM_TOTAL_MISMATCH",
                confidence_features={"rule_id": "CALC.CLAIM_TOTAL_MISMATCH", "arithmetic_proof": True,
                    "claim_amount": str(claim), "computed": str(computed), "table_total": str(stated),
                    "stated_claim": f"청구 본문 청구 금액: {claim:,}원 (손해액 표 합계 기재: {stated:,}원)",
                    "lawful_calculation": f"동일 표 세부 {len(labels)}개 항목의 정당한 합산 금액은 {computed:,}원입니다 (본문 청구액과 차이 {claim - computed:+,}원).",
                    "verification_needed": "청구취지 금액과 세부 손해액 표 사이에 합산 누락·일부청구 여부 또는 오기가 있는지 소장·준비서면을 대조해야 합니다."},
                evidence=[Evidence.create(description="본문과 단일 손해액 표", grade=EvidenceGrade.A,
                    document_id=doc.document_id, page=block.page, excerpt=text[:500])]))
        included = re.search(r"향\s*후\s*치료비[^.。]{0,90}이미\s*합계에\s*포함", text)
        if included and not any(re.search(r"향\s*후|장래|추후|치료비", label) for label in labels):
            out.append(Finding.create(
                type=FindingType.ARITHMETIC_MISMATCH, status=VerificationStatus.SUSPICIOUS,
                severity=Severity.MEDIUM, evidence_grade=EvidenceGrade.C,
                title="향후 치료비가 합계에 포함되었다는 설명과 표 항목을 대조해야 한다",
                detail="단일 손해액 표에 향후 치료비 항목을 찾지 못했다. 다른 항목에 포함했는지, 누락되었는지는 사람이 확인해야 한다.",
                document_id=doc.document_id, block_id=block.block_id, page=block.page,
                engine="claim_engine.calculation", confidence=0.6, rule_id="CALC.INCLUDED_ITEM_NOT_LISTED",
                confidence_features={"rule_id": "CALC.INCLUDED_ITEM_NOT_LISTED", "human_review": True,
                    "table_labels": labels, "claim": included.group(),
                    "stated_claim": included.group()[:200],
                    "lawful_calculation": f"단일 손해액 표({', '.join(labels[:6])})에서 향후 치료비 항목을 찾을 수 없어 합계 포함 여부가 계산상 확인되지 않습니다.",
                    "verification_needed": "향후 치료비 추정서와 손해액 세부 표를 대조해 다른 항목에 합산되었는지 또는 표 기재가 누락되었는지 확인해야 합니다."},
                evidence=[Evidence.create(description="포함 주장과 표 항목", grade=EvidenceGrade.C,
                    document_id=doc.document_id, page=block.page, excerpt=included.group())]))
    return out
