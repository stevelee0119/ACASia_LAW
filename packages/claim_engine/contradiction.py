"""Compare like assertions, retaining uncertainty and source locations."""
from __future__ import annotations

from collections import defaultdict
from copy import copy
from dataclasses import fields
from datetime import date
from decimal import Decimal, InvalidOperation
from itertools import combinations
import re
from typing import Any

from packages.common.enums import EvidenceGrade, FindingType, Severity, VerificationStatus
from packages.common.schemas import Claim, Evidence, Event, Finding
from .fact_merge import find_repeats
from .positions import Dispute, attach_disputes
from .structure import structure_claim_text

ENGINE_NAME = "claim_engine.contradiction"
EVENT_LABELS = {"INCORPORATION": "설립", "CONTRACT": "계약", "TERMINATION": "종료",
                "PAYMENT": "지급", "INCIDENT": "사건 발생", "FILING": "제출", "DECISION": "결정"}
ORDER_RULES = [
    ("INCORPORATION", "CONTRACT", "설립일과 계약 당시 당사자의 지위를 확인하세요."),
    ("CONTRACT", "TERMINATION", "종료가 같은 계약에 관한 것인지 확인하세요."),
    ("CONTRACT", "PAYMENT", "선지급 또는 앞선 구두 합의가 있는지 확인하세요."),
    ("INCIDENT", "FILING", "제출 서류가 어느 사건에 관한 것인지 확인하세요."),
    ("FILING", "DECISION", "제출과 결정이 같은 절차에 관한 것인지 확인하세요."),
]


def _structured(event: Event) -> Event:
    """Apply conservative surface flags even to legacy callers constructing Events."""
    result = copy(event)
    lexical = structure_claim_text(event.description)
    for name in ("negated", "hearsay", "quoted", "conditional", "alternative"):
        setattr(result, name, getattr(result, name) or lexical[name])
    for name in ("transaction_id", "event_identity", "object_id", "speaker_id", "target_id",
                 "amount", "currency", "amount_scope", "action"):
        if getattr(result, name) is None:
            setattr(result, name, lexical[name])
    if lexical["stance"] not in {"ASSERTED", "UNSPECIFIED"}:
        result.stance = lexical["stance"]
    elif result.stance == "UNSPECIFIED":
        result.stance = "ASSERTED"
    return result


def _assertion(event: Event) -> bool:
    # 앞 문장에서 이어받은 날짜와 표에서 옮긴 줄은 본문 사건의 되풀이다. 모순 판정에는 쓰지 않는다(TK-266).
    if event.date_basis not in ("EXPLICIT", "YEAR_INFERRED") or event.source_kind != "PROSE" or event.date_precision != "DAY":
        return False
    return (event.stance == "ASSERTED" and not any((event.negated, event.hearsay,
            event.quoted, event.conditional, event.alternative)))


def _identity(event: Event) -> tuple:
    """An exhibit label never proves transaction identity."""
    return (event.project_id, event.transaction_id) if event.transaction_id else ()


def _compatible(first: Event, second: Event) -> bool:
    if not _identity(first) or _identity(first) != _identity(second):
        return False
    for name in ("speaker_id", "target_id", "object_id"):
        left, right = getattr(first, name), getattr(second, name)
        if left and right and left != right:
            return False
    return True


def _evidence(event: Event) -> Evidence:
    return Evidence.create("문서의 주장 내용 (독립적인 사실 입증은 아님)", EvidenceGrade.C,
                           document_id=event.document_id, block_id=event.block_id,
                           page=event.page, span=event.span, excerpt=event.description)


_LOCATION_FIELDS = (
    "event_id", "document_id", "block_id", "page", "span", "project_id",
    "source_run_id", "source_document_sha256", "event_identity", "transaction_id",
)


def _location(event: Event) -> dict[str, Any]:
    return {name: getattr(event, name) for name in _LOCATION_FIELDS}


def _inferred_year_review(first: Event, second: Event) -> tuple[str, str] | None:
    """연도를 보충한 날짜가 낀 순서 충돌을 '연도를 잘못 보충함'과 '날짜가 어긋남'으로 나눈다.

    앞서야 할 first가 second보다 늦다. 보충한 연도를 한 해 옮겨 순서가 맞으면 연도를 먼저 의심한다.
    """
    guessed = [e for e in (first, second) if e.date_basis == "YEAR_INFERRED"]
    if not guessed:
        return None
    for event in guessed:
        year = event.date.year + (1 if event is second else -1)
        try:
            moved = event.date.replace(year=year)
        except ValueError:                      # 2월 29일
            continue
        if (first.date <= moved) if event is second else (moved <= second.date):
            return "YEAR_LIKELY_WRONG", (
                f"서면이 연도를 적지 않은 '{event.raw_date_text.strip()}'을 앞뒤 문맥에 따라 {event.date.year}년으로 보았습니다. "
                f"{year}년으로 보면 순서가 맞으므로, 날짜가 어긋난 것인지보다 연도부터 확인하세요.")
    event = guessed[0]
    return "DATE_CONFLICT", (
        f"서면이 연도를 적지 않은 '{event.raw_date_text.strip()}'을 {event.date.year}년으로 보았습니다. "
        "연도를 한 해 옮겨도 순서가 맞지 않으므로 날짜 기재가 어긋났을 수 있습니다.")


def analyze_timeline(events: list[Event]) -> list[Finding]:
    """Return contextual ordering candidates, never an automatic legal impossibility."""
    by_kind: dict[str, list[Event]] = defaultdict(list)
    for source in events:
        event = _structured(source)
        if event.date and _assertion(event) and event.project_id and event.transaction_id:
            by_kind[event.event_kind].append(event)
    findings = []
    for first_kind, second_kind, rule in ORDER_RULES:
        for first in by_kind[first_kind]:
            for second in by_kind[second_kind]:
                if not _compatible(first, second) or second.date >= first.date:
                    continue
                review = _inferred_year_review(first, second)
                year_doubt = review is not None and review[0] == "YEAR_LIKELY_WRONG"
                findings.append(Finding.create(
                    type=FindingType.TIMELINE_CONTRADICTION, status=VerificationStatus.UNVERIFIED,
                    severity=Severity.LOW if year_doubt else Severity.MEDIUM, evidence_grade=EvidenceGrade.C,
                    title=(f"{'연도 확인' if year_doubt else '날짜 순서 검토'}: "
                           f"{EVENT_LABELS[second_kind]}이(가) {EVENT_LABELS[first_kind]}보다 앞섬"),
                    detail=f"{review[1]} {rule}" if review else rule,
                    document_id=second.document_id, block_id=second.block_id, page=second.page,
                    engine=ENGINE_NAME, advisory_only=True, tags=["TIMELINE", "CONTEXT_REQUIRED"],
                    # 순서 규칙(ORDER_RULES)마다, 그리고 보충한 연도가 의심되는 경우를 따로 센다
                    rule_id=f"TIMELINE.{'YEAR_DOUBT' if year_doubt else 'ORDER'}.{second_kind}_BEFORE_{first_kind}",
                    confidence_features={"identity": list(_identity(first)), "rule": rule,
                                         "sources": [_location(first), _location(second)],
                                         "extraction_confidence_is_probability": False,
                                         **({"inferred_year": review[0]} if review else {})},
                    evidence=[_evidence(first), _evidence(second)],
                ))
    return findings


def _comparable_amount(event: Event) -> Decimal | None:
    if not event.amount or not event.currency:
        return None
    try:
        value = Decimal(event.amount)
        return value if value.is_finite() else None
    except InvalidOperation:
        return None


def cross_document_contradictions(events_by_document: dict[str, list[Event]]) -> list[Finding]:
    """Compare individual events; transaction-only contract matches stay candidates.

    Payments without an event_identity are never compared: one transaction can
    contain many installments. Results describe conflicting assertions, not proof.
    """
    groups: dict[tuple, list[Event]] = defaultdict(list)
    for document_id, events in events_by_document.items():
        for source in events:
            event = _structured(source)
            if source.document_id and source.document_id != document_id:
                raise ValueError("Event document_id conflicts with the document group")
            event.document_id = document_id
            if not _assertion(event) or not _identity(event) or event.event_kind == "GENERIC":
                continue
            if not event.event_identity and event.event_kind != "CONTRACT":
                continue
            groups[(_identity(event), event.event_kind, event.event_identity)].append(event)
    findings = []
    for (_, kind, event_identity), events in groups.items():
        for first, second in combinations(events, 2):
            if first.document_id == second.document_id or not _compatible(first, second):
                continue
            differences = {}
            # 한쪽 연도를 보충했고 월·일이 같으면 다른 것은 보충한 연도뿐이다. 문서끼리의 불일치가 아니다.
            only_guessed_year = ("YEAR_INFERRED" in (first.date_basis, second.date_basis) and first.date and second.date
                                 and (first.date.month, first.date.day) == (second.date.month, second.date.day))
            if first.date and second.date and first.date != second.date and not only_guessed_year:
                differences["date"] = [first.date.isoformat(), second.date.isoformat()]
            left, right = _comparable_amount(first), _comparable_amount(second)
            if (event_identity and first.currency == second.currency
                    and first.amount_scope == second.amount_scope and left is not None and right is not None
                    and left != right):
                differences["amount"] = [str(left), str(right)]
            if not differences:
                continue
            identified = bool(event_identity and first.project_id and first.speaker_id and first.target_id
                              and first.speaker_id == second.speaker_id and first.target_id == second.target_id)
            findings.append(Finding.create(
                type=FindingType.CROSS_DOCUMENT_CONTRADICTION, status=VerificationStatus.UNVERIFIED,
                severity=Severity.MEDIUM, evidence_grade=EvidenceGrade.C,
                title=f"{EVENT_LABELS.get(kind, kind)}에 관한 문서의 기재가 다릅니다", detail=(
                    "식별자가 일치하는 같은 행위에 서로 다른 값이 기재되어 있습니다. 각 원문의 주장을 확인하세요."
                    if identified else "불일치 후보입니다. 같은 사건·당사자·개별 행위인지 먼저 확인하세요."),
                engine=ENGINE_NAME, document_id=second.document_id, block_id=second.block_id, page=second.page,
                advisory_only=True, tags=["CROSS_DOCUMENT", "ASSERTION_CONFLICT" if identified else "IDENTITY_UNCERTAIN"],
                rule_id="XDOC.EVENT_VALUE_CONFLICT" if identified else "XDOC.EVENT_CONFLICT_CANDIDATE",
                confidence_features={"comparison_scope": "EXPLICIT_EVENT" if identified else "CANDIDATE",
                                     "differences": differences, "sources": [_location(first), _location(second)],
                                     "evidence_relationship": "UNASSESSED"},
                evidence=[_evidence(first), _evidence(second)],
            ))
    return findings


def claim_contradictions(claims: list[Claim], *, project_id: str) -> list[Finding]:
    """Adapt structured claims to comparison, within one explicit project."""
    if not project_id:
        raise ValueError("project_id is required")
    by_document: dict[str, list[Event]] = defaultdict(list)
    event_fields = {field.name for field in fields(Event)} - {"event_id", "date", "description", "event_kind"}
    for claim in claims:
        if claim.project_id != project_id or not claim.document_id or not claim.action:
            continue
        try:
            claimed_date = date.fromisoformat(claim.asserted_date) if claim.asserted_date else None
        except ValueError:
            continue
        kwargs = {name: getattr(claim, name) for name in event_fields if hasattr(claim, name)}
        by_document[claim.document_id].append(Event(
            event_id=claim.claim_id, date=claimed_date, description=claim.text,
            event_kind=claim.action, **kwargs))
    return cross_document_contradictions(by_document)


NO_EVIDENCE = "[근거 미작성]"
_WEEKDAYS_KR = ("월", "화", "수", "목", "금", "토", "일")
_TIMELINE_ATTACHMENT_RE = re.compile(
    r"(?:별첨|별지|첨부)\s*제?\s*\d+\s*호?(?:\s*의\s*\d+)*"
    r"(?:\s*[,\(]?\s*(?:제\s*|[pP]\.\s*)?\d+(?:\s*[~～\-–]\s*\d+)?\s*(?:쪽|면|페이지|[pP](?![A-Za-z]))\s*\)?)?"
)


def _format_timeline_date(d: date) -> str:
    return f"{d.year % 100:02d}.{d.month}.{d.day}.({_WEEKDAYS_KR[d.weekday()]})"


def _format_timeline_evidence(event: Event) -> str:
    from packages.document_facts.exhibits import parse_exhibits

    found: list[str] = []
    for ref in event.evidence_references or []:
        raw = " ".join(str(ref.get("raw_text") or "").split()).strip()
        if raw and raw not in found:
            found.append(raw)
    if found:
        return ", ".join(found)

    desc = event.description or ""
    spans_and_labels: list[tuple[int, int, str]] = []
    seen_spans: set[tuple[int, int]] = set()
    for ref in parse_exhibits(desc):
        span = tuple(ref["span"])
        if span in seen_spans:
            continue
        seen_spans.add(span)
        label = " ".join(str(ref.get("label") or "").split()).strip()
        if label:
            spans_and_labels.append((span[0], span[1], label))

    for match in _TIMELINE_ATTACHMENT_RE.finditer(desc):
        m_start, m_end = match.start(), match.end()
        if any(not (m_end <= s0 or m_start >= s1) for s0, s1 in seen_spans):
            continue
        text = " ".join(match.group(0).split()).strip(" ,.;:()[]{}")
        if text:
            spans_and_labels.append((m_start, m_end, text))

    spans_and_labels.sort(key=lambda item: (item[0], item[1]))
    for _, _, label in spans_and_labels:
        if label not in found:
            found.append(label)
    return ", ".join(found) if found else NO_EVIDENCE


def _timeline_dedup_key(event: Event, desc: str, evidence_summary: str) -> tuple[Any, ...]:
    date_key = event.date.isoformat() if event.date else ""
    has_doc_id = bool(event.document_id or event.source_document_sha256)
    has_exact_loc = (event.span is not None) or bool(event.block_id and event.page is not None)
    has_complete_source = has_doc_id and has_exact_loc
    source_key: tuple[Any, ...] = (
        (
            event.document_id or "",
            event.source_document_sha256 or "",
            event.block_id or "",
            event.page if event.page is not None else -1,
            tuple(event.span) if event.span is not None else (),
        )
        if has_complete_source
        else ("__incomplete_source__", event.event_id)
    )
    fact_key = (
        event.event_identity or "",
        event.transaction_id or "",
        event.action or "",
        event.speaker_id or "",
        event.speaker_text or "",
        event.target_id or "",
        event.target_text or "",
        bool(event.negated),
        bool(event.hearsay),
        bool(event.quoted),
        bool(event.conditional),
        bool(event.alternative),
        event.stance or "",
        evidence_summary,
    )
    return (date_key, desc, source_key, fact_key)


def _timeline_sort_key(event: Event) -> tuple:
    """날짜 → 시각 → 원문 위치. 시각을 적지 않은 사실은 그날의 맨 앞에 둔다."""
    return (event.date, -1 if event.time_minutes is None else event.time_minutes,
            event.document_id or "", event.page or 0, (event.span or (0, 0))[0])


def _display_date(event: Event) -> str:
    if event.date_precision == "MONTH":
        return f"{event.date.year % 100:02d}.{event.date.month}."
    text = _format_timeline_date(event.date)
    if event.date_end:
        end = date.fromisoformat(event.date_end)
        full = _format_timeline_date(end)
        text += "~" + (full if end.year != event.date.year else full.split(".", 1)[1])
    return text


_WORD_RE = re.compile(r"[가-힣A-Za-z0-9]{2,}")
_TIME_WORD_RE = re.compile(r"^(?:\d+[년월일시분]?경?|오전|오후|새벽|아침|저녁|같은|다음)$")


def _words(text: str) -> set[str]:
    return {w for w in _WORD_RE.findall(text) if not _TIME_WORD_RE.match(w)}


def _same_fact(first: str, second: str, ratio: float, least: int = 2) -> bool:
    """두 서술이 같은 사실을 적은 것으로 볼 만큼 낱말이 겹치는가. 조사 차이는 포함 관계로 흡수한다."""
    short, long_text = sorted((first, second), key=lambda t: len(_words(t)))
    words = _words(short)
    shared = sum(1 for w in words if w in long_text or (len(w) > 2 and w[:-1] in long_text))
    return shared >= least and shared >= ratio * len(words)


def _restates(row: dict[str, Any], event: Event, desc: str) -> bool:
    """한 문서가 연표·통화표·본문에 거듭 적은 같은 일시의 같은 사실인가. 문서가 다르면 합치지 않는다."""
    if (not event.document_id or row["document_id"] != event.document_id
            or row["source_document_sha256"] != event.source_document_sha256
            or (row["date"], row["time_minutes"], row["date_precision"])
            != (event.date.isoformat(), event.time_minutes, event.date_precision)):
        return False
    clock = event.time_precision in ("MINUTE", "HOUR") and row["time_precision"] in ("MINUTE", "HOUR")
    if clock:
        # 연표의 한 줄과 본문의 한 문장이 같은 시각을 적었으면 낱말이 하나만 겹쳐도 같은 사실로 본다.
        crossed = row["source_kind"] != event.source_kind
        return _same_fact(row["description"], desc, 0.0 if crossed else 0.3, 1 if crossed else 2)
    # 시각이 없으면 같은 날의 다른 일일 수 있다. 문서가 스스로 정리한 연표와 본문 사이에서만 합친다.
    return row["source_kind"] == "TABLE" and event.source_kind == "PROSE" and _same_fact(
        row["description"], desc, 0.5)


_DISPUTED = "(다툼 있음)"


def _merge_evidence(row: dict[str, Any], summary: str) -> None:
    if summary != NO_EVIDENCE:
        merged = [] if row["evidence_summary"] == NO_EVIDENCE else row["evidence_summary"].split(", ")
        row["evidence_summary"] = ", ".join(dict.fromkeys(merged + summary.split(", ")))


def _fold_repeats(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """같은 날의 같은 행위를 적은 줄을 가장 자세한 줄로 모은다. 모인 서술·근거·위치는 그 줄에 남긴다."""
    folded = find_repeats(rows)
    for index, hub_index in folded:
        row, hub = rows[index], rows[hub_index]
        hub["same_time_statements"].append({
            "description": row["description"], "time_text": row["time_text"], "section": row["section"],
            **{name: row[name] for name in _LOCATION_FIELDS}})
        hub["same_time_statements"].extend(row["same_time_statements"])
        _merge_evidence(hub, row["evidence_summary"])
        if _DISPUTED in row["formatted_content"] and _DISPUTED not in hub["formatted_content"]:
            hub["formatted_content"] += f" {_DISPUTED}"
    gone = {index for index, _ in folded}
    return [row for index, row in enumerate(rows) if index not in gone]


def build_timeline(events: list[Event], disputes: list[Dispute] | None = None) -> list[dict[str, Any]]:
    """날짜 → 시각 순서의 사실 줄. 같은 사실을 거듭 적은 서술은 지우지 않고 대표 줄 아래에 모은다.

    disputes는 서면이 적은 당사자별 입장이며 해당 사실 줄에 붙는다.
    """
    out: list[dict[str, Any]] = []
    seen: set[tuple[Any, ...]] = set()
    # 같은 일시에서는 문서가 스스로 정리한 표의 행을 대표로 쓴다.
    ordered = sorted((e for e in events if e.date),
                     key=lambda e: (_timeline_sort_key(e)[:2], e.source_kind != "TABLE", _timeline_sort_key(e)[2:]))
    for event in ordered:
        desc = " ".join((event.description or "").split())
        ev_summary = _format_timeline_evidence(event)
        key = (_timeline_dedup_key(event, desc, ev_summary), event.time_text)
        if key in seen:
            continue
        seen.add(key)
        row = None
        for candidate in reversed(out):
            if (candidate["date"], candidate["time_minutes"]) != (event.date.isoformat(), event.time_minutes):
                break
            if _restates(candidate, event, desc):
                row = candidate
        if row is not None:
            row["same_time_statements"].append({"description": desc, "time_text": event.time_text,
                                                "section": event.section, **_location(event)})
            _merge_evidence(row, ev_summary)
            continue
        item = event.to_dict()
        item["formatted_date"] = _display_date(event)
        item["formatted_time"] = event.time_text
        item["formatted_content"] = " ".join((event.summary or "").split()) or desc
        item["evidence_summary"] = ev_summary
        item["same_time_statements"] = []
        out.append(item)
    rows = _fold_repeats(out)
    attach_disputes(rows, disputes or [])
    return rows
