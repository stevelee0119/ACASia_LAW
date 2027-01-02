"""호증 목록 읽기 — 목록 구역·줄·칸, 작성일과 문서 날짜.

`claim_engine.evidence_consistency`에 있던 정의를 글자 그대로 옮겼다.
"""
from __future__ import annotations

import re
from datetime import date
from typing import Any, Dict, List, Optional, Tuple
from packages.common.schemas import NormalizedDocument
from packages.document_engine.reading_text import build_reading_text, join_separator
from packages.document_facts.exhibits import parse_exhibits, split_items
from packages.document_facts.dates import delivery_role
from packages.document_facts.exhibit_zone import (
    EXHIBIT_LIST_HEADING_RE, HEADING, HEADING_TAIL, ITEM, SUBHEADING, exhibit_line_roles, leading_exhibit,
)

from .shared import DATE_RE, _EXHIBIT_REF_SENTENCE_RE

STANDALONE_DATE_RE = re.compile(r"^\s*(?:19|20)\d{2}\s*\.\s*\d{1,2}\s*\.\s*\d{1,2}\s*\.?\s*$")
HEADER_KEYS = {
    "id": ("호증", "증거번호", "증번", "번호", "순번"),
    "name": ("서증명", "증거명", "자료명", "문서명", "표목", "증거방법", "제출자료", "자료"),
    "date": ("작성일", "작성일자", "발급일", "발행일", "일자", "날짜"),
    "author": ("작성자", "작성명의인", "발행", "발급기관", "발급처", "제출자"),
    "purpose": ("입증취지", "입증 취지", "증명취지", "입증사항", "요지"),
    "amount": ("금액", "액수"),
}
MIN_ID_SHARE = 0.6  # 열 내용으로 증거표를 찾을 때: 호증 참조가 있는 행의 비율


# --- 날짜 --------------------------------------------------------------------------
def _k(value: date) -> str:
    return f"{value.year}. {value.month}. {value.day}."


def calendar_date(text: str) -> Tuple[Optional[date], Optional[str]]:
    """문자열의 첫 날짜를 읽는다. 반환 (날짜, 오류). 달력에 없는 날짜면 (None, "2026. 4. 31.")."""
    m = DATE_RE.search(text or "")
    if not m:
        return None, None
    y, mo, d = int(m.group("y")), int(m.group("m")), int(m.group("d"))
    try:
        return date(y, mo, d), None
    except ValueError:
        return None, m.group(0).strip()


def _all_dates(text: str) -> List[date]:
    out = []
    for m in DATE_RE.finditer(text or ""):
        try:
            out.append(date(int(m.group("y")), int(m.group("m")), int(m.group("d"))))
        except ValueError:
            continue
    return out


SIGNATURE_LINE_RE = re.compile(r"\(\s*인\s*\)|귀\s*중|대\s*리\s*인|서\s*명|날\s*인")


def document_date(doc: NormalizedDocument) -> Optional[date]:
    """서면의 작성일: 날짜만 있는 줄 가운데 바로 뒤(3줄 안)에 서명·귀중 줄이 오는 첫 날짜.

    증거설명서 뒤에 진술서 등이 붙어 있으면 뒤쪽 날짜는 첨부 문서의 작성일이므로 첫 서명 날짜를 쓴다.
    서명 줄이 바닥글(대리인 표시)에만 있는 서면은 같은 쪽 바닥글까지 본다.
    """
    blocks = [b for b in doc.body_blocks(include_running_heads=True) if b.block_type not in ("table", "table_line")]
    for index, block in enumerate(blocks):
        if block.block_type == "running_head" or not STANDALONE_DATE_RE.match(block.text or ""):
            continue
        following = [b for b in blocks[index + 1:index + 6] if b.page == block.page]
        prose = [b for b in following if b.block_type != "running_head"][:3]
        heads = [b for b in following if b.block_type == "running_head"]
        if any(SIGNATURE_LINE_RE.search(b.text or "") for b in prose) or (
                len(prose) == 0 and any(SIGNATURE_LINE_RE.search(b.text or "") for b in heads)):
            parsed, _ = calendar_date(block.text)
            if parsed:
                return parsed
    return None


# --- 호증 목록 ---------------------------------------------------------------------
def _cell(value: Any) -> str:
    text = ""
    for line in str(value or "").splitlines():
        line = line.strip()
        if line:
            text = (text + join_separator(text, line) + line) if text else line
    return " ".join(text.split())


def _row(values: Dict[str, Any], ref: Dict[str, Any], **extra: Any) -> Dict[str, Any]:
    branches = ref.get("branches") or []
    return {**values, "party": ref["party"], "number": ref["number"], "branches": branches,
            "branch": str(branches[0]) if len(branches) == 1 else None,
            "label": f"{ref['party']} 제{ref['number']}호증" + (f"의 {branches[0]}" if len(branches) == 1 else
                                                              f"의 {branches[0]} 내지 {branches[-1]}" if branches else ""),
            **extra}


def exhibit_rows(doc: NormalizedDocument) -> List[Dict[str, Any]]:
    """문서의 호증 목록을 증거마다 한 행으로 읽는다: {id, party, number, branches, name, date, author, purpose}.

    표는 머리글 칸(호증·서증명·작성일…)으로 찾는다. 한 칸에 여러 증거가 묶인 표기('갑 제2, 3호증',
    '갑 제5호증의 1 내지 3')는 호증 문법(exhibits.py)으로 풀어 증거마다 행을 만든다(v5 3-1).
    """
    rows: List[Dict[str, Any]] = []
    for table in doc.structure.get("tables") or []:
        cells = table.get("cells") or []
        if len(cells) < 2:
            continue
        header = [_cell(h) for h in cells[0]]
        columns = {}
        for key, names in HEADER_KEYS.items():
            for index, title in enumerate(header):
                if any(name in title.replace(" ", "") for name in names) and index not in columns.values():
                    columns[key] = index
                    break
        body = cells[1:]
        if "id" not in columns or len(columns) < 3:
            # 표 제목·머리글이 표준과 달라도(양형자료 제출서 등) 열 내용으로 증거표를 알아본다(v5 3-3)
            columns, body = _columns_by_content(cells), cells
            if not columns:
                continue
        for row in body:
            values = {key: _cell(row[index]) if index < len(row) else "" for key, index in columns.items()}
            for ref in parse_exhibits(values.get("id", "")):
                rows.append(_row(values, ref, table_ref=table.get("table_ref"), page=table.get("page"), from_lines=False, in_section=True))
    return rows or _exhibit_lines(doc)


def _columns_by_content(cells: List[List[Any]]) -> Dict[str, int]:
    """머리글 없이 열 내용으로 증거표 열을 정한다. 호증 참조가 칸 첫머리에 오는 행이 60% 이상인 열을 번호 열로,
    날짜가 가장 많은 열을 작성일 열로, 번호 열 뒤 첫 글 열을 서증명, 마지막 글 열을 입증취지로 본다."""
    rows = [[_cell(c) for c in row] for row in cells if any(str(c or "").strip() for c in row)]
    if len(rows) < 2:
        return {}
    width = max(len(r) for r in rows)

    def share(index, test):
        values = [r[index] for r in rows if index < len(r) and r[index]]
        return (sum(1 for v in values if test(v)) / len(rows)) if values else 0.0

    def is_ref(value):
        refs = parse_exhibits(value)
        return bool(refs) and refs[0]["span"][0] == 0

    id_col = max(range(width), key=lambda i: share(i, is_ref))
    if share(id_col, is_ref) < MIN_ID_SHARE:
        return {}
    columns = {"id": id_col}
    dates = [(share(i, lambda v: bool(DATE_RE.search(v))), i) for i in range(width) if i != id_col]
    if dates and max(dates)[0] >= 0.5:
        columns["date"] = max(dates)[1]
    text_cols = [i for i in range(width) if i not in columns.values()
                 and share(i, lambda v: bool(re.search(r"[가-힣]{2,}", v))) >= 0.5]
    if not text_cols:
        return {}
    columns["name"] = text_cols[0]
    if len(text_cols) >= 2:
        columns["purpose"] = text_cols[-1]
    if len(text_cols) >= 3:
        columns["author"] = text_cols[1]
    amount = [i for i in range(width) if i not in columns.values() and share(i, lambda v: bool(re.search(r"\d[\d,]{3,}\s*원", v))) >= 0.5]
    if amount:
        columns["amount"] = amount[0]
    return columns


# 목록 줄이 아닌 것: 날짜만 있는 줄, 서명·첨부·당사자 줄, 번호 머리말로 시작하는 새 항목
_NOT_CONTINUATION_RE = re.compile(r"^\s*(?:(?:19|20)\d{2}\s*\.|첨\s*부|위\s|원\s*고|피\s*고|대\s*리\s*인|귀\s*중|"
                                  r"\d{1,2}\s*[.)]|[가-하]\s*[.)]|[①-⑳]|[■□▶-]|입\s*증\s*방\s*법|증\s*거\s*목\s*록)")
# 증거 목록 구역의 머리글: 공용 부품의 것 하나를 쓴다(옛 이름은 쓰던 곳을 위해 남긴다)
_EXHIBIT_SECTION_HEAD_RE = EXHIBIT_LIST_HEADING_RE


def _exhibit_lines(doc: NormalizedDocument) -> List[Dict[str, Any]]:
    """표가 없을 때: 문단 첫머리가 호증 번호인 목록(입증방법·증거설명 목록)을 행으로 읽는다.

    - 입증방법/첨부서류 구역(Section) 안의 항목은 제목에 '일부 발췌', '발췌본'이 있더라도
      정식 증거 목록으로 인정한다(FP-01 정밀화).
    - 본문 서술 구역에서 문장 중간에 참조되는 호증('중 발췌하여', '참조' 등)만 목록 정의에서 제외한다.
    """
    rows: List[Dict[str, Any]] = []
    reading = build_reading_text(doc)
    previous_was_item = False
    in_heading_section = False
    paragraphs = reading.text.split("\n")
    # 줄의 역할(목록 머리글 / 목록 줄 / 본문 언급 / 소제목)은 공용 부품이 정한다
    roles = exhibit_line_roles(paragraphs)

    for paragraph_index, paragraph in enumerate(paragraphs):
        stripped = paragraph.strip()
        if not stripped:
            continue

        role = roles[paragraph_index]
        if role == HEADING:
            in_heading_section = True
            previous_was_item = False
            continue
        if role == HEADING_TAIL:
            # 문단 끝에 머리글이 붙었다. 이 문단은 본문으로 읽고 다음 문단부터 목록 구역이다
            in_heading_section = True
        # 호증으로 시작하는 본문 소제목은 목록 줄이 아니다. 본문 문장(서증을 풀이하는 문장)은 옛 행동대로
        # 아래에서 가린다 — 목록 없이 문장으로 서증을 늘어놓는 서면이 있어서다.
        if role == SUBHEADING and not in_heading_section:
            previous_was_item = False
            continue
        # 머리글 아래이거나, 머리글 없이 목록 꼴 줄이 잇따르는 자리면 목록 구역이다
        in_exhibit_section = in_heading_section or role == ITEM

        # 앞머리의 번호/불릿(예: '1. ', '5. ', '- ', '가. ')을 정규화하여 호증 시작 판별
        lead = leading_exhibit(stripped)
        is_leading_exhibit = lead is not None
        cand_text = lead[1] if lead else stripped

        raw_items = split_items(cand_text) if is_leading_exhibit else []
        items = []
        for ref, rest in raw_items:
            rest_s = rest.strip()
            if (
                re.match(r"^(?:[이가은는을를에와과도만]|에서|으로|부터|까지|보다)(?:\s|$)", rest_s)
                and (
                    _EXHIBIT_REF_SENTENCE_RE.search(rest_s)
                    or re.search(r"(?:나열되어|기재되어|제출되어|있으며|한다|하였다|였다|된다|되었다)[.,]?\s*$", rest_s)
                    or re.search(r"(?:나열되어|기재되어|제출되어)", rest_s)
                )
            ):
                continue
            # 입증방법 구역 안이면 제목에 '발췌'가 있어도 정식 목록으로 수용
            if in_exhibit_section:
                items.append((ref, rest))
            else:
                # 본문 서술 영역에서는 서술형 참조 표현이 있으면 목록 정의에서 제외
                if _EXHIBIT_REF_SENTENCE_RE.search(rest) or _EXHIBIT_REF_SENTENCE_RE.search(stripped):
                    continue
                # 날짜가 있거나 번호형 목록 구조(예: '1. 갑 제5호증')이면 본문 영역이라도 수용
                if DATE_RE.search(rest) or re.match(r"^\d+[\.\)]", stripped):
                    items.append((ref, rest))
                else:
                    # 명백한 서술 문장이 이어지는 경우 본문 참조로 간주
                    if len(rest) > 20 and any(v in rest for v in ("하였다", "바와 같이", "살피건대", "주장한다")):
                        continue
                    items.append((ref, rest))

        if not items:
            if (previous_was_item and rows and stripped and len(stripped) <= 40 and not DATE_RE.search(stripped)
                    and not _NOT_CONTINUATION_RE.match(stripped) and not parse_exhibits(stripped)):
                group = rows[-1].get("line_group")
                for row in rows:
                    if row.get("line_group") == group and not row.get("date"):
                        row["name"] = (row["name"] + join_separator(row["name"], stripped) + stripped).strip()
                continue
            previous_was_item = False
            continue
        previous_was_item = True
        for index, (ref, rest) in enumerate(items):
            found = DATE_RE.search(rest)
            name = rest[:found.start()].strip() if found else rest
            tail = rest[found.end():].strip() if found else ""
            rows.append(_row({"id": ref["label"], "name": name, "date": found.group(0) if found else "",
                              "date_role": delivery_role(rest, found.end()) if found else "",
                              "author": tail, "purpose": tail}, ref, table_ref=None, page=None, from_lines=True,
                             in_section=in_exhibit_section, role=role,
                             line_group=(paragraph_index, ref["span"])))
    return rows
