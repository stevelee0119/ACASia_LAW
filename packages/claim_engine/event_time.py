"""문장·표 칸의 시각 표기를 읽어 Time Table의 표시 문구와 정렬 기준으로 바꾼다(TK-266).

- 원문이 적은 만큼만 말한다. '경'·'부터'·'낮'을 지우거나 정확한 시각으로 바꾸지 않는다.
- '낮'·'저녁' 같은 시간대는 같은 날 안의 순서를 정하는 데만 대표 분(分)을 쓴다.
- 오전·오후가 없는 1~6시는 추정하지 않고 '오전·오후 미기재'로 남긴다.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
import re
from typing import List, Optional

MINUTE, HOUR, PERIOD, AMBIGUOUS = "MINUTE", "HOUR", "PERIOD", "AMBIGUOUS"

_HALF = r"오전|오후|새벽|아침|낮|저녁|밤|심야"
_CLOCK_RE = re.compile(
    rf"(?<![가-힣\d])(?:(?P<half>{_HALF})\s*)?(?<![\d.:])(?P<h>\d{{1,2}})\s*시"
    r"(?:\s*(?P<m>\d{1,2})\s*분|\s*(?P<half_hour>반)(?![가-힣])|(?=\s*(?:경|쯤|께|무렵|부터|까지|정각|에)|[\s,.)~∼/–-]|$))"
    r"(?:\s*(?P<about>경|쯤|께|무렵))?(?P<bound>부터|까지)?")
_COLON_RE = re.compile(
    r"(?<![\d:제])(?P<h>\d{1,2}):(?P<m>\d{2})(?::\d{2})?(?![\d:])"
    r"(?:\s*(?P<about>경|쯤|께|무렵))?(?P<bound>부터|까지)?")
_NAMED_RE = re.compile(r"(?<![가-힣])(?P<name>정오|자정)(?=경|쯤|께|무렵|부터|까지|에|[\s,.)~]|$)"
                       r"(?P<about>경|쯤|께|무렵)?(?P<bound>부터|까지)?")
_NAMED = {"정오": 720, "자정": 1440}
# 시간대 → 같은 날 안에서 놓일 자리(분). 정확한 시각이 아니다.
_PERIODS = [
    (r"오후\s*늦게|늦은\s*오후", 1020), (r"밤\s*늦게|늦은\s*밤|심야", 1380),
    (r"(?:이른\s*)?새벽", 180), (r"(?:이른\s*)?아침", 420), (r"오전", 540),
    (r"점심|낮", 720), (r"오후", 840), (r"저녁", 1110), (r"밤", 1260),
]
_PERIOD_RE = re.compile("|".join(f"(?P<p{i}>{p})" for i, (p, _) in enumerate(_PERIODS)))
_PERIOD_TAIL_RE = re.compile(r"(?:\s*중)?(?:에는|에|경|무렵|쯤)?(?![가-힣])")
_LIST_JOIN_RE = re.compile(r"\s*(?:과|와|및|,|/|·)\s*")
_RANGE_JOIN_RE = re.compile(r"\s*[~∼–-]\s*")


@dataclass(frozen=True)
class TimeMention:
    start: int
    end: int
    label: str
    minutes: Optional[int]
    precision: str
    bare_colon: bool = False     # '09:53'처럼 시각 표지 없이 숫자만 있는 꼴. 날짜 곁에서만 시각으로 본다.


def _to_24h(half: Optional[str], hour: int) -> Optional[int]:
    if hour > 24:
        return None
    if half and hour > 12:          # '오후 15시'처럼 겹쳐 적은 꼴
        return hour
    if half in ("오전", "새벽", "아침"):
        return 0 if hour == 12 else hour
    if half in ("오후", "저녁"):
        return 12 if hour == 12 else hour + 12
    if half == "낮":
        return hour + 12 if hour <= 5 else hour
    if half in ("밤", "심야"):
        return hour if hour <= 4 else hour + 12
    return hour


def _suffix(match: re.Match) -> str:
    return ("경" if match["about"] else "") + (match["bound"] or "")


def _clock_mentions(text: str) -> List[TimeMention]:
    out: List[TimeMention] = []
    previous: Optional[TimeMention] = None
    for match in _CLOCK_RE.finditer(text):
        minute = int(match["m"]) if match["m"] else (30 if match["half_hour"] else 0)
        raw_hour = int(match["h"])
        hour = _to_24h(match["half"], raw_hour)
        if hour is None or minute > 59:
            continue
        if not match["half"] and raw_hour <= 12 and previous is not None and previous.minutes is not None:
            # '오후 3시 …, 5시'처럼 앞 시각의 오전·오후를 이어 쓰는 꼴
            if previous.minutes >= 720 and raw_hour < 12 and (raw_hour + 12) * 60 + minute >= previous.minutes:
                hour = raw_hour + 12
        elif not match["half"] and 1 <= raw_hour <= 6:
            shown = f"{raw_hour}시" + (f" {minute}분" if minute else "") + _suffix(match)
            out.append(TimeMention(match.start(), match.end(), f"{shown}(오전·오후 미기재)", None, AMBIGUOUS))
            continue
        precision = MINUTE if match["m"] or match["half_hour"] else HOUR
        previous = TimeMention(match.start(), match.end(), f"{hour:02d}:{minute:02d}{_suffix(match)}",
                               hour * 60 + minute, precision)
        out.append(previous)
    return out


def find_times(text: str) -> List[TimeMention]:
    """시각 표기를 나온 순서대로 돌려준다. 이어 적은 시각(A와 B, A~B)은 하나로 묶는다."""
    found = _clock_mentions(text)
    for match in _COLON_RE.finditer(text):
        hour, minute = int(match["h"]), int(match["m"])
        if hour <= 24 and minute <= 59:
            found.append(TimeMention(match.start(), match.end(), f"{hour:02d}:{minute:02d}{_suffix(match)}",
                                     hour * 60 + minute, MINUTE,
                                     bare_colon=not (match["about"] or match["bound"])))
    for match in _NAMED_RE.finditer(text):
        found.append(TimeMention(match.start(), match.end(), match["name"] + _suffix(match),
                                 _NAMED[match["name"]], MINUTE))
    found.sort(key=lambda t: t.start)
    joined: List[TimeMention] = []
    for item in found:
        if joined and joined[-1].end <= item.start:
            last, between = joined[-1], text[joined[-1].end:item.start]
            is_range = bool(_RANGE_JOIN_RE.fullmatch(between)) or (last.label.endswith("부터") and not between.strip())
            if is_range or _LIST_JOIN_RE.fullmatch(between):
                left, right = (last.label.removesuffix("부터"), item.label.removesuffix("까지")) if is_range \
                    else (last.label, item.label)
                joined[-1] = replace(last, end=item.end, label=left + ("~" if is_range else " / ") + right,
                                     bare_colon=last.bare_colon and item.bare_colon)
                continue
        joined.append(item)
    return joined


def period_at(text: str, position: int) -> Optional[TimeMention]:
    """position에서 바로 시작하는 시간대 표현('낮', '오후 늦게')."""
    match = _PERIOD_RE.match(text, position)
    if not match:
        return None
    tail = _PERIOD_TAIL_RE.match(text, match.end())
    if not tail:
        return None
    index = int(match.lastgroup[1:])
    return TimeMention(match.start(), match.end(), " ".join(match.group(0).split()), _PERIODS[index][1], PERIOD)
