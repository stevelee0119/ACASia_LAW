#!/usr/bin/env python3
"""규칙 이름 목록 — 지적을 만드는 자리마다 판단 경로 이름(`rule_id=`)이 붙었는지 본다.

구조 개편 계획(docs/architecture/REFACTORING_PLAN.md 1.1)의 도구다.

  python scripts/rule_catalog.py            # 이름 목록과 이름 없는 자리
  python scripts/rule_catalog.py --check    # 이름 없는 자리가 있으면 종료 코드 1
  python scripts/rule_catalog.py --json

규칙:
- `Finding.create(...)`·`Finding(...)` 호출은 `rule_id=` 키워드를 준다.
- 그 값이 함수 인자를 그대로 넘기는 것이면(도우미 함수) 같은 파일 안에서 그 도우미를 부르는 자리도
  `rule_id=`를 줘야 한다.
"""
from __future__ import annotations

import argparse
import ast
import json
import re
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

ROOT = Path(__file__).resolve().parents[1]
PRODUCT_DIRS = ("packages", "apps", "workers")
NAME_RE = re.compile(r"^[A-Z][A-Z0-9_]*(\.[A-Z0-9_]+){1,3}$")
# 지적 자료 모양을 정의하는 파일(만드는 자리가 아니다)
SKIP = {"packages/common/schemas.py"}


def _is_creation(call: ast.Call) -> bool:
    func = call.func
    if isinstance(func, ast.Name):
        return func.id == "Finding"
    return (isinstance(func, ast.Attribute) and func.attr == "create"
            and isinstance(func.value, ast.Name) and func.value.id == "Finding")


def _keyword(call: ast.Call, name: str) -> Optional[ast.expr]:
    return next((kw.value for kw in call.keywords if kw.arg == name), None)


def _literals(node: ast.expr) -> List[str]:
    """이 식이 낼 수 있는 글자 이름들(조건식·사전 값까지)."""
    return sorted({item.value for item in ast.walk(node)
                   if isinstance(item, ast.Constant) and isinstance(item.value, str) and NAME_RE.match(item.value)})


def scan_file(path: Path, root: Path = ROOT) -> Dict[str, Any]:
    rel = str(path.relative_to(root))
    tree = ast.parse(path.read_text(encoding="utf-8"))
    functions = [node for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))]

    def owner(line: int) -> Optional[ast.AST]:
        inside = [f for f in functions if f.lineno <= line <= (f.end_lineno or f.lineno)]
        return max(inside, key=lambda f: f.lineno) if inside else None

    sites: List[Dict[str, Any]] = []
    helpers: Set[str] = set()          # rule_id 인자를 그대로 넘기는 도우미 함수 이름
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and _is_creation(node)):
            continue
        value = _keyword(node, "rule_id")
        func = owner(node.lineno)
        name = getattr(func, "name", "<module>")
        site = {"file": rel, "line": node.lineno, "function": name, "names": [], "missing": value is None}
        if value is not None:
            site["names"] = _literals(value)
            params = {a.arg for a in (func.args.args + func.args.kwonlyargs)} if func is not None else set()
            if isinstance(value, ast.Name) and value.id in params:
                helpers.add(name)
                site["helper"] = True
            elif any(kw.arg is None for kw in node.keywords) and not site["names"]:
                site["helper"] = True
        sites.append(site)
    # 도우미를 부르는 자리
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        called = node.func.id if isinstance(node.func, ast.Name) else (
            node.func.attr if isinstance(node.func, ast.Attribute) else None)
        if called not in helpers:
            continue
        value = _keyword(node, "rule_id")
        func = owner(node.lineno)
        passthrough = isinstance(value, ast.Name) and func is not None and value.id in {
            a.arg for a in (func.args.args + func.args.kwonlyargs)}
        if passthrough:
            helpers.add(func.name)   # 한 겹 더 감싼 도우미
        sites.append({"file": rel, "line": node.lineno, "function": getattr(func, "name", "<module>"),
                      "names": _literals(value) if value is not None else [], "missing": value is None,
                      "via": called, **({"helper": True} if passthrough else {})})
    return {"sites": sites}


def collect(root: Path = ROOT) -> List[Dict[str, Any]]:
    sites: List[Dict[str, Any]] = []
    for base in PRODUCT_DIRS:
        folder = root / base
        for path in sorted(folder.rglob("*.py")) if folder.is_dir() else []:
            if "__pycache__" in path.parts or str(path.relative_to(root)) in SKIP:
                continue
            sites += scan_file(path, root)["sites"]
    return sites


def unaccepted(root: Path = ROOT) -> List[str]:
    """`rule_id=`를 넘기는데 받는 쪽 함수가 그 인자를 받지 않는 호출. 그 경로가 돌 때에야 TypeError가 난다."""
    accepts: Dict[str, bool] = {}
    calls: List[tuple] = []
    for base in PRODUCT_DIRS:
        folder = root / base
        for path in sorted(folder.rglob("*.py")) if folder.is_dir() else []:
            if "__pycache__" in path.parts:
                continue
            rel = str(path.relative_to(root))
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    ok = node.args.kwarg is not None or any(
                        a.arg == "rule_id" for a in node.args.args + node.args.kwonlyargs)
                    accepts[node.name] = accepts.get(node.name, False) or ok
                elif isinstance(node, ast.Call) and _keyword(node, "rule_id") is not None and not _is_creation(node):
                    called = node.func.id if isinstance(node.func, ast.Name) else (
                        node.func.attr if isinstance(node.func, ast.Attribute) else None)
                    if called:
                        calls.append((rel, node.lineno, called))
    return [f"{rel}:{line} {called}(rule_id=…)" for rel, line, called in calls
            if called in accepts and not accepts[called]]


def catalog(sites: List[Dict[str, Any]]) -> Dict[str, List[str]]:
    names: Dict[str, List[str]] = defaultdict(list)
    for site in sites:
        for name in site["names"]:
            names[name].append(f"{site['file']}:{site['line']}")
    return dict(sorted(names.items()))


def missing(sites: List[Dict[str, Any]]) -> List[str]:
    return [f"{site['file']}:{site['line']} ({site['function']}" + (f" → {site['via']}" if site.get("via") else "") + ")"
            for site in sites if site["missing"]]


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--only", help="이 글자가 경로에 든 파일만")
    args = parser.parse_args(argv)

    sites = [site for site in collect() if not args.only or args.only in site["file"]]
    names, unnamed = catalog(sites), missing(sites)
    unnamed += [f"받는 쪽에 rule_id 인자가 없음: {line}" for line in unaccepted()]
    if args.json:
        print(json.dumps({"names": names, "missing": unnamed}, ensure_ascii=False, indent=1))
    else:
        print(f"지적을 만드는 자리 {len(sites)} · 경로 이름 {len(names)} · 이름 없는 자리 {len(unnamed)}")
        for line in unnamed:
            print("  이름 없음: " + line)
    return 1 if (args.check and unnamed) else 0


if __name__ == "__main__":
    sys.exit(main())
