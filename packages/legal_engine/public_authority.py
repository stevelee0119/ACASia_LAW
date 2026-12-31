"""재결례·위원회 결정·부처 유권해석의 표기 규칙과 공식 조회 대상 표(TK-260).

번호 꼴과 기관(또는 '해석·회신' 같은 말)이 함께 있을 때만 인용으로 본다. 부서 문서번호("총무과-1234호로 통지")는
해석을 뜻하는 말이 번호 바로 앞뒤에 없으면 인용이 아니다. 표에 있는 자료만 공식 DB에서 번호로 조회한다.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True)
class Source:
    target: str            # 국가법령정보 공동활용 target
    label: str
    number_key: str
    date_key: str
    agency_key: str
    # 목록 자료의 대부분에 번호가 있어 번호 미발견을 지적할 수 있는지(2026-12-31 표본 30건 기준)
    numbered: bool = True
    has_detail: bool = True

    @property
    def dated(self) -> bool:
        """해석일(explYd)로 목록을 좁힐 수 있는 부처 해석인지."""
        return self.target.endswith("CgmExpc")


SOURCES = {
    "조세심판원": Source("ttSpecialDecc", "조세심판원 재결례", "청구번호", "의결일자", "재결청"),
    "국가인권위원회": Source("nhrck", "국가인권위원회 결정문", "사건번호", "의결일자", "위원회명"),
    "고용노동부": Source("moelCgmExpc", "고용노동부 법령해석", "안건번호", "해석일자", "해석기관명"),
    "국세청": Source("ntsCgmExpc", "국세청 법령해석", "안건번호", "해석일자", "해석기관명", has_detail=False),
    "국방부": Source("mndCgmExpc", "국방부 법령해석", "안건번호", "해석일자", "해석기관명", numbered=False),
    "행정안전부": Source("moisCgmExpc", "행정안전부 법령해석", "안건번호", "해석일자", "해석기관명", numbered=False),
    "국토교통부": Source("molitCgmExpc", "국토교통부 법령해석", "안건번호", "해석일자", "해석기관명", numbered=False),
}
# 옛 부처 이름. 옛 회신도 지금 부처의 자료에 실려 있다.
_FORMER = {"노동부": "고용노동부", "행정자치부": "행정안전부", "안전행정부": "행정안전부",
           "건설교통부": "국토교통부", "국토해양부": "국토교통부"}
_MINISTRY = "|".join([k for k, v in SOURCES.items() if v.dated] + list(_FORMER))

DATE = r"(?:19|20)\d{2}\s*\.\s*\d{1,2}\s*\.\s*\d{1,2}\s*\.?"
_BEFORE = rf"(?:(?P<date>{DATE})\s*(?:자\s*)?(?:선고\s*|재결\s*)?[(,]?\s*)?"
# 번호 뒤의 날짜는 괄호로 묶였거나 문장·목록이 거기서 끝나거나 '결정·회신' 등이 바로 이어질 때만 결정일로 본다.
_AFTER = (rf"(?:\s*\(\s*(?P<closed>{DATE})\s*(?:자\s*)?\)"
          rf"|\s*,\s*(?P<listed>{DATE})(?=\s*(?:자\s*)?(?:[),;.]|$|결정|재결|회신|회시|해석|유권해석|참조|등))\s*(?:자(?=\s))?)?")
_SIDO = {"서울": "서울", "부산": "부산", "대구": "대구", "인천": "인천", "광주": "광주", "대전": "대전", "울산": "울산",
         "세종": "세종", "경기": "경기", "강원": "강원", "제주": "제주", "충청북": "충북", "충북": "충북", "충청남": "충남",
         "충남": "충남", "전라북": "전북", "전북": "전북", "전라남": "전남", "전남": "전남", "경상북": "경북", "경북": "경북",
         "경상남": "경남", "경남": "경남"}
_REGION = rf"(?P<sido>{'|'.join(_SIDO)})(?:특별자치시|특별자치도|특별시|광역시|시|도)?"

_TAX_TRIBUNAL = re.compile(
    rf"(?:(?:조세심판원|국세심판원|국세심판소)\s*)?{_BEFORE}"
    rf"(?P<no>(?:조심|국심)\s*(?:19|20)?\d{{2}}\s*[가-힣]{{1,2}}\s*\d{{1,5}}(?!\d)){_AFTER}(?:\s*(?:결정|재결))?")
_APPEAL = re.compile(
    rf"(?:(?P<agency>(?:(?:중앙|국무총리|감사원|{_REGION.replace('?P<sido>', '?:')}(?:\s?교육청)?)\s?)?행정심판위원회|중앙행심위|행심위)\s*)?"
    rf"{_BEFORE}(?:사건번호\s*)?제?"
    r"(?P<no>[가-힣]{0,3}행심\s*(?:19|20)\d{2}\s*-\s*\d{1,6}(?!\d)|(?:19|20)\d{2}\s*[가-힣]{1,4}행심\s*\d{1,6}(?!\d)|(?:19|20)\d{2}\s*-\s*\d{4,6}(?!\d))"
    rf"(?:\s*호)?{_AFTER}\)?(?:\s*(?:재결|결정))?")
_RIGHTS = re.compile(
    rf"(?:국가인권위원회|인권위)\s*{_BEFORE}(?P<no>\d{{2}}\s*-?\s*진(?:정|차|인|기)?\s*-?\s*\d{{1,7}}(?!\d)){_AFTER}(?:\s*(?:결정|권고))?")
_REPLY_WORD = r"(?:행정해석|유권해석|법령해석|질의\s*회신|질의\s*회시|질의\s*회답|회신|회시|회답|해석)"
_TAX_REPLY_NO = r"(?:서면|사전|기준|적부)-(?:19|20)\d{2}-[가-힣]{2,12}-\d{1,6}"  # 국세청 해석에만 붙는 번호 꼴
_REPLY = re.compile(
    rf"(?<![가-힣])(?P<agency>{_MINISTRY})(?:의|은|는|이|가|도)?\s*(?P<before>{_REPLY_WORD})?\s*[(,]?\s*(?:회시번호\s*:?\s*)?{_BEFORE}"
    rf"(?P<no>(?:{_TAX_REPLY_NO}|[가-힣]{{2,14}}\d?(?:과|팀|단|담당관|센터)-\d{{1,6}}|[가-힣]{{2,6}}\s?(?:\d{{5}}|(?:19|20)\d{{2}})-\d{{1,6}})(?!\d))"
    rf"(?:\s*호)?{_AFTER}\)?(?:\s*(?:에\s*(?:따른|의한)|의|에서의)?\s*(?P<after>{_REPLY_WORD}))?")
_MOLEG = re.compile(
    r"법제처\s*(?:법령해석(?:례|\s*사례)?\s*)?[(,]?\s*(?:안건번호\s*)?(?P<no>\d{2}\s*-\s*\d{4})(?!\d)\)?(?:\s*(?:해석례|법령해석례))?")
_DASHES = str.maketrans("－–‐‑", "----")  # 공식 목록과 문서에 섞여 쓰이는 줄표. 길이가 같아 위치가 바뀌지 않는다.


def find(text: str):
    """(종류, 기관, 번호, 날짜, 시작, 끝)을 낸다. 종류는 ADMIN_APPEAL 또는 INTERPRETATION."""
    text = text.translate(_DASHES)
    if "조심" in text or "국심" in text:
        for m in _TAX_TRIBUNAL.finditer(text):
            yield "ADMIN_APPEAL", "조세심판원", m["no"], _date(m), m.start(), m.end()
    if "행심" in text or "행정심판위원회" in text:
        for m in _APPEAL.finditer(text):
            if m["agency"] or "행심" in m["no"]:
                agency = re.sub(r"\s", "", m["agency"] or "")
                agency = {"중앙행심위": "중앙행정심판위원회", "행심위": "행정심판위원회"}.get(agency, agency)
                yield "ADMIN_APPEAL", agency or None, m["no"], _date(m), m.start(), m.end()
    if "인권위" in text:
        for m in _RIGHTS.finditer(text):
            yield "ADMIN_APPEAL", "국가인권위원회", m["no"].replace("-", ""), _date(m), m.start(), m.end()
    if "-" in text:
        for m in _REPLY.finditer(text):
            agency = _FORMER.get(m["agency"], m["agency"])
            if m["before"] or m["after"] or (agency == "국세청" and re.match(_TAX_REPLY_NO, m["no"])):
                yield "INTERPRETATION", agency, m["no"], _date(m), m.start(), m.end()
        if "법제처" in text:
            for m in _MOLEG.finditer(text):
                yield "INTERPRETATION", "법제처", m["no"], None, m.start(), m.end()


def _date(m) -> Optional[str]:
    return m["date"] or m["closed"] or m["listed"]


def source_for(agency: Optional[str]) -> Optional[Source]:
    return SOURCES.get(re.sub(r"\s", "", agency or ""))


def _commission(name: str) -> str:
    """행정심판위원회 이름의 표기·개칭 차이를 뺀 비교값. 기관을 밝히지 않았으면 빈 문자열."""
    bare = re.sub(r"\s|행정심판위원회$", "", name or "")
    if bare in ("중앙", "국무총리", "국민권익위원회"):  # 국무총리 → 중앙행정심판위원회(국민권익위원회 소속)
        return "중앙"
    region = re.fullmatch(rf"{_REGION}(?P<school>교육청|교육감)?", bare)
    return _SIDO[region["sido"]] + ("교육청" if region["school"] else "") if region else bare


def same_agency(written: Optional[str], official: Optional[str]) -> bool:
    """서면의 재결기관과 공식 기록의 재결청이 같은 곳인지. 한쪽이라도 기관을 밝히지 않았으면 다르다고 보지 않는다."""
    left, right = _commission(written or ""), _commission(official or "")
    return not left or not right or left == right


def _core(number: str) -> str:
    """공백과 앞에 붙는 기관 약칭(조심·국심·행심·경행심)을 뺀 번호."""
    return re.sub(r"^(?:조심|국심|[가-힣]{0,3}행심)", "", re.sub(r"\s", "", str(number or "").translate(_DASHES)))


def number_key(number: str) -> str:
    """표기 차이(공백·'조심'·'제'·'호'·일련번호 앞 0)를 뺀 비교값."""
    bare = re.sub(r"^제|호$", "", _core(number))
    return re.sub(r"0*(\d+)$", lambda m: m[1] or "0", bare)


def queries(number: str) -> list[str]:
    """공식 목록은 일련번호를 0으로 채워 적기도 한다(2019서0123, 2013-01262). 문서 표기 다음에 채운 꼴을 묻는다."""
    bare = _core(number)
    out = [bare]
    old = re.fullmatch(r"([가-힣]{2,6})(\d{5}-\d+)", bare)
    if old:  # 2000년대 초 회신은 '근기 68207-1980'처럼 띄어 적힌 채로 실려 있고, 붙여 물으면 나오지 않는다.
        out.append(f"{old[1]} {old[2]}")
    head = re.fullmatch(r"(.*?)(\d+)", bare)
    width = 5 if re.fullmatch(r"\d{4}-\d+", bare) else 4 if re.fullmatch(r"\d{4}[가-힣]{1,2}\d+", bare) else 0
    if head and len(head[2]) < width:
        out.append(head[1] + head[2].zfill(width))
    return out
