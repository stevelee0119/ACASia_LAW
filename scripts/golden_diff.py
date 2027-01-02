#!/usr/bin/env python3
"""결과 동등 확인 — 구조만 옮기는 변경이 검증 결과를 바꾸지 않았는지 본다.

구조 개편 계획(docs/architecture/REFACTORING_PLAN.md 4.1절)의 '옮기기' 단계 수용 기준이다.
같은 입력을 기준 코드와 대상 코드로 오프라인에서 돌려, 보고서 자료 전체를 글자 그대로 비교한다.

  python scripts/golden_diff.py check --base origin/main        # 기준 커밋과 지금 작업 트리 비교
  python scripts/golden_diff.py snapshot --out 결과.json         # 지금 코드의 결과만 저장
  python scripts/golden_diff.py compare 기준.json 대상.json      # 저장한 두 결과 비교

- 실행마다 달라지는 값(식별자·시각·걸린 시간)은 지운 뒤 비교한다. 식별자는 처음 나온 순서의 번호로
  바꿔 서로 가리키는 관계는 남긴다.
- 은퇴·holdout 세트의 차이는 문장을 찍지 않고 규칙·유형과 건수만 찍는다.
- 규칙 이름만 바꾸는 단계는 `--rename 대응표.json`(옛 이름 → 새 이름)을 주면 그 차이는 같다고 본다.
- 차이가 있으면 종료 코드 1.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"

MIME = {
    ".pdf": "application/pdf",
    ".txt": "text/plain",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".hwpx": "application/hwp+zip",
    ".png": "image/png",
}

# 문장을 찍지 않는 묶음(봉인 규칙: 집계만)
SEALED_MARKERS = ("retired_sealed", "holdout")

# 실행마다 달라지는 칸. 값째로 지운다.
VOLATILE_KEYS = frozenset({
    "started_at", "finished_at", "created_at", "generated_at", "checked_at", "retrieved_at", "fetched_at",
    "elapsed_ms", "elapsed_seconds", "duration_ms", "duration_seconds", "seconds", "wall_seconds",
    "latency_ms", "timings", "stage_seconds", "stage_timings",
    # 돌린 날짜. 한국 자정을 걸친 두 실행이 이 칸만으로 달라졌다(2027-01-03). 날짜에 따라 달라지는 판정은 그대로 비교된다.
    "current_date",
})
# 난수 식별자: `F_…`·`CIT_…`(12자). `AUTH_CIT_…`처럼 앞말이 붙은 것은 끝의 `CIT_…`만 바꿔 같은 번호를 가리키게 한다.
# 난수 식별자에서 만든 `source-…`(24자)·`REQ_…`(10자)도 같이 바꾼다.
ID_RE = re.compile(r"([A-Z]+_|(?<![A-Za-z0-9])[a-z]{2,12}-)([0-9a-z]{12}|[0-9a-f]{24}|[0-9a-f]{10})(?![0-9A-Za-z])")
# 난수 식별자 순서에 따라 차례가 달라지는 칸. 다른 칸을 먼저 읽어 번호를 정한 뒤에 읽는다.
LATE_KEYS = ("engine_data",)
STAMP_RE = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})?")
# 코드가 바뀌면 늘 달라지는 칸(코드 지문). 결과가 아니라 '어느 코드로 돌렸나'의 기록이라 비교에서 뺀다.
CODE_FINGERPRINT = (r"^/verification_key$", r"^/run_manifest/implementation(/|$)")
# 지적의 신원으로 쓰는 칸(차이를 사람이 읽을 때만 쓴다. 비교는 전체 칸으로 한다)
FINDING_BRIEF = ("type", "status", "evidence_grade", "advisory_only", "engine")


# ---------------------------------------------------------------- 입력 묶음

def default_groups(fixtures: Path = FIXTURES) -> List[Tuple[str, List[Path]]]:
    """(묶음 이름, 문서 경로들). 묶음 하나가 프로젝트 하나로 돈다(문서 간 점검 포함)."""
    groups: List[Tuple[str, List[Path]]] = []

    def testset(path: Path) -> None:
        truth = path / "ground_truth.json"
        if not truth.is_file():
            return
        documents = json.loads(truth.read_text(encoding="utf-8")).get("documents") or {}
        files = [path / spec["file"] for spec in documents.values() if (path / spec["file"]).is_file()]
        if files:
            groups.append((str(path.relative_to(fixtures)), files))

    testset(fixtures / "legal_verifier_testset")
    testset(fixtures / "holdout")
    retired = fixtures / "retired_sealed"
    for path in sorted(retired.iterdir()) if retired.is_dir() else []:
        testset(path)
    for name in ("rag_controls", "online/tk180", "online/timeline022"):
        files = _documents_in(fixtures / name)
        if files:
            groups.append((name, files))
    # 낱개 문서는 하나씩 돈다
    for path in _documents_in(fixtures) + _documents_in(fixtures / "probes"):
        groups.append((str(path.relative_to(fixtures)), [path]))
    return groups


def _documents_in(folder: Path) -> List[Path]:
    if not folder.is_dir():
        return []
    return sorted(p for p in folder.iterdir()
                  if p.is_file() and p.suffix.lower() in MIME and p.name.lower() != "readme.txt")


def extra_group(path: Path) -> Tuple[str, List[Path]]:
    path = path.resolve()
    if path.is_file():
        return (f"추가/{path.name}", [path])
    return (f"추가/{path.name}", _documents_in(path))


# ---------------------------------------------------------------- 실행

def _doc_key(name: str) -> str:
    stem = Path(name).stem
    match = re.match(r"^([A-Za-z]{1,6}-?\d{1,3})", stem)
    return match.group(1) if match else stem[:40]


def run_group(files: List[Path]) -> Dict[str, Any]:
    """묶음 하나를 돌려 보고서 자료를 만든다. 코드는 sys.path 맨 앞의 저장소에서 읽는다."""
    from packages.audit_engine import AuditChain
    from packages.report_engine.exporters import to_payload
    from packages.verification_engine import DocumentInput, ProjectContext, VerificationPipeline

    documents = []
    used: Counter = Counter()
    for path in files:
        key = _doc_key(path.name)
        used[key] += 1
        document_id = key if used[key] == 1 else f"{key}-{used[key]}"
        documents.append(DocumentInput(
            document_id=document_id, path=str(path), filename=path.name,
            mime_type=MIME.get(path.suffix.lower(), ""), sha256=hashlib.sha256(path.read_bytes()).hexdigest()))
    pipeline = VerificationPipeline(audit=AuditChain())
    result = pipeline.run("golden", ProjectContext(project_id="golden"), documents)
    payload = to_payload(result)
    payload["scores"] = result.scores
    return json.loads(json.dumps(payload, ensure_ascii=False, default=str))


def normalize(value: Any) -> Any:
    """실행마다 달라지는 값을 지운다. 식별자는 처음 나온 순서의 번호로 바꾼다."""
    seen: Dict[str, str] = {}
    counts: Counter = Counter()

    def ident(match: "re.Match[str]") -> str:
        token = match.group(0)
        if token not in seen:
            prefix = match.group(1).rstrip("_-")
            counts[prefix] += 1
            seen[token] = f"{prefix}#{counts[prefix]}"
        return seen[token]

    def text(raw: str) -> str:
        return STAMP_RE.sub("<시각>", ID_RE.sub(ident, raw))

    def walk(node: Any) -> Any:
        if isinstance(node, dict):
            keys = [key for key in node if key not in VOLATILE_KEYS]
            keys = [key for key in keys if key not in LATE_KEYS] + [key for key in keys if key in LATE_KEYS]
            return {text(str(key)): walk(node[key]) for key in keys}
        if isinstance(node, list):
            return [walk(item) for item in node]
        if isinstance(node, str):
            return text(node)
        return node

    return _canonical_graph(walk(value))


def _canonical_graph(node: Any) -> Any:
    """근거 그래프 분석의 묶음 번호는 난수 식별자 순서로 매겨진다. 번호를 버리고 '무엇이 한 묶음인가'만 남긴다."""
    if isinstance(node, list):
        return [_canonical_graph(item) for item in node]
    if not isinstance(node, dict):
        return node
    out = {key: _canonical_graph(item) for key, item in node.items()}
    analysis = out.get("evidence_graph_analysis")
    if isinstance(analysis, dict):
        clusters = analysis.get("dedup_clusters")
        if isinstance(clusters, list):
            analysis["dedup_clusters"] = sorted(
                ({"node_ids": sorted(map(str, c.get("node_ids") or [])),
                  "finding_ids": sorted(map(str, c.get("finding_ids") or []))} for c in clusters if isinstance(c, dict)),
                key=_canon)
        mapping = analysis.get("finding_to_component")
        if isinstance(mapping, dict):
            # 두 묶음에 걸친 지적은 먼저 나온 묶음에 배정되는데 그 순서가 난수 식별자 순이다(제품의 비결정성).
            # 어느 지적이 그래프에 올랐는지만 남긴다. 묶음 자체는 dedup_clusters로 비교한다.
            analysis["finding_to_component"] = sorted(map(str, mapping))
    return out


def snapshot(groups: Iterable[Tuple[str, List[Path]]], *, progress: bool = True) -> Dict[str, Any]:
    # OCR 한 번의 시간 한도(기본 30초)는 부하에 따라 넘기도 해서, 같은 코드의 결과가 실행마다 달라졌다(이미지 글 층이
    # 한쪽에만 생김 — 저장본 둘을 함께 돌렸을 때). 비교용 실행에서는 한도를 넉넉히 둔다. 밖에서 준 값이 있으면 그대로 쓴다.
    os.environ.setdefault("LV_OCR_TIMEOUT_SECONDS", "900")
    out: Dict[str, Any] = {}
    for name, files in groups:
        if progress:
            print(f"  돌리는 중: {name} (문서 {len(files)})", file=sys.stderr, flush=True)
        try:
            payload = normalize(run_group(files))
        except Exception as exc:  # 묶음 하나의 실패도 결과다(양쪽이 같이 실패해야 같다)
            payload = {"실행 오류": f"{type(exc).__name__}: {exc}"}
        # 제품 공통 머리말(용어집)은 묶음마다 같으므로 한 번만 둔다
        out[name] = payload
    return {"groups": out}


# ---------------------------------------------------------------- 비교

def _canon(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _rule_id(finding: Dict[str, Any]) -> str:
    return str(finding.get("rule_id") or (finding.get("confidence_features") or {}).get("rule_id") or "")


def _is_finding_list(value: Any) -> bool:
    return (isinstance(value, list) and bool(value)
            and all(isinstance(item, dict) and "finding_id" in item and "type" in item for item in value))


def _brief(finding: Dict[str, Any], sealed: bool) -> str:
    head = f"{_rule_id(finding) or '(이름 없음)'} " + "/".join(str(finding.get(key)) for key in FINDING_BRIEF)
    return head if sealed else f"{head} | {str(finding.get('title'))[:70]}"


def apply_rename(snapshot_data: Dict[str, Any], rename: Dict[str, str]) -> Dict[str, Any]:
    """옛 규칙 이름을 새 이름으로 바꾼 사본. 규칙 이름이 값으로 들어간 문자열만 통째로 바꾼다."""
    if not rename:
        return snapshot_data

    def walk(node: Any) -> Any:
        if isinstance(node, dict):
            return {key: walk(item) for key, item in node.items()}
        if isinstance(node, list):
            return [walk(item) for item in node]
        if isinstance(node, str):
            return rename.get(node, node)
        return node

    return walk(snapshot_data)


def drop_paths(node: Any, ignore: List["re.Pattern[str]"], path: str = "") -> Any:
    if not ignore:
        return node
    if isinstance(node, dict):
        return {key: drop_paths(item, ignore, f"{path}/{key}") for key, item in node.items()
                if not any(pattern.search(f"{path}/{key}") for pattern in ignore)}
    if isinstance(node, list):
        return [drop_paths(item, ignore, f"{path}/[]") for item in node]
    return node


def diff(base: Any, target: Any, path: str, sealed: bool, out: List[str], limit: int = 400) -> None:
    if len(out) >= limit:
        return
    if _is_finding_list(base) or _is_finding_list(target):
        _diff_findings(base or [], target or [], path, sealed, out)
        return
    if isinstance(base, dict) and isinstance(target, dict):
        for key in sorted(set(base) | set(target)):
            if key not in target:
                out.append(f"{path}/{key}: 대상에 없음")
            elif key not in base:
                out.append(f"{path}/{key}: 대상에 새로 생김")
            else:
                diff(base[key], target[key], f"{path}/{key}", sealed, out, limit)
        return
    if isinstance(base, list) and isinstance(target, list):
        if len(base) != len(target):
            out.append(f"{path}: 길이 {len(base)} → {len(target)}")
            return
        for index, (left, right) in enumerate(zip(base, target)):
            diff(left, right, f"{path}[{index}]", sealed, out, limit)
        return
    if base != target:
        if sealed or path.endswith(("/detail", "/excerpt", "/text")):
            out.append(f"{path}: 값이 다름")
        else:
            out.append(f"{path}: {str(base)[:80]!r} → {str(target)[:80]!r}")


def _diff_findings(base: List[Dict[str, Any]], target: List[Dict[str, Any]], path: str, sealed: bool,
                   out: List[str]) -> None:
    left, right = Counter(_canon(item) for item in base), Counter(_canon(item) for item in target)
    if left == right:
        if [_canon(item) for item in base] != [_canon(item) for item in target]:
            out.append(f"{path}: 지적 {len(base)}건의 순서만 다름")
        return
    gone, new = left - right, right - left
    out.append(f"{path}: 지적 {len(base)} → {len(target)}건 (사라짐 {sum(gone.values())}, 새로 생김 {sum(new.values())})")
    for label, bucket in (("  - 사라짐", gone), ("  + 새로 생김", new)):
        for line, count in sorted(Counter(_brief(json.loads(item), sealed) for item in bucket.elements()).items()):
            out.append(f"{label} ×{count}: {line}")


def compare(base: Dict[str, Any], target: Dict[str, Any], *, rename: Optional[Dict[str, str]] = None,
            ignore: Optional[List[str]] = None) -> List[str]:
    patterns = [re.compile(item) for item in (*CODE_FINGERPRINT, *(ignore or []))]
    base_groups = {name: drop_paths(payload, patterns)
                   for name, payload in (apply_rename(base, rename or {}).get("groups") or {}).items()}
    target_groups = {name: drop_paths(payload, patterns) for name, payload in (target.get("groups") or {}).items()}
    lines: List[str] = []
    for name in sorted(set(base_groups) | set(target_groups)):
        if name not in base_groups or name not in target_groups:
            lines.append(f"[{name}] 한쪽에만 있는 묶음")
            continue
        found: List[str] = []
        diff(base_groups[name], target_groups[name], "", any(mark in name for mark in SEALED_MARKERS), found)
        lines.extend(f"[{name}] {line}" for line in found)
    return lines


def summary(snapshot_data: Dict[str, Any]) -> str:
    groups = snapshot_data.get("groups") or {}
    findings = sum(len(doc.get("findings") or []) for payload in groups.values()
                   for doc in payload.get("documents") or [])
    project = sum(len(payload.get("project_findings") or []) for payload in groups.values())
    failed = sum(1 for payload in groups.values() if "실행 오류" in payload)
    return f"묶음 {len(groups)} · 문서 지적 {findings} · 프로젝트 지적 {project} · 실행 오류 {failed}"


# ---------------------------------------------------------------- 명령

def _clean_env() -> Dict[str, str]:
    env = {key: os.environ[key] for key in ("PATH", "HOME", "PLAYWRIGHT_BROWSERS_PATH", "TESSDATA_PREFIX", "LANG")
           if key in os.environ}
    env.update({"LV_ALLOW_NETWORK": "0", "LV_PSEUDONYM_SECRET": "ci-only-not-a-real-secret", "PYTHONHASHSEED": "0"})
    return env


def _snapshot_in(code_root: Path, out: Path, extra: List[str], only: List[str]) -> None:
    """code_root의 코드로 결과를 만든다. 입력은 늘 이 저장소의 것을 쓴다(양쪽이 같은 입력을 읽는다)."""
    command = [sys.executable, str(Path(__file__).resolve()), "snapshot", "--out", str(out),
               "--code-root", str(code_root)]
    for item in extra:
        command += ["--input", item]
    for item in only:
        command += ["--only", item]
    subprocess.run(command, check=True, cwd=str(code_root), env=_clean_env())


def _selected(extra: List[str], only: List[str]) -> List[Tuple[str, List[Path]]]:
    groups = default_groups() + [extra_group(Path(item)) for item in extra]
    if only:
        groups = [(name, files) for name, files in groups if any(token in name for token in only)]
    return groups


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("snapshot", "check"):
        cmd = sub.add_parser(name)
        cmd.add_argument("--input", action="append", default=[], help="더 돌릴 폴더·파일(저장소 밖 탐침 등)")
        cmd.add_argument("--only", action="append", default=[], help="이름에 이 글자가 든 묶음만")
        if name == "snapshot":
            cmd.add_argument("--out", required=True)
            cmd.add_argument("--code-root", default=str(ROOT))
        else:
            cmd.add_argument("--base", required=True, help="기준 커밋")
            cmd.add_argument("--rename", help="옛 규칙 이름 → 새 이름 JSON")
            cmd.add_argument("--ignore", action="append", default=[], help="비교에서 뺄 경로 정규식")
            cmd.add_argument("--keep", help="두 결과를 남길 폴더")
    cmp_cmd = sub.add_parser("compare")
    cmp_cmd.add_argument("base")
    cmp_cmd.add_argument("target")
    cmp_cmd.add_argument("--rename")
    cmp_cmd.add_argument("--ignore", action="append", default=[])
    args = parser.parse_args(argv)

    if args.command == "snapshot":
        sys.path.insert(0, str(Path(args.code_root).resolve()))
        data = snapshot(_selected(args.input, args.only))
        Path(args.out).write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        print(f"결과 저장: {summary(data)}")
        return 0

    rename = json.loads(Path(args.rename).read_text(encoding="utf-8")) if args.rename else None
    if args.command == "compare":
        base = json.loads(Path(args.base).read_text(encoding="utf-8"))
        target = json.loads(Path(args.target).read_text(encoding="utf-8"))
    else:
        keep = Path(args.keep) if args.keep else Path(tempfile.mkdtemp(prefix="golden_"))
        keep.mkdir(parents=True, exist_ok=True)
        worktree = Path(tempfile.mkdtemp(prefix="golden_base_"))
        subprocess.run(["git", "worktree", "add", "--detach", "--force", str(worktree), args.base],
                       check=True, cwd=str(ROOT), stdout=subprocess.DEVNULL)
        try:
            _snapshot_in(worktree, keep / "base.json", args.input, args.only)
        finally:
            subprocess.run(["git", "worktree", "remove", "--force", str(worktree)], cwd=str(ROOT),
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        _snapshot_in(ROOT, keep / "target.json", args.input, args.only)
        base = json.loads((keep / "base.json").read_text(encoding="utf-8"))
        target = json.loads((keep / "target.json").read_text(encoding="utf-8"))

    lines = compare(base, target, rename=rename, ignore=args.ignore)
    print(f"기준: {summary(base)}")
    print(f"대상: {summary(target)}")
    if not lines:
        print("결과 동등: 차이 0")
        return 0
    print(f"결과가 다르다: {len(lines)}줄")
    for line in lines:
        print("  " + line)
    return 1


if __name__ == "__main__":
    sys.exit(main())
