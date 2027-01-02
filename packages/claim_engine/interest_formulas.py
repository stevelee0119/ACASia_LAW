"""결정론적 이자·지연손해금·법정변제충당·지체상금 산식 검산.

오탐 방지 원칙:
- 실무에서 적법하게 공존하는 계산 관행(ACT/365F vs ACT/ACT, 원 미만 절사 vs 반올림,
  기산일 명시 여부에 따른 초일 산입/불산입, 구간별 절사 vs 최종 절사)의 전체 유효 구간을
  먼저 산출하고, 기재 금액이 그 [최소-1원, 최대+1원] 밖으로 명백히 벗어난 경우에만
  CONTRADICTED(A등급)로 판정한다.
- 상대방 주장 전언, 가정, 근사치('약', '가량'), 범위('~원'), 월이율/복리/미확정 장래이자는 제외한다.
"""
from __future__ import annotations

import re
from calendar import isleap
from datetime import date, timedelta
from decimal import Decimal, ROUND_DOWN, ROUND_HALF_UP
from typing import Dict, List, Optional, Sequence, Tuple

from packages.common.confidence import score as confidence_score
from packages.common.enums import EvidenceGrade, FindingType, Severity, VerificationStatus
from packages.common.schemas import Evidence, Finding, NormalizedDocument

ENGINE_NAME = "claim_engine.calculation"

_DATE_PAT = r"(?P<y>\d{4})\s*[.\-년]\s*(?P<m>\d{1,2})\s*[.\-월]\s*(?P<d>\d{1,2})\s*[.일]?"
_RATE_PAT = r"(?:연|연리)\s*(?P<rate>\d+(?:\.\d+)?)\s*(?:%|퍼센트)"
_STATED_INT_RE = re.compile(
    r"(?:지연손해금|지연이자|약정이자|법정이자|발생이자|이자(?:액)?|합계(?:액)?)\s*"
    r"(?:은|는|이|가|합계|총|금|:|=)?\s*"
    r"(?P<amt>\d{1,3}(?:,\d{3})+|\d{4,})\s*원"
)
_PRINCIPAL_RE = re.compile(
    r"(?:원금|대여원금|미지급\s*원금|계약금액|미지급\s*대금|잔금)\s*(?:금)?\s*"
    r"(?P<amt>\d{1,3}(?:,\d{3})+|\d{4,})\s*원|"
    r"(?P<amt2>\d{1,3}(?:,\d{3})+|\d{4,})\s*원\s*(?:에\s*대한|의)"
)
_RANGE_RE = re.compile(
    r"(?P<s_y>\d{4})\s*[.\-년]\s*(?P<s_m>\d{1,2})\s*[.\-월]\s*(?P<s_d>\d{1,2})\s*[.일]?\s*"
    r"(?P<next>다음\s*날|익일)?(?:부터|에서)\s*"
    r"(?P<e_y>\d{4})\s*[.\-년]\s*(?P<e_m>\d{1,2})\s*[.\-월]\s*(?P<e_d>\d{1,2})\s*[.일]?\s*까지"
    r"(?:\s*\(?\s*(?P<days>\d{1,4})\s*일(?:간)?\s*\)?)?"
    r"[^.。\n]{0,45}?" + _RATE_PAT
)
_EXPLICIT_FORMULA_RE = re.compile(
    r"(?P<p>\d{1,3}(?:,\d{3})+|\d{4,})\s*원?\s*[×*xX]\s*"
    r"(?:연\s*)?(?P<rate>\d+(?:\.\d+)?)\s*%\s*[×*xX]\s*"
    r"(?P<days>\d{1,4})\s*일?\s*[/÷]\s*(?P<denom>365|366)\s*[=＝]\s*"
    r"(?P<stated>\d{1,3}(?:,\d{3})+|\d{4,})\s*원?"
)
_DELAY_PENALTY_RE = re.compile(
    r"계약금액\s*(?:금\s*)?(?P<p>\d{1,3}(?:,\d{3})+|\d{4,})\s*원"
    r"[^.。\n]{0,80}?지체상금률\s*(?:일\s*)?(?:(?P<num>\d+(?:\.\d+)?)\s*/\s*(?P<den>\d+)|(?P<pct>\d+(?:\.\d+)?)\s*%)"
    r"[^.。\n]{0,60}?지체일수\s*(?P<days>\d{1,4})\s*일"
    r"[^.。\n]{0,60}?지체상금(?:은|이|액|:|\s)*\s*(?:금\s*)?(?P<stated>\d{1,3}(?:,\d{3})+|\d{4,})\s*원"
)
_REPAY_RE = re.compile(
    r"(?:기변제|일부\s*변제|변제충당|중도\s*변제)[^.。\n]{0,40}?"
    r"(?P<y>\d{4})\s*[.\-년]\s*(?P<m>\d{1,2})\s*[.\-월]\s*(?P<d>\d{1,2})\s*[.일]?"
    r"[^.。\n]{0,40}?(?P<amt>\d{1,3}(?:,\d{3})+|\d{4,})\s*원"
)
_REMAINING_PRINCIPAL_RE = re.compile(
    r"(?:변제\s*충당\s*후\s*)?(?:잔존\s*원금|남은\s*원금)\s*(?:은|는|이|가|:|=|금)?\s*"
    r"(?P<amt>\d{1,3}(?:,\d{3})+|\d{4,})\s*원"
)
_GUARD_RE = re.compile(
    r"월\s*\d+(?:\.\d+)?\s*%|복리|월복리|추정|예상|가정하|주장하나|주장은\s*사실과|약\s*\d|대략|가량|내외|다\s*갚는\s*날까지"
)
_PRINCIPAL_FIRST_AGREEMENT_RE = re.compile(r"원금\s*(?:에\s*)?우선\s*충당|원금부터\s*충당")


def _safe_date(y: str, m: str, d: str) -> Optional[date]:
    try:
        return date(int(y), int(m), int(d))
    except ValueError:
        return None


def _dec(raw: str) -> Decimal:
    return Decimal(raw.replace(",", ""))


def _act_act_accrual(principal: Decimal, rate_pct: Decimal, start: date, stop_excl: date) -> Decimal:
    if stop_excl <= start:
        return Decimal(0)
    total = Decimal(0)
    cur = start
    while cur < stop_excl:
        year_end = date(cur.year + 1, 1, 1)
        seg_end = min(stop_excl, year_end)
        seg_days = (seg_end - cur).days
        denom = Decimal(366 if isleap(cur.year) else 365)
        total += principal * (rate_pct / Decimal(100)) * Decimal(seg_days) / denom
        cur = seg_end
    return total


def _valid_band_for_segments(
    principal: Decimal,
    segments: Sequence[Tuple[date, date, Decimal, bool]],
) -> Tuple[Decimal, Decimal]:
    """모든 적법 관행 조합({ACT/365F, ACT/ACT} × {절사, 반올림} × {구간별, 합산후} × {불산입/산입})의 [min, max] 반환."""
    candidates: List[Decimal] = []
    # 각 세그먼트의 시작일 포함 여부 조합 (다음날/익일 명시 시 False 고정)
    start_options_per_seg: List[List[bool]] = [
        [False] if is_next_day else [False, True]
        for _s, _e, _r, is_next_day in segments
    ]

    def _enumerate_starts(idx: int, acc: List[bool]) -> List[List[bool]]:
        if idx == len(start_options_per_seg):
            return [list(acc)]
        res: List[List[bool]] = []
        for opt in start_options_per_seg[idx]:
            acc.append(opt)
            res.extend(_enumerate_starts(idx + 1, acc))
            acc.pop()
        return res

    for start_flags in _enumerate_starts(0, []):
        for denom_mode in ("365F", "ACT/ACT"):
            raw_segs: List[Decimal] = []
            for (s_dt, e_dt, rate_pct, _), inc_start in zip(segments, start_flags):
                first = s_dt + timedelta(days=0 if inc_start else 1)
                stop_excl = e_dt + timedelta(days=1)
                if stop_excl <= first:
                    raw_segs.append(Decimal(0))
                    continue
                if denom_mode == "365F":
                    days = (stop_excl - first).days
                    raw_segs.append(principal * (rate_pct / Decimal(100)) * Decimal(days) / Decimal(365))
                else:
                    raw_segs.append(_act_act_accrual(principal, rate_pct, first, stop_excl))
            for r_mode in (ROUND_DOWN, ROUND_HALF_UP):
                # 1) 최종 합산 후 반올림/절사
                candidates.append(sum(raw_segs, Decimal(0)).quantize(Decimal("1"), rounding=r_mode))
                # 2) 구간별 반올림/절사 후 합산
                candidates.append(sum((v.quantize(Decimal("1"), rounding=r_mode) for v in raw_segs), Decimal(0)))
    return min(candidates), max(candidates)


def _interest_finding(
    doc: NormalizedDocument,
    title: str,
    detail: str,
    stated: Decimal,
    low: Decimal,
    high: Decimal,
    block_id: Optional[str],
    page: Optional[int],
    excerpt: str,
    extra: Optional[Dict[str, object]] = None,
    *,
    rule_id: str,
) -> Finding:
    mid = ((low + high) / Decimal(2)).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    features: Dict[str, object] = {
        "arithmetic_proof": True,
        "deterministic_rule": True,
        "kind": "FORMULA",
        "rule_id": rule_id,
        "stated": str(stated),
        "computed": str(mid),
        "valid_min": str(low),
        "valid_max": str(high),
        "stated_claim": f"기재 금액: {stated:,}원",
        "lawful_calculation": (
            f"적법한 일할 계산 관행(365일/윤년·절사/반올림) 전체 허용 범위는 {low:,}원 ~ {high:,}원입니다 "
            f"(기재값 {stated:,}원은 허용 범위를 벗어남)."
        ),
        "verification_needed": "기산일·종료일·연이율·변제충당 순서를 기준으로 원리금 계산 내역을 재검산해야 합니다.",
    }
    if extra:
        features.update(extra)
    return Finding.create(
        type=FindingType.ARITHMETIC_MISMATCH,
        status=VerificationStatus.CONTRADICTED,
        severity=Severity.HIGH,
        evidence_grade=EvidenceGrade.A,
        title=title,
        detail=detail,
        confidence=confidence_score(features),
        confidence_features=features,
        document_id=doc.document_id,
        block_id=block_id,
        page=page,
        engine=ENGINE_NAME,
        rule_id=rule_id,
        tags=["CALCULATION", "INTEREST"],
        evidence=[
            Evidence.create(
                description="이자·지연손해금 산식 검산",
                grade=EvidenceGrade.A,
                document_id=doc.document_id,
                page=page,
                block_id=block_id,
                excerpt=excerpt[:320],
                supports=False,
            )
        ],
    )


def interest_formula_findings(doc: NormalizedDocument) -> List[Finding]:
    """문서 본문·블록의 명시적 이자·지연손해금·법정변제충당·지체상금 산식 오류를 검산한다."""
    findings: List[Finding] = []
    seen = set()
    tolerance = Decimal("1")

    for block in doc.body_blocks():
        text = re.sub(r"\s+", " ", (block.text or "")).strip()
        if not text or _GUARD_RE.search(text):
            continue

        # 1. 명시적 곱셈·나눗셈 이자 산식 (P × R% × N일 / 365 = I)
        for m in _EXPLICIT_FORMULA_RE.finditer(text):
            p = _dec(m.group("p"))
            rate = Decimal(m.group("rate"))
            days = Decimal(m.group("days"))
            denom = Decimal(m.group("denom"))
            stated = _dec(m.group("stated"))
            raw = p * (rate / Decimal(100)) * days / denom
            low = raw.quantize(Decimal("1"), rounding=ROUND_DOWN)
            high = raw.quantize(Decimal("1"), rounding=ROUND_HALF_UP)
            if stated < low - tolerance or stated > high + tolerance:
                key = (block.block_id, "EXPLICIT", str(stated), str(low))
                if key not in seen:
                    seen.add(key)
                    findings.append(
                        _interest_finding(
                            doc,
                            f"이자 산식 계산 오류: 기재 {stated:,}원 (정산 범위 {low:,}~{high:,}원)",
                            f"원금 {p:,}원 × 연 {rate}% × {days}일 ÷ {denom}일 계산값({low:,}~{high:,}원)과 기재액({stated:,}원)에 오차가 발생했다.",
                            stated, low, high, block.block_id, block.page, m.group(0),
                            rule_id="CALC.INTEREST_MISMATCH",
                        )
                    )

        # 2. 지체상금 산식 (계약금액 × 지체상금률 × 지체일수 = 지체상금)
        for m in _DELAY_PENALTY_RE.finditer(text):
            p = _dec(m.group("p"))
            days = Decimal(m.group("days"))
            stated = _dec(m.group("stated"))
            if m.group("pct") is not None:
                rate = Decimal(m.group("pct")) / Decimal(100)
            else:
                rate = Decimal(m.group("num")) / Decimal(m.group("den"))
            raw = p * rate * days
            low = raw.quantize(Decimal("1"), rounding=ROUND_DOWN)
            high = raw.quantize(Decimal("1"), rounding=ROUND_HALF_UP)
            if stated < low - tolerance or stated > high + tolerance:
                key = (block.block_id, "DELAY_PENALTY", str(stated), str(low))
                if key not in seen:
                    seen.add(key)
                    findings.append(
                        _interest_finding(
                            doc,
                            f"지체상금 계산 오류: 기재 {stated:,}원 (정산 범위 {low:,}~{high:,}원)",
                            f"계약금액 {p:,}원 기준 {days}일분 지체상금({low:,}~{high:,}원)과 기재 지체상금({stated:,}원)이 다르다.",
                            stated, low, high, block.block_id, block.page, m.group(0),
                            rule_id="CALC.DELAY_PENALTY_MISMATCH",
                        )
                    )

        # 3. 구간 기반 지연손해금 / 법정변제충당 검산
        p_match = _PRINCIPAL_RE.search(text)
        if not p_match:
            continue
        principal = _dec(p_match.group("amt") or p_match.group("amt2"))
        if principal <= 0:
            continue

        ranges: List[Tuple[date, date, Decimal, bool, Optional[int]]] = []
        for m in _RANGE_RE.finditer(text):
            s_dt = _safe_date(m.group("s_y"), m.group("s_m"), m.group("s_d"))
            e_dt = _safe_date(m.group("e_y"), m.group("e_m"), m.group("e_d"))
            if s_dt is None or e_dt is None or e_dt < s_dt:
                continue
            rate = Decimal(m.group("rate"))
            is_next = bool(m.group("next"))
            explicit_days = int(m.group("days")) if m.group("days") else None
            ranges.append((s_dt, e_dt, rate, is_next, explicit_days))

        if not ranges:
            continue

        # 3-a. 중도 일부 변제 및 법정변제충당 (민법 제479조: 이자 우선 충당 후 잔존원금)
        repay_m = _REPAY_RE.search(text)
        rem_m = _REMAINING_PRINCIPAL_RE.search(text)
        if repay_m and not _PRINCIPAL_FIRST_AGREEMENT_RE.search(text):
            repay_dt = _safe_date(repay_m.group("y"), repay_m.group("m"), repay_m.group("d"))
            repay_amt = _dec(repay_m.group("amt"))
            if repay_dt is not None and repay_amt > 0:
                first_s, _first_e, first_rate, first_next, _ = ranges[0]
                if first_s <= repay_dt:
                    i1_low, i1_high = _valid_band_for_segments(
                        principal, [(first_s, repay_dt, first_rate, first_next)]
                    )
                    # 잔존원금 허용 범위: 원금 - max(0, 변제액 - i1)
                    rem_low = max(Decimal(0), principal - max(Decimal(0), repay_amt - i1_low))
                    rem_high = max(Decimal(0), principal - max(Decimal(0), repay_amt - i1_high))
                    if rem_low > rem_high:
                        rem_low, rem_high = rem_high, rem_low
                    if rem_m:
                        stated_rem = _dec(rem_m.group("amt"))
                        if stated_rem < rem_low - tolerance or stated_rem > rem_high + tolerance:
                            key = (block.block_id, "ALLOC_REM", str(stated_rem), str(rem_low))
                            if key not in seen:
                                seen.add(key)
                                findings.append(
                                    _interest_finding(
                                        doc,
                                        f"법정변제충당 잔존원금 오류: 기재 {stated_rem:,}원 (정산 {rem_low:,}~{rem_high:,}원)",
                                        f"민법 제479조에 따라 변제일({repay_dt})까지의 이자({i1_low:,}~{i1_high:,}원)에 먼저 충당한 뒤 원금에 충당하면 잔존원금은 {rem_low:,}~{rem_high:,}원이다.",
                                        stated_rem, rem_low, rem_high, block.block_id, block.page, text,
                                        rule_id="CALC.STATUTORY_ALLOCATION_MISMATCH",
                                    )
                                )
                    continue

        # 3-b. 단일 또는 다구간 차등 이율 지연손해금 합산 검산
        # 문단 내 마지막 총 지연손해금/이자 기재액(단, 원금·변제액과 동일하지 않고 1개 이상의 구간 합계 문맥일 때)
        int_matches = list(_STATED_INT_RE.finditer(text))
        if not int_matches:
            continue
        stated_int = _dec(int_matches[-1].group("amt"))
        if stated_int == principal:
            continue
        segs = [(s_dt, e_dt, rate, is_next) for s_dt, e_dt, rate, is_next, _ in ranges]
        low, high = _valid_band_for_segments(principal, segs)
        if stated_int < low - tolerance or stated_int > high + tolerance:
            rule_id = "CALC.SEGMENTED_INTEREST_MISMATCH" if len(segs) >= 2 else "CALC.INTEREST_MISMATCH"
            key = (block.block_id, rule_id, str(stated_int), str(low))
            if key not in seen:
                seen.add(key)
                findings.append(
                    _interest_finding(
                        doc,
                        f"지연손해금 계산 오류: 기재 {stated_int:,}원 (허용 범위 {low:,}~{high:,}원)",
                        f"원금 {principal:,}원 기준 {len(segs)}개 구간 일할 계산 범위({low:,}~{high:,}원)와 기재 지연손해금({stated_int:,}원)이 일치하지 않는다.",
                        stated_int, low, high, block.block_id, block.page, text,
                        rule_id=rule_id,
                    )
                )

    return findings
