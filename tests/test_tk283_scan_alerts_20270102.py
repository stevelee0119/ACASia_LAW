"""코드 스캔 경고 2건(2027-01-02, py/path-injection)의 보완: 채점 도구의 세트 폴더와 실행 요약 파일.

TK-283과 같은 원칙이다 — 명령줄·환경 값으로 받은 경로는 정해진 폴더 안일 때만 연다.
"""
from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

from scripts import eval_testset, path_guard


def _outside_folder() -> Path:
    """허용 폴더(저장소·임시 폴더·사용자 홈·주 작업 폴더) 어디에도 들지 않는 경로."""
    for candidate in (Path("/usr/share/lv-no-such-set"), Path("/var/lib/lv-no-such-set")):
        try:
            path_guard.contained_path(candidate, *path_guard.INPUT_ROOTS)
        except ValueError:
            return candidate
    pytest.skip("허용 폴더 밖의 경로를 만들 수 없는 환경")


def test_scoring_refuses_a_set_folder_outside_the_allowed_folders():
    outside = _outside_folder()
    with pytest.raises(ValueError):
        eval_testset.run_pipeline(outside)
    with pytest.raises(ValueError):
        eval_testset.score({"documents": {}}, outside, db_available=False)


def test_scoring_still_reads_a_set_inside_the_repository_or_a_temp_folder(tmp_path):
    # 허용 폴더 안이면 경로 검사를 지나 파일을 찾는 데까지 간다(빈 폴더라 '파일 없음'으로 끝난다)
    with pytest.raises(FileNotFoundError):
        eval_testset.run_pipeline(tmp_path)
    with pytest.raises(FileNotFoundError):
        eval_testset.score({"documents": {}}, tmp_path, db_available=False)
    fixed = eval_testset.ROOT / "tests/fixtures/legal_verifier_testset"
    assert path_guard.contained_path(fixed, *path_guard.INPUT_ROOTS) == fixed.resolve()


def test_a_runner_file_is_used_only_inside_the_runner_or_system_temp_folder(tmp_path, monkeypatch):
    monkeypatch.delenv("RUNNER_TEMP", raising=False)
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    assert path_guard.runner_file("GITHUB_STEP_SUMMARY") is None          # 값이 없으면 쓰지 않는다
    inside = Path(tempfile.gettempdir()) / "lv-summary-check.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(inside))
    assert path_guard.runner_file("GITHUB_STEP_SUMMARY") == Path(inside).resolve()
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(eval_testset.ROOT / "README.md"))
    assert path_guard.runner_file("GITHUB_STEP_SUMMARY") is None          # 저장소 파일에 덧쓰지 않는다
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", "/etc/lv-summary.md")
    assert path_guard.runner_file("GITHUB_STEP_SUMMARY") is None


def test_the_source_check_writes_its_summary_through_the_guard():
    text = (eval_testset.ROOT / "scripts/live_source_check.py").read_text(encoding="utf-8")
    assert 'runner_file("GITHUB_STEP_SUMMARY")' in text
    assert 'os.getenv("GITHUB_STEP_SUMMARY")' not in text
