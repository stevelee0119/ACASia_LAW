"""'확인하지 못한 항목'의 기준과 유형(TK-270).

공식 원문으로 확인했고 남은 것이 사건 적용 판단뿐이면 미확인이 아니다. 모든 사건에서 사람이 정하는 일이라
따로 적지 않는다. 진행 상태·배포 판정·집계·보고서가 모두 이 한 기준을 쓴다. 화면(app.js UNVERIFIED_CAUSES)은
같은 유형 이름을 쓰며, 두 목록이 어긋나지 않는지는 tests/test_tk270_unverified_screen.py가 확인한다.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Optional

# (열쇠, 유형 이름, 할 일)
TYPES = (
    ("notfound", "공개 DB 조회 범위에 없음",
     "공식 DB가 모든 재판·결정을 싣지는 않으므로 없는 근거라고 단정할 수 없습니다. 판결문·결정문 사본으로 실제 있는지 확인하세요."),
    ("number", "사건번호가 없거나 조회 경로가 없어 찾지 못함",
     "서면에 적힌 정보만으로는 공식 DB에서 찾을 수 없습니다. 사건번호·안건번호와 원문 제출을 요구하세요."),
    ("content", "인용 내용을 원문과 대조하지 못함", "근거가 있다는 것은 확인했습니다. 인용한 문구가 원문과 같은지 확인하세요."),
    ("date", "적용 기준일 미입력", "프로젝트 편집에서 적용법령 기준일(사건 발생일 등)을 입력한 뒤 다시 검증하세요."),
    ("effective", "사건 당시 시행 중인 조문인지 확인하지 못함", "인용한 조문의 시행일이 사건 기준일 전인지 확인하세요."),
    ("connection", "외부 출처 연결 장애·시간 초과", "잠시 뒤 ‘다시 검증’을 누르세요. 반복되면 관리자에게 알리세요."),
    ("budget", "문서의 외부 조회 시간 한도 소진", "출처 장애가 아닙니다. 인용이 많은 서면은 나누어 검증하세요."),
    ("key", "출처 접속 키 미설정·권한 없음", "관리자가 해당 출처의 접속 키를 서버에 설정해야 합니다."),
    ("unsupported", "검증 경로가 없는 인용 유형", "해당 인용은 원문을 직접 확인하세요."),
    ("page", "스캔 쪽의 글자를 읽지 못함(OCR)", "원본 화질을 높이거나 글자가 들어 있는 PDF·DOCX로 다시 올리세요."),
    ("body", "문서 본문을 추출하지 못함", "암호·손상 여부를 확인하고 PDF·DOCX·HWPX 등 다른 형식으로 다시 올리세요."),
    ("engine", "검사 단계가 오류로 끝남", "‘다시 검증’을 누르세요. 반복되면 관리자에게 알리세요."),
    ("reference", "참고자료(Drive) 대조를 마치지 못함", "참고자료 대조는 보조 의견입니다. 공식 원문 확인 결과에는 영향이 없습니다."),
    ("extra", "관련 법조문·판례 변경 추가 조회를 마치지 못함", "인용 자체의 확인 결과에는 영향이 없습니다. 필요하면 다시 검증하세요."),
    ("other", "그 밖의 사유", "아래 기록에서 사유를 확인하세요."),
)
# 확인은 끝났고 법률 적용 판단만 남았다는 설명. 이 설명만 남은 항목은 미확인이 아니다.
_APPLIES = re.compile(r"사건 적용|적용성|법률 적용 결론|부칙·경과조치|기준일·조문 시행일 또는 부분 시행 조건"
                      r"|사건 특정 기준일\(|내용이 개정됐다")
_OLD_SUPPLEMENT = re.compile(r"\s*\(부칙 내용:.*?\.\.\.\)", re.S)


def _notes(item: Dict[str, Any]) -> List[str]:
    reason = _OLD_SUPPLEMENT.sub("", str(item.get("reason") or ""))
    return [n.strip() for n in reason.split(";") if n.strip()]


def truly_unverified(item: Any) -> bool:
    """실제로 확인하지 못한 항목인가."""
    if not isinstance(item, dict):
        return True
    if (item.get("revision") or {}).get("status") == "UNKNOWN":
        return True
    status, scope = str(item.get("status") or ""), item.get("scope")
    if item.get("kind") == "applicability" or status == "VERIFIED":
        return False
    # scope는 옛 결과에서 검토 기준일 묶음(incident·issue)으로 덮여 있을 수 있어 확인 상태를 먼저 본다.
    confirmed = status == "PARTIALLY_VERIFIED" or (not status and scope == "PARTIAL")
    return not confirmed or not all(_APPLIES.search(n) for n in _notes(item))


def unverified_type(item: Dict[str, Any]) -> str:
    kind, reason = item.get("kind"), str(item.get("reason") or "")
    lookup = item.get("source_lookup") or {}
    fixed = {"page": "page", "document": "body", "document_body": "body", "engine": "engine",
             "reference_review": "reference", "reference_library": "reference",
             "related_authority": "extra", "precedent_change": "extra"}
    if kind in fixed:
        return fixed[kind]
    if (item.get("revision") or {}).get("status") == "UNKNOWN":
        return "connection"
    for key, hit in (
        ("unsupported", item.get("status") == "SKIPPED" or "지원하지 않습니다" in reason),
        ("key", re.search(r"OC가 없거나|키|권한|401|403", re.sub(r"시도:.*", "", reason))),
        ("budget", lookup.get("budget_exhausted")),
        ("connection", lookup.get("retryable") or re.search(
            r"재조회|시간 한도|시간 초과|보류|연결|응답을 확보하지 못|TIMEOUT|RATE_LIMITED|조회 불가\(", reason)),
        ("date", "기준일이 입력되지 않았다" in reason),
        ("number", re.search(r"정확한 안건·사건번호|사건번호를 식별하지 못|공식 조회 경로가 없다|별도 공식 API 대상", reason)),
        ("content", re.search(r"대조하지 않았다|원문 대조가 더 필요|인용 대조 불가|일부만 포함", reason)),
        ("effective", re.search(r"시행 중이었는지|시행기간|조문별 시행일", reason)),
        ("notfound", re.search(r"찾지 못|확인되지 않|확인하지 못했다 —|일치하는 기록|공식 기록이 없|미수록|미발견|NOT_FOUND|확인 불가", reason)),
    ):
        if hit:
            return key
    return "other"


def _target(item: Dict[str, Any]) -> str:
    name = " ".join(str(item.get("raw_text") or item.get("title") or "").split())
    return name or (f"{item['page']}쪽" if item.get("page") else "")


def _merged(items: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    counts: Dict[str, int] = {}
    for item in items:
        if name := _target(item):
            counts[name] = counts.get(name, 0) + 1
    return [{"name": n, "count": c} for n, c in sorted(counts.items(), key=lambda p: -p[1])]


def group_unverified(items: Iterable[Any]) -> List[Dict[str, Any]]:
    """유형별 묶음. 같은 대상은 한 번만 적고 횟수를 붙인다. 건수 합은 미확인 항목 수와 같다."""
    members: Dict[str, List[Dict[str, Any]]] = {}
    for item in items:
        if truly_unverified(item):
            item = item if isinstance(item, dict) else {"reason": str(item)}
            members.setdefault(unverified_type(item), []).append(item)
    return [{"key": key, "title": title, "action": action, "count": len(members[key]),
             "targets": _merged(members[key]),
             "reasons": list(dict.fromkeys(str(i.get("reason") or "") for i in members[key] if i.get("reason")))}
            for key, title, action in TYPES if key in members]


def revised_provisions(items: Iterable[Any]) -> List[Dict[str, Any]]:
    """사건 기준일 이후 내용이 바뀐 인용 조문(조문마다 한 줄)."""
    rows: Dict[str, Dict[str, Any]] = {}
    for item in items:
        revision: Optional[Dict[str, Any]] = (item.get("revision") or {}) if isinstance(item, dict) else {}
        if revision.get("status") == "CHANGED":
            name = _target(item) or "-"
            rows.setdefault(name, {"target": name, "count": 0, **revision})["count"] += 1
    return list(rows.values())
