"""한 서면이 같은 날의 같은 행위를 시각의 자세함만 달리해 거듭 적은 줄을 하나로 모은다(TK-266).

'오전 10시 30분경부터 기록을 제출', '오전 기록 제출', '(시각 없이) 기록을 제출'은 한 사실이다.
행위가 같고 주체·대상·상대방·장소·수량·긍정부정 가운데 어긋나는 것이 없을 때만 모은다.
어느 줄에 속하는지 정할 수 없으면 모으지 않는다. 모인 서술은 지우지 않고 대표 줄의 원문으로 남긴다.
"""
from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any, Dict, FrozenSet, List, Optional, Set, Tuple

from .event_time import AMBIGUOUS, PERIOD
from .fact_summary import leading_subject

# 시간대 표현이 가리킬 수 있는 범위(분). 쓰는 사람마다 달라 넉넉히 잡는다.
_PERIOD_RANGES = (("새벽", 0, 420), ("아침", 300, 660), ("오전", 0, 720), ("점심", 660, 900), ("낮", 540, 1080),
                  ("오후", 720, 1440), ("저녁", 1020, 1440), ("밤", 1080, 1440), ("심야", 1260, 1440))

_PAREN_RE = re.compile(r"\s*[(（][^()（）]*[)）]")
_HEADER_RE = re.compile(r"^(.{1,60}?)\s+—\s+")
_TOKEN_RE = re.compile(r"[가-힣A-Za-z0-9]+")
_AGAIN_RE = re.compile(r"(?<![가-힣])(?:다시|재차|또|또다시|추가|추가로|거듭|두\s*번째|[2-9]차)(?![가-힣])")
_NEGATIVE_RE = re.compile(r"않|못|없|부인|거부|거절|불응")
_QUANTITY_RE = re.compile(r"(\d[\d,.]*)\s*(억|만|천|원|명|건|회|차|개월|개|대|통|부|호|%|퍼센트|년)")
# 행위 이름 뒤의 끝말: '제출하지 않음', '제출함', '송달받음'
_ENDING_RE = re.compile(r"(?<=[가-힣]{2})(?:(?:하지|되지)\s*(?:않음|못함)|함|됨|받음)$")
# 사물을 꾸미는 행위: '창고에서 가져간 기록', '발생한 사고', '회수해 간 기록'
_MODIFIER_RE = re.compile(r"([가-힣]{2,}?)(?:하였던|했던|되었던|됐던|한|된|해|간|온)(?=\s)")
_JOINED_RE = re.compile(r"([가-힣]{2,}?)(?:을|를)?\s+및\s")
_CLAUSE_END_RE = re.compile(r"(?:하고|하며|되고|되며|받고|않고|하여|되어|받아|않아|,)$")
_OBLIQUE_RE = re.compile(r"(?:에게|에서|에|으로|로|과|와|및|의|보다|부터|까지|히|게)$")
_PARTICLE_RE = re.compile(r"(?:으로부터|로부터|에게서|에게|에서|에는|에도|에|으로|로|은|는|이|가|을|를|의|와|과|도)$")
_RECIPIENT_RE = re.compile(r"(?:([가-힣A-Za-z0-9]+)\s+)?([가-힣A-Za-z0-9]{2,})에게(?:서|는)?(?=\s|$)")
_PLACE_RE = re.compile(r"([가-힣A-Za-z0-9]{2,})에서(?:는)?(?=\s|$)")
_FILLER = frozenset("사실 경우 당시 관련 대한 위한 통한 이날 실제 직접 일체 전량 전부 모두 함께 즉시 다시 재차 추가".split())


def _stem(word: str) -> str:
    return _PARTICLE_RE.sub("", word) if len(word) > 2 else word


def text_words(text: str) -> FrozenSet[str]:
    return frozenset(_stem(w) for w in _TOKEN_RE.findall(text)) - _FILLER


def words_overlap(first: str, second: str) -> bool:
    """'사건'과 '사건기록'처럼 한쪽이 다른 쪽을 품는가. 한 글자는 같아야 한다('갑'과 '갑을상사'는 다르다)."""
    if min(len(first), len(second)) < 2:
        return first == second
    return first in second or second in first


def _share(first: FrozenSet[str], second: FrozenSet[str]) -> bool:
    return any(words_overlap(a, b) for a in first for b in second)


def _same_party(first: FrozenSet[str], second: FrozenSet[str]) -> bool:
    """같은 사람·기관을 적은 것일 수 있는가. 서로에게 없는 이름이 양쪽에 남으면 다른 주체다."""
    if not first or not second:
        return True
    for a in first:
        for b in second:
            short, name = sorted((a, b), key=len)
            if len(short) == 1 and len(name) == 3 and name[0] == short:      # '박 대령'과 '박○○ 수사단장'
                return True
    rest_first = [a for a in first if not any(words_overlap(a, b) for b in second)]
    rest_second = [b for b in second if not any(words_overlap(a, b) for a in first)]
    return not (rest_first and rest_second)


@dataclass(frozen=True)
class Act:
    """요약 한 줄에서 읽은 행위의 뼈대. 적지 않은 항목은 비워 두며, 비었으면 어긋난다고 보지 않는다."""

    verbs: FrozenSet[str]
    header: FrozenSet[str]          # 연표 행의 '장소·주체' 칸. 주체인지 장소인지 정해지지 않는다.
    subject: FrozenSet[str]
    objects: FrozenSet[str]
    recipient: FrozenSet[str]
    places: FrozenSet[str]
    quantities: Tuple[Tuple[str, str], ...]
    words: FrozenSet[str]
    negative: bool
    again: bool


def read_act(summary: str, original: str = "") -> Act:
    text = _PAREN_RE.sub("", summary).strip(" .")
    header = _HEADER_RE.match(text)
    text = text[header.end():] if header else text
    subject = leading_subject(text)
    body = text[len(subject):].strip()
    core = _ENDING_RE.sub("", body)
    words = [w.strip("‘’“”'\".") for w in core.split()]
    verbs: Set[str] = set()
    objects: List[str] = []
    if words:
        last = _stem(words[-1])
        modifiers = {m[1] for m in _MODIFIER_RE.finditer(core)}
        # '가져간 기록'처럼 줄이 사물로 끝나면 꾸미는 말이 행위이고 끝말은 대상이다.
        is_thing = (core == body and modifiers and last in original
                    and not re.search(re.escape(last) + r"(?:을|를)?\s*(?:하|되|됐|했|받|시)", original))
        # 서술어로 쓰인 말이라야 행위다. 본문이 명사로만 적은 줄은 무엇을 했는지 알 수 없어 모으지 않는다.
        is_act = bool(header) or last.endswith("다") or last not in original or re.search(
            re.escape(last) + r"(?:을|를|이|가)?\s*(?:하|한|했|되|된|됐|받|시)", original)
        verbs = set(modifiers) if is_thing else {last} if is_act else set()
        verbs |= {m[1] for m in _JOINED_RE.finditer(core)}
        for word in reversed(words if is_thing else words[:-1]):
            stem = _stem(word)
            if _CLAUSE_END_RE.search(word) or len(objects) == 3:
                break
            if not _OBLIQUE_RE.search(word) and len(stem) >= 2 and stem not in _FILLER:
                objects.append(stem)
    recipient = _RECIPIENT_RE.search(body)
    return Act(
        verbs=frozenset(verbs), header=text_words(header[1]) if header else frozenset(), subject=text_words(subject),
        objects=frozenset(objects), places=frozenset(_PLACE_RE.findall(body)),
        recipient=frozenset(filter(None, recipient.groups())) if recipient else frozenset(),
        quantities=tuple((n.replace(",", ""), u) for n, u in _QUANTITY_RE.findall(body)), words=text_words(body),
        negative=bool(_NEGATIVE_RE.search(" ".join(body.split()[-2:]))), again=bool(_AGAIN_RE.search(body)))


def _same_verbs(member: Act, hub: Act) -> bool:
    """member의 행위가 모두 hub에 있는가. 다른 행위가 더 적혀 있으면 그 사실이 묻히므로 모으지 않는다."""
    return bool(member.verbs) and all(
        any(v == h or (len(v) >= 2 and h.startswith(v) and len(h) - len(v) == 1) for h in hub.verbs)
        for v in member.verbs)


def _header_fits(act: Act, other: Act) -> bool:
    if not act.header or not (other.subject or other.header):
        return True
    return _same_party(act.header, other.subject | other.header) or _share(act.words, other.subject)


def same_act(member: Act, hub: Act) -> bool:
    if not _same_verbs(member, hub) or member.negative != hub.negative or member.again != hub.again:
        return False
    if not (_same_party(member.subject, hub.subject) and _header_fits(member, hub) and _header_fits(hub, member)
            and _same_party(member.recipient, hub.recipient)):
        return False
    if member.places and hub.places and not _share(member.places, hub.places):
        return False
    for unit in {u for _, u in member.quantities} & {u for _, u in hub.quantities}:
        if not {n for n, u in member.quantities if u == unit} & {n for n, u in hub.quantities if u == unit}:
            return False
    if member.objects and hub.objects:
        return _share(member.objects, hub.objects)
    return bool(member.subject and hub.subject)         # '갑 과장은 사임'처럼 대상이 없는 행위


# 추출 단계에서 이미 다르다고 읽은 항목. 어느 한쪽이 비었으면 다르다고 보지 않는다.
_IDENTITY_FIELDS = ("event_identity", "transaction_id", "action", "speaker_id", "target_id", "amount")


def _structure_fits(member: Dict[str, Any], hub: Dict[str, Any]) -> bool:
    if any(member[f] and hub[f] and member[f] != hub[f] for f in _IDENTITY_FIELDS):
        return False
    if member["summary"] and hub["summary"]:
        # 긍정부정 표시는 문장 전체의 것이라 다른 절의 '…하지 않는다'까지 담는다. 요약한 행위 절의 긍정부정으로 가린다.
        return True
    return (member["negated"], member["stance"]) == (hub["negated"], hub["stance"])


def _is_located(row: Dict[str, Any]) -> bool:
    return bool(row["document_id"]) and (row["span"] is not None or bool(row["block_id"] and row["page"] is not None))


def _rank(row: Dict[str, Any]) -> int:
    """시각의 자세함. 0 시각, 1 시간대, 2 적지 않음."""
    return 2 if not row["time_text"] else 1 if row["time_precision"] == PERIOD else 0


def _time_fits(member: Dict[str, Any], hub: Dict[str, Any]) -> bool:
    if AMBIGUOUS in (member["time_precision"], hub["time_precision"]):
        return False
    rank = _rank(member)
    if rank == 2:
        return True
    if rank == 0:
        return False                                    # 시각을 밝힌 두 줄은 같은 시각일 때만 앞 단계에서 모은다
    if _rank(hub) == 1:
        return member["time_text"] == hub["time_text"]
    span = next(((a, b) for name, a, b in _PERIOD_RANGES if name in member["time_text"]), None)
    return bool(span) and span[0] <= hub["time_minutes"] <= span[1]


def find_repeats(rows: List[Dict[str, Any]]) -> List[Tuple[int, int]]:
    """(합칠 줄, 대표 줄) 번호 쌍. 대표 줄은 다시 다른 줄에 합치지 않는다."""
    days: Dict[Tuple[Any, ...], List[int]] = {}
    for index, row in enumerate(rows):
        if _is_located(row) and not row["conditional"] and not row["alternative"]:
            key = (row["document_id"], row["source_document_sha256"], row["date"], row["date_precision"], row["date_end"])
            days.setdefault(key, []).append(index)
    pairs: List[Tuple[int, int]] = []
    for indexes in days.values():
        if len(indexes) < 2:
            continue
        acts = {i: read_act(rows[i]["formatted_content"], rows[i]["description"]) for i in indexes}
        indexes.sort(key=lambda i: (_rank(rows[i]), rows[i]["source_kind"] != "TABLE", -len(acts[i].words), i))
        hubs: List[int] = []
        for i in indexes:
            fits = [h for h in hubs if _time_fits(rows[i], rows[h])
                    and _structure_fits(rows[i], rows[h]) and same_act(acts[i], acts[h])]
            hub: Optional[int] = None
            if fits:
                best = min(_rank(rows[h]) for h in fits)
                closest = [h for h in fits if _rank(rows[h]) == best]
                hub = closest[0] if len(closest) == 1 else None     # 두 시각 중 어느 쪽인지 모르면 그대로 둔다
            if hub is None:
                hubs.append(i)
            else:
                pairs.append((i, hub))
    return pairs


__all__ = ["Act", "find_repeats", "read_act", "same_act", "text_words", "words_overlap"]
