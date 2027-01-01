"""TK-283: 명령줄로 받은 경로는 정해진 폴더 안에서만 읽고 쓴다 (코드 스캔 경고 2건 보완).

- 참고자료 추출 하위 프로세스(packages.rag_engine.extract)는 부모가 만든 작업 폴더 안의 파일만 읽고 쓴다.
- 실연동 점검 도구(scripts/live_source_check.py)의 결과 파일은 현재 폴더나 임시 폴더 안에만 쓴다.
"""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

from packages.rag_engine import extract as extract_module
from packages.rag_engine import library

ROOT = Path(__file__).resolve().parents[1]
BODY = "제1조 이 문서는 추출 경로 시험을 위한 합성 문서이다.\n"


def _run(monkeypatch, workdir, argv):
    if workdir is None:
        monkeypatch.delenv("LV_EXTRACT_WORKDIR", raising=False)
    else:
        monkeypatch.setenv("LV_EXTRACT_WORKDIR", str(workdir))
    monkeypatch.setattr(sys, "argv", ["extract", *[str(item) for item in argv]])
    monkeypatch.setattr(sys, "platform", "test")          # 메모리 상한은 이 시험의 대상이 아니다
    return extract_module.main()


def _workdir(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    (work / "reference.txt").write_text(BODY, encoding="utf-8")
    return work


def test_the_child_reads_and_writes_inside_its_work_folder(tmp_path, monkeypatch):
    work = _workdir(tmp_path)
    _run(monkeypatch, work, [work / "reference.txt", work / "result.json", "reference.txt", "text/plain"])
    result = json.loads((work / "result.json").read_text(encoding="utf-8"))
    assert result["chunks"] and "합성 문서" in json.dumps(result, ensure_ascii=False)


def test_a_source_outside_the_work_folder_is_not_read(tmp_path, monkeypatch):
    work = _workdir(tmp_path)
    outside = tmp_path / "secret.txt"
    outside.write_text(BODY, encoding="utf-8")
    with pytest.raises(SystemExit) as stop:
        _run(monkeypatch, work, [outside, work / "result.json", "reference.txt", "text/plain"])
    assert stop.value.code == extract_module.EXIT_PATH_OUTSIDE_WORKDIR != 0
    assert not (work / "result.json").exists()


def test_a_source_that_climbs_out_with_dots_is_not_read(tmp_path, monkeypatch):
    work = _workdir(tmp_path)
    (tmp_path / "secret.txt").write_text(BODY, encoding="utf-8")
    with pytest.raises(SystemExit):
        _run(monkeypatch, work, [work / ".." / "secret.txt", work / "result.json", "reference.txt", "text/plain"])
    assert not (work / "result.json").exists()


def test_a_link_that_points_outside_is_not_read(tmp_path, monkeypatch):
    work = _workdir(tmp_path)
    outside = tmp_path / "secret.txt"
    outside.write_text(BODY, encoding="utf-8")
    (work / "link.txt").symlink_to(outside)
    with pytest.raises(SystemExit):
        _run(monkeypatch, work, [work / "link.txt", work / "result.json", "reference.txt", "text/plain"])
    assert not (work / "result.json").exists()


def test_the_result_is_not_written_outside_the_work_folder(tmp_path, monkeypatch):
    work = _workdir(tmp_path)
    with pytest.raises(SystemExit):
        _run(monkeypatch, work, [work / "reference.txt", tmp_path / "result.json", "reference.txt", "text/plain"])
    assert not (tmp_path / "result.json").exists()


def test_a_checkpoint_outside_the_work_folder_is_not_read(tmp_path, monkeypatch):
    work = _workdir(tmp_path)
    checkpoint = tmp_path / "continuation.json"
    checkpoint.write_text("{}", encoding="utf-8")
    with pytest.raises(SystemExit):
        _run(monkeypatch, work, [work / "reference.txt", work / "result.json", "reference.txt", "text/plain", checkpoint])
    assert not (work / "result.json").exists()


def test_a_sibling_folder_with_the_same_prefix_is_outside(tmp_path, monkeypatch):
    work = _workdir(tmp_path)
    sibling = tmp_path / "work-other"
    sibling.mkdir()
    (sibling / "reference.txt").write_text(BODY, encoding="utf-8")
    with pytest.raises(SystemExit):
        _run(monkeypatch, work, [sibling / "reference.txt", work / "result.json", "reference.txt", "text/plain"])


def test_without_a_work_folder_the_child_does_nothing(tmp_path, monkeypatch):
    work = _workdir(tmp_path)
    with pytest.raises(SystemExit):
        _run(monkeypatch, None, [work / "reference.txt", work / "result.json", "reference.txt", "text/plain"])
    assert not (work / "result.json").exists()


def test_the_parent_names_the_work_folder_for_the_child(tmp_path):
    env = library.build_isolated_extract_env(tmp_path, source_env={})
    assert env["LV_EXTRACT_WORKDIR"] == str(tmp_path)


def test_the_real_subprocess_still_extracts(tmp_path):
    result = library.isolated_extract(BODY.encode("utf-8"), "참고.txt", "text/plain", directory=tmp_path, timeout=120)
    assert "합성 문서" in json.dumps(result, ensure_ascii=False)


# --- 실연동 점검 도구의 결과 파일 -----------------------------------------------------------------------

def _tool():
    spec = importlib.util.spec_from_file_location("live_source_check_tk283", ROOT / "scripts" / "live_source_check.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_the_report_may_be_written_in_the_current_folder_or_a_temp_folder(tmp_path, monkeypatch):
    tool = _tool()
    monkeypatch.chdir(tmp_path)
    assert tool.report_path("live-source-check.json") == (tmp_path / "live-source-check.json").resolve()
    assert tool.report_path(str(tmp_path / "sub" / "out.json")) == (tmp_path / "sub" / "out.json").resolve()


def test_the_report_is_refused_outside_those_folders(tmp_path, monkeypatch):
    tool = _tool()
    inside = tmp_path / "inside"
    inside.mkdir()
    monkeypatch.chdir(inside)
    monkeypatch.setattr(tool.tempfile, "gettempdir", lambda: str(inside / "tmp"))
    for raw in ("../escape.json", str(tmp_path / "escape.json"), "/etc/escape.json"):
        with pytest.raises(SystemExit):
            tool.report_path(raw)


def test_a_bad_report_path_stops_the_tool_before_any_check_runs(tmp_path, monkeypatch, capsys):
    tool = _tool()
    inside = tmp_path / "inside"
    inside.mkdir()
    monkeypatch.chdir(inside)
    monkeypatch.setattr(tool.tempfile, "gettempdir", lambda: str(inside / "tmp"))
    monkeypatch.setattr(tool, "check_secrets", lambda: pytest.fail("경로가 틀리면 점검(유료 호출 포함)을 시작하지 않는다"))
    monkeypatch.setattr(sys, "argv", ["live_source_check.py", "--json-out", str(tmp_path / "escape.json")])
    with pytest.raises(SystemExit) as stop:
        tool.main()
    assert stop.value.code not in (0, None)
    assert not (tmp_path / "escape.json").exists()
