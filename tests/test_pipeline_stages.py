"""문서 검증의 단계 순서 — 구조 개편 계획 3.4.

`VerificationPipeline._run_document`가 한 함수에 이어 적던 일을 단계 메서드로 나눴다. 순서는
`READING_STAGES`·`REVIEW_STAGES`에 적혀 있고, 그 사이에 숨은 지시문 검사·포렌식 검사·격리 판정이 돈다.
소스의 글자 순서가 아니라 실제로 불린 순서를 본다.
"""
import pytest

from packages.common.schemas import Block, NormalizedDocument, Page
from packages.pii_engine import PseudonymStore
from packages.verification_engine import pipeline as pipeline_module
from packages.verification_engine.document_run import DocumentRun
from packages.verification_engine.pipeline import (
    READING_STAGES,
    REVIEW_STAGES,
    DocumentInput,
    ProjectContext,
    VerificationPipeline,
)


def _doc():
    text = "원고는 피고에게 금 1,000,000원의 지급을 구한다."
    return NormalizedDocument("doc", "synthetic.txt", "text/plain", "synthetic-hash",
                              pages=[Page(1, blocks=[Block("b1", text, 1)])])


def _pipeline(tmp_path, monkeypatch):
    monkeypatch.setattr(pipeline_module, "parse_document", lambda *args, **kw: _doc())
    monkeypatch.setattr(pipeline_module, "PseudonymStore", lambda project_id: PseudonymStore(project_id, root=tmp_path))
    return VerificationPipeline()


def _run(pipeline):
    return pipeline.run("run-stages", ProjectContext("project-stages"), [DocumentInput("doc", "synthetic.txt", "synthetic.txt")])


def _record_calls(pipeline, monkeypatch):
    """단계 메서드와 두 검사가 불린 순서를 적는다. 원래 하던 일은 그대로 한다."""
    calls = []

    def recording(name, original):
        def wrapper(*args, **kwargs):
            calls.append(name)
            return original(*args, **kwargs)
        return wrapper

    for name in READING_STAGES + REVIEW_STAGES:
        monkeypatch.setattr(pipeline, name, recording(name, getattr(pipeline, name)))
    monkeypatch.setattr(pipeline.adversarial, "scan", recording("adversarial_scan", pipeline.adversarial.scan))
    monkeypatch.setattr(pipeline.forensic, "scan", recording("forensic_scan", pipeline.forensic.scan))
    return calls


def test_stages_are_methods_and_each_is_listed_once():
    names = READING_STAGES + REVIEW_STAGES
    assert len(set(names)) == len(names)
    for name in names:
        assert callable(getattr(VerificationPipeline, name)), name


def test_stages_run_in_the_declared_order_with_the_scans_in_between(tmp_path, monkeypatch):
    pipeline = _pipeline(tmp_path, monkeypatch)
    calls = _record_calls(pipeline, monkeypatch)
    _run(pipeline)
    assert calls == [*READING_STAGES, "adversarial_scan", "forensic_scan", *REVIEW_STAGES]


def test_no_review_stage_runs_when_the_hidden_instruction_scan_breaks(tmp_path, monkeypatch):
    """숨은 지시문 검사가 고장 나면 모델 호출이 있는 검토 단계는 하나도 돌지 않는다."""
    pipeline = _pipeline(tmp_path, monkeypatch)
    calls = _record_calls(pipeline, monkeypatch)

    def broken(doc):
        raise RuntimeError("INJECTED")

    monkeypatch.setattr(pipeline.adversarial, "scan", broken)
    _run(pipeline)
    assert calls == list(READING_STAGES)


@pytest.mark.parametrize("field", ["doc", "citations", "claims", "check_context", "instruction_texts", "mask_for_models"])
def test_values_passed_between_stages_are_declared_on_the_run(field):
    assert field in DocumentRun.__dataclass_fields__
