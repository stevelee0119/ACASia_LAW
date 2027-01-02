"""날짜 검증·내부 불일치 모듈을 나눈 것의 약속 — 구조 개편 계획 3.2 · 3.3.

`claim_engine.date_verifier`의 정의는 `claim_engine/date_checks/`로, `claim_engine.internal_inconsistency`의
정의는 `claim_engine/inconsistency/`로 옮겼다. 부르는 쪽과 시험은 옛 모듈의 이름을 그대로 쓰므로, 옛 모듈의
이름은 옮긴 것 그 자체여야 한다. 부품에 이름을 더하고 옛 모듈의 다시 내보내기 목록에 넣지 않으면 여기서 걸린다.
"""
import ast
import importlib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
ENGINE = ROOT / "packages" / "claim_engine"
SPLITS = {"date_verifier": "date_checks", "internal_inconsistency": "inconsistency"}
CASES = sorted((old, folder, path.stem) for old, folder in SPLITS.items()
               for path in (ENGINE / folder).glob("*.py") if path.stem != "__init__")


def defined_names(path: Path) -> list:
    names = []
    for node in ast.parse(path.read_text(encoding="utf-8")).body:
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            names.append(node.name)
        elif isinstance(node, ast.Assign):
            names.extend(n.id for target in node.targets for n in ast.walk(target) if isinstance(n, ast.Name))
        elif isinstance(node, ast.AnnAssign) and node.value is not None and isinstance(node.target, ast.Name):
            names.append(node.target.id)
    return names


def test_both_modules_have_parts():
    assert {old for old, _, _ in CASES} == set(SPLITS)
    assert len(CASES) >= 20


@pytest.mark.parametrize("old,folder,part", CASES)
def test_old_module_names_are_the_moved_definitions(old, folder, part):
    old_module = importlib.import_module(f"packages.claim_engine.{old}")
    module = importlib.import_module(f"packages.claim_engine.{folder}.{part}")
    names = defined_names(ENGINE / folder / f"{part}.py")
    assert names
    missing = [name for name in names if getattr(old_module, name, None) is not getattr(module, name)]
    assert missing == []


@pytest.mark.parametrize("old,folder,part", CASES)
def test_parts_do_not_import_the_old_module(old, folder, part):
    """부품이 옛 모듈을 들여오면 순환이 생긴다."""
    tree = ast.parse((ENGINE / folder / f"{part}.py").read_text(encoding="utf-8"))
    modules = [node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)]
    modules += [alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names]
    assert not [module for module in modules if module.split(".")[-1] == old]


@pytest.mark.parametrize("old", sorted(SPLITS))
def test_old_modules_define_nothing_of_their_own(old):
    """옛 모듈은 다시 내보내는 껍데기다. 여기에 정의를 다시 두면 부품의 것과 갈라진다."""
    tree = ast.parse((ENGINE / f"{old}.py").read_text(encoding="utf-8"))
    assert not [node.name for node in tree.body if isinstance(node, (ast.FunctionDef, ast.ClassDef))]
    assert not [node for node in tree.body if isinstance(node, ast.Assign)]
