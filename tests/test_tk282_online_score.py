"""TK-282 공식 DB와 AI 모델 3종을 모두 켠 채점(2027-01-01 사용자 지시). 실제 호출 없이 집계·판정만 확인한다."""
import importlib.util
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _call(provider, ok=True, **extra):
    return {"provider": provider, "model": f"{provider}-model", "ok": ok, "cost_usd": 0.01, **extra}


def _result(executions, **lookup):
    adapters = {"law_go_kr": {"requests": 10, "by_status": {"READY": 10}, "retryable_failures": 0, **lookup}}
    return {"model_executions": executions, "run_manifest": {"source_lookup_summary": {"adapters": adapters}}}


REPORT = {"overall": 77.7, "defect_items": 9, "false_positives_total": 1, "a_grade_false_positives": 0,
          "items": [{"doc": "D-1", "type": "T", "target": "놓친 항목", "credit": 0, "how": "-"},
                    {"doc": "D-2", "type": "T", "target": "찾은 항목", "credit": 1, "how": "-"}]}
ALL = [_call("openai"), _call("anthropic"), _call("gemini")]


def test_a_run_with_all_three_providers_answering_is_measured():
    card = _load("score_online").build_card("holdout", _result(ALL), REPORT, seconds=12.4, product_ref="abc1234")
    assert (card["status"], card["overall"], card["false_positives"]) == ("MEASURED", 77.7, 1)
    assert card["product_ref"] == "abc1234" and card["seconds"] == 12


@pytest.mark.parametrize("executions", [
    [_call("openai"), _call("anthropic")],                              # 한 곳을 부르지 않음
    [_call("openai"), _call("anthropic"), _call("gemini", ok=False)],   # 한 곳이 모두 실패
    [],
])
def test_a_run_where_a_provider_never_answered_is_not_measured(executions):
    card = _load("score_online").build_card("dev", _result(executions), REPORT)
    assert card["status"] == "NOT_MEASURED" and card["overall"] is None
    assert "모델 공급자" in card["reason"]


def test_a_failed_official_lookup_is_not_measured_even_when_models_answered():
    card = _load("score_online").build_card("dev", _result(ALL, by_status={"READY": 9, "ERROR": 1}), REPORT)
    assert card["status"] == "NOT_MEASURED" and "공식 DB" in card["reason"]


def test_a_provider_with_some_failures_still_counts_and_the_failures_are_reported():
    scorer = _load("score_online")
    card = scorer.build_card("dev", _result(ALL + [_call("gemini", ok=False)]), REPORT)
    assert card["status"] == "MEASURED"
    assert card["models"]["gemini"] == {"calls": 2, "failed": 1, "reused": 0, "models": ["gemini-model"], "cost_usd": 0.02}
    assert "gemini 2회(실패 1)" in scorer.render(card)


@pytest.mark.parametrize("name,shown", [("dev", True), ("holdout", False), ("sealed_20261008", False)])
def test_only_the_development_set_lists_what_was_missed(name, shown):
    scorer = _load("score_online")
    card = scorer.build_card(name, _result(ALL), REPORT)
    assert ("missed" in card) is shown
    assert ("놓친 항목" in scorer.render(card)) is shown
    assert "찾은 항목" not in scorer.render(card)


def test_the_summary_carries_counts_and_names_only():
    """프롬프트·응답·오류 문장처럼 서면 내용이 섞일 수 있는 값은 요약에 넣지 않는다."""
    scorer = _load("score_online")
    noisy = [_call(p, error="서면 문장이 섞인 오류", purpose="p", prompt_version="v") for p in ("openai", "anthropic", "gemini")]
    card = scorer.build_card("holdout", _result(noisy), REPORT)
    assert "서면 문장" not in scorer.render(card) and "서면 문장" not in str(card)


def test_missing_conditions_are_named_without_values(monkeypatch):
    scorer = _load("score_online")
    for name in scorer.REQUIRED:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-secret-value")
    monkeypatch.setenv("LV_ALLOW_NETWORK", "0")
    missing = scorer.missing_conditions()
    assert missing == ["LV_LAW_GO_KR_OC", "ANTHROPIC_API_KEY", "GEMINI_API_KEY", "LV_ALLOW_NETWORK=1"]
    assert "sk-secret-value" not in " ".join(missing)


def test_the_workflow_never_runs_on_its_own_and_takes_only_a_hex_commit():
    text = (ROOT / ".github" / "workflows" / "online-score.yml").read_text(encoding="utf-8")
    assert "schedule:" not in text and "pull_request" not in text      # 유료 호출이 자동으로 돌지 않는다
    assert "contains(github.event.head_commit.message, '[online-score')" in text
    assert re.search(r"grep -qE '\^\[0-9a-f\]\{7,40\}\$'", text)          # 커밋 값 검증
    assert "${{ github.event.head_commit.message }}" not in text.split("steps:")[1]  # 커밋 메시지를 명령에 직접 넣지 않는다
    assert "2>/dev/null" in text                                         # 제품 로그를 공개 기록에 남기지 않는다
