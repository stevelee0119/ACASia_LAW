"""사건 문장을 '누가 무엇을 했는지' 한 줄로 줄인다(TK-266).

규칙으로 군말을 덜어 낼 뿐 새 낱말을 짓지 않는다. 부정·부인과 혐의라는 성격은 반드시 남기고,
줄일 수 없으면 원문을 그대로 쓴다. 원문은 Event.description에 따로 남는다.
"""
from __future__ import annotations

import re
from typing import Optional, Tuple

from .event_time import find_times

_LEAD_RE = re.compile(
    r"^\s*(?:(?:그럼에도(?:\s*불구하고)?|이에(?:\s*따라)?|그에\s*따라|또한|또|한편|그러나|그런데|하지만|이후|그\s*후|그\s*뒤|따라서|"
    r"그\s*결과|결과적으로|결론적으로|그리하여|이처럼|이와\s*같이|즉|아울러|특히|결국|다만|그리고|이어(?:서)?|나아가|더욱이|실제로|반면)\s*,?\s+)+")
_PAREN_RE = re.compile(r"\s*[(（][^()（）]*[)）]")
_DISPUTE_RE = re.compile(r"다투|다툼|부인|반박|반발")
_PARTICLE_AFTER_DATE_RE = re.compile(r"(?:경)?(?:에야|에는|에도|에|경|로)?(?=[\s,]|$)\s*,?\s*")
_PERIOD_WORD_RE = re.compile(r"(?:이른\s*)?(?:새벽|아침|오전|낮|오후|저녁|밤)(?:\s*늦게)?(?:에는|에|경)?(?=[\s,]|$)\s*,?\s*")
# '…하였다는 혐의로', '…하였다는 이유로': 앞 내용은 확인된 사실이 아니라 혐의·처분 사유로 적힌 것이다.
_ALLEGED_RE = re.compile(r"다는\s*(?P<kind>(?:[가-힣·]+\s+){0,2}[가-힣·]*(?:혐의|의혹|공소사실)|(?P<ground>이유|사유)(?=로|를))")
_CHARGE_RE = re.compile(r"^(공소사실|피의사실|범죄사실)[가-힣\s]{0,8}[은는]\s+[\"“‘']?")
_CHARGE_END_RE = re.compile(r"다[\"”’']?\s*는\s*것이다\s*\.?\s*$")
_FULL_DATE_RE = re.compile(r"(?:19|20)\d{2}\s*[.년]\s*\d{1,2}\s*[.월]\s*\d{1,2}\s*[.일]?(?:경)?\s*")
_NUMBERING_RE = re.compile(r"^\s*(?:\d{1,2}[.)]|[가-하][.)]|[①-⑳])\s+(?=[가-힣])")
_REVOKE_RE = re.compile(r"^(?P<act>.*(?:한|된)\s.+?)(?:을|를)\s*(?:모두\s*)?취소(?:한다|하라)$")
# 다음 날짜 앞에서 끊을 수 있는 연결 꼴과 그 명사형
_LINK_ENDINGS = ((re.compile(r"[을를]\s*거쳐$"), ""), (re.compile(r"(?<=[가-힣])(받)(?:고|아)$"), "받음"),
                 (re.compile(r"(?<=[가-힣]{2})(?:하여|하고|되어|되고)$"), ""))
_NOT_APPOSITIVE_RE = re.compile(r"(?:법|본|원|고|개|증|대리|상속|연대보증|피고|참고|관계|당사)인$")
_NOT_SUBJECT_RE = re.compile(
    r"(?:하는|되는|있는|없는|않는|받는|라는|다는|로는|에는|에서는|에게는|던지는|받은|않은|같은|많은|높은|적은|맺은|입은|얻은|"
    r"남은|들은|없이|같이|높이|많이|깊이)$")
_SUBJECT_TOKEN_RE = re.compile(r"[가-힣A-Za-z0-9○△□＊*’'\"”]+(?:은|는|이|가|측도)$")
_ADNOMINAL_RE = re.compile(r"(?:[가-힣](?:한|된|던)|(?:져|해|려)(?:간|온)|(?:열|벌어|이루어|일어|걸|알려|숨)(?:린|진|난|어난))$")
_CONNECTIVE_RE = re.compile(r"(?:하여|되어|하고|하며|으며|하자|에서|해)$")
_FINITE_PRESENT_RE = re.compile(r"다\s*[.)]*\s*$")
_KEEP_PRESENT_RE = re.compile(r"(?:있|없|예정이|않)다\s*[.)]*\s*$")
_COPULA_RE = re.compile(r"(?:내역|자료|점|것|문제|쟁점|이유|의미|사안|사건)이다\s*[.)]*\s*$")
_SELF_RE = re.compile(r"^\s*(?:본|이)\s*(?:사건\s*)?[가-힣]*(?:서면|요지서|의견서|답변서|소장|고소장|신청서|청구서)(?:은|는)(?=\s)")
_CLOSED_CLAUSE_RE = re.compile(r"(?:고|으며|으나|는데|지만|으므로)\s*,?\s*$")
_LEADING_CLOCK_RE = re.compile(r"(?:까지|부터|에는|에)?\s*,?\s*")


def _plain_style(text: str) -> str:
    """합쇼체 종결을 해라체로 맞춘다: 하였습니다 → 하였다, 합니다 → 한다."""
    text = re.sub(r"(?<=[가-힣])습니다(?![가-힣])", "다", text)
    text = re.sub(r"입니다(?![가-힣])", "이다", text)
    return re.sub(r"([가-힣])니다(?![가-힣])", lambda m: (
        chr(ord(m[1]) - 13) + "다" if (ord(m[1]) - 0xAC00) % 28 == 17 else m[0]), text)


def _has_past_tail(char: str) -> bool:
    return "가" <= char <= "힣" and (ord(char) - 0xAC00) % 28 == 20


def _clauses(text: str) -> list[Tuple[int, int]]:
    """과거 시제 뒤의 연결어미(…하였고, …하였으며, …하였으나)에서만 나눈다. 인용절은 나누지 않는다."""
    spans, start = [], 0
    for match in re.finditer(r"([가-힣])(?:고|으며|으나|는데|지만|으므로)(?=\s|,)\s*,?\s*", text):
        if _has_past_tail(match[1]) and match[1] not in "있겠" and start < match.start():
            spans.append((start, match.end()))
            start = match.end()
    spans.append((start, len(text)))
    return [s for s in spans if s[1] > s[0]]


def _with_nieun_m(stem: str) -> str:
    """'밝혔'의 어간 꼴을 명사형으로: 받 → 받음, 밝히 → 밝힘."""
    code = ord(stem[-1]) - 0xAC00
    return stem + "음" if code % 28 else stem[:-1] + chr(ord(stem[-1]) + 16)


_OBJECT_RE = re.compile(r"([가-힣])([을를])\s+(?=[가-힣]{2,}$)")


def _drop_object_particle(match: re.Match) -> str:
    """'계획을 취소' → '계획 취소'. 받침과 맞지 않으면('마을 방문') 조사가 아니다."""
    closed = (ord(match[1]) - 0xAC00) % 28 != 0
    return f"{match[1]} " if closed == (match[2] == "을") else match[0]


def _noun_ending(text: str) -> str:
    """종결어미를 명사형으로 바꾼다. 부정·불능은 그대로 드러난다."""
    body = re.sub(r"(?:다|고|으며|으나|는데|지만|으므로)?\s*,?\s*[.。]?\s*$", "", text.rstrip(" ,.。"))
    if not body:
        return text
    if (revoked := _REVOKE_RE.match(text.rstrip(" .。"))):        # 청구취지: '피고가 한 ○○처분을 취소한다'
        return revoked["act"]
    for present, noun in (("한다", "함"), ("된다", "됨"), ("이다", "임")):
        if text.rstrip(" .。").endswith(present):
            return text.rstrip(" .。")[:-2] + noun
    body = re.sub(r"(?:하게|하기에)\s*(?:되었|이르렀)$", "하였", body)
    simple = re.match(r"^(?P<head>.*[가-힣]{2})(?:하였|했|되었|됐|시켰)$", body)
    if simple and not re.search(r"(?:도|만|못|아니|당|게|[을를])$", simple["head"]):
        return _OBJECT_RE.sub(_drop_object_particle, simple["head"])
    last = body[-1]
    if _has_past_tail(last) and last != "있":
        before = body[:-1]
        code = ord(last) - 0xAC00
        initial, medial = code // 588, (code % 588) // 28
        if initial == 11 and medial in (0, 4) and before:                     # 받았·들었·되었
            return _with_nieun_m(before)
        if last == "였":
            return body[:-2] + "함" if body.endswith("하였") else before + "임"
        if last == "했":
            return before + "함"
        medial = {6: 20, 9: 8, 14: 13, 10: 11}.get(medial, medial)            # 혔→히, 왔→오, 뒀→두, 됐→되
        return before + chr(0xAC00 + initial * 588 + medial * 28 + 16)
    if last in "있없않":
        return body + "음"
    return text.rstrip(" .。")


def _until_next_date(action: str) -> str:
    """뒤에 다른 날짜의 일이 이어지면 그 앞까지만 쓴다('의결을 거쳐 4. 28. 처분' → '의결')."""
    following = _FULL_DATE_RE.search(action)
    if not following:
        return action
    head = action[:following.start()].rstrip(" ,")
    for pattern, noun in _LINK_ENDINGS:
        if pattern.search(head):
            return pattern.sub(noun, head)
    return action


def _marks_subject(word: str) -> bool:
    """조사 은·는·이·가가 붙은 낱말인가. 받침과 맞지 않으면 이름의 끝 글자다('김재은 과장')."""
    if not _SUBJECT_TOKEN_RE.fullmatch(word) or _NOT_SUBJECT_RE.search(word) or len(word) < 2:
        return False
    before, particle = word[-2], word[-1]
    if not "가" <= before <= "힣" or particle == "도":
        return True
    return ((ord(before) - 0xAC00) % 28 != 0) == (particle in "은이")


def leading_subject(text: str) -> str:
    """절 첫머리의 주어 구. 꾸미는 말('…를 받은')은 주어로 보지 않는다."""
    end = 0
    for index, token in enumerate(re.finditer(r"\S+", text)):
        word = token.group(0)
        if index > 9:
            return ""
        end = token.end()
        if _marks_subject(word.rstrip(",")):
            return text[:end]
        if word.endswith((",", ";")):
            return ""
    return ""


def _strip_lead(text: str) -> str:
    return _LEAD_RE.sub("", text + " ").strip() if _LEAD_RE.match(text + " ") else text.strip()


def _split_at_moment(text: str, raw_date: str, clock: Optional[Tuple[int, int]]) -> Optional[Tuple[str, str, str]]:
    """이 줄의 날짜·시각을 덜어 내고 (앞부분, 뒷부분, 남겨야 할 범위 표지 '이날부터')를 돌려준다."""
    spans = []
    marker = ""
    start = text.find(raw_date) if raw_date else -1
    if start >= 0:
        end = start + len(raw_date)
        # '3. 5.자 공문', '3월 5일 밤을 기점으로'처럼 날짜가 문장의 성분이면 덜어 내지 않는다.
        if re.match(r"\s*\.?\s*(?:자|의|에\s*(?:대한|관한|의한|따른)|(?:새벽|아침|오전|낮|오후|저녁|밤)[을의])\s", text[end:]):
            return None
        end = re.compile(r"[.\s]*(?:\([월화수목금토일]\))?").match(text, end).end()
        limit = re.compile(r"(?:경)?(부터|까지)(?:는|도)?\s*,?\s*|(로)\s+(?=[가-힣]*(?:지정|예정|연기|변경))").match(text, end)
        if limit:
            marker, end = f"이날{limit[1] or limit[2]}", limit.end()
        else:
            end = _PARTICLE_AFTER_DATE_RE.match(text, end).end() if _PARTICLE_AFTER_DATE_RE.match(text, end) else end
            period = _PERIOD_WORD_RE.match(text, end)
            end = period.end() if period else end
        spans.append((start, end))
    if clock:
        begin, end = clock
        end = _LEADING_CLOCK_RE.match(text, end).end()
        if spans and not text[spans[0][1]:begin].strip(" ,"):
            spans[0] = (spans[0][0], end)
        else:
            spans.append((begin, end))
    if not spans:
        return None
    before = text[:spans[0][0]] + (text[spans[0][1]:spans[1][0]] if len(spans) > 1 else "")
    if len(spans) > 1 and spans[1][0] < spans[0][0]:
        before = text[:spans[0][0]]
    return before, text[spans[-1][1]:], marker


def _modifies_noun(after: str) -> bool:
    """날짜 뒤 첫 서술어가 명사를 꾸미는 꼴인가('3월 5일 발생한 화재는 …')."""
    tokens = re.findall(r"[가-힣0-9]+", after)[:12]
    for token, following in zip(tokens, tokens[1:] + [""]):
        if token.endswith(("해", "어", "아")) and following in ("간", "온", "준", "둔"):    # '회수해 간 기록'
            return True
        if _marks_subject(token):
            return False
        if _CONNECTIVE_RE.search(token) and not token.endswith("에서"):
            return False
        if _ADNOMINAL_RE.search(token):
            return True
        if _has_past_tail(token[-2:-1] or " "):
            return False
    return False


def states_no_fact(sentence: str, date_end: int) -> bool:
    """서면 자신을 소개하거나, 날짜를 꾸밈말로만 쓰고 현재형 평가로 끝나는 문장인가."""
    after = _plain_style(sentence[date_end:])
    sentence = sentence[:date_end] + after
    if _SELF_RE.match(sentence):
        return True
    if not _FINITE_PRESENT_RE.search(sentence):
        return False
    tail = re.sub(r"다\s*[.)]*\s*$", "", sentence)
    if _has_past_tail(tail[-1:] or " ") or _KEEP_PRESENT_RE.search(sentence) or len(_clauses(sentence)) > 1:
        return False
    return _modifies_noun(after) and (
        bool(_COPULA_RE.search(sentence)) or not leading_subject(_strip_lead(sentence[:date_end])))


def _charged_act(text: str) -> Tuple[str, str]:
    """'공소사실의 요지는 "피고인이 …하였다"는 것이다' → (피고인이 …하였다, 공소사실)."""
    charge = _CHARGE_RE.match(text)
    if charge and _CHARGE_END_RE.search(text):
        return _CHARGE_END_RE.sub("다", text[charge.end():]), charge[1]
    return text, ""


# 문장이 끝났거나 이어지는 절로 끊겼는가. 줄바꿈·쪽 넘김에 잘린 문장은 줄이면 뜻이 달라진다.
_FINISHED_RE = re.compile(r"(?:[다고며나지음함됨임것중]|는데)[\"”’'\s.,)]*$")


def _parenthetical_label(removed: str, raw_date: str) -> str:
    """괄호 속 날짜의 이름: '(대금: 1억 원, 납기일: 2024. 12. 31.)' → 납기일."""
    before = removed.partition(raw_date)[0] if raw_date and raw_date in removed else ""
    label = re.search(r"([가-힣]{1,10}(?:일|일자|기한|시기|만료))\s*[:：]?\s*$", before)
    return label[1] if label else ""


def summarize_fact(sentence: str, raw_date: str = "", time_label: str = "") -> str:
    """한 문장을 핵심 사실로 줄인다. 줄인 결과가 너무 짧으면 원문을 돌려준다."""
    original = " ".join(sentence.split()).strip()
    text = _NUMBERING_RE.sub("", _plain_style(original))
    if re.fullmatch(r"[(（].*[)）]\.?", text):
        text = text.strip("(（)）. ")
    removed = "".join(_PAREN_RE.findall(text))
    text, label = _charged_act(_strip_lead(_PAREN_RE.sub("", text)))
    if raw_date and raw_date not in text and (name := _parenthetical_label(removed, raw_date)):
        return f"{name} — {text.rstrip(' .')}"
    clock = next(((t.start, t.end) for t in find_times(text) if t.label == time_label), None) if time_label else None
    moment = _split_at_moment(text, raw_date, clock)
    before, after, marker = moment or ("", text, "")

    earlier = [before[a:b] for a, b in _clauses(before)] if before else []
    near = _strip_lead(earlier[-1]) if earlier and not _CLOSED_CLAUSE_RE.search(earlier[-1]) else ""
    subject = leading_subject(near)
    rest = near[len(subject):].strip()
    alleged = _ALLEGED_RE.search(after)
    nested = bool(_FULL_DATE_RE.search(rest) and leading_subject(_FULL_DATE_RE.sub("", rest).strip())
                  and not _ALLEGED_RE.search(rest))         # '…하였다는 이유로'까지 닫혔으면 바깥 주어의 일이다
    if not alleged and before.strip() and (nested or not _FINISHED_RE.search(after)):
        return original.rstrip(".")             # 누가 한 일인지 단정할 수 없으면 줄이지 않는다
    if alleged:
        inner = leading_subject(_FULL_DATE_RE.sub("", rest).strip())
        if inner or not leading_subject(after[:alleged.start()]):          # 날짜가 혐의·사유로 적힌 행위의 날이다
            subject, rest = (inner, "") if inner else (subject, rest)
            after = after[:alleged.start()] + "다"
            label = "사유로 기재" if alleged["ground"] else alleged["kind"]
        else:                                                       # 날짜는 바깥 행위(처분·기소)의 날이다
            after = re.sub(r"^\S*(?:로|를)?\s*", "", after[alleged.end():])
    elif moment and not subject.endswith(("은", "는")) and _modifies_noun(after):
        topic = next((m for m in re.finditer(r"\S+", after) if m.group(0).endswith(("은", "는"))
                      and _marks_subject(m.group(0))), None)
        if topic:                               # '3월 5일 발생한 화재 사고는 …': 날짜가 꾸미는 사건 자체
            result = f"{subject} {after[:topic.end() - 1].strip()}".strip()
            return result if len(re.findall(r"[가-힣]", result)) >= 6 else original

    action = after[slice(*_clauses(after)[0])] if after else ""
    action = _until_next_date(action.strip()) if moment else action
    if len(rest) > 30 or "," in rest or _FULL_DATE_RE.search(rest) or (
            re.search(r"[가-힣]인$", rest) and not _NOT_APPOSITIVE_RE.search(rest)):      # '다음 날인'
        rest = ""
    if not subject and not leading_subject(action) and earlier:
        subject = leading_subject(_strip_lead(earlier[0]))
    parts = [subject.replace(",", ""), marker, rest, _noun_ending(action.strip())]
    result = " ".join(" ".join(p for p in parts if p).split())
    if len(re.findall(r"[가-힣]", result)) < 6:
        return original.rstrip(".")
    if label:
        result += f" ({label})"
    if _DISPUTE_RE.search(removed):
        result += " (다툼 있음)"
    return result


def noun_style(sentence: str) -> str:
    """한 문장의 끝만 명사형으로 바꾼다. 당사자의 말이므로 시제를 남긴다: '승낙을 받았다' → '승낙을 받았음'."""
    text = _plain_style(" ".join(sentence.split())).rstrip(" .。")
    return f"{text[:-1]}음" if text.endswith("다") and _has_past_tail(text[-2:-1]) else _noun_ending(text)


def summarize_cell(text: str, time_label: str = "") -> str:
    """표의 칸은 이미 요약이므로 일시 칸에 옮긴 첫머리 시각만 덜어 낸다."""
    clock = next((t for t in find_times(text) if t.label == time_label), None) if time_label else None
    if clock and not text[:clock.start].strip():
        rest = text[_LEADING_CLOCK_RE.match(text, clock.end).end():]
        if re.match(r"\s*[~∼–-]", rest):           # '12시 50분~오후'는 범위라서 그대로 둔다
            return text
        return rest if len(re.findall(r"[가-힣]", rest)) >= 4 else text
    if time_label and text.startswith(time_label):
        rest = text[len(time_label):].strip()
        return rest if len(re.findall(r"[가-힣]", rest)) >= 4 else text
    return text


def is_plain_past_statement(sentence: str, date_end: int) -> bool:
    """날짜에 일어난 일을 과거형으로 곧바로 적은 문장인가(예정·판단·견해를 적은 문장은 아니다)."""
    sentence = sentence[:date_end] + _plain_style(sentence[date_end:])
    tail = re.sub(r"다\s*[.)]*\s*$", "", sentence)
    return tail != sentence and _has_past_tail(tail[-1:]) and not _modifies_noun(sentence[date_end:])


__all__ = ["leading_subject", "is_plain_past_statement", "noun_style", "states_no_fact", "summarize_cell", "summarize_fact"]
