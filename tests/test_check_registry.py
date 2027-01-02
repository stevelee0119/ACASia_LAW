"""구조 개편 1단계: 판단 경로 이름(`Finding.rule_id`)과 검사 등록부(`verification_engine/checks.py`).

값은 모두 합성이다.
"""
import importlib.util
import sys
from pathlib import Path

import pytest

from packages.common import config
from packages.common.enums import EvidenceGrade, FindingType, Severity, VerificationStatus
from packages.common.schemas import Block, Finding, NormalizedDocument, Page
from packages.pii_engine import PseudonymStore
from packages.verification_engine import checks
from packages.verification_engine import pipeline as pipeline_module
from packages.verification_engine.checks import Check, CheckContext, CheckStage, run_check_stages
from packages.verification_engine.finalize import fill_required_fields
from packages.verification_engine.manifest import RunManifest
from packages.verification_engine.pipeline import DocumentInput, ProjectContext, VerificationPipeline

ROOT = Path(__file__).resolve().parents[1]


def _tool(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _finding(title="지적", **kw):
    return Finding.create(type=FindingType.ARITHMETIC_MISMATCH, status=VerificationStatus.SUSPICIOUS,
                          severity=Severity.LOW, evidence_grade=EvidenceGrade.B,
                          title=title, detail="합성", engine="claim_engine.synthetic", **kw)


def _doc(text="원고는 피고에게 금 1,000,000원의 지급을 구한다."):
    return NormalizedDocument("doc", "synthetic.txt", "text/plain", "synthetic-hash",
                              pages=[Page(1, blocks=[Block("b1", text, 1)])])


def _context(findings=None):
    return CheckContext(doc=_doc(), document_id="doc", findings=[] if findings is None else findings)


# ── 판단 경로 이름 ────────────────────────────────────────────────────────────────────────────

def test_every_place_that_creates_a_finding_names_its_judgment_path():
    catalog = _tool("rule_catalog")
    sites = catalog.collect()
    assert sites, "지적을 만드는 자리를 하나도 찾지 못했다(도구 고장)"
    assert catalog.missing(sites) == []
    assert catalog.unaccepted() == []


def test_path_names_written_in_the_code_follow_the_naming_form():
    catalog = _tool("rule_catalog")
    names = catalog.catalog(catalog.collect())
    assert names
    bad = sorted(name for name in names if not catalog.NAME_RE.match(name))
    assert bad == []


def test_the_path_name_is_kept_and_the_old_label_is_left_alone():
    finding = _finding(rule_id="CALC.SYNTHETIC_PATH")
    fill_required_fields([finding], _doc(), "doc")
    assert finding.rule_id == "CALC.SYNTHETIC_PATH"
    # 옛 이름표는 지금까지와 같은 방식으로 채워진다(엔진:유형)
    assert finding.confidence_features["rule_id"] == "claim_engine.synthetic:ARITHMETIC_MISMATCH"
    assert finding.to_dict()["rule_id"] == "CALC.SYNTHETIC_PATH"


def test_a_finding_without_a_path_name_falls_back_to_the_old_label():
    finding = _finding(confidence_features={"rule_id": "CALC.OLD_LABEL"})
    assert finding.to_dict()["rule_id"] == "CALC.OLD_LABEL"   # 채우기 전에도 읽는 쪽은 이름을 본다
    fill_required_fields([finding], _doc(), "doc")
    assert finding.rule_id == "CALC.OLD_LABEL"


# ── 등록부: 순서와 오류 처리 ──────────────────────────────────────────────────────────────────

def test_every_registered_function_name_is_known_to_the_pipeline_module():
    for stage in checks.ALL_STAGES:
        for check in stage.checks:
            if check.function:
                assert callable(pipeline_module.CHECK_FUNCTIONS[check.function]), check.function


def test_a_check_replaced_in_the_pipeline_module_is_the_one_that_runs(tmp_path, monkeypatch):
    """단계 고장을 지어내는 시험은 파이프라인 모듈의 이름을 바꿔 끼운다. 그 이름이 실제로 불려야 한다."""
    called = []
    monkeypatch.setattr(pipeline_module, "check_periods", lambda doc: called.append(doc.document_id) or [])
    _run(tmp_path, monkeypatch)
    assert called == ["doc"]


def test_stage_order_is_declared_in_one_place():
    assert [stage.name for stage in checks.FACT_STAGES] == [
        "arithmetic", "period_recalculation", "timeline", "legal_rules", "evidence_consistency"]
    assert [stage.name for stage in checks.FORM_STAGES] == ["calendar_dates", "provision_form"]
    names = [check.name for stage in checks.ALL_STAGES for check in stage.checks]
    assert len(names) == len(set(names)), "검사 이름이 겹친다"


def _broken(function, ctx):
    raise ValueError("합성 오류")


def test_one_broken_check_does_not_erase_the_other_checks_of_its_stage():
    stage = CheckStage("timeline", "사건", lambda ctx: 0, optional=True, checks=(
        Check("first", call=lambda _, ctx: [_finding("앞")]),
        Check("broken", call=_broken),
        Check("last", call=lambda _, ctx: [_finding("뒤")]),
    ))
    ctx, manifest, warnings = _context(), RunManifest(), []
    run_check_stages([stage], ctx, manifest, warnings, {})
    assert [f.title for f in ctx.findings] == ["앞", "뒤"]
    entry = manifest.engines["timeline"]["documents"][0]
    assert entry["error"] == "ValueError" and entry["findings"] == 2
    assert warnings == []   # 경고 이름이 없는 단계는 실행 기록에만 남긴다


def test_a_stage_with_a_warning_name_reports_the_failure_and_goes_on():
    stages = [
        CheckStage("legal_rules", "본문 블록", lambda ctx: 1, warning="법리 규칙 검토", checks=(
            Check("broken", call=_broken), Check("after", call=lambda _, ctx: [_finding("같은 단계")]))),
        CheckStage("evidence_consistency", "증거", lambda ctx: 0, warning="증거 정합성 점검", checks=(
            Check("next", call=lambda _, ctx: [_finding("다음 단계")]),)),
    ]
    ctx, manifest, warnings = _context(), RunManifest(), []
    run_check_stages(stages, ctx, manifest, warnings, {})
    assert [f.title for f in ctx.findings] == ["같은 단계", "다음 단계"]
    assert warnings == ["법리 규칙 검토 경고: 합성 오류"]
    assert manifest.engines["legal_rules"]["errors"] == ["doc: ValueError"]
    assert not manifest.engines["evidence_consistency"]["errors"]


def test_a_required_stage_still_stops_the_document_but_only_after_its_other_checks_ran():
    stage = CheckStage("required", "블록", lambda ctx: 0, checks=(
        Check("broken", call=_broken), Check("after", call=lambda _, ctx: [_finding("남는 지적")])))
    ctx, manifest = _context(), RunManifest()
    with pytest.raises(ValueError):
        run_check_stages([stage], ctx, manifest, [], {})
    assert [f.title for f in ctx.findings] == ["남는 지적"]
    assert manifest.engines["required"]["errors"] == ["doc: ValueError"]


def test_a_switched_off_check_is_not_called():
    called = []
    stage = CheckStage("s", "블록", lambda ctx: 0, checks=(
        Check("off", call=lambda _, ctx: called.append("off") or [], enabled=lambda ctx: False),
        Check("on", call=lambda _, ctx: called.append("on") or [])))
    run_check_stages([stage], _context(), RunManifest(), [], {})
    assert called == ["on"]


def test_later_checks_see_the_findings_of_earlier_ones():
    seen = []
    stage = CheckStage("s", "블록", lambda ctx: 0, checks=(
        Check("first", call=lambda _, ctx: [_finding("먼저")]),
        Check("second", call=lambda _, ctx: seen.extend(f.title for f in ctx.findings) or [])))
    run_check_stages([stage], _context(), RunManifest(), [], {})
    assert seen == ["먼저"]


# ── 파이프라인이 등록부를 지나가는지 ──────────────────────────────────────────────────────────

def _run(tmp_path, monkeypatch):
    monkeypatch.setattr(pipeline_module, "parse_document", lambda *args, **kw: _doc())
    monkeypatch.setattr(pipeline_module, "PseudonymStore",
                        lambda project_id: PseudonymStore(project_id, root=tmp_path))
    return VerificationPipeline().run("run-registry", ProjectContext("project-registry"),
                                      [DocumentInput("doc", "synthetic.txt", "synthetic.txt")])


def test_the_pipeline_runs_the_registered_stages_in_the_declared_order(tmp_path, monkeypatch):
    result = _run(tmp_path, monkeypatch)
    manifest = result.run_manifest if isinstance(result.run_manifest, dict) else result.run_manifest.to_dict()
    order = [name for name in manifest["engines"] if name in {stage.name for stage in checks.ALL_STAGES}]
    assert order == [stage.name for stage in checks.ALL_STAGES]
    for name in order:
        assert manifest["engines"][name]["executed"] and not manifest["engines"][name]["errors"]


def test_a_check_broken_inside_the_pipeline_leaves_the_rest_of_the_document(tmp_path, monkeypatch):
    stages = list(checks.FACT_STAGES)
    index = [stage.name for stage in stages].index("timeline")
    timeline = stages[index]
    stages[index] = CheckStage(timeline.name, timeline.unit, timeline.inputs, optional=timeline.optional,
                               warning=timeline.warning,
                               checks=(Check("broken", call=_broken),
                                       Check("marker", call=lambda _, ctx: [_finding("살아남은 지적", document_id="doc",
                                                                             rule_id="CALC.SYNTHETIC_MARKER")])))
    monkeypatch.setattr(pipeline_module, "FACT_STAGES", tuple(stages))
    result = _run(tmp_path, monkeypatch)
    titles = [f.title for d in result.documents for f in d.findings]
    assert "살아남은 지적" in titles
    manifest = result.run_manifest if isinstance(result.run_manifest, dict) else result.run_manifest.to_dict()
    assert manifest["engines"]["timeline"]["errors"] == ["doc: ValueError"]
    assert manifest["engines"]["evidence_consistency"]["executed"]


# ── 규칙 스위치 ───────────────────────────────────────────────────────────────────────────────

def test_rule_switches_are_read_in_one_place_and_follow_the_environment(monkeypatch):
    for name, variable in config.RULE_SWITCHES.items():
        monkeypatch.delenv(variable, raising=False)
        assert config.rule_switch(name) is False
        monkeypatch.setenv(variable, "1")
        assert config.rule_switch(name) is True
    with pytest.raises(KeyError):
        config.rule_switch("no_such_switch")


def test_rule_code_does_not_read_switch_variables_by_itself():
    names = set(config.RULE_SWITCHES.values()) | {"LV_CLAUSE_NORMALIZER_MODE"}
    allowed = {"packages/common/config.py", "packages/verification_engine/environment.py"}   # 뒤 것은 상태 표시용
    offenders = []
    for path in sorted((ROOT / "packages").rglob("*.py")):
        rel = str(path.relative_to(ROOT))
        if rel in allowed:
            continue
        text = path.read_text(encoding="utf-8")
        offenders += [f"{rel}: {name}" for name in names if name in text]
    assert offenders == []
