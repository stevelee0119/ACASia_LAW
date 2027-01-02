#!/usr/bin/env python3
"""구조 지표 — 제품 코드의 구조 부채를 세고, 기준선보다 늘면 실패한다.

구조 개편 계획(docs/architecture/REFACTORING_PLAN.md 8절)의 '늘지 못하게 막는다'를 맡는다.

  python scripts/structure_metrics.py            # 지금 값을 찍는다
  python scripts/structure_metrics.py --check    # 기준선(docs/architecture/structure_baseline.json)보다 늘면 종료 코드 1
  python scripts/structure_metrics.py --update   # 줄어든 값만 기준선에 반영한다(늘리지 않는다)

기준선을 올리려면(지표가 늘어도 되게 하려면) 파일을 직접 고치고 사용자 승인을 받는다.
"""
from __future__ import annotations

import argparse
import ast
import json
import re
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

ROOT = Path(__file__).resolve().parents[1]
BASELINE = ROOT / "docs" / "architecture" / "structure_baseline.json"
PRODUCT_DIRS = ("packages", "apps", "workers")
# 화면 스크립트(줄 수만 센다)
WEB_STATIC = Path("apps/web/static")


def product_files(root: Path = ROOT) -> List[Path]:
    files: List[Path] = []
    for name in PRODUCT_DIRS:
        base = root / name
        if base.is_dir():
            files += [p for p in base.rglob("*.py") if "__pycache__" not in p.parts]
    return sorted(files)


def _function_lengths(tree: ast.AST) -> List[Tuple[str, int]]:
    out = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            out.append((node.name, (node.end_lineno or node.lineno) - node.lineno + 1))
    return out


def _package_of(path: Path, root: Path) -> Optional[str]:
    parts = path.relative_to(root).parts
    if parts[0] == "packages" and len(parts) > 2:
        return parts[1]
    if parts[0] in ("apps", "workers"):
        return parts[0]
    return None


def _imported_packages(tree: ast.AST) -> Set[str]:
    """이 파일이 가져오는 최상위 묶음. 함수 안의 늦은 import도 센다(순환을 가리는 데 쓰이므로)."""
    found: Set[str] = set()
    for node in ast.walk(tree):
        names: Iterable[str] = ()
        if isinstance(node, ast.ImportFrom) and node.module and not node.level:
            names = (node.module,)
        elif isinstance(node, ast.Import):
            names = (alias.name for alias in node.names)
        for name in names:
            parts = name.split(".")
            if parts[0] == "packages" and len(parts) > 1:
                found.add(parts[1])
            elif parts[0] in ("apps", "workers"):
                found.add(parts[0])
    return found


def measure(root: Path = ROOT) -> Dict[str, Any]:
    files = product_files(root)
    lengths: List[Tuple[str, str, int]] = []
    over_1000: List[str] = []
    regex = 0
    graph: Dict[str, Set[str]] = defaultdict(set)
    upward: List[str] = []
    for path in files:
        text = path.read_text(encoding="utf-8")
        rel = str(path.relative_to(root))
        if text.count("\n") + 1 > 1000:
            over_1000.append(rel)
        tree = ast.parse(text)
        lengths += [(rel, name, size) for name, size in _function_lengths(tree)]
        regex += sum(1 for node in ast.walk(tree)
                     if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                     and isinstance(node.func.value, ast.Name) and node.func.value.id == "re"
                     and node.func.attr in ("compile", "search", "match", "fullmatch", "findall", "finditer",
                                            "sub", "subn", "split"))
        package = _package_of(path, root)
        if package:
            imported = _imported_packages(tree) - {package}
            graph[package] |= imported
            if package not in ("apps", "workers") and imported & {"apps", "workers"}:
                upward.append(rel)
    cycles = sorted({tuple(sorted((a, b))) for a, targets in graph.items() for b in targets
                     if a in graph.get(b, ())})
    static = root / WEB_STATIC
    scripts = sorted(static.glob("*.js")) if static.is_dir() else []
    largest_js = max((p.read_text(encoding="utf-8").count("\n") + 1 for p in scripts), default=0)
    return {
        "metrics": {
            "files_over_1000_lines": len(over_1000),
            "functions_over_100_lines": sum(1 for *_, size in lengths if size > 100),
            "functions_over_300_lines": sum(1 for *_, size in lengths if size > 300),
            "longest_function_lines": max((size for *_, size in lengths), default=0),
            "regex_calls": regex,
            "package_cycles": len(cycles),
            "engine_files_importing_apps": len(upward),
            "largest_web_script_lines": largest_js,
        },
        "detail": {
            "files_over_1000_lines": over_1000,
            "functions_over_300_lines": sorted(f"{rel}:{name} ({size})" for rel, name, size in lengths if size > 300),
            "package_cycles": [f"{a} ↔ {b}" for a, b in cycles],
            "engine_files_importing_apps": sorted(upward),
        },
        "totals": {"python_files": len(files), "functions": len(lengths)},
    }


def check(current: Dict[str, int], baseline: Dict[str, int]) -> List[str]:
    return [f"{name}: 기준선 {baseline[name]} → 지금 {value} (늘었다)"
            for name, value in sorted(current.items()) if name in baseline and value > baseline[name]]


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--update", action="store_true")
    parser.add_argument("--detail", action="store_true")
    args = parser.parse_args(argv)

    result = measure()
    current = result["metrics"]
    baseline = json.loads(BASELINE.read_text(encoding="utf-8"))["metrics"] if BASELINE.is_file() else {}
    for name, value in current.items():
        mark = "" if name not in baseline else f" (기준선 {baseline[name]})"
        print(f"{name}: {value}{mark}")
    if args.detail:
        print(json.dumps(result["detail"], ensure_ascii=False, indent=1))
    if args.update:
        merged = {name: min(value, baseline.get(name, value)) for name, value in current.items()}
        BASELINE.parent.mkdir(parents=True, exist_ok=True)
        BASELINE.write_text(json.dumps({"note": "구조 지표 상한. 줄어들 때만 --update로 내린다. 올리려면 사용자 승인.",
                                        "metrics": merged}, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        print(f"기준선 저장: {BASELINE.relative_to(ROOT)}")
        return 0
    if args.check:
        problems = check(current, baseline)
        if problems:
            print("구조 지표가 기준선을 넘었다:")
            for line in problems:
                print("  " + line)
            return 1
        print("구조 지표: 기준선 이내")
    return 0


if __name__ == "__main__":
    sys.exit(main())
