"""본문이 호증을 들며 적은 값과 그 호증 원문의 값을 대조한다(TK-280).

"12,500,000원을 송금하였다(갑 제1호증)"라고 적었는데 갑 제1호증 이체확인증의 이체금액이 11,500,000원이면 어느 쪽이
맞는지 원본으로 확인해야 한다. 증거목록의 금액은 evidence_consistency가, 이 모듈은 본문 문장이 든 값을 본다.

틀린 지적을 막는 원칙
  - 문장이 호증 하나만 들고, 같은 종류의 값도 하나만 적었을 때 본다.
  - 항목 이름·쓰임·둘레 낱말이 맞는 값끼리만 비교한다(이체금액과 이체금액, 계약일과 계약일). 쓰임이 서로 다르면 뺀다.
  - 가장 잘 맞는 원문 값이 하나로 정해지지 않거나, 본문의 값이 원문 어딘가에 있으면 지적하지 않는다.
  - 옮겨 적다 생기는 꼴(숫자 자리 뒤바뀜, 한 자리 오기, 날짜의 연·월·일 하나)일 때만 지적한다. 전혀 다른 값은 일부 지급·
    계산한 값·다른 항목일 수 있고 규칙으로는 가를 수 없다(독립 작성 사례에서 맞는 지적 5건에 틀린 지적 6건).
  - 증거 원문은 같은 파일의 호증 제목 아래 구획, 입증방법란에 내용까지 적은 줄, 호증 번호를 단 별도 파일에서 읽는다.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from packages.common.enums import EvidenceGrade, FindingType, Severity, VerificationStatus
from packages.common.schemas import Block, Evidence, Finding, NormalizedDocument
from packages.document_engine.reading_text import build_reading_text, sentence_bounds

from .calculation import parse_amounts
from packages.document_facts.exhibits import parse_exhibits
from .korean_amount import parse_korean_amount

ENGINE_NAME = "claim_engine.exhibit_values"
Key = Tuple[str, int, Tuple[int, ...]]

# 값의 쓰임. 앞 낱말이 더 좁은 뜻이면 먼저 둔다(계약금은 계약 대금이 아니다).
AMOUNT_ROLES: Tuple[Tuple[str, "re.Pattern[str]"], ...] = tuple((name, re.compile(rx)) for name, rx in (
    ("잔액", r"잔액|잔고"), ("수수료", r"수수료"), ("세액", r"부가(?:가치)?세|세액|소득세"), ("이자", r"이자|지연손해금"),
    ("한도", r"한도"), ("위약금", r"위약금|위약벌|손해배상액"), ("계약금", r"계약금(?!액)|착수금"), ("중도금", r"중도금"),
    ("잔금", r"잔금"), ("보증금", r"보증금"), ("차임", r"차임|월세|임료|임차료"),
    ("대여금", r"대여|차용|빌[려린렸]|원금"), ("치료비", r"치료비|진료비|입원비|수술비|약제비|병원비|의료비"),
    ("수리비", r"수리비|보수비|공사\s*견적"), ("임금", r"임금|기본급|급여|월급|퇴직금|수당"),
    ("대금", r"대금|계약금액|공사비|매매가|도급금액"),
    ("지급", r"이체|송금|입금|지급|납부|결제|변제|영수|보낸|보냈|출금|지출"),
))
DATE_ROLES: Tuple[Tuple[str, "re.Pattern[str]"], ...] = tuple((name, re.compile(rx)) for name, rx in (
    ("발급", r"발급|발행|출력|조회|인쇄"), ("입사", r"입사|채용|재직\s*기간|근무\s*기간|임용|근로\s*개시|근무\s*(?:개시|시작)"), ("변제기", r"변제기|지급\s*기일|상환일|납부\s*기한|지급\s*기한"),
    ("해지", r"해지|해제|취소"), ("종료", r"준공|완공|만료|종료"),
    ("착수", r"착공|시작|개시"), ("체결", r"체결|매수|매도|계약일|계약\s*일자|계약을\s*맺|약정일|합의일"),
    ("이체", r"이체|송금|입금|지급|납부|결제|변제|보낸\s*날"), ("인도", r"인도|인수|납품|입고|출고"),
    ("발송", r"발송|발신|통보|통지"), ("도달", r"도달|송달|수령|배달"),
    ("사고", r"사고|추돌|충돌|충격|넘어[져졌]|일어[나났]|다[쳐쳤]|발생\s*일"), ("전입", r"전입"), ("진단", r"진단(?!서)"), ("퇴원", r"퇴원"), ("검수", r"검수"), ("진료", r"진료|내원|입원|수술|치료|초진|[가-힣]{2}술을"),
    ("위반", r"위반\s*(?:일|행위)|적발"), ("처분", r"처분|징계|해고|시행\s*일"), ("접수", r"접수|제출|고소|고발|등기를\s*(?:마[쳤치]|경료)"), ("퇴사", r"퇴사|퇴직|사직"),
))
# 값 옆에 쓰임을 적지 않은 원문은 자료 이름으로 쓰임을 정한다
TITLE_ROLES = {
    "amount": (("지급", r"이체|송금|입금|영수증|거래\s*내역"), ("치료비", r"진료비|치료비|약제비"), ("대여금", r"차용|대여"),
               ("수리비", r"수리비|정비|견적"), ("임금", r"급여|임금"), ("잔액", r"잔액|잔고")),
    "date": (("이체", r"이체|송금|입금"), ("체결", r"계약서|합의서|약정서|차용증"), ("인도", r"인수증|인도|납품"),
             ("발송", r"내용증명|통지서|통보서"), ("사고", r"사고"), ("전입", r"주민등록"), ("처분", r"처분")),
}
NATIVE_NUMBERS = {"한": 1, "두": 2, "세": 3, "네": 4, "다섯": 5, "여섯": 6, "일곱": 7, "여덟": 8, "아홉": 9, "열": 10}
UNIT_ALIAS = {"차례": "회", "번": "회", "건": "회", "주간": "주", "일간": "일간", "평방미터": "㎡", "m²": "㎡"}
QUANTITY_RE = re.compile(
    r"(?<![\d,.제가-힣])(?<!월\s)(?<!\d\.\s)(?P<n>\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?|(?:%s)(?=\s))\s*(?P<u>개소|개(?!월|사|년)|명|회|차례|번(?!지|호|째)|㎡|m²|평방미터|평(?!가|균|소|일)|"
    r"상자|매(?!월|매|년|각|입|도)|장(?!기|소|부)|대(?!금|리|표|한|해)|건(?!물|강|설|축)|주간|주(?!식|장|소|택|문|체|요)|일간|일(?![가-힣]*(?:자|경)|부터|까지|에(?!\s*(?:이르|이릅|걸쳐|달))|\s*\d)|(?<=\d)년(?!\s*\d|도|생|차|월|경|전|부터|제)|개월|시간)(?!\s*(?:차|부|째|변론|공판|기일|이상|이하|이내|미만|초과|가량|정도|당))"
    % "|".join(NATIVE_NUMBERS))
DATE_RE = re.compile(r"(?<!\d)(?P<y>(?:19|20)\d{2})\s*(?:[./-]|년)\s*(?P<m>\d{1,2})\s*(?:[./-]|월)\s*(?P<d>\d{1,2})(?!\d)\s*일?")
GENERIC_PAIRS = {"수량", "횟수", "인원", "면적", "기간", "원고", "피고", "제품", "물품", "물건", "이상", "위에", "따르", "의하", "하면",
                 "까지", "부터", "위와", "같이", "보는", "바와", "대로", "호증", "증의", "내용", "기재", "금액", "합계", "총액", "일자", "날짜", "하였", "였습", "습니", "니다", "였다", "었다", "있었", "받았", "사실", "현장", "그중", "각각", "모두", "이후"}
# 작성자가 스스로 다르다고 밝히거나, 일부만 말하거나, 상대방의 주장을 옮긴 문장은 불일치가 아니다
NOT_A_CLAIM_RE = re.compile(r"(?:원|액|금)\s*중\s|가운데|일부|그\s?중|주장하(?:나|지만|고|는|였으나)|(?:라고|다고)\s*(?:주장|항변|진술)|항변하|다르|다릅|"
                            r"아니|허위|불구|실제|바로잡|착오|공제한|공제하면|공제하고|뺀|더한|합산|와\s*달리|과\s*달리|오기|정정")
APPROX_BEFORE_RE = re.compile(r"(?:약|대략|최소|최대|적어도)\s*(?:금\s*)?$")
APPROX_AFTER_RE = re.compile(r"^\s*(?:여\s|여원|가량|정도|이상|이하|미만|남짓|안팎)")
FIRST_CLAUSE_RE = re.compile(r"하고|하며|(?<![관대위의정통])하여|한\s*(?:뒤|후|다음)|맺고|되어|되고|인데|는데|으나|지만|므로|면서|,|\||;")
SECTION_END_RE = re.compile(r"^\s*[\[【<(]?\s*(?:\d+\s*[.)]|[가-하]\s*[.)])?\s*(?:청\s*구\s*취\s*지|청\s*구\s*원\s*인|신\s*청\s*취\s*지|신\s*청\s*이\s*유|"
                            r"입\s*증\s*방\s*법|증\s*거\s*방\s*법|소\s*명\s*방\s*법|첨\s*부\s*서\s*류|결\s*론|이\s*유|증\s*거\s*설\s*명\s*서)\s*[\]】>)]?\s*$|귀\s*중\s*$")
HEAD_PREFIX_RE = re.compile(r"^\s*(?P<list>\d+\s*[.)]\s*)?(?:(?:첨부|별지|별첨|붙임)\s*(?:자료|서류)?\s*\d*\s*[.:)]?\s*)?[\[【<(「]?\s*")
PARTICLE_RE = re.compile(r"^(?:은|는|이|가|을|를|에|과|와|으로|로|도|의|만)(?=[\s,.]|$|의하|서|는|도)")
SENTENCE_TAIL_RE = re.compile(r"(?:다|음|함|됨|임|요)\s*[.)]?\s*$")
# 호증을 소제목으로 쓰고 그 아래 주장을 적은 구획은 원문이 아니다
ARGUMENT_RE = re.compile(r"호\s*증|위\s*증거|입증|인정할\s*수")
FILE_LABEL_RE = re.compile(r"^(?P<p>갑|을|병|증)\s*제?\s*(?P<n>\d{1,3})\s*(?:호\s*증?)?\s*(?:(?:의|-)\s*(?P<b>\d{1,3}))?(?=[\s_.\-(]|$)")
ONLY_CITATION_RE = re.compile(r"^[\s(\[]*(?:갑|을|병|정|증|검)\s*제?\s*\d[^다]{0,60}[)\]]\s*[.]?\s*$")


# 기간마다 정한 값(월 차임)과 모은 값(연체 차임 합계)은 서로 비교하지 않는다
PER_UNIT_RE = re.compile(r"(?:매월|매일|매년|(?<!\d)월|일당|시간당|시급|일급|[1가-힣](?:일|대|개|평|시간|인)당|단가)[가-힣]{0,6}?(?:일?금)?$")
# 본문이 그 항목을 말하지 않았으면 비교하지 않는 부수 금액
SIDE_ROLES = {"잔액", "수수료", "세액", "이자", "한도"}
SCALE_RE = re.compile(r"단\s*위\s*[:：]?\s*(?:원\s*,\s*)?(?P<u>천|백만|만|억)\s*원")
SCALES = {"천": 1000, "만": 10000, "백만": 1000000, "억": 100000000}
TOTAL_RE = re.compile(r"합계|합하여|총(?!회|무|장|칙)|모두|소계|연체|(?<![가-힣])계\s*[:：]?\s*$")
# 값 바로 앞의 항목 이름: '퇴직금은 금', '변제기:', '변제기를'
HEAD_NOUN_RE = re.compile(r"([가-힣]{2,12})\s*(?:\([^()\n]{0,15}\))?\s*(?:[:|]\s*|\s)?(?:일?금\s*|총\s*|약\s*|[₩￦\\]\s*)*$")
HEAD_PARTICLE_RE = re.compile(r"(?:으로|에서|에게|은|는|이|가|을|를|로|의|인|도|만)$")
HANGUL_AMOUNT_RE = re.compile(r"(?<![가-힣])(?:일금|금)?\s*(?P<w>[일이삼사오육칠팔구십백천만억]{2,}(?:\s[일이삼사오육칠팔구십백천만억]{2,})*)\s*원")

# 제목 줄이 있는 표에서 단위 없이 적는 칸: 칸 이름의 끝말 → 본문이 쓸 수 있는 단위
COLUMN_UNITS = {"수량": ("개", "대", "매", "장", "상자"), "인원": ("명",), "면적": ("㎡", "평"), "횟수": ("회",), "일수": ("일",)}
CELL_SPLIT_RE = re.compile(r"\s{2,}|\t|\s*\|\s*")
PLAIN_NUMBER_RE = re.compile(r"\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?")
BARE_AMOUNT_RE = re.compile(r"(?<![\d,.\-₩￦\\])\d{1,3}(?:,\d{3})+(?![\d,.]|\s*[가-힣㎡%])")


@dataclass
class Value:
    kind: str
    key: Any
    raw: str
    line: str
    roles: Set[str]
    hint: Set[str] = field(default_factory=set)  # 값 옆에 쓰임이 없어 자료 이름으로 짐작한 쓰임
    pairs: Set[str] = field(default_factory=set)
    head: str = ""
    item: str = ""  # 일반적인 이름까지 포함한 항목 이름
    edge: str = ""  # 기간의 시작(start)·끝(end)
    per_unit: bool = False
    total: bool = False
    block: Optional[Block] = None
    ocr: bool = False


@dataclass
class Source:
    doc: NormalizedDocument
    name: str
    lines: List[Tuple[str, Block]]
    listed: bool = False  # 입증방법란에 내용까지 적은 줄(원문 사본이 아니다)


def _roles_in(text: str, table) -> Set[str]:
    """글 안의 쓰임 낱말. 같은 자리에 겹치는 낱말은 먼저 적은(좁은) 쓰임만 남긴다."""
    taken: List[Tuple[int, int]] = []
    out: Set[str] = set()
    for name, rx in table:
        for m in rx.finditer(text):
            if not any(a < m.end() and m.start() < b for a, b in taken):
                taken.append(m.span())
                out.add(name)
    return out


def _nearest_role(text: str, table) -> Set[str]:
    best: Tuple[int, str] = (-1, "")
    for name, rx in table:
        for m in rx.finditer(text):
            if m.end() > best[0]:
                best = (m.end(), name)
    return {best[1]} if best[1] else set()


def _first_clause(text: str, limit: int) -> str:
    text = text[:limit]
    cut = FIRST_CLAUSE_RE.search(text)
    return text[:cut.end()] if cut else text


def _pairs(text: str) -> Set[str]:
    out: Set[str] = set()
    for word in re.findall(r"[가-힣]{2,}", text):
        out.update(word[i:i + 2] for i in range(len(word) - 1))
    return out - GENERIC_PAIRS


def _near_pairs(kind: str, before: str, after: str) -> Set[str]:
    return _pairs(before[-30:] + " " + _first_clause(after, 45 if kind == "date" else 14))


def _raw_values(text: str, form: bool = False) -> List[Tuple[str, Any, int, int]]:
    """[(종류, 비교 값, 시작, 끝)]. 어림값은 뺀다. form: '기본급  2,850,000'처럼 단위를 줄인 서식의 금액도 읽는다."""
    found: List[Tuple[str, Any, int, int]] = []
    for m in BARE_AMOUNT_RE.finditer(text) if form else ():
        found.append(("amount", Decimal(m.group(0).replace(",", "")), m.start(), m.end()))
    for a in parse_amounts(text):
        if a.value > 0 and re.search(r"원|[₩￦\\]|KRW", text[a.start:a.end + 1]):
            # '보증금 5,000만 원'의 '금'은 앞 낱말의 끝이지 금액 표기가 아니다
            glued = a.start > 0 and text[a.start] == "금" and re.match(r"[가-힣]", text[a.start - 1])
            found.append(("amount", a.value, a.start + 1 if glued else a.start, a.end))
    for m in HANGUL_AMOUNT_RE.finditer(text):
        value = parse_korean_amount(m["w"])
        if value and value >= 1000:
            found.append(("amount", value, m.start(), m.end()))
    for m in DATE_RE.finditer(text):
        try:
            found.append(("date", date(int(m["y"]), int(m["m"]), int(m["d"])), m.start(), m.end()))
        except ValueError:
            continue
    for m in QUANTITY_RE.finditer(text):
        if re.search(r"제\s*$", text[:m.start()]):
            continue
        if m["u"] == "년" and not re.fullmatch(r"\d{1,2}", m["n"]):
            continue
        number = NATIVE_NUMBERS.get(m["n"]) or float(m["n"].replace(",", ""))
        found.append(("quantity", (UNIT_ALIAS.get(m["u"], m["u"]), float(number)), m.start(), m.end()))
    # '약 6주간의 치료'는 진단서의 확정된 표현이라 어림값으로 보지 않는다
    return [v for v in found if (not APPROX_BEFORE_RE.search(text[:v[2]]) or v[0] == "quantity" and v[1][0] == "주")
            and not APPROX_AFTER_RE.search(text[v[3]:])]


def _marks(kind: str, before: str, after: str) -> Dict[str, Any]:
    """값 둘레에서 읽는 표지: 항목 이름, 기간의 시작·끝, 단위당·합계."""
    label = re.split(r"[,/;]|\s{3,}", before.rstrip())[-1]
    noun = HEAD_NOUN_RE.search(label)
    head = HEAD_PARTICLE_RE.sub("", noun.group(1)) if noun else ""
    edge = ""
    if kind == "date":
        if re.match(r"\s*\.?\s*(?:\([월화수목금토일]\)\s*)?(?:부터|[~∼〜～]|에서)", after):
            edge = "start"
        elif re.match(r"\s*\.?\s*까지", after) or re.search(r"(?:부터|[~∼〜～])\s*$", before):
            edge = "end"
    return {"head": head if len(head) >= 2 and head not in GENERIC_PAIRS else "", "item": head, "edge": edge,
            "per_unit": bool(PER_UNIT_RE.search(re.sub(r"[\s:：|(]", "", before[-24:]))), "total": bool(TOTAL_RE.search(before[-18:]))}


def _column_cells(lines: List[Tuple[str, Block]]) -> Dict[int, List[Tuple[int, int, Tuple[str, ...], str, str]]]:
    """제목 줄 아래 행에서 단위 없이 적은 수량 칸: {줄 번호: [(시작, 끝, 단위들, 칸 이름, 행의 첫 칸)]}."""
    found: Dict[int, List[Tuple[int, int, Tuple[str, ...], str, str]]] = {}
    header: List[str] = []
    for index, (line, _) in enumerate(lines):
        cells = [(m.start(), m.group(0)) for m in re.finditer(r"[^\s|](?:[^\s|]|\s(?![\s|]))*", line)]
        names = [text for _, text in cells]
        if len(cells) >= 3 and not re.search(r"\d", line) and any(n.endswith(tuple(COLUMN_UNITS)) for n in names):
            header = names
        elif header and len(cells) == len(header):
            for (start, text), name in zip(cells, header):
                units = next((u for key, u in COLUMN_UNITS.items() if name.endswith(key)), None)
                if units and PLAIN_NUMBER_RE.fullmatch(text):
                    found.setdefault(index, []).append((start, start + len(text), units, name, names[0]))
        elif line.strip():
            header = []
    return found


def _exhibit_values(source: Source) -> List[Value]:
    out: List[Value] = []
    columns = _column_cells([(line.replace("\t", "   "), block) for line, block in source.lines])
    scale = next((SCALES[m["u"]] for line, _ in source.lines for m in [SCALE_RE.search(line)] if m), 1)
    for index, (line, block) in enumerate(source.lines):
        line = line.replace("\t", "   ")
        cells = columns.get(index, [])
        for start, end, units, name, item in cells:
            for unit in units:
                out.append(Value("quantity", (unit, float(line[start:end].replace(",", ""))), line[start:end], line.strip(),
                                 set(), pairs=_pairs(item), head=name, block=block, ocr=block.source_layer == "ocr_layer"))
        label = re.split(r"[:：|]", line, maxsplit=1)[0] if re.search(r"[:：|]", line[:20]) else ""
        for kind, key, start, end in _raw_values(line, form=True):
            before, after = line[:start], line[end:]
            if any(a < end and start < b for a, b, *_ in cells):
                continue  # 수량 칸의 숫자는 금액이 아니다
            if kind == "amount" and scale > 1 and BARE_AMOUNT_RE.fullmatch(line[start:end]):
                key = key * scale  # '(단위: 천원)' 표
            roles: Set[str] = set()
            hint: Set[str] = set()
            if kind != "quantity":
                table = AMOUNT_ROLES if kind == "amount" else DATE_ROLES
                roles = _nearest_role(before, table) or _roles_in(_first_clause(after, 30), table)
                bare = not re.search(r"[가-힣]{2,}|\d", before + after)
                if roles == {"입사"} and re.search(r"[~∼〜～]\s*$", before):
                    roles = {"퇴사"}  # 재직기간의 끝
                title = {n for n, rx in TITLE_ROLES[kind] if re.search(rx, source.name)}
                if not roles and (not bare or kind == "amount" or title == {"체결"}):
                    hint = title
            out.append(Value(kind, key, line[start:end].strip(), line.strip(), roles, hint,
                             _near_pairs(kind, before, after) | _pairs(label)
                             | (_pairs(source.name) if TOTAL_RE.search(before[-18:]) else set()), block=block,
                             ocr=block.source_layer == "ocr_layer", **_marks(kind, before, after)))
    return out


def _body_values(sentence: str) -> List[Value]:
    out: List[Value] = []
    for kind, key, start, end in _raw_values(sentence):
        before, after = sentence[:start], sentence[end:]
        roles: Set[str] = set()
        if kind == "amount":
            roles = _nearest_role(before[-25:], AMOUNT_ROLES) | _roles_in(_first_clause(after, 35), AMOUNT_ROLES)
        elif kind == "date":
            roles = (_roles_in(_first_clause(after, 45), DATE_ROLES) or _nearest_role(before[-15:], DATE_ROLES)
                     # 사고 경위는 여러 마디로 이어 적는다('신호를 위반하여 진입하다가 … 충격')
                     or _roles_in(re.split(r"[(\[]", after)[0], DATE_ROLES) & {"사고"})
        out.append(Value(kind, key, sentence[start:end].strip(), sentence, roles, set(), _near_pairs(kind, before, after),
                         **_marks(kind, before, after)))
    return out


def _key(ref: Dict[str, Any]) -> Key:
    return ref["party"], ref["number"], tuple(ref["branches"])


def _heading(line: str) -> Optional[Tuple[Key, str, str, bool]]:
    """호증 제목 줄이면 (호증, 표기, 자료 이름, 내용이 같은 줄에 있는가)."""
    prefix = HEAD_PREFIX_RE.match(line)
    rest = line[prefix.end():]
    refs = parse_exhibits(rest)
    if len(refs) != 1 or refs[0]["span"][0] != 0 or len(refs[0]["branches"]) > 1:
        return None
    tail = rest[refs[0]["span"][1]:]
    if PARTICLE_RE.match(tail):
        return None
    name, colon, content = tail.partition(":")
    name = name.strip(" \t]】>)」(-")
    if len(name) > 40:
        return None
    if colon and re.search(r"\d", content):
        return _key(refs[0]), refs[0]["label"], name, True
    if prefix["list"] or SENTENCE_TAIL_RE.search(tail.rstrip("]】>)」 ")) or DATE_RE.search(tail):
        return None
    return _key(refs[0]), refs[0]["label"], name, False


def _split(doc: NormalizedDocument) -> Tuple[List[Block], List[Tuple[Key, Source]]]:
    """본문 블록과 호증별 원문. 파일 이름이 호증이면 파일 전체가 그 호증의 원문이다."""
    blocks = doc.body_blocks()
    stem = unicodedata.normalize("NFC", doc.filename or "").strip()
    label = FILE_LABEL_RE.match(stem)
    if label:
        key = (label["p"], int(label["n"]), (int(label["b"]),) if label["b"] else ())
        lines = [(line, b) for b in blocks for line in (b.text or "").splitlines()]
        return [], [(key, Source(doc, stem.rsplit(".", 1)[0], lines))]
    body: List[Block] = []
    sources: List[Tuple[Key, Source]] = []
    current: Optional[Source] = None
    for block in blocks:
        text = block.text or ""
        for line in text.splitlines():
            if current is not None and SECTION_END_RE.search(line):
                current = None
            head = _heading(line)
            if head and head[3]:
                sources.append((head[0], Source(doc, head[2], [(line, block)], listed=True)))
                current = None
            elif head:
                current = Source(doc, head[2], [])
                sources.append((head[0], current))
            elif current is not None:
                if not current.name and line.strip():
                    current.name = line.strip()[:40]
                current.lines.append((line, block))
            elif not body or body[-1] is not block:
                body.append(block)
    kept = []
    for key, source in sources:
        if source.listed or not any(ARGUMENT_RE.search(line) for line, _ in source.lines):
            kept.append((key, source))
        else:  # 주장을 적은 구획이면 본문으로 되돌린다
            body.extend(b for _, b in source.lines)
    wanted = {id(b) for b in body}
    return [b for b in blocks if id(b) in wanted], kept


def _sentences(doc: NormalizedDocument, blocks: List[Block]) -> Iterable[Tuple[str, Optional[Block]]]:
    reading = build_reading_text(doc, [b for b in blocks if b.block_type not in ("table", "table_line")])
    rows: List[Tuple[str, int]] = []
    for start, end in sentence_bounds(reading.text):
        sentence = " ".join(reading.text[start:end].split())
        if rows and ONLY_CITATION_RE.match(sentence):  # '…하였습니다. (갑 제1호증)'
            rows[-1] = (rows[-1][0] + " " + sentence, rows[-1][1])
        elif sentence:
            rows.append((sentence, start))
    return [(sentence, reading.locate(start)[0]) for sentence, start in rows]


def _digits(value: Value) -> str:
    number = value.key[1] if value.kind == "quantity" else value.key
    return f"{number:f}".rstrip("0").rstrip(".").replace(".", "") if "." in f"{number:f}" else f"{number:f}"


def _near(value: Value, other: Value) -> bool:
    """옮겨 적다 생기는 잘못의 꼴: 숫자의 자리가 뒤바뀌었거나 날짜의 한 칸만 다르다."""
    if value.kind == "date":
        a, b = value.key, other.key
        return sum((a.year != b.year, a.month != b.month, a.day != b.day)) == 1
    x, y = _digits(value), _digits(other)
    return len(x) >= 3 and len(x.replace("0", "")) >= 2 and x != y and sorted(x) == sorted(y)


def _one_digit(value: Value, other: Value) -> bool:
    """자릿수가 같고 한 자리만 다르다(12,500,000 ↔ 11,500,000, 6주 ↔ 4주)."""
    if value.kind == "date":
        return False
    x, y = _digits(value), _digits(other)
    return len(x) == len(y) and sum(a != b for a, b in zip(x, y)) == 1


def _score(value: Value, other: Value) -> int:
    """원문 값이 본문 값과 같은 항목일 점수. 쓰임·기간 끝·단위가 어긋나면 0."""
    if value.roles and other.roles and not value.roles & other.roles:
        return 0
    if "발급" in other.roles and "발급" not in value.roles:
        return 0
    if value.edge and other.edge and value.edge != other.edge:
        return 0
    if other.roles & SIDE_ROLES and not other.roles & value.roles:
        return 0
    if value.per_unit and other.total or value.total and other.per_unit:
        return 0
    near = _near(value, other)
    if value.kind == "amount" and not near:
        ratio = max(value.key, other.key) / min(value.key, other.key)
        if ratio >= (2 if value.per_unit != other.per_unit else 10) and _digits(value).rstrip("0") != _digits(other).rstrip("0"):
            return 0
        # 계약서를 들며 적은 지급액은 계약 대금의 일부일 수 있다
        if "지급" in value.roles and "대금" in other.roles and "지급" not in other.roles:
            return 0
    score = min(3, len(value.pairs & other.pairs))
    if value.head and other.head and (value.head.endswith(other.head) or other.head.endswith(value.head)):
        score += 4
    shared = value.roles & other.roles
    if value.kind == "quantity" and not score and value.item and value.item == other.item:
        score = 1  # '면적은 992㎡' ↔ '면적: 929㎡'처럼 흔한 이름이라도 양쪽이 같은 이름으로 적은 값
    if shared:  # '지급하였다'는 어느 돈에나 붙는 말이라 항목을 가르는 힘이 약하다
        score += 2 if shared == {"지급"} else 3
    elif value.roles & other.hint:
        score += 3 if value.kind == "date" else 2
    if value.kind == "quantity" and other.total and not value.total and not near:
        return 0  # 발행 총수·정원 같은 전체 수량은 한 사람의 수량과 비교하지 않는다
    if other.edge and not value.edge and EDGE_OF_ROLE.get(other.edge, set()).isdisjoint(value.roles):
        score = max(0, score - 3)  # 어느 날에 한 일은 기간의 첫날·끝날과 견주지 않는다(입사일·만료일처럼 끝점을 말한 때는 견준다)
    if value.total and other.total:
        score += 2
    elif score and other.total:
        score += 1 if re.search(r"(?<![가-힣])계\s*[:：]?\s*$", other.line[:other.line.find(other.raw)]) else 2
    if score and near:
        score += 1 if value.kind == "date" else 5
    return score


def _comparable(value: Value, others: List[Value], alone: bool) -> Optional[Value]:
    """본문 값과 같은 항목인 원문 값이 하나로 정해지고 본문과 다르면 그 값. alone: 문장에 같은 종류의 값이 하나뿐이다."""
    same_kind = [o for o in others if o.kind == value.kind and (value.kind != "quantity" or o.key[0] == value.key[0])]
    if any(o.key == value.key for o in same_kind):
        return None
    scored = [(_score(value, o), o) for o in same_kind]
    best = max((score for score, _ in scored), default=0)
    needed = {"quantity": 1, "amount": 2, "date": 3}[value.kind] if alone else 4
    top = [o for score, o in scored if score == best]
    if best < needed or len({o.key for o in top}) != 1:
        return None
    # 옮겨 적다 생기는 꼴일 때만 지적한다. 그 밖의 차이는 일부 지급·계산값·다른 항목과 규칙으로 구별되지 않는다.
    return top[0] if _near(value, top[0]) or _one_digit(value, top[0]) else None


EDGE_OF_ROLE = {"start": {"입사", "착수"}, "end": {"퇴사", "종료", "변제기"}}
KIND_LABEL = {"amount": "금액", "date": "날짜", "quantity": "수량"}


def _finding(value: Value, other: Value, label: str, block: Optional[Block], doc: NormalizedDocument,
             source: Source) -> Finding:
    ocr = other.ocr or (block is not None and block.source_layer == "ocr_layer")
    grade = EvidenceGrade.C if ocr else EvidenceGrade.B
    kind = KIND_LABEL[value.kind]
    place = "입증방법란" if source.listed else "증거 원문"
    title = f"본문의 {kind}과 인용한 증거의 {kind}이 다르다: {label} — 본문 {value.raw}, {place} {other.raw}"
    title = title.replace("날짜과", "날짜와").replace("날짜이", "날짜가")
    detail = (f"본문은 {label}을 들어 {value.raw}(이)라고 적었으나 {place}에는 {other.raw}(으)로 적혀 있다. "
              "옮겨 적다 생긴 잘못으로 보이는 차이다. 두 값이 같은 항목인지, 어느 쪽이 맞는지 원본으로 확인한다.")
    if ocr:
        detail += " 글자 인식(OCR)으로 읽은 값이므로 인식 오류인지 먼저 본다."
    page = block.page if block else None
    return Finding.create(
        type=FindingType.CROSS_DOCUMENT_CONTRADICTION,
        # 같은 항목인지는 규칙으로 확정하지 못하므로(독립 작성 사례에서 지적 22건 중 2건이 다른 항목) 확인 대상으로 낸다
        status=VerificationStatus.SUSPICIOUS, severity=Severity.LOW if ocr else Severity.MEDIUM, evidence_grade=grade,
        title=title, detail=detail, confidence=0.5 if ocr else 0.7, document_id=doc.document_id, page=page, engine=ENGINE_NAME,
        block_id=block.block_id if block else None, rule_id="EVI.EXHIBIT_VALUE_MISMATCH", tags=["EXHIBIT_VALUE"],
        confidence_features={"deterministic_rule": True, "rule_id": "EVI.EXHIBIT_VALUE_MISMATCH",
                             "defect_code": "EXHIBIT_VALUE_MISMATCH", "exhibit": label, "value_kind": value.kind,
                             "body_value": value.raw, "exhibit_value": other.raw, "differences": title,
                             "sources": [{"document_id": doc.document_id, "block_id": block.block_id if block else ""},
                                         {"document_id": source.doc.document_id, "block_id": other.block.block_id}]},
        evidence=[Evidence.create(description=f"{doc.filename} 본문의 기재", grade=grade, document_id=doc.document_id,
                                  block_id=block.block_id if block else None, page=page, excerpt=value.line[:300]),
                  Evidence.create(description=f"{label} {place}의 기재", grade=grade,
                                  document_id=source.doc.document_id, block_id=other.block.block_id,
                                  page=other.block.page, excerpt=other.line[:300])])


def exhibit_value_findings(documents: Iterable[NormalizedDocument]) -> List[Finding]:
    """함께 입력된 문서들에서 본문의 값과 인용한 호증 원문의 값이 다른 곳을 모은다."""
    bodies: List[Tuple[NormalizedDocument, List[Block]]] = []
    sources: Dict[Key, List[Source]] = {}
    for doc in documents:
        body, found = _split(doc)
        bodies.append((doc, body))
        for key, source in found:
            sources.setdefault(key, []).append(source)
    exhibits: Dict[Key, List[Tuple[Value, Source]]] = {}
    for key, items in sources.items():
        originals = [s for s in items if not s.listed]
        rows = [(v, s) for s in originals for v in _exhibit_values(s)]
        exhibits[key] = rows or [(v, s) for s in items if s.listed for v in _exhibit_values(s)]
    out: List[Finding] = []
    seen: Set[Tuple[Any, ...]] = set()
    if not any(exhibits.values()):
        return out
    for doc, body in bodies:
        for sentence, block in _sentences(doc, body):
            refs = parse_exhibits(sentence)
            keys = {_key(r) for r in refs}
            if len(keys) != 1 or NOT_A_CLAIM_RE.search(sentence):
                continue
            key = keys.pop()
            rows = exhibits.get(key)
            if not rows:
                continue
            values = _body_values(sentence)
            for value in values:
                unit = value.key[0] if value.kind == "quantity" else None
                peers = {v.key for v in values if v.kind == value.kind and (unit is None or v.key[0] == unit)}
                other = _comparable(value, [v for v, _ in rows], alone=len(peers) == 1)
                mark = (doc.document_id, key, value.kind, value.key)
                if other is None or mark in seen:
                    continue
                seen.add(mark)
                out.append(_finding(value, other, refs[0]["label"], block, doc, next(s for v, s in rows if v is other)))
    return out
