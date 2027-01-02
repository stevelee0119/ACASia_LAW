"""문서만 바꾼 푸시의 자동 검사 범위 판단 (2027-01-02 사용자 승인 '자동 검사 줄이기').

지키려는 것: 문서가 아닌 파일이 하나라도 바뀌었거나, 직전 커밋의 같은 검사가 성공으로 끝나 있지 않거나,
판단할 수 없으면 언제나 전체 검사다.
"""
from __future__ import annotations

import pytest

from scripts import ci_change_scope as scope

OLD, NEW, BASE = "a" * 40, "b" * 40, "c" * 40


def _decide(event, payload, files, *, ancestor=True, previous_ok=True):
    asked = []

    def changed(old, new, from_merge_base):
        asked.append((old, new, from_merge_base))
        return files

    heavy, reason = scope.decide(event, payload, changed=changed, is_ancestor=lambda a, b: ancestor,
                                 predecessor_ok=lambda sha: asked.append(("previous", sha)) or previous_ok)
    return heavy, reason, asked


def _sync(before=OLD, after=NEW):
    return {"action": "synchronize", "before": before, "after": after,
            "pull_request": {"base": {"sha": BASE}, "head": {"sha": after}}}


@pytest.mark.parametrize("path", [
    "docs/scorecards/DAILY_TREND.md", "docs/handoff/tickets/TK-1.md", "README.md", "CLAUDE.md",
    "docs/images/screen.png", "docs/scorecards/ticket_registry.json", "docs/scorecards/version_verdicts.json",
])
def test_records_and_prose_count_as_documents(path):
    assert scope.is_doc_path(path)


@pytest.mark.parametrize("path", [
    "packages/llm_router/privacy.py", "tests/test_x.py", "scripts/score_gate.py", "config/a.txt",
    "requirements.txt", ".github/workflows/ci.yml", "render.yaml",
    # 게이트가 값을 읽는 파일은 문서가 아니다
    "docs/scorecards/baseline.json", "docs/scorecards/regression_v2_baseline.json",
    "docs/scorecards/retired_manifest.json", "docs/scorecards/first_touch_log.jsonl", "docs/releases.json",
    "docs/scorecards/approved_test_marks.json", "docs/eval_ci/RUN.json",
    "docs/scorecards/version_performance.csv", "tests/fixtures/notes.md", "packages/README.md", "",
])
def test_everything_else_is_not_a_document(path):
    assert not scope.is_doc_path(path)


def test_a_push_that_only_changed_documents_after_a_green_commit_is_light():
    heavy, reason, asked = _decide("pull_request", _sync(), ["docs/a.md", "README.md"])
    assert heavy is False and "가벼운 검사" in reason
    assert asked == [(OLD, NEW, False), ("previous", OLD)]   # 이 푸시가 더한 것만 보고, 직전 커밋의 검사를 확인한다


def test_one_file_that_is_not_a_document_means_the_full_run():
    heavy, reason, _ = _decide("pull_request", _sync(), ["docs/a.md", "packages/x.py"])
    assert heavy is True and "packages/x.py" in reason


def test_documents_on_top_of_a_commit_that_is_not_green_get_the_full_run():
    heavy, reason, _ = _decide("pull_request", _sync(), ["docs/a.md"], previous_ok=False)
    assert heavy is True and "성공으로 끝나 있지 않음" in reason


def test_a_force_push_gets_the_full_run():
    heavy, _, asked = _decide("pull_request", _sync(), ["docs/a.md"], ancestor=False)
    assert heavy is True and asked == []   # 바뀐 파일을 보기도 전에 전체 검사로 정한다


def test_a_newly_opened_pull_request_is_judged_on_its_whole_change():
    payload = {"action": "opened", "pull_request": {"base": {"sha": BASE}, "head": {"sha": NEW}}}
    heavy, _, asked = _decide("pull_request", payload, ["docs/a.md"])
    assert heavy is False and asked == [(BASE, NEW, True), ("previous", BASE)]
    assert _decide("pull_request", payload, ["docs/a.md", "scripts/x.py"])[0] is True


def test_a_push_to_a_protected_branch_follows_the_same_rule():
    payload = {"before": OLD, "after": NEW}
    assert _decide("push", payload, ["docs/a.md"])[0] is False
    assert _decide("push", payload, ["migrations/1.sql"])[0] is True


@pytest.mark.parametrize("event,payload", [
    ("workflow_dispatch", {}),
    ("", {}),
    ("push", {"before": "0" * 40, "after": NEW}),     # 새 브랜치의 첫 푸시
    ("push", {"after": NEW}),
    ("pull_request", {"action": "synchronize", "before": OLD, "pull_request": {"base": {"sha": BASE}, "head": {}}}),
])
def test_anything_that_cannot_be_judged_gets_the_full_run(event, payload):
    assert _decide(event, payload, ["docs/a.md"])[0] is True


def test_an_unreadable_change_list_gets_the_full_run():
    assert _decide("pull_request", _sync(), [])[0] is True


def test_the_latest_run_of_the_same_check_decides():
    runs = [
        {"name": "점수 하락 게이트", "started_at": "2027-01-02T01:00:00Z", "conclusion": "cancelled"},
        {"name": "점수 하락 게이트", "started_at": "2027-01-02T02:00:00Z", "conclusion": "success"},
        {"name": "다른 검사", "started_at": "2027-01-02T03:00:00Z", "conclusion": "failure"},
    ]
    assert scope.latest_conclusion(runs, "점수 하락 게이트") == "success"
    assert scope.latest_conclusion(list(reversed(runs[:2])) + [
        {"name": "점수 하락 게이트", "started_at": "2027-01-02T04:00:00Z", "conclusion": None}], "점수 하락 게이트") is None
    assert scope.latest_conclusion(runs, "없는 검사") is None


def test_without_a_token_or_with_odd_values_the_previous_commit_is_never_trusted():
    assert scope.api_predecessor_ok("", "", "점수 하락 게이트")(OLD) is False
    assert scope.api_predecessor_ok("owner/repo", "", "점수 하락 게이트")(OLD) is False
    # 주소에 넣을 값의 꼴이 다르면 요청하지 않고 끝낸다
    assert scope.api_predecessor_ok("owner/repo/../x", "token", "점수 하락 게이트")(OLD) is False
    assert scope.api_predecessor_ok("owner/repo", "token", "점수 하락 게이트")("main/../x") is False


def test_the_result_is_written_only_inside_the_runner_temp_folder(tmp_path, monkeypatch):
    outside = scope.ROOT / "heavy_output_should_not_exist.txt"
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(tmp_path / "missing.json"))
    monkeypatch.setenv("GITHUB_OUTPUT", str(outside))
    monkeypatch.delenv("RUNNER_TEMP", raising=False)
    monkeypatch.delenv("GITHUB_ENV", raising=False)
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    assert scope.main([]) == 0
    assert not outside.exists()


def test_an_error_while_judging_falls_back_to_the_full_run(tmp_path, monkeypatch, capsys):
    out = tmp_path / "out"
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(tmp_path / "missing.json"))
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    monkeypatch.delenv("GITHUB_ENV", raising=False)
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    assert scope.main(["--check-name", "점수 하락 게이트"]) == 0
    assert out.read_text(encoding="utf-8").strip() == "heavy=true"
    assert "전체 검사" in capsys.readouterr().out


def test_the_tests_that_read_documents_are_listed_for_the_light_run():
    listed = scope.doc_tests()
    assert "tests/test_eval_metrics_tools.py" in listed       # 티켓 등록부를 읽는다
    assert "tests/test_update_readme.py" in listed
    assert "tests/test_ci_change_scope.py" in listed
    assert all(name.startswith("tests/") and name.endswith(".py") for name in listed)


def _event(tmp_path, monkeypatch, name, payload):
    import json
    event = tmp_path / "event.json"
    event.write_text(json.dumps(payload), encoding="utf-8")
    out = tmp_path / "out"
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(event))
    monkeypatch.setenv("GITHUB_EVENT_NAME", name)
    monkeypatch.setenv("GITHUB_REPOSITORY", "owner/repo")
    monkeypatch.setenv("GITHUB_TOKEN", "token")
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    monkeypatch.setenv("GITHUB_ENV", str(tmp_path / "env"))
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    monkeypatch.delenv("RUNNER_TEMP", raising=False)
    return out


def test_the_whole_command_reaches_the_light_run_for_a_documents_only_push(tmp_path, monkeypatch, capsys):
    """첫 판은 `os`를 가져오지 않아 실제 실행이 늘 '판단 오류 → 전체 검사'로 떨어졌다(2027-01-02, 51114bc에서 확인).
    오류가 안전한 쪽으로 떨어져 시험이 잡지 못했다. 명령 전체를 돌려 가벼운 검사까지 가는지 본다."""
    out = _event(tmp_path, monkeypatch, "pull_request", _sync())
    monkeypatch.setattr(scope, "git_changed", lambda old, new, merge_base: ["docs/a.md"])
    monkeypatch.setattr(scope, "git_is_ancestor", lambda old, new: True)
    monkeypatch.setattr(scope, "api_predecessor_ok", lambda repo, token, name: (lambda sha: (repo, token, name, sha) == (
        "owner/repo", "token", "점수 하락 게이트", OLD)))
    assert scope.main(["--check-name", "점수 하락 게이트"]) == 0
    printed = capsys.readouterr().out
    assert "판단 중 오류" not in printed and "가벼운 검사" in printed
    assert out.read_text(encoding="utf-8").strip() == "heavy=false"
    assert (tmp_path / "env").read_text(encoding="utf-8").strip() == "HEAVY=0"


def test_the_whole_command_judges_a_real_event_without_an_internal_error(tmp_path, monkeypatch, capsys):
    # 저장소에 없는 커밋이면 '조상이 아님'으로 전체 검사다 — 내부 오류로 떨어진 것이 아니어야 한다
    out = _event(tmp_path, monkeypatch, "pull_request", _sync())
    assert scope.main(["--check-name", "점수 하락 게이트"]) == 0
    printed = capsys.readouterr().out
    assert "판단 중 오류" not in printed and "조상이 아님" in printed
    assert out.read_text(encoding="utf-8").strip() == "heavy=true"

