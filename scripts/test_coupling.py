#!/usr/bin/env python3
"""시험 결합 목록 — 시험이 제품 모듈의 내부에 어떻게 묶여 있는지 뽑는다.

구조 개편 계획(docs/architecture/REFACTORING_PLAN.md 0.4)의 도구다. 모듈을 옮기기 전에
'이 모듈을 건드리면 어느 시험이 조용히 헛돌 수 있는가'를 본다.

  python scripts/test_coupling.py                        # 전체 집계
  python scripts/test_coupling.py --module packages/claim_engine/evidence_consistency.py
  python scripts/test_coupling.py --changed --base origin/main   # 바뀐 제품 모듈에 묶인 시험

묶인 방식:
- private : 비공개 이름(`_이름`)을 가져오거나 `모듈._이름`으로 쓴다. 옛 경로에 재수출을 남기면 흡수된다.
- patch   : 모듈의 이름을 바꿔치기한다(monkeypatch.setattr·mock.patch·setattr). 쓰는 자리가 다른 모듈로
            옮겨 가면 바꿔치기가 효과 없이 지나간다 — 재수출로 흡수되지 않는다.
- source  : 소스를 글자로 읽는다(inspect.getsource·파일 읽기). 옮기면 깨지거나 헛돈다.
"""
from __future__ import annotations

import argparse
import ast
import json
import re
import subprocess
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

ROOT = Path(__file__).resolve().parents[1]
PRODUCT_ROOTS = ("packages", "apps", "workers")
SOURCE_PATH_RE = re.compile(r"(?:packages|apps|workers)/[\w/]+\.(?:py|js)")
Row = Tuple[str, str, str]  # (방식, 모듈, 이름)


def _module_file(dotted: str, root: Path) -> Optional[str]:
    path = root / (dotted.replace(".", "/") + ".py")
    if path.is_file():
        return str(path.relative_to(root))
    package = root / dotted.replace(".", "/") / "__init__.py"
    return str(package.relative_to(root)) if package.is_file() else None


def _is_product(dotted: str) -> bool:
    return dotted.split(".")[0] in PRODUCT_ROOTS


def scan(path: Path, root: Path = ROOT) -> List[Row]:
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except SyntaxError:
        return []
    aliases: Dict[str, str] = {}   # 시험 안의 이름 → 제품 모듈 파일
    rows: Set[Row] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if _is_product(alias.name):
                    module = _module_file(alias.name, root)
                    if module:
                        aliases[alias.asname or alias.name.split(".")[-1]] = module
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level and _is_product(node.module):
            owner = _module_file(node.module, root)
            for alias in node.names:
                as_module = _module_file(f"{node.module}.{alias.name}", root)
                if as_module:
                    aliases[alias.asname or alias.name] = as_module
                elif owner and alias.name.startswith("_") and not alias.name.startswith("__"):
                    rows.add(("private", owner, alias.name))
    parametrized, enclosing = _parametrized(tree)
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id in aliases:
            if node.attr.startswith("_") and not node.attr.startswith("__"):
                rows.add(("private", aliases[node.value.id], node.attr))
        if not isinstance(node, ast.Call):
            continue
        name = _call_name(node.func)
        args = node.args
        if name.endswith("setattr") and len(args) >= 2:
            target, attr = args[0], args[1]
            chain: List[str] = []
            base = target
            while isinstance(base, ast.Attribute):   # `모듈.클래스`의 이름을 바꿔치기하는 꼴
                chain.append(base.attr)
                base = base.value
            if isinstance(base, ast.Name) and base.id in aliases and isinstance(attr, ast.Constant):
                rows.add(("patch", aliases[base.id], ".".join([*reversed(chain), str(attr.value)])))
            elif isinstance(base, ast.Name) and base.id in aliases and isinstance(attr, ast.Name):
                # 이름을 변수로 넘기는 꼴(parametrize로 여러 이름을 돌려 가며 바꿔치기). 값을 찾으면 하나씩 적는다.
                values = parametrized.get((id(enclosing.get(id(node))), attr.id))
                for value in values or [f"(변수 {attr.id})"]:
                    rows.add(("patch", aliases[base.id], ".".join([*reversed(chain), value])))
            elif isinstance(target, ast.Constant) and isinstance(target.value, str) and _is_product(target.value):
                rows |= _dotted_patch(target.value, root)
        elif name.split(".")[-1] == "patch" and args and isinstance(args[0], ast.Constant) \
                and isinstance(args[0].value, str) and _is_product(args[0].value):
            rows |= _dotted_patch(args[0].value, root)
        elif name.endswith("patch.object") and len(args) >= 2 and isinstance(args[0], ast.Name) \
                and args[0].id in aliases and isinstance(args[1], ast.Constant):
            rows.add(("patch", aliases[args[0].id], str(args[1].value)))
        elif name.endswith("getsource") and args:
            target = args[0]
            base = target.value if isinstance(target, ast.Attribute) else target
            while isinstance(base, ast.Attribute):
                base = base.value
            if isinstance(base, ast.Name) and base.id in aliases:
                rows.add(("source", aliases[base.id], ast.unparse(target)))
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            for match in SOURCE_PATH_RE.findall(node.value):
                if (root / match).is_file():
                    rows.add(("source", match, "(파일 읽기)"))
    return sorted(rows)


def _parametrized(tree: ast.AST) -> Tuple[Dict[Tuple[int, str], List[str]], Dict[int, ast.AST]]:
    """(함수, 인자 이름) → parametrize가 주는 글자 값들, 그리고 노드 → 그 노드를 품은 함수."""
    values: Dict[Tuple[int, str], List[str]] = {}
    owner: Dict[int, ast.AST] = {}
    for func in ast.walk(tree):
        if not isinstance(func, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for child in ast.walk(func):
            owner.setdefault(id(child), func)
        for decorator in func.decorator_list:
            if not (isinstance(decorator, ast.Call) and _call_name(decorator.func).endswith("parametrize")
                    and len(decorator.args) >= 2 and isinstance(decorator.args[0], ast.Constant)
                    and isinstance(decorator.args[1], (ast.List, ast.Tuple))):
                continue
            names = [n.strip() for n in str(decorator.args[0].value).split(",")]
            for row in decorator.args[1].elts:
                cells = row.elts if isinstance(row, (ast.Tuple, ast.List)) and len(names) > 1 else [row]
                for name, cell in zip(names, cells):
                    if isinstance(cell, ast.Constant) and isinstance(cell.value, str):
                        values.setdefault((id(func), name), []).append(cell.value)
    return values, owner


def _call_name(func: ast.AST) -> str:
    parts: List[str] = []
    while isinstance(func, ast.Attribute):
        parts.append(func.attr)
        func = func.value
    if isinstance(func, ast.Name):
        parts.append(func.id)
    return ".".join(reversed(parts))


def _dotted_patch(dotted: str, root: Path) -> Set[Row]:
    parts = dotted.split(".")
    for cut in range(len(parts) - 1, 0, -1):   # `모듈.클래스.메서드`도 모듈까지 거슬러 올라간다
        owner = _module_file(".".join(parts[:cut]), root)
        if owner:
            return {("patch", owner, ".".join(parts[cut:]))}
    return set()


def collect(root: Path = ROOT) -> Dict[str, List[Row]]:
    tests = root / "tests"
    return {str(path.relative_to(root)): rows
            for path in sorted(tests.rglob("*.py")) if (rows := scan(path, root))}


def by_module(coupling: Dict[str, List[Row]]) -> Dict[str, Dict[str, Dict[str, List[str]]]]:
    """모듈 → 방식 → 이름 → 시험 파일들."""
    out: Dict[str, Dict[str, Dict[str, List[str]]]] = defaultdict(lambda: defaultdict(lambda: defaultdict(list)))
    for test, rows in coupling.items():
        for kind, module, name in rows:
            out[module][kind][name].append(test)
    return out


def totals(coupling: Dict[str, List[Row]]) -> Dict[str, int]:
    kinds: Dict[str, Set[Any]] = defaultdict(set)
    files: Dict[str, Set[str]] = defaultdict(set)
    for test, rows in coupling.items():
        for kind, module, name in rows:
            kinds[kind].add((module, name))
            files[kind].add(test)
    return {
        "private_names": len(kinds["private"]), "private_test_files": len(files["private"]),
        "patched_names": len(kinds["patch"]), "patch_test_files": len(files["patch"]),
        "source_reads": len(kinds["source"]), "source_test_files": len(files["source"]),
    }


def changed_modules(base: str, root: Path = ROOT) -> List[str]:
    out = subprocess.run(["git", "diff", "--name-only", f"{base}...HEAD"], cwd=str(root), check=True,
                         capture_output=True, text=True).stdout.split()
    work = subprocess.run(["git", "diff", "--name-only", "HEAD"], cwd=str(root), check=True,
                          capture_output=True, text=True).stdout.split()
    return sorted({name for name in out + work if name.split("/")[0] in PRODUCT_ROOTS})


def report(modules: List[str], table: Dict[str, Dict[str, Dict[str, List[str]]]]) -> List[str]:
    lines: List[str] = []
    for module in modules:
        kinds = table.get(module)
        if not kinds:
            continue
        lines.append(f"{module}")
        for kind in ("patch", "source", "private"):
            names = kinds.get(kind) or {}
            if not names:
                continue
            tests = sorted({test for items in names.values() for test in items})
            lines.append(f"  {kind}: 이름 {len(names)}개 · 시험 {len(tests)}개 파일")
            for name in sorted(names):
                lines.append(f"    {name}: {', '.join(sorted(set(names[name])))}")
    return lines


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--module", action="append", default=[])
    parser.add_argument("--changed", action="store_true")
    parser.add_argument("--base", default="origin/main")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    coupling = collect()
    table = by_module(coupling)
    if args.json:
        print(json.dumps({"totals": totals(coupling), "modules": table}, ensure_ascii=False, indent=1))
        return 0
    modules = list(args.module) + (changed_modules(args.base) if args.changed else [])
    if modules:
        lines = report(modules, table)
        print("\n".join(lines) if lines else "묶인 시험 없음")
        return 0
    for name, value in totals(coupling).items():
        print(f"{name}: {value}")
    ranked = sorted(table.items(), key=lambda item: -sum(len(names) for names in item[1].values()))
    print("묶인 이름이 많은 모듈:")
    for module, kinds in ranked[:15]:
        print(f"  {module}: " + ", ".join(f"{kind} {len(names)}" for kind, names in sorted(kinds.items())))
    return 0


if __name__ == "__main__":
    sys.exit(main())
