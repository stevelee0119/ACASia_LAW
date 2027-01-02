"""증거 정합성 모듈을 나눈 것의 약속 — 구조 개편 계획 3.1.

`claim_engine.evidence_consistency`의 정의를 `claim_engine/evidence/` 아래로 옮겼다. 부르는 쪽과 시험은
옛 모듈의 이름을 그대로 쓰므로, 옛 모듈의 이름은 옮긴 것 그 자체여야 한다.
"""
import ast
import importlib
from pathlib import Path

import pytest

from packages.claim_engine import evidence_consistency

ROOT = Path(__file__).resolve().parents[1]
PARTS = sorted(path.stem for path in (ROOT / "packages" / "claim_engine" / "evidence").glob("*.py") if path.stem != "__init__")


def defined_names(path: Path) -> list:
    names = []
    for node in ast.parse(path.read_text(encoding="utf-8")).body:
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            names.append(node.name)
        elif isinstance(node, ast.Assign):
            names.extend(n.id for target in node.targets for n in ast.walk(target) if isinstance(n, ast.Name))
    return names


def test_there_are_parts():
    assert len(PARTS) >= 8


@pytest.mark.parametrize("part", PARTS)
def test_old_module_names_are_the_moved_definitions(part):
    module = importlib.import_module(f"packages.claim_engine.evidence.{part}")
    names = defined_names(ROOT / "packages" / "claim_engine" / "evidence" / f"{part}.py")
    assert names
    missing = [name for name in names if getattr(evidence_consistency, name, None) is not getattr(module, name)]
    assert missing == []


@pytest.mark.parametrize("part", PARTS)
def test_parts_do_not_import_the_old_module(part):
    """부품이 옛 모듈을 들여오면 순환이 생기고, 옛 모듈의 이름을 바꿔 끼운 것이 부품 안에서 다르게 보인다."""
    tree = ast.parse((ROOT / "packages" / "claim_engine" / "evidence" / f"{part}.py").read_text(encoding="utf-8"))
    modules = [node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)]
    assert not [module for module in modules if module.endswith("evidence_consistency")]


def test_the_orchestrator_and_the_patched_numbering_stay_in_the_old_module():
    """얼린 기준과 비교하는 시험이 이 모듈의 `_numbering`을 바꿔 끼운다. 부르는 쪽(`check_exhibits`)도 여기 있어야 듣는다."""
    here = defined_names(ROOT / "packages" / "claim_engine" / "evidence_consistency.py")
    assert {"check_document", "check_exhibits", "_numbering"} <= set(here)
