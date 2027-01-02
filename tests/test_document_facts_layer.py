"""문서 사실 묶음(packages/document_facts)의 층 규칙 — 구조 개편 계획 2A.1.

규칙 패키지(claim_engine·legal_engine)가 서로를 부르던 까닭은 함께 쓰는 읽기 부품이었다. 그 부품을 아래
층으로 내렸으므로, 두 패키지는 서로를 부르지 않고 아래 층은 규칙 패키지를 부르지 않는다.
"""
import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
RULE_PACKAGES = ("claim_engine", "legal_engine", "forensic_engine", "adversarial_engine", "verification_engine")


def imported_packages(path: Path) -> set:
    names = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        modules = []
        if isinstance(node, ast.ImportFrom) and node.module and not node.level:
            modules.append(node.module)
        elif isinstance(node, ast.Import):
            modules.extend(alias.name for alias in node.names)
        for module in modules:
            parts = module.split(".")
            if parts[0] == "packages" and len(parts) > 1:
                names.add(parts[1])
    return names


def package_imports(package: str) -> dict:
    return {str(path.relative_to(ROOT)): imported_packages(path)
            for path in sorted((ROOT / "packages" / package).rglob("*.py"))}


def test_document_facts_does_not_call_rule_packages():
    offenders = {path: sorted(names & set(RULE_PACKAGES))
                 for path, names in package_imports("document_facts").items() if names & set(RULE_PACKAGES)}
    assert offenders == {}


@pytest.mark.parametrize("package,other", [("claim_engine", "legal_engine"), ("legal_engine", "claim_engine")])
def test_claim_and_legal_rule_packages_do_not_call_each_other(package, other):
    offenders = sorted(path for path, names in package_imports(package).items() if other in names)
    assert offenders == []


def test_old_module_names_are_the_moved_modules():
    """옛 이름으로 들여와도 옮긴 모듈 그 자체다. 한쪽 이름으로 바꿔 끼운 것이 다른 쪽에도 보인다."""
    import packages.claim_engine.exhibits as old_exhibits
    import packages.legal_engine.polarity as old_polarity
    from packages.document_facts import exhibits, polarity
    assert old_exhibits is exhibits and old_polarity is polarity


def test_old_names_of_moved_parts_are_the_same_objects():
    from packages.claim_engine import chronology, classification, evidence_consistency
    from packages.document_facts import dates, kinds, sections
    assert chronology.is_heading is sections.is_heading and chronology.paragraph_spans is sections.paragraph_spans
    assert classification.document_kind is kinds.document_kind
    assert evidence_consistency.DATE_RE is dates.FULL_DATE_RE


def test_document_engine_does_not_call_the_verification_engine():
    """지시문 구간을 빼는 부품은 문서 읽기 층의 것이다. 문서 읽기 층이 검증 파이프라인을 부르지 않는다."""
    offenders = sorted(path for path, names in package_imports("document_engine").items() if "verification_engine" in names)
    assert offenders == []


def test_old_name_of_the_sanitized_input_module_is_the_moved_module():
    import packages.verification_engine.sanitized_input as old
    from packages.document_engine import sanitized_input
    assert old is sanitized_input
