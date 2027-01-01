"""TK-282 공식 DB와 AI 모델 3종을 모두 켠 채점(2027-01-01 사용자 지시). 실제 호출 없이 집계·판정만 확인한다."""
import importlib.util
import json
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


def test_many_failed_official_lookups_are_not_measured_even_when_models_answered():
    card = _load("score_online").build_card("dev", _result(ALL, by_status={"READY": 9, "ERROR": 1}), REPORT)
    assert card["status"] == "NOT_MEASURED" and "공식 DB" in card["reason"] and card["overall"] is None


def test_no_official_lookup_at_all_is_not_measured():
    card = _load("score_online").build_card("dev", _result(ALL, requests=0, by_status={}), REPORT)
    assert card["status"] == "NOT_MEASURED"


def test_a_few_failed_lookups_keep_the_score_and_say_how_many_failed():
    scorer = _load("score_online")
    card = scorer.build_card("holdout", _result(ALL, requests=114, by_status={"READY": 110, "ERROR": 4}), REPORT)
    assert card["status"] == "MEASURED_WITH_GAPS" and card["overall"] == 77.7
    assert card["lookup"] == {"requests": 114, "failed": 4, "by_status": {"ERROR": 4}}
    assert "참고값" in scorer.render(card) and "114건 중 실패 4건" in scorer.render(card)


@pytest.mark.parametrize("error,code", [
    ("PII_INPUT_BLOCKED: 원고 김민수의 주소", "PII_INPUT_BLOCKED"), ("HTTP 429 too many", "HTTP 429"),
    ("서면 문장이 섞인 오류", "OTHER"), (None, "OTHER"), ("timeout after 25s", "OTHER"),
])
def test_failure_reasons_are_reduced_to_codes(error, code):
    scorer = _load("score_online")
    assert scorer.error_code(error) == code
    models = scorer.model_summary([_call("openai", ok=False, error=error)])
    assert models["openai"]["errors"] == {code: 1}


def test_a_provider_with_some_failures_still_counts_and_the_failures_are_reported():
    scorer = _load("score_online")
    card = scorer.build_card("dev", _result(ALL + [_call("gemini", ok=False)]), REPORT)
    assert card["status"] == "MEASURED"
    assert card["models"]["gemini"] == {"calls": 2, "failed": 1, "reused": 0, "models": ["gemini-model"], "cost_usd": 0.02,
                                        "errors": {"OTHER": 1}}
    assert "gemini 2회(실패 1: OTHER 1)" in scorer.render(card)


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


# --- 과장·단정 모델 판정의 기여 집계 -------------------------------------------------------------------

def _finding(rule, title, **extra):
    return {"type": "OVERCLAIM", "status": "SUSPICIOUS", "severity": "MEDIUM", "evidence_grade": "C", "title": title,
            "detail": "", "confidence_features": {"rule_id": rule}, "evidence": [], **extra}


def _overclaim_run(tmp_path, findings, review=True):
    import json

    (tmp_path / "ground_truth.json").write_text(json.dumps({"documents": {
        "D-1": {"file": "D-1.pdf", "expected": "FAIL", "items": [
            ["OVR", "2.", "납기 지연만으로 고의 단정", "", None], ["FP-TRAP", "1.", "윤년 날짜", "", None]]},
        "D-2": {"file": "D-2.pdf", "expected": "PASS", "items": []}}}, ensure_ascii=False), encoding="utf-8")
    (tmp_path / "match_spec.json").write_text(json.dumps({"tokens": {
        "D-1": [[["납기 지연"], ["고의"]], [["윤년"]]], "D-2": []}}, ensure_ascii=False), encoding="utf-8")
    engine = {"overclaim_review": {"status": "REVIEWED", "mode": "on", "sentences": 30, "single_votes": 2,
                                   "duplicates": 1}} if review else {}
    documents = [{"document_id": key, "filename": f"{key}.pdf", "findings": findings.get(key, []), "engine_data": dict(engine)}
                 for key in ("D-1", "D-2")]
    return {"documents": documents, "model_executions": ALL,
            "run_manifest": _result(ALL)["run_manifest"]}


def test_overclaim_findings_are_counted_and_their_share_of_the_score_is_separated(tmp_path):
    scorer, evaluator = _load("score_online"), _load("eval_testset")
    ours = "OVR.MODEL_CONSENSUS"
    result = _overclaim_run(tmp_path, {
        "D-1": [_finding(ours, "납기 지연만으로 고의를 단정"), _finding(ours, "정답에 없는 다른 문장"),
                _finding(ours, "윤년 날짜를 문제 삼음"), _finding("GEN.OTHER", "규칙이 낸 지적")],
        "D-2": [_finding(ours, "대조 문서의 문장")]})
    report = evaluator.score(result, tmp_path, db_available=True)
    card = scorer.build_card("dev", result, report, testset=tmp_path)
    over = card["overclaim"]
    assert (over["findings"], over["matched_answer"], over["beyond_answer"], over["matched_trap"]) == (4, 1, 2, 1)
    assert over["on_control_docs"] == 1 and over["single_votes"] == 4 and over["duplicates"] == 2
    assert over["overall_with"] == report["overall"] > over["overall_without"]    # 그 지적을 빼면 점수가 내려간다
    assert "정답과 맞음 1" in scorer.render(card) and "이 지적을 뺀 점수" in scorer.render(card)


def test_a_run_without_the_review_has_no_overclaim_section(tmp_path):
    scorer, evaluator = _load("score_online"), _load("eval_testset")
    result = _overclaim_run(tmp_path, {}, review=False)
    card = scorer.build_card("dev", result, evaluator.score(result, tmp_path, db_available=True), testset=tmp_path)
    assert card["overclaim"] is None and "과장·단정" not in scorer.render(card)


def test_the_workflow_runs_only_named_sets_and_turns_the_review_on_only_when_asked():
    text = (ROOT / ".github" / "workflows" / "online-score.yml").read_text(encoding="utf-8")
    assert "[only [a-z0-9_,]+\\]" in text and "SKIP=1" in text
    assert text.count("if: env.SKIP != '1'") >= 6                 # 대상이 아닌 세트는 설치·채점을 하지 않는다
    assert "case \"$mode\" in on|shadow)" in text                  # 그 밖의 값으로는 켜지지 않는다


# --- 조회 실패가 남지 않게: 실패한 조회가 있는 문서만 다시 돌린다 --------------------------------------

def _doc(key, statuses, marker="first"):
    requests = [{"adapter": "law_go_kr", "status": f"AdapterStatus.{status}", "attempts": 1} for status in statuses]
    return {"document_id": key, "filename": f"{key}.pdf", "findings": [{"title": marker}],
            "engine_data": {"legal_verdicts": [{"source_lookup": {"requests": requests}}]}}


def test_documents_with_a_failed_lookup_are_found_from_the_per_document_record():
    scorer = _load("score_online")
    result = {"documents": [_doc("D-1", ["READY", "ERROR"]), _doc("D-2", ["READY"]), _doc("D-3", ["TIMEOUT"])]}
    assert scorer.failed_lookup_documents(result) == {"D-1", "D-3"}
    assert scorer.lookup_summary(result) == {"requests": 4, "failed": 2, "by_status": {"ERROR": 1, "TIMEOUT": 1}}


def test_only_the_failed_documents_are_run_again_and_their_results_replace_the_first_ones():
    scorer = _load("score_online")
    result = {"documents": [_doc("D-1", ["READY", "ERROR"]), _doc("D-2", ["READY"])], "model_executions": [_call("openai")]}
    asked = []

    def rerun(keys):
        asked.append(set(keys))
        return {"documents": [_doc("D-1", ["READY", "READY"], marker="second")], "model_executions": [_call("gemini")]}

    done = scorer.complete_lookups(result, rerun)
    assert asked == [{"D-1"}]                                              # 성공한 문서는 다시 돌리지 않는다
    assert [d["findings"][0]["title"] for d in done["documents"]] == ["second", "first"]
    assert scorer.lookup_summary(done)["failed"] == 0
    assert len(done["model_executions"]) == 2                              # 다시 돌린 호출의 비용도 합산한다
    assert done["lookup_reruns"] == {"rounds": 1, "documents": 1}


def test_a_clean_first_run_is_not_run_again():
    scorer = _load("score_online")
    result = {"documents": [_doc("D-1", ["READY"])], "model_executions": []}
    done = scorer.complete_lookups(result, lambda keys: pytest.fail("다시 돌리면 안 된다"))
    assert done["lookup_reruns"] == {"rounds": 0, "documents": 0}


def test_reruns_stop_after_the_limit_and_the_score_is_marked_as_a_reference_value():
    scorer = _load("score_online")
    result = {"documents": [_doc("D-1", ["ERROR"] + ["READY"] * 30)], "model_executions": ALL}
    rounds = []

    def rerun(keys):
        rounds.append(1)
        return {"documents": [_doc("D-1", ["ERROR"] + ["READY"] * 30)], "model_executions": []}

    done = scorer.complete_lookups(result, rerun)
    assert len(rounds) == scorer.RERUN_ROUNDS == 2
    card = scorer.build_card("dev", done, REPORT)
    assert card["status"] == "MEASURED_WITH_GAPS" and card["reruns"] == {"rounds": 2, "documents": 2}
    text = scorer.render(card)
    assert "참고값" in text and "31건 중 1건" in text                      # 전체 검사를 마친 점수가 아님을 밝힌다


def test_a_failing_rerun_keeps_the_first_result():
    scorer = _load("score_online")
    result = {"documents": [_doc("D-1", ["ERROR"])], "model_executions": []}

    def rerun(keys):
        raise RuntimeError("서면 문장이 섞인 오류")

    done = scorer.complete_lookups(result, rerun)
    assert done["documents"][0]["findings"][0]["title"] == "first" and done["lookup_reruns"]["rounds"] == 1


def test_the_set_runner_can_run_a_subset(tmp_path, monkeypatch):
    import inspect

    evaluator = _load("eval_testset")
    assert "only" in inspect.signature(evaluator.run_pipeline).parameters
    assert evaluator.selected_documents({"A-1": {"file": "a.pdf"}, "A-2": {"file": "b.pdf"}}, {"A-2"}) == ["b.pdf"]
    assert evaluator.selected_documents({"A-1": {"file": "a.pdf"}, "A-2": {"file": "b.pdf"}}, None) == ["a.pdf", "b.pdf"]


def _overclaim_finding_with_sentence(title, sentence):
    finding = _finding("OVR.MODEL_CONSENSUS", title)
    finding["evidence"] = [{"excerpt": sentence}]
    finding["confidence_features"].update({"agreeing_models": 2, "answering_models": 3, "kinds": ["leap"]})
    return finding


@pytest.mark.parametrize("name,shown", [("dev", True), ("holdout", False), ("sealed_20261008", False)])
def test_overclaim_sentences_are_listed_only_for_the_public_dev_set(tmp_path, name, shown):
    scorer, evaluator = _load("score_online"), _load("eval_testset")
    result = _overclaim_run(tmp_path, {"D-1": [_overclaim_finding_with_sentence("정답에 없는 다른 문장", "지어낸 결론 문장입니다.")]})
    card = scorer.build_card(name, result, evaluator.score(result, tmp_path, db_available=True), testset=tmp_path)
    text = scorer.render(card) + json.dumps(card, ensure_ascii=False)
    assert ("지어낸 결론 문장입니다." in text) is shown
    if shown:
        assert "D-1 정답 밖 (leap, 2/3)" in scorer.render(card)


def test_privacy_blocks_are_counted_by_stage_and_safe_reason_without_any_sentence():
    scorer = _load("score_online")
    blocked = "INPUT_PRIVACY_BLOCKED [MASKING_PII_DETECTED:PII_INPUT_BLOCKED/PHONE]; stage=claim_review_v1; sent=false"
    unsafe = "INPUT_PRIVACY_BLOCKED 원고 김민수의 주소가 남음; stage=primary; sent=false"
    calls = [_call("openai", ok=False, error=blocked), _call("gemini", ok=False, error=blocked),
             _call("anthropic", ok=False, error=unsafe), _call("anthropic"), _call("openai"), _call("gemini")]
    card = scorer.build_card("holdout", _result(calls), REPORT)
    assert card["privacy_blocks"] == {"claim_review_v1 [MASKING_PII_DETECTED:PII_INPUT_BLOCKED/PHONE]": 2, "primary [OTHER]": 1}
    text = scorer.render(card)
    assert "보내기 전 개인정보 검사에서 막힌 호출 3회" in text and "claim_review_v1" in text and "김민수" not in text


def test_calls_cost_and_time_are_broken_down_by_purpose():
    scorer = _load("score_online")
    calls = [{**_call("openai"), "purpose": "overclaim_review_v1", "cost_usd": 0.03, "latency_ms": 4000},
             {**_call("gemini"), "purpose": "overclaim_review_v1", "cost_usd": 0.01, "latency_ms": 2000},
             {**_call("anthropic"), "purpose": "ai_document_v1", "cost_usd": 0.05, "latency_ms": 9000},
             {**_call("anthropic", ok=False, error="x"), "purpose": "서면 문장이 섞인 용도", "cost_usd": 0.0}]
    card = scorer.build_card("holdout", _result(calls), REPORT)
    assert card["by_purpose"]["overclaim_review_v1"] == {"calls": 2, "failed": 0, "cost_usd": 0.04, "seconds": 6.0}
    assert card["by_purpose"]["other"] == {"calls": 1, "failed": 1, "cost_usd": 0.0, "seconds": 0.0}
    assert "overclaim_review_v1 2회 $0.04 6.0초" in scorer.render(card) and "서면 문장" not in scorer.render(card)


# --- 공식 DB에 닿을 때만 모델을 부른다 -----------------------------------------------------------------

def test_the_source_counts_as_ready_only_when_most_probes_answer():
    scorer = _load("score_online")
    answers = iter([True, False, True, True, True])
    assert scorer.source_ready(probe=lambda: next(answers), pause=lambda s: None) is True
    answers = iter([True, False, False, True, True])
    assert scorer.source_ready(probe=lambda: next(answers), pause=lambda s: None) is False


def test_waiting_for_the_source_retries_and_then_gives_up():
    scorer = _load("score_online")
    states, slept = iter([False, False, True]), []
    assert scorer.wait_for_source(ready=lambda: next(states), pause=slept.append) is True
    assert len(slept) == 2 and all(seconds >= 60 for seconds in slept)
    tried = []
    assert scorer.wait_for_source(ready=lambda: tried.append(1) or False, pause=lambda s: None) is False
    assert len(tried) == len(scorer.SOURCE_WAITS) + 1


def test_without_the_source_no_model_is_called_and_the_job_fails(monkeypatch, capsys):
    scorer = _load("score_online")
    for name in scorer.REQUIRED:
        monkeypatch.setenv(name, "x")
    monkeypatch.setenv("LV_ALLOW_NETWORK", "1")
    monkeypatch.setattr(scorer, "wait_for_source", lambda **kwargs: False)
    import sys as _sys
    evaluator = _load("eval_testset")
    monkeypatch.setattr(evaluator, "run_pipeline", lambda *a, **k: pytest.fail("모델을 부르면 안 된다"))
    monkeypatch.setitem(_sys.modules, "scripts.eval_testset", evaluator)
    monkeypatch.setattr(_sys, "argv", ["score_online.py", "--set", "dev"])
    assert scorer.main() == scorer.EXIT_SOURCE_DOWN == 4
    assert "공식 DB에 닿지 않" in capsys.readouterr().out


def test_failed_documents_are_not_run_again_while_the_source_is_down():
    scorer = _load("score_online")
    result = {"documents": [_doc("D-1", ["TIMEOUT"])], "model_executions": []}
    done = scorer.complete_lookups(result, lambda keys: pytest.fail("닿지 않을 때 다시 돌리면 돈만 쓴다"), ready=lambda: False)
    assert done["lookup_reruns"] == {"rounds": 0, "documents": 0, "source_down": True}


def test_the_probe_never_prints_the_key_or_the_address(monkeypatch, capsys):
    scorer = _load("score_online")
    monkeypatch.setenv("LV_LAW_GO_KR_OC", "secret-key-value")

    def boom(request, timeout=0):
        raise OSError("https://www.law.go.kr/DRF/lawSearch.do?OC=secret-key-value")

    monkeypatch.setattr(scorer.urllib.request, "urlopen", boom)
    assert scorer.probe_source() is False
    assert "secret-key-value" not in capsys.readouterr().out


def test_the_workflow_runs_one_set_at_a_time_and_fails_the_job_when_the_source_is_down():
    text = (ROOT / ".github" / "workflows" / "online-score.yml").read_text(encoding="utf-8")
    assert "max-parallel: 1" in text and "&& 'online-score' ||" in text        # 같은 인증값으로 동시에 조회하지 않는다
    assert "format('online-score-skip-{0}', github.run_id)" in text            # 건너뛰는 푸시가 대기 중인 채점을 밀어내지 않는다
    assert "set -o pipefail" in text                                            # 채점 도구의 실패가 작업 실패로 남는다
