# -*- coding: utf-8 -*-
"""온라인 채점 실행을 차례로 돌리는 운전 도구의 판단 규칙 (TK-282·286).

법령정보센터에 닿지 않는 실행기가 잡힌 작업만 다시 돌리고, 다른 단계에서 실패하면 유료 호출이 섞였을 수 있으므로
멈춘다. 이 시험은 그 판단만 본다(GitHub를 부르지 않는다).
"""
from __future__ import annotations

from scripts import online_measure_driver as driver


def test_nothing_failed_means_done():
    assert driver.next_step([], reruns=0) == ("ok", "")


def test_connection_check_failure_is_rerun():
    failed = [("완전 온라인 채점 (dev)", [driver.CONNECT_STEP])]
    assert driver.next_step(failed, reruns=3)[0] == "rerun"


def test_failure_at_another_step_stops_the_run():
    failed = [("완전 온라인 채점 (dev)", [driver.CONNECT_STEP]), ("완전 온라인 채점 (holdout)", ["채점"])]
    action, why = driver.next_step(failed, reruns=0)
    assert action == "stop" and "holdout" in why and "dev" not in why


def test_a_failed_job_without_step_detail_is_not_blindly_rerun():
    assert driver.next_step([("완전 온라인 채점 (dev)", [])], reruns=0)[0] == "stop"


def test_reruns_are_bounded():
    failed = [("완전 온라인 채점 (dev)", [driver.CONNECT_STEP])]
    assert driver.next_step(failed, reruns=driver.MAX_RERUNS)[0] == "stop"


def test_dispatch_fields_carry_every_input():
    fields = driver.dispatch_fields("claude/x", {"only": "sealed_20270102", "overclaim": "on"})
    assert fields == ["-f", "ref=claude/x", "-f", "inputs[only]=sealed_20270102", "-f", "inputs[overclaim]=on"]


def test_state_file_must_be_inside_the_working_or_temp_folder(monkeypatch, tmp_path):
    import pytest

    work = tmp_path / "work"
    work.mkdir()
    (tmp_path / "outside.json").write_text("{}", encoding="utf-8")
    monkeypatch.chdir(work)
    monkeypatch.setattr(driver.tempfile, "gettempdir", lambda: str(work))
    with pytest.raises(SystemExit):
        driver.state_file(str(tmp_path / "outside.json"))
    with pytest.raises(SystemExit):
        driver.state_file("../outside.json")
    assert driver.state_file("state.json") == work / "state.json"
