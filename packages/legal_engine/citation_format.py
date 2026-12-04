"""인용 서지 형식 검사(v2 Phase 2). 공식 DB 조회 전에, DB와 무관하게 성립할 수 없는 표기를 확정한다.

보수성 원칙: DB에 없다는 이유만으로 '부존재'라고 하지 않는다. 대신 형식상 존재할 수 없는 표기는 DB와
무관하게 INVALID_FORMAT(A)으로 확정한다. 여기서 보는 것은 달력·연도 산술처럼 누구나 확인할 수 있는 사실과,
공식 재판예규로 확인한 사건부호표(config/legal_rules/case_codes.json)에 적힌 것뿐이다. 표에 없거나 근거가
불확실한 조합은 판단하지 않는다(unknown).
"""
from __future__ import annotations

import re
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional

from packages.common.enums import CitationType

from .normalize import split_case_number

CASE_CODES_PATH = Path(__file__).resolve().parents[2] / "config" / "legal_rules" / "case_codes.yaml"
DATED_TYPES = (CitationType.CASE, CitationType.CONSTITUTIONAL, CitationType.INTERPRETATION,
               CitationType.ADMIN_APPEAL, CitationType.ADMIN_RULE)


@lru_cache(maxsize=1)
def case_code_table() -> Dict[str, Any]:
    """공식 재판예규 별표에서 옮긴 사건부호표(scripts/build_case_codes.py). 파일이 없으면 빈 표(판단하지 않음)."""
    try:
        import yaml

        return yaml.safe_load(CASE_CODES_PATH.read_text(encoding="utf-8")) or {}
    except (OSError, ValueError, ImportError):
        return {}


LEVEL_FAMILY = {"SUPREME": "대법원", "FIRST": "하급법원", "APPELLATE": "하급법원"}


def court_family(court: str) -> Optional[str]:
    """문서에 적힌 법원 → 대법원 / 헌법재판소 / 행정심판 / 하급법원. 알 수 없으면 None."""
    name = (court or "").replace(" ", "")
    if not name:
        return None
    if "대법원" in name:
        return "대법원"
    if "헌법재판소" in name:
        return "헌법재판소"
    if "행정심판" in name or "행심" in name:
        return "행정심판"
    if name.endswith("법원") or "법원" in name or name.endswith("지원"):
        return "하급법원"
    return None


def code_court_family(code: str) -> Optional[str]:
    """사건부호가 가리키는 법원 종류. 표에 없거나 여러 법원에 쓰이는 부호는 None(unknown)."""
    if code == "행심":
        return "행정심판"
    table = case_code_table()
    if code in (table.get("constitutional_codes") or {}):
        return "헌법재판소"
    entry = (table.get("codes") or {}).get(code)
    return LEVEL_FAMILY.get((entry or {}).get("level")) if entry else None


_HIGH_COURT_FORBIDDEN_CODES = frozenset({
    "가합", "가단", "가소", "고합", "고단", "고정", "고약", "고약전",
    "구합", "구단", "드합", "드단", "차", "차전",
})
_DISTRICT_COURT_FORBIDDEN_CODES = frozenset({"누"})
_ADMIN_COURT_FORBIDDEN_CODES = frozenset({
    "가합", "가단", "가소", "나", "다", "고합", "고단", "고정", "고약", "고약전", "노", "도", "누", "두", "허",
})
_PATENT_COURT_FORBIDDEN_CODES = frozenset({
    "가합", "가단", "가소", "나", "다", "고합", "고단", "고정", "고약", "고약전", "노", "도", "구합", "구단", "누", "두",
})
_ORDER_ONLY_CODES = frozenset({"차", "차전", "고약", "고약전"})


def _court_established_min_year(court_name: str, code: str) -> Optional[Tuple[int, str]]:
    c = (court_name or "").replace(" ", "")
    if "헌법재판소" in c or code.startswith("헌"):
        return 1988, "헌법재판소(1988. 9. 1. 개원)"
    if "특허법원" in c or code == "허":
        return 1998, "특허법원(1998. 3. 1. 개원)"
    if "행정법원" in c or code in ("구합", "구단"):
        return 1998, "서울행정법원(1998. 3. 1. 개원)"
    if "서울회생법원" in c:
        return 2017, "서울회생법원(2017. 3. 1. 개원)"
    if "수원회생법원" in c or "부산회생법원" in c:
        return 2023, f"{c}(2023. 3. 1. 개원)"
    if "대법원" in c or c.endswith("법원"):
        return 1948, "대한민국 법원(1948년 사법부 수립)"
    return None


def _court_code_violations(citation: Any, code: str, year: int,
                           official_record: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    table = case_code_table()
    source = table.get("source") or {}
    written = court_family(citation.court or "")
    inferred = code_court_family(code)
    court_compact = (citation.court or "").replace(" ", "")
    kind_norm = re.sub(r"\s+", "", str(getattr(citation, "case_kind", None) or ""))
    constitutional = table.get("constitutional_codes") or {}
    if written == "헌법재판소" and constitutional and code not in constitutional:
        # 헌법재판소 사건은 「헌법재판소 사건의 접수에 관한 규칙」 제8조 제3항의 부호(헌가·헌나·…)만 쓴다. 민사·형사 일반 부호가
        # 사건부호표에 없더라도(unknown) 헌법재판소 표시와 '헌' 부호가 아닌 조합은 이 규칙만으로 성립이 불가능하다.
        basis = table.get("constitutional_source") or {}
        return [_with_actual_court({
            "rule_id": "FMT.COURT_CODE_MISMATCH", "field": "court", "value": f"{citation.court} {code}",
            "kind": "COURT_CODE", "inferred_court": inferred or "법원(헌법재판소 외)",
            "reason": (f"헌법재판소 사건부호는 {'·'.join(constitutional)}뿐이다(근거: {basis.get('title', '헌법재판소 사건부호표')}). "
                       f"'{code}'는 헌법재판소 사건부호가 아니므로 문서의 '{citation.court}' 표시와 맞지 않는다"),
            "source_url": basis.get("url")}, official_record, lambda actual: court_family(actual) != "헌법재판소")]
    entry = (table.get("codes") or {}).get(code) or {}
    exclusive = entry.get("exclusive_court")
    if exclusive and written == "하급법원" and exclusive not in court_compact:
        # 전속 관할 부호(예: 특허1심 '허' → 특허법원): 하급법원끼리라도 다른 법원 표시와는 맞지 않는다
        basis = (table.get("exclusive_court_basis") or {}).get(exclusive) or {}
        return [_with_actual_court({
            "rule_id": "FMT.COURT_CODE_MISMATCH", "field": "court", "value": f"{citation.court} {code}",
            "kind": "COURT_CODE", "inferred_court": exclusive,
            "reason": (f"사건부호 '{code}'는 {entry.get('case_type', '')} 부호로 {exclusive} 사건에만 붙는다"
                       f"(근거: {basis.get('title', exclusive + ' 관할')}). 문서는 {citation.court}로 적었다"),
            "source_url": basis.get("url")}, official_record, lambda actual: exclusive in str(actual).replace(" ", ""))]

    # 심급·전문법원–사건부호 비호환 (고등법원 vs 1심 부호, 지방법원 vs 행정항소심 '누', 행정/특허법원 vs 민·형사 부호)
    if written == "하급법원":
        if "고등법원" in court_compact and code in _HIGH_COURT_FORBIDDEN_CODES:
            return [{
                "rule_id": "FMT.COURT_CODE_MISMATCH", "field": "court", "value": f"{citation.court} {code}",
                "kind": "COURT_CODE", "inferred_court": "지방법원/가정법원/행정법원(1심)",
                "reason": f"사건부호 '{code}'는 1심 전용 부호이므로 항소심인 '{citation.court}' 표시와 맞지 않는다",
            }]
        if ("지방법원" in court_compact or court_compact.endswith("지원")) and code in _DISTRICT_COURT_FORBIDDEN_CODES:
            return [{
                "rule_id": "FMT.COURT_CODE_MISMATCH", "field": "court", "value": f"{citation.court} {code}",
                "kind": "COURT_CODE", "inferred_court": "고등법원",
                "reason": f"사건부호 '{code}'는 고등법원 행정 항소심 전속 부호이므로 '{citation.court}' 표시와 맞지 않는다",
            }]
        if "행정법원" in court_compact and code in _ADMIN_COURT_FORBIDDEN_CODES:
            return [{
                "rule_id": "FMT.COURT_CODE_MISMATCH", "field": "court", "value": f"{citation.court} {code}",
                "kind": "COURT_CODE", "inferred_court": inferred or "일반 민사/형사 법원",
                "reason": f"사건부호 '{code}'는 '{citation.court}'의 행정 1심 관할 부호가 아니다",
            }]
        if "특허법원" in court_compact and code in _PATENT_COURT_FORBIDDEN_CODES:
            return [{
                "rule_id": "FMT.COURT_CODE_MISMATCH", "field": "court", "value": f"{citation.court} {code}",
                "kind": "COURT_CODE", "inferred_court": inferred or "일반 민사/형사 법원",
                "reason": f"사건부호 '{code}'는 '{citation.court}' 관할 부호가 아니다",
            }]
        if "전원합의체" in kind_norm:
            return [{
                "rule_id": "FMT.EN_BANC_COURT_MISMATCH", "field": "case_kind", "value": f"{citation.court} {kind_norm}",
                "kind": "COURT_CODE", "inferred_court": "대법원",
                "reason": f"전원합의체 재판은 대법원(또는 헌법재판소 전원재판부)에서만 이루어지므로 '{citation.court}' 표시와 맞지 않는다",
            }]

    if not written or not inferred or written == inferred:
        return []
    meaning = entry.get("case_type") or (table.get("constitutional_codes") or {}).get(code) or ""
    until = entry.get("supreme_court_until_year")
    if until and written == "대법원":
        if year <= int(until) or year <= int(entry.get("supreme_court_unknown_until_year") or until):
            return []  # 그 시기 대법원도 이 부호를 썼거나, 경계 연도라 판단하지 않는다
        return [{"rule_id": "FMT.CODE_OUT_OF_PERIOD", "field": "case_number", "value": f"{year}{code}",
                 "kind": "COURT_CODE", "inferred_court": inferred,
                 "reason": f"대법원 사건부호로 '{code}'는 {until}년까지 접수된 사건에만 쓰였다"
                           f"(현행 예규상 '{code}'는 {meaning})", "source_url": source.get("url")}]
    if entry.get("source") == "SUPPLEMENT":
        # 현행 별표 제공 파일에 없어 연혁본 별표에서 보충한 부호: 근거로 그 연혁본 버전을 적는다
        source = table.get("supplement_source") or source
    basis = source.get("title", "사건부호표") + (f", {source['version']}" if source.get("version") else "")
    reason = (f"사건부호 '{code}'는 {meaning or inferred + ' 사건'} 부호로 {inferred} 사건에 붙는다. "
              f"문서는 {citation.court}로 적었다(근거: {basis})")
    violation = {"rule_id": "FMT.COURT_CODE_MISMATCH", "field": "court", "value": f"{citation.court} {code}",
                 "kind": "COURT_CODE", "inferred_court": inferred, "reason": reason,
                 "source_url": source.get("url")}
    return [_with_actual_court(violation, official_record, lambda actual: court_family(actual) == inferred)]


def _with_actual_court(violation: Dict[str, Any], official_record: Optional[Dict[str, Any]], matches) -> Dict[str, Any]:
    """부호가 가리키는 법원의 DB로 다시 찾은 기록이 있으면 '법원 표시 오류(실제: ○○ 판결)'로 알린다."""
    actual = (official_record or {}).get("court")
    if actual and matches(actual):
        kind = (official_record or {}).get("case_kind") or "판결"
        violation["actual_court"] = actual
        violation["reason"] += f". 법원 표시 오류(실제: {actual} {kind.replace('전원합의체 ', '')})"
    return violation


def _decision(citation: Any) -> tuple:
    """추출한 선고·결정·회신일 → (date 또는 None, 문서 표기, 달력에 없는지)."""
    value = citation.decision_date or ""
    m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", value)
    if not m:
        raw = getattr(citation, "raw_text", None) or getattr(citation, "text", None) or ""
        rm = re.search(r"((?:19|20)\d{2})\.\s*(\d{1,2})\.\s*(\d{1,2})\.?", raw)
        if not rm:
            return None, None, False
        y, mo, d = (int(g) for g in rm.groups())
    else:
        y, mo, d = (int(g) for g in m.groups())
    written = f"{y}. {mo}. {d}."
    try:
        return date(y, mo, d), written, False
    except ValueError:
        return None, written, True


def format_violations(citation: Any, *, today: Optional[date] = None,
                      official_record: Optional[Dict[str, Any]] = None,
                      filing_date: Optional[date] = None) -> List[Dict[str, Any]]:
    """형식상 성립할 수 없는 사유 목록. 비어 있으면 형식 위반 없음(존재 확인과는 별개).

    official_record: 공식 기록이 이 사건번호를 확인한 경우, 시계·연도 산술 규칙(미래 날짜, 선고연도<접수연도)은
    적용하지 않고 공식 기록과의 대조에 맡긴다. 달력에 없는 날짜는 어떤 기록으로도 성립하지 않으므로 그대로 본다.
    """
    today = today or date.today()
    out: List[Dict[str, Any]] = []
    # 공식 기록이 이 사건번호를 확인했으면 시계에 기댄 규칙(미래 날짜·연도, 선고연도<접수연도)은 쓰지 않는다.
    # 날짜 차이는 공식 기록과의 메타데이터 대조가 따로 보고한다.
    confirmed = bool(official_record)
    if citation.type not in DATED_TYPES:
        return out
    decided, written, impossible = _decision(citation)
    if impossible:
        out.append({"rule_id": "FMT.DATE_NOT_ON_CALENDAR", "kind": "DATE", "field": "date", "value": written,
                    "reason": f"'{written}'은(는) 달력에 없는 날짜다"})
    elif decided and decided > today and not confirmed:
        out.append({"rule_id": "FMT.FUTURE_DATE", "kind": "DATE", "field": "date", "value": written,
                    "reason": f"'{written}'은(는) 아직 오지 않은 날짜다"})
    elif decided and filing_date and decided > filing_date and not confirmed:
        out.append({"rule_id": "FMT.DECIDED_AFTER_DOCUMENT_DATE", "kind": "DATE", "field": "date", "value": written,
                    "reason": f"선고일({written})이 서면 작성일({filing_date.isoformat()})보다 미래다"})
    if citation.type not in (CitationType.CASE, CitationType.CONSTITUTIONAL):
        return out
    parts = split_case_number(citation.canonical_case_number or citation.case_number or "")
    if not parts:
        return out
    year, code, _serial = parts
    full_year = int(year) if len(year) == 4 else 1900 + int(year)
    if full_year > today.year and not confirmed:
        out.append({"rule_id": "FMT.FUTURE_CASE_YEAR", "kind": "YEAR", "field": "case_number", "value": year,
                    "reason": f"사건번호의 접수연도({full_year})가 아직 오지 않았다"})
    est_info = _court_established_min_year(getattr(citation, "court", None) or "", code)
    if est_info and not confirmed:
        min_year, est_label = est_info
        if full_year < min_year or (decided and decided.year < min_year):
            out.append({
                "rule_id": "FMT.BEFORE_COURT_ESTABLISHED", "kind": "YEAR", "field": "case_number", "value": year,
                "reason": f"{est_label} 이전 시점({full_year if full_year < min_year else decided.year}년)의 재판·사건번호는 성립이 불가능하다",
            })
    if decided and decided.year < full_year and not confirmed:
        out.append({"rule_id": "FMT.DECIDED_BEFORE_FILED", "kind": "YEAR", "field": "date", "value": written,
                    "reason": f"선고연도({decided.year})가 사건번호의 접수연도({full_year})보다 앞선다"})
    out += _court_code_violations(citation, code, full_year, official_record)
    out += _trial_kind_violations(citation, code)
    return out


_DECISION_ONLY_CODES = frozenset({
    "라", "마", "그", "로", "모", "부", "아", "스", "즈",
    "카", "카합", "카단", "카기", "재마", "재라", "재모", "재로",
    "감로", "감모", "초사", "초기",
})
_JUDGMENT_ONLY_CODES = frozenset({
    "가합", "가단", "가소", "나", "다",
    "고합", "고단", "노", "도",
    "구합", "구단", "누", "두",
})


def _trial_kind_violations(citation: Any, code: str) -> List[Dict[str, Any]]:
    """사건부호가 결정 전용인지 판결 전용인지에 따라 재판유형(판결/결정/명령) 불일치를 검출한다."""
    kind_raw = getattr(citation, "case_kind", None) or ""
    kind_norm = re.sub(r"\s+", "", str(kind_raw))
    if not kind_norm:
        return []
    table = case_code_table()
    constitutional = set((table.get("constitutional_codes") or {}).keys())
    decision_codes = _DECISION_ONLY_CODES | constitutional
    if code in (decision_codes | _ORDER_ONLY_CODES) and "판결" in kind_norm and "결정" not in kind_norm and "명령" not in kind_norm:
        return [{
            "rule_id": "FMT.TRIAL_KIND_MISMATCH",
            "kind": "TRIAL_KIND",
            "field": "case_kind",
            "value": f"{code} {kind_raw}",
            "reason": f"사건부호 '{code}'는 결정(또는 명령) 사건 부호이므로 '{kind_raw}' 표기와 맞지 않는다",
        }]
    if code in _JUDGMENT_ONLY_CODES and ("결정" in kind_norm or "명령" in kind_norm) and "판결" not in kind_norm:
        return [{
            "rule_id": "FMT.TRIAL_KIND_MISMATCH",
            "kind": "TRIAL_KIND",
            "field": "case_kind",
            "value": f"{code} {kind_raw}",
            "reason": f"사건부호 '{code}'는 본안 판결 사건 부호이므로 '{kind_raw}' 표기와 맞지 않는다",
        }]
    return []

