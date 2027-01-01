"""한 사실을 두고 서면이 적은 당사자별 입장을 읽어 Time Table의 그 사실 줄에 붙인다(TK-268).

서면이 누구의 말인지 밝힌 네 꼴만 읽는다: 쟁점 비교표, '쟁점 - 주장(○○ 측) - 반론(△△ 측)' 문단,
'(○○: … / △△: …)' 병기, 사실 바로 뒤에 이어지는 '○○는 …고 주장한다. 반면 △△는 …' 문장.
입장을 지어내지 않으며, 어느 사실을 두고 하는 말인지 하나로 정해지지 않으면 붙이지 않는다.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import Any, Dict, FrozenSet, Iterable, List, Optional, Sequence, Tuple

from packages.common.schemas import NormalizedDocument
from packages.common.section_path import SectionPath
from packages.common.textutil import sentences

from .chronology import DATE_RE, MONTH_DAY_RE, narrative_units, paragraph_spans
from .fact_merge import read_act, text_words, words_overlap
from .fact_summary import leading_subject, noun_style

_KIND = r"(?:진술|입장|주장|의견|답변|판단|반론|항변|반박|해명|공소사실)"
_LABEL_RE = re.compile(rf"^\s*(?P<party>[^:：|]{{2,30}}?)(?:의)?\s*{_KIND}\s*(?:요지)?\s*[:：]\s*(?P<text>\S.*)$", re.S)
_TITLE_RE = re.compile(rf"^\s*(?P<party>.{{2,20}}?)(?:의)?\s*{_KIND}\s*(?:요지)?\s*$")
_ISSUE_RE = re.compile(r"^\s*(?:심층\s*)?(?:쟁점|논점)\s*\d*\s*[.:)]?\s*(?P<topic>\S.{3,80})$")
_STRUCTURE_RE = re.compile(r"^\s*제\s*\d+\s*[편장절관](?![가-힣])")
_SIDE_RE = re.compile(rf"^\s*(?:[가-힣]{{2}}\s+)?{_KIND}\s*[(（](?P<party>[^()（）]{{2,20}})[)）]\s*[:：]\s*(?P<text>\S.*)$", re.S)
# 파서가 문단을 이어 붙였어도 표지 앞에서 나눈다.
_SPLIT_RE = re.compile(rf"(?=(?:쟁점|논점)\s*\d+\s*[.:])|(?=(?:예상\s+)?{_KIND}\s*[(（][^()（）]{{2,20}}[)）]\s*[:：])"
                       r"|(?=(?<![가-힣])(?:재반론|재재반론|판단\s*요소|소결|검토)\s*[:：])")
_BRACKET_RE = re.compile(r"\s*[(（]([^()（）]{5,200})[)）]")
_BRACKET_ITEM_RE = re.compile(r"^\s*(?P<party>[가-힣○△□][가-힣○△□\s]{1,24}?)\s*[:：]\s*(?P<text>\S.*)$")
_REPORT_RE = re.compile(r"(?:주장|반박|항변|해명|설명|진술|부인|답변)(?:하(?:였|고\s*있)|했|한)다\s*[.)]*\s*$|다투(?:었|고\s*있)다\s*[.)]*\s*$|다툰다\s*[.)]*\s*$")
_CONTRAST_RE = re.compile(r"^[\s(（]*(?:이에\s*(?:대하여|대해서?|맞서)|그에\s*(?:대하여|대해서?)|반면(?:에)?|그러나|하지만|한편)\s*,?\s+")
# 판단하는 쪽은 다투는 당사자가 아니다.
_JUDGE_RE = re.compile(r"(?:법원|재판부|원심|제?\d심|헌법재판소|판례|판결)$")
_NOT_PARTY = frozenset("예상 상대 반대 주요 핵심 최종 기존 추가 당사자 쌍방 양측 각자 종합 법리 법적 사실".split())
# 쟁점 제목에서 무엇을 다투는지만 적은 말. 어느 사실인지 가리키지 않는다.
_ABSTRACT = frozenset(
    "여부 성격 해석 동기 인식 경위 이유 의미 범위 존부 유무 목적 의도 취지 효력 내용 공방 쟁점 문제 판단 평가 책임 성립 구체적 및".split())
_ABSTRACT_RE = re.compile(r"(?:적법|위법|정당|부당|타당|신빙|필요|상당|고의|과실)성?$")
_TITLE_WORDS = frozenset("측 전 당시".split())


@dataclass(frozen=True)
class Position:
    party: str
    text: str
    document_id: Optional[str] = None
    page: Optional[int] = None
    section: str = ""

    def to_dict(self) -> Dict[str, Any]:
        first = next(iter(sentences(self.text)), self.text)
        return {"party": self.party, "text": self.text, "summary": noun_style(first),
                "document_id": self.document_id, "page": self.page, "section": self.section}


@dataclass(frozen=True)
class Dispute:
    """한 쟁점의 입장들. 사실은 제목의 날짜·낱말(topic)이나 본문 자리(anchor)로 찾는다."""

    positions: Tuple[Position, ...]
    document_id: Optional[str] = None
    topic: str = ""
    day: Optional[Tuple[Optional[int], int, int]] = None
    anchor: Optional[Tuple[str, int, int]] = None
    words: FrozenSet[str] = field(default_factory=frozenset)


def _party(text: str) -> str:
    name = " ".join(text.split()).strip(" ·-•")
    valid = re.search(r"[가-힣]{2}|[가-힣]\s*측", name) and not re.search(r"\d", name)
    thing = name.split()[-1:] and name.split()[-1] in _NOT_PARTY | _ABSTRACT        # '인도 사실은 다투고 있다'
    return "" if not valid or thing or _JUDGE_RE.search(name) else name


def _read_topic(title: str) -> Tuple[str, Optional[Tuple[Optional[int], int, int]], FrozenSet[str]]:
    day = None
    if (full := DATE_RE.search(title)):
        day = (int(full["y"]), int(full["m"]), int(full["d"]))
        title = title[:full.start()] + title[full.end():]
    elif (short := MONTH_DAY_RE.search(title)):
        day = (None, int(short["m"]), int(short["d"] or short["d2"]))
        title = title[:short.start()] + title[short.end():]
    topic = " ".join(title.split()).strip(" .,")
    words = frozenset(w for w in text_words(topic) if len(w) >= 2 and w not in _ABSTRACT and not _ABSTRACT_RE.search(w))
    return topic, day, words


def _issue(title: str, positions: Sequence[Position], document_id: Optional[str]) -> Optional[Dispute]:
    topic, day, words = _read_topic(title)
    if not positions or len(words) < (1 if day else 2):
        return None
    return Dispute(tuple(positions), document_id, topic, day, None, words)


def _table_disputes(rows: Sequence[Sequence[Any]], where: Dict[str, Any]) -> Iterable[Dispute]:
    titles = [_TITLE_RE.match(str(c or "")) for c in rows[0]] if rows else []
    sides = {i: p for i, m in enumerate(titles) if m and (p := _party(m["party"]))}
    for row in rows:
        positions, rest = [], []
        for index, cell in enumerate(str(c or "").strip() for c in row):
            labelled = _LABEL_RE.match(cell)
            party = _party(labelled["party"]) if labelled else ""
            if party:
                positions.append(Position(party, labelled["text"].strip(), **where))
            elif index in sides:
                if row is not rows[0] and len(re.findall(r"[가-힣]", cell)) >= 2:
                    positions.append(Position(sides[index], cell, **where))
            elif not positions:
                rest.append(cell)
        if rest and (found := _issue(" ".join(rest), positions, where["document_id"])):
            yield found


def _reported(sentence: str) -> Optional[Tuple[str, str]]:
    """'○○는 …고 주장한다' → (○○, …고 주장한다)"""
    if not _REPORT_RE.search(sentence):
        return None
    text = _CONTRAST_RE.sub("", sentence).strip(" ()（）")
    subject = leading_subject(text)
    party = _party(subject[:-1]) if subject.endswith(("은", "는")) and len(subject) <= 25 else ""
    return (party, text[len(subject):].strip()) if party else None


def _rebuttals(text: str, lines: object, block_id: str, where: Dict[str, Any]) -> Iterable[Dispute]:
    for unit in narrative_units(text, lines):
        index = 0
        while index < len(unit):
            run, first = [], index
            while index < len(unit) and (said := _reported(unit[index][0])):
                run.append((said, unit[index]))
                index += 1
            if not run:
                index += 1
                continue
            contrast = any(_CONTRAST_RE.match(part[0]) for _, part in run)
            if len({party for (party, _), _ in run}) < 2 and not contrast:
                continue
            # 첫 문장이 날짜를 적은 주장이면 그 문장 자체가 사실 줄이다.
            dated = bool(DATE_RE.search(run[0][1][0]) or MONTH_DAY_RE.search(run[0][1][0]))
            if not dated and not first:
                continue
            _, start, end = run[0][1] if dated else unit[first - 1]
            yield Dispute(tuple(Position(p, t, **where) for (p, t), _ in run), where["document_id"],
                          anchor=(block_id, start, end))


def read_disputes(doc: NormalizedDocument) -> List[Dispute]:
    """서면 한 건에서 당사자별 입장을 읽는다."""
    out: List[Dispute] = []
    path = SectionPath()
    title, positions = "", []

    def close() -> None:
        nonlocal title, positions
        if title and (found := _issue(title, positions, doc.document_id)):
            out.append(found)
        title, positions = "", []

    for block in doc.body_blocks():
        attributes = block.attributes or {}
        cells = attributes.get("cells")
        if isinstance(cells, list) and cells:
            close()
            section = str(attributes.get("section") or path)
            out.extend(_table_disputes(cells, {"document_id": doc.document_id, "page": block.page, "section": section}))
            continue
        lines = attributes.get("lines")
        for start, end in paragraph_spans(block.text, lines):
            for part in filter(str.strip, _SPLIT_RE.split(block.text[start:end])):
                path.read(part)
                if (issue := _ISSUE_RE.match(part.strip())) and not re.search(r"다\s*\.?\s*$", part):
                    close()
                    title = issue["topic"]
                elif _STRUCTURE_RE.match(part):
                    close()
                elif title and (side := _SIDE_RE.match(part) or _LABEL_RE.match(part)) and (party := _party(side["party"])):
                    positions.append(Position(party, " ".join(side["text"].split()), doc.document_id, block.page, str(path)))
        out.extend(_rebuttals(block.text, lines, block.block_id,
                              {"document_id": doc.document_id, "page": block.page, "section": str(path)}))
    close()
    return out


def _row_text(row: Dict[str, Any]) -> str:
    return " ".join([row["formatted_content"], row["description"], *(s["description"] for s in row["same_time_statements"])])


def _names(party: str) -> List[str]:
    return [w for w in text_words(party) if w not in _TITLE_WORDS and len(w) >= 2]


def _mentions(word: str, words: FrozenSet[str]) -> bool:
    return any(words_overlap(word, other) for other in words)


def _find_row(dispute: Dispute, rows: Sequence[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if dispute.anchor:
        block_id, start, end = dispute.anchor
        hit = [r for r in rows if r["document_id"] == dispute.document_id and any(
            p.get("block_id") == block_id and p.get("span") and p["span"][0] < end and start < p["span"][1]
            for p in (r, *r["same_time_statements"]))]
        return hit[0] if len(hit) == 1 else None
    ranked: List[Tuple[Tuple[int, int, int], Dict[str, Any]]] = []
    for row in rows:
        if dispute.day:
            year, month, day = (int(v) for v in row["date"].split("-"))
            if row["date_precision"] != "DAY" or (dispute.day[0] or year, *dispute.day[1:]) != (year, month, day):
                continue
        words = text_words(_row_text(row))
        if not all(_mentions(w, words) for w in dispute.words):
            continue
        act = read_act(row["formatted_content"], row["description"])
        last = act.verbs | text_words(re.sub(r"\s*[(（][^()（）]*[)）]", "", row["formatted_content"]).split()[-1])
        core = last | act.objects
        ranked.append(((sum(_mentions(w, core) for w in dispute.words),
                        sum(_mentions(w, last) for w in dispute.words),       # '회수 통보'보다 '회수'
                        sum(_mentions(n, words) for p in dispute.positions for n in _names(p.party))), row))
    if not ranked:
        return None
    best = max(score for score, _ in ranked)
    top = [row for score, row in ranked if score == best]
    return top[0] if len(top) == 1 else None


def _bracketed(text: str, row: Dict[str, Any]) -> Tuple[Tuple[Position, ...], str]:
    """'통화함(갑: 중단 요구 / 을: 일정 문의)' → 입장들과 괄호를 뺀 내용"""
    for bracket in _BRACKET_RE.finditer(text):
        items = [_BRACKET_ITEM_RE.match(part) for part in re.split(r"\s*[/;]\s*", bracket[1])]
        if not all(items):
            continue
        outside = text_words(text[:bracket.start()] + text[bracket.end():])
        found = []
        for item in items:
            label = _TITLE_RE.match(item["party"])
            party = _party(label["party"] if label else item["party"])
            named = party.endswith("측") or bool(label) or (
                len(items) > 1 and any(_mentions(n, outside) for n in _names(party)))
            if not party or not named:
                break
            found.append(Position(party, item["text"].strip(), row["document_id"], row["page"], row["section"]))
        else:
            return tuple(found), (text[:bracket.start()] + text[bracket.end():]).strip()
    return (), text


def _covers(wide: Dict[str, Any], narrow: Dict[str, Any]) -> bool:
    """narrow의 당사자가 모두 wide에 있는가."""
    return all(any(_mentions(n, frozenset(_names(w["party"]))) for n in _names(p["party"]))
               or any(w["party"] == p["party"] for w in wide["positions"])
               for p in narrow["positions"] for w in [max(
                   wide["positions"], key=lambda q: sum(_mentions(n, frozenset(_names(q["party"]))) for n in _names(p["party"])))])


def attach_disputes(rows: List[Dict[str, Any]], disputes: Iterable[Dispute]) -> None:
    """입장을 해당 사실 줄에 붙인다. 모든 줄에 disputes 목록(없으면 빈 목록)이 생긴다."""
    for row in rows:
        row["disputes"] = []
    for dispute in disputes:
        own = [r for r in rows if r["document_id"] == dispute.document_id]
        row = _find_row(dispute, own) or (_find_row(dispute, [r for r in rows if r not in own]) if dispute.topic else None)
        if row is not None:
            row["disputes"].append({"topic": dispute.topic, "positions": [p.to_dict() for p in dispute.positions]})
    for row in rows:
        found, rest = _bracketed(row["formatted_content"], row)
        if not found:
            continue
        row["formatted_content"] = rest
        brief = {"topic": "", "positions": [p.to_dict() for p in found]}
        if not any(_covers(wide, brief) for wide in row["disputes"]):   # 같은 사람들의 입장이 더 자세히 있으면 되풀이하지 않는다
            row["disputes"].insert(0, brief)


__all__ = ["Dispute", "Position", "attach_disputes", "read_disputes"]
