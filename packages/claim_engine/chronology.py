"""Time Table 입력 만들기: 본문 문장과 연표·통화표에서 '날짜 + 시각 + 서술'을 뽑는다(TK-266).

이 모듈은 위치와 문자열만 다룬다. 사건 종류·호증·부인 여부 같은 법률 구조는 extractor가 붙인다.

날짜를 이어받거나 연도를 보충한 항목은 basis로 구분해 남기고, 근거 날짜가 없으면 만들지 않는다.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
import re
import unicodedata
from typing import Callable, Dict, Iterator, List, Optional, Set, Tuple

from packages.common.section_path import SectionPath
from packages.common.textutil import sentences

from .event_time import AMBIGUOUS, PERIOD, TimeMention, find_times, period_at
from .fact_summary import is_plain_past_statement, states_no_fact, summarize_cell, summarize_fact

DATE_RE = re.compile(
    r"(?P<y>(?:19|20)\d{2})\s*[.\-년]\s*(?P<m>\d{1,2})\s*[.\-월]\s*(?P<d>\d{1,2})\s*[일]?"
)
# 연도 없는 날짜. '3.5%'·'1.2.3.' 같은 숫자와 섞이지 않게 양쪽을 막는다.
MONTH_DAY_RE = re.compile(
    r"(?<![\d.])(?P<m>\d{1,2})\s*(?:\.\s*(?P<d>\d{1,2})\s*\.(?!\s*\d{1,2}\s*\.)|월\s*(?P<d2>\d{1,2})\s*일)(?!\d)")
_MONTH_RE = re.compile(r"(?P<y>(?:19|20)\d{2})\s*[.년]\s*(?P<m>\d{1,2})\s*[.월]?\s*(?P<tail>[~∼–-].*)?$")
_RANGE_TO_RE = re.compile(r"[.\s]*[~∼–]\s*(?P<m>\d{1,2})\s*[.월]\s*(?P<d>\d{1,2})\s*[.일]")
_RELATIVE_RE = re.compile(r"(?<![가-힣])(?:(?P<next>(?:그\s*)?다음\s*날|이튿날|익일)|(?P<prev>전날)|(?P<same>같은\s*날|이날|당일))")
_AFTER_DATE_RE = re.compile(r"[.\s]*(?:\([월화수목금토일]\))?\s*,?\s*")
_STRUCTURE_HEADING_RE = re.compile(r"^\s*(?:제\s*\d+\s*[장절관편]|(?:심층\s*)?(?:쟁점|논점|주장)\s*\d+|목\s*차)(?![가-힣])")
_NUMBERED_RE = re.compile(r"^\s*(?:[ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩIVX]+|\d{1,2}|[가-하]|[(（]?\d{1,2}[)）]|[①-⑳])\s*[.)]?\s+")
_TRAILING_DATE_RE = re.compile(r"[(（][^()（）]*\d{1,2}\s*\.[^()（）]*[)）]\s*$")
_FINITE_END_RE = re.compile(r"(?:다|요|까|음|함|됨|임)\s*[.?!。]?\s*$")
_EVIDENCE_ITEM_RE = re.compile(r"^[\s•·▪◦*\-–]*(?:소)?(?:갑|을|병|정|증)\s*제?\s*\d+\s*호(?:증)?(?:\s*의\s*\d+)*\s*[:：]")
_CLAUSE_BREAK_RE = re.compile(r"(?:[고며나만데]\s*,|[;；])\s*")
_ASIDE_RE = re.compile(r"(?<=[.다]\))\s+(?=\S)")
_HANGUL_RE = re.compile(r"[가-힣]")

# 생년월일은 사건이 아니고 개인정보다.
_BIRTH_BEFORE_RE = re.compile(r"(?:생년월일|출생일?|생일)\s*[:：]?\s*$")

CARRY_LIMIT = 20          # 날짜를 이어받을 수 있는 최대 문장 수

AuthorityTest = Callable[[str, int, int], bool]


@dataclass
class Entry:
    """Time Table 한 줄의 원자료. start·end는 블록 본문에서의 위치다."""

    date: date
    text: str
    start: int
    end: int
    raw_date: str = ""
    basis: str = "EXPLICIT"
    time: Optional[TimeMention] = None
    date_precision: str = "DAY"
    date_end: Optional[date] = None
    source_kind: str = "PROSE"
    summary: str = ""
    section: str = ""

    def event_fields(self) -> dict:
        out = {"summary": self.summary[:300], "section": self.section, "date_basis": self.basis, "date_precision": self.date_precision, "source_kind": self.source_kind,
               "date_end": self.date_end.isoformat() if self.date_end else None}
        if self.time is not None:
            out.update(time_text=self.time.label, time_minutes=self.time.minutes, time_precision=self.time.precision)
            if self.time.minutes is not None and self.time.precision != PERIOD:
                out["event_time"] = f"{self.time.minutes // 60:02d}:{self.time.minutes % 60:02d}"
        return out


def _safe_date(year: int, month: int, day: int) -> Optional[date]:
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _month_day(match: re.Match) -> Tuple[int, int]:
    return int(match["m"]), int(match["d"] or match["d2"])


class DateContext:
    """문서를 앞에서부터 읽으며 '지금 서술 중인 날짜'와 연도 근거를 들고 있는다."""

    def __init__(self, texts: List[str], is_authority: AuthorityTest) -> None:
        self._years: Dict[Tuple[int, int], Set[int]] = {}
        self._last_year: Optional[int] = None
        self._narrative: Optional[date] = None
        self._age = 0
        self.section = SectionPath()
        for text in texts:
            for match in DATE_RE.finditer(text):
                if not is_authority(text, match.start(), match.end()):
                    self._years.setdefault((int(match["m"]), int(match["d"])), set()).add(int(match["y"]))
                    until = _RANGE_TO_RE.match(text, match.end())      # '2024. 3. 5. ~ 3. 6.'의 뒤 날짜
                    if until:
                        self._years.setdefault((int(until["m"]), int(until["d"])), set()).add(int(match["y"]))

    @property
    def narrative(self) -> Optional[date]:
        return self._narrative if self._age <= CARRY_LIMIT else None

    def advance(self) -> None:
        self._age += 1

    def set(self, value: date) -> None:
        self._narrative, self._last_year, self._age = value, value.year, 0

    def enter_heading(self, text: str) -> None:
        """제목은 서술의 단락을 끊는다. 날짜 하나만 적힌 제목은 그 절의 날짜가 된다."""
        dates = [d for d in (_safe_date(int(m["y"]), int(m["m"]), int(m["d"])) for m in DATE_RE.finditer(text)) if d]
        self._narrative = None
        if dates:
            self._last_year = dates[-1].year
            if len(set(dates)) == 1 and not re.search(r"[~∼–]", text):
                self.set(dates[0])

    def known_year(self, month: int, day: int) -> Optional[int]:
        """문서가 같은 월·일을 한 연도로만 적었으면 그 연도."""
        years = self._years.get((month, day), set())
        return next(iter(years)) if len(years) == 1 else None

    def resolve(self, month: int, day: int) -> Optional[date]:
        """본문의 연도 없는 날짜: 문서에 나온 같은 월·일의 연도, 없으면 바로 앞 서술의 연도."""
        year = self.known_year(month, day) or self._last_year
        return _safe_date(year, month, day) if year else None


def is_heading(text: str) -> bool:
    """장·절 제목, 목차 줄, 날짜를 괄호로 덧붙인 번호 제목. 서술어로 끝나는 문장은 제목이 아니다."""
    stripped = text.strip()
    if _FINITE_END_RE.search(stripped):
        return False
    if _STRUCTURE_HEADING_RE.match(stripped):
        return True
    return len(stripped) <= 120 and bool(_NUMBERED_RE.match(stripped) and _TRAILING_DATE_RE.search(stripped))


def _paragraph_spans(text: str, lines: object) -> List[Tuple[int, int]]:
    """파서가 여러 문단을 한 블록으로 합쳤으면 원래 문단 경계로 되돌린다.

    좌표가 있는 줄(PDF)은 눈에 보이는 줄일 뿐 문단이 아니므로 나누지 않는다.
    """
    whole = [(0, len(text))]
    if not isinstance(lines, list) or not lines or not all(
            isinstance(item, dict) and item.get("bbox") is None and item.get("text") for item in lines):
        return whole
    spans, cursor = [], 0
    for item in lines:
        # 합치는 단계가 글자를 정규화하므로('①'→'1') 같은 방식으로 맞춰 찾는다.
        line = unicodedata.normalize("NFKC", item["text"]).strip()
        start = text.find(line, cursor)
        if start < 0:
            return whole
        cursor = start + len(line)
        spans.append((start, cursor))
    return spans


def narrative_units(text: str, lines: object = None) -> Iterator[List[Tuple[str, int, int]]]:
    """블록을 (문장, 시작, 끝) 묶음으로 나눈다. 묶음 하나가 원래 문단 하나다."""
    for begin, finish in _paragraph_spans(text, lines):
        unit, cursor = [], begin
        for sentence in sentences(text[begin:finish]):
            # '(…하였다.) 같은 날 …'처럼 괄호 문장이 앞에 붙으면 떼어 낸다.
            for part in _ASIDE_RE.split(sentence) if sentence.startswith("(") else [sentence]:
                start = text.find(part, cursor, finish)
                if start < 0:
                    continue
                cursor = start + len(part)
                unit.append((part, start, cursor))
        if unit:
            yield unit


def is_not_fact_line(sentence: str) -> bool:
    """증거 목록 한 줄이거나 날짜만 있는 줄(작성일)."""
    if _EVIDENCE_ITEM_RE.match(sentence) and not re.search(r"(?:다|음|함)\s*[.)]?\s*$", sentence):
        return True
    return len(_HANGUL_RE.findall(DATE_RE.sub("", sentence))) < 2


def _depth_mask(text: str) -> List[bool]:
    mask, depth = [], 0
    for char in text:
        if char in "(（":
            depth += 1
        mask.append(depth > 0)
        if char in ")）" and depth:
            depth -= 1
    return mask


def _past_predicate(text: str) -> bool:
    """받침 ㅆ 뒤에 종결·연결 어미가 오는 과거 서술이 있는가."""
    for match in re.finditer(r"([가-힣])(?:다|고|으며|음|습니다|으나|지만|는데|으므로)", text):
        if (ord(match.group(1)) - 0xAC00) % 28 == 20 and match.group(1) not in "있겠":
            return True
    return False


_EVALUATION_END_RE = re.compile(
    r"(?:보기\s*어렵|볼\s*수\s*(?:있|없)|보아야\s*(?:한|하)|아니|아니\s*한|위법하|부당하|적법하|정당하|타당하|무효이|"
    r"해당(?:한|하지\s*(?:않는|아니한))|성립(?:한|하지\s*(?:않는|아니한))|의미(?:한|하)|속한|이전된|여지가\s*(?:있|없|크))"
    r"다\s*[.]?\s*$")


def is_evaluation(sentence: str) -> bool:
    """날짜를 들지만 지난 일을 서술하지 않고 법적 평가로 끝나는 문장인가."""
    return bool(_EVALUATION_END_RE.search(sentence)) and not _past_predicate(sentence)


def states_timed_fact(sentence: str) -> bool:
    """시각을 적어 지난 일을 서술한 문장인가."""
    return _past_predicate(sentence) and any(not t.bare_colon for t in find_times(sentence))


@dataclass
class _Anchor:
    """한 문장 안에서 날짜 하나와 그에 딸린 시각."""

    date: date
    basis: str
    start: int
    raw: str
    explicit: bool
    times: List[TimeMention] = field(default_factory=list)


def _anchors(sentence: str, context: DateContext, is_authority: AuthorityTest) -> List[_Anchor]:
    """문장 안의 날짜·시각을 왼쪽부터 짝짓는다."""
    inside = _depth_mask(sentence)
    tokens: List[Tuple[int, str, object]] = []
    covered: List[Tuple[int, int]] = []
    for match in DATE_RE.finditer(sentence):
        covered.append(match.span())
        value = _safe_date(int(match["y"]), int(match["m"]), int(match["d"]))
        if (value and not is_authority(sentence, match.start(), match.end())
                and not _BIRTH_BEFORE_RE.search(sentence[:match.start()])):
            tokens.append((match.start(), "full", (match, value)))
    for match in MONTH_DAY_RE.finditer(sentence):
        if inside[match.start()] or any(s <= match.start() < e for s, e in covered):
            continue
        value = context.resolve(*_month_day(match))
        if value:
            tokens.append((match.start(), "partial", (match, value)))
    for match in _RELATIVE_RE.finditer(sentence):
        if not inside[match.start()]:
            tokens.append((match.start(), "relative", match))
    clocks = find_times(sentence)
    tokens += [(t.start, "time", t) for t in clocks]
    if clocks:      # 시각을 적은 문장에서는 뒤 절 첫머리의 '오후 늦게'도 그날의 경과다.
        for match in _CLAUSE_BREAK_RE.finditer(sentence):
            period = period_at(sentence, match.end())
            if period and not inside[match.start()] and not any(t.start <= period.start < t.end for t in clocks):
                tokens.append((period.start, "time", period))
    tokens.sort(key=lambda item: item[0])

    anchors: List[_Anchor] = []
    current: Optional[_Anchor] = None
    base = context.narrative

    def adjacent_period(end: int) -> Optional[TimeMention]:
        return period_at(sentence, _AFTER_DATE_RE.match(sentence, end).end())

    for position, kind, value in tokens:
        if kind in ("full", "partial"):
            match, day = value
            anchor = _Anchor(day, "EXPLICIT" if kind == "full" else "YEAR_INFERRED", position, match.group(0),
                             explicit=kind == "full")
            period = adjacent_period(match.end())
            if period and not any(t.start <= period.start < t.end for t in clocks):
                anchor.times.append(period)
            anchors.append(anchor)
            if not inside[position]:
                current, base = anchor, day
                context.set(day)
        elif kind == "relative" and base is not None:
            shift = 1 if value["next"] else -1 if value["prev"] else 0
            current = _Anchor(base + timedelta(days=shift), "RELATIVE" if shift else "CARRIED", position,
                              value.group(0), explicit=False)
            anchors.append(current)
        elif kind == "time":
            clock: TimeMention = value
            owner = current
            if inside[position]:
                # 괄호 안 시각은 같은 괄호 안에서 먼저 나온 연월일에만 붙는다.
                owner = next((a for a in reversed(anchors) if inside[a.start] and a.start < position), None)
                if owner is None:
                    continue
            if clock.bare_colon:
                before = [a for a in anchors if a.start < position]
                gap = _AFTER_DATE_RE.match(sentence, before[-1].start + len(before[-1].raw)).end() if before else -1
                if gap != clock.start:
                    continue
            if owner is None:
                if base is None:
                    continue
                current = owner = _Anchor(base, "CARRIED", position, "", explicit=False)
                anchors.append(owner)
            owner.times.append(clock)
    return anchors


def prose_entries(sentence: str, start: int, context: DateContext, is_authority: AuthorityTest) -> List[Entry]:
    """문장 하나의 사실 줄. 시각이 둘 이상이면 절(節) 경계에서 나누고, 나눌 수 없으면 한 줄에 함께 적는다."""
    context.advance()
    anchors = _anchors(sentence, context, is_authority)
    if is_evaluation(sentence):
        return []
    past = _past_predicate(sentence)
    guessed = [a for a in anchors if a.basis == "YEAR_INFERRED"]

    def states_fact(anchor: _Anchor) -> bool:
        """연월일을 모두 적었으면 줄이 된다. 보충·이어받은 날짜는 그날 한 일을 과거형으로 적었을 때만 줄이 된다."""
        if states_no_fact(sentence, anchor.start + len(anchor.raw)):
            return False
        if anchor.explicit:
            return True
        if any(t.precision != PERIOD or anchor.basis == "YEAR_INFERRED" for t in anchor.times):
            return past
        return (anchor.basis == "YEAR_INFERRED" and len(guessed) == 1
                and is_plain_past_statement(sentence, anchor.start + len(anchor.raw)))

    kept = [a for a in anchors if states_fact(a)]
    items = [(a, t) for a in kept for t in (a.times or [None])]
    if not items:
        return []
    if sum(1 for _, t in items if t is not None) < 2:
        return [Entry(a.date, sentence, start, start + len(sentence), a.raw, a.basis, t, section=str(context.section),
                      summary=summarize_fact(sentence, a.raw, t.label if t else "")) for a, t in items]

    def begin(item) -> int:
        anchor, clock = item
        return anchor.start if clock is None or clock is anchor.times[0] else clock.start

    items.sort(key=begin)
    inside = _depth_mask(sentence)
    groups: List[List[tuple]] = [[items[0]]]
    cuts = [0]
    for previous, item in zip(items, items[1:]):
        left = previous[1].end if previous[1] else previous[0].start + len(previous[0].raw)
        breaks = [m.end() for m in _CLAUSE_BREAK_RE.finditer(sentence, left, begin(item)) if not inside[m.start()]]
        if breaks:
            groups.append([item])
            cuts.append(breaks[-1])
        else:
            groups[-1].append(item)
    cuts.append(len(sentence))

    entries: List[Entry] = []
    for index, group in enumerate(groups):
        raw = sentence[cuts[index]:cuts[index + 1]]
        clause = raw.strip().rstrip(",;； ")
        clause_start = start + cuts[index] + (len(raw) - len(raw.lstrip()))
        by_anchor: Dict[int, Tuple[_Anchor, List[TimeMention]]] = {}
        for anchor, clock in group:
            by_anchor.setdefault(id(anchor), (anchor, []))[1].extend([clock] if clock else [])
        for anchor, times in by_anchor.values():
            clock = _merge_times(times)
            entries.append(Entry(anchor.date, clause, clause_start, clause_start + len(clause), anchor.raw,
                                 anchor.basis, clock, section=str(context.section),
                                 summary=summarize_fact(clause, anchor.raw, clock.label if clock else "")))
    return entries


def _merge_times(times: List[TimeMention]) -> Optional[TimeMention]:
    """한 절에 함께 적힌 시각을 한 줄로 모은다. 구체적인 시각이 있으면 시간대 표현은 뺀다."""
    exact = [t for t in times if t.precision != PERIOD] or times
    if len(exact) < 2:
        return exact[0] if exact else None
    first = exact[0]
    return TimeMention(first.start, exact[-1].end, " / ".join(dict.fromkeys(t.label for t in exact)),
                       first.minutes, first.precision)


# ---------------------------------------------------------------- 연표·통화표
_DATE_HEADER_RE = re.compile(r"^(?:발생\s*)?(?:일\s*자|일\s*시|날\s*짜|연\s*월\s*일|년\s*월\s*일|일자\s*[·/]?\s*시[각간])$")
_TIME_HEADER_RE = re.compile(r"^(?:발생\s*)?시\s*[각간]$")
_EVIDENCE_HEADER_RE = re.compile(r"증거\s*(?:번호|명|의\s*표시)|서증|입증\s*취지|호증")
_SOURCE_HEADER_RE = re.compile(r"근거|증거|출처|비고")
_LEDGER_HEADER_RE = re.compile(r"금액|잔액|이율|이자|입금|출금|원금|단가|수량")
_BLANK_DATE = {"", "〃", "″", '"', "상동", "위와 같음", "같은 날", "동일"}


def _table_columns(rows: List[List[str]]) -> Optional[Tuple[int, Optional[int], List[int], int]]:
    """(날짜 열, 시각 열, 내용 열들, 첫 자료 행). 사실을 적은 연표가 아니면 None."""
    header = rows[0]
    date_col = next((i for i, cell in enumerate(header[:2]) if _DATE_HEADER_RE.match(cell)), None)
    first = 1
    if date_col is None:
        # 머리글이 없는 연표: 모든 행의 첫 칸이 연월일로 시작한다.
        if len(rows) < 2 or not all(row and DATE_RE.match(row[0]) for row in rows):
            return None
        date_col, first, header = 0, 0, ["" for _ in header]
    if any(_EVIDENCE_HEADER_RE.search(c) for c in header) or any(_LEDGER_HEADER_RE.search(c) for c in header):
        return None
    time_col = next((i for i, c in enumerate(header) if i != date_col and _TIME_HEADER_RE.match(c)), None)
    content = [i for i, c in enumerate(header)
               if i not in (date_col, time_col) and not _SOURCE_HEADER_RE.search(c)]
    amounts = sorted(sum(len(_HANGUL_RE.findall(row[i])) for i in content if i < len(row)) for row in rows[first:])
    if not amounts or amounts[len(amounts) // 2] < 6:
        return None
    return date_col, time_col, content, first


def _table_year(cells: List[str], context: DateContext) -> Optional[int]:
    """연도를 생략한 표: 행 가운데 연도를 알 수 있는 날짜가 모두 같은 해일 때만 그 해를 표 전체에 쓴다."""
    years = {context.known_year(*_month_day(m)) for m in map(MONTH_DAY_RE.match, cells) if m} - {None}
    years |= {int(m["y"]) for m in map(DATE_RE.match, cells) if m}
    return years.pop() if len(years) == 1 else None


def _cell_date(cell: str, context: DateContext, table_year: Optional[int]) -> Optional[Tuple[date, str, str, Optional[date], str, int]]:
    """날짜 칸 → (날짜, basis, precision, 끝 날짜, 원문, 날짜가 끝난 위치)."""
    full = DATE_RE.match(cell)
    if full:
        value, basis, end = _safe_date(int(full["y"]), int(full["m"]), int(full["d"])), "EXPLICIT", full.end()
        raw = full.group(0)
    elif (partial := MONTH_DAY_RE.match(cell)):
        year = context.known_year(*_month_day(partial)) or table_year
        value, basis = _safe_date(year, *_month_day(partial)) if year else None, "YEAR_INFERRED"
        end, raw = partial.end(), partial.group(0)
    elif (month := _MONTH_RE.match(cell)):
        value = _safe_date(int(month["y"]), int(month["m"]), 1)
        return (value, "EXPLICIT", "MONTH", None, cell, len(cell)) if value else None
    else:
        return None
    if value is None:
        return None
    finish = None
    range_mark = re.match(r"[.\s]*[~∼–]\s*", cell[end:])
    if range_mark:
        rest = cell[end + range_mark.end():]
        other = DATE_RE.match(rest)
        short = MONTH_DAY_RE.match(rest)
        if other:
            finish = _safe_date(int(other["y"]), int(other["m"]), int(other["d"]))
            end += range_mark.end() + other.end()
        elif short:
            finish = _safe_date(value.year, *_month_day(short))
            end += range_mark.end() + short.end()
    return value, basis, "DAY", finish, raw, end


def _cell_time(text: str) -> Optional[TimeMention]:
    found = find_times(text)
    if found:
        return _merge_times(found)
    stripped = len(text) - len(text.lstrip(" .,"))
    return period_at(text, stripped)


def _cell_statements(text: str) -> List[Tuple[Optional[TimeMention], str]]:
    """칸 안 문장마다 시각을 찾아 (시각, 서술)로 나눈다. 시각이 없는 문장은 앞 시각에 붙이지 않는다."""
    out: List[Tuple[Optional[TimeMention], str]] = []
    for sentence in sentences(text):
        mentions = [t for t in find_times(sentence) if not t.bare_colon]
        clock = _merge_times(mentions) if mentions else period_at(sentence, 0)
        if clock is None and out and out[-1][0] is None:
            out[-1] = (None, f"{out[-1][1]}. {sentence}")
        else:
            out.append((clock, sentence))
    return out


def table_entries(text: str, rows: object, context: DateContext, section: Optional[str] = None) -> List[Entry]:
    """연표·통화표의 행을 사실 줄로 바꾼다. 증거 목록·금액 장부·쟁점표는 대상이 아니다.

    section은 파서가 적어 둔 표의 원래 위치다. 없으면 읽고 있는 위치를 쓴다.
    """
    where = str(context.section) if section is None else section
    if not isinstance(rows, list) or len(rows) < 2:
        return []
    table = [[" ".join(str(c or "").split()) for c in row] for row in rows if isinstance(row, (list, tuple))]
    columns = _table_columns(table) if table and table[0] else None
    if columns is None:
        return []
    date_col, time_col, content_cols, first = columns
    spans = _row_spans(text, len(table))
    table_year = _table_year([row[date_col] for row in table[first:] if date_col < len(row)], context)
    entries: List[Entry] = []
    previous = None
    for index, row in enumerate(table[first:], start=first):
        cell = row[date_col] if date_col < len(row) else ""
        parsed = _cell_date(cell, context, table_year)
        rest = ""
        if parsed:
            previous, rest = parsed, cell[parsed[5]:]
        elif previous and cell in _BLANK_DATE:
            parsed = (previous[0], "CARRIED", previous[2], None, cell, 0)
        else:
            continue
        value, basis, precision, finish, raw, _ = parsed
        cells = [row[i] for i in content_cols if i < len(row) and row[i]]
        if not cells:
            continue
        clock = _cell_time(rest) if rest.strip(" .") else None
        if clock is None and time_col is not None and time_col < len(row):
            clock = _cell_time(row[time_col])
        label = " — ".join(cells[:-1])
        statements = [(clock, cells[-1])] if clock else _cell_statements(cells[-1])
        start, end = spans[index] if spans else (0, len(text))
        for moment, statement in statements:
            body = statement.strip().rstrip(".")
            short = summarize_cell(body, moment.label if moment else "")
            head = f"{label} — " if label else ""
            entries.append(Entry(value, head + body, start, end, raw, basis, moment, precision, finish, "TABLE",
                                 head + short, where))
    return entries


def _row_spans(text: str, count: int) -> Optional[List[Tuple[int, int]]]:
    """표 본문은 행마다 한 줄이다. 줄 수가 맞을 때만 행 위치를 쓴다."""
    spans, cursor = [], 0
    for line in text.split("\n"):
        spans.append((cursor, cursor + len(line)))
        cursor += len(line) + 1
    return spans if len(spans) == count else None


__all__ = ["AMBIGUOUS", "DATE_RE", "DateContext", "Entry", "is_heading", "is_not_fact_line", "narrative_units",
           "prose_entries", "states_timed_fact", "table_entries"]
