"""공식 DB 연결 진단 도구(TK-286): 집계만 찍고, 연결 제한을 짧게 둔 재시도를 센다."""
from pathlib import Path

from scripts import source_probe

ROOT = Path(__file__).resolve().parents[1]


def test_summary_counts_kinds_and_delays_without_any_detail():
    rows = [("ok", 0.81), ("connect:ConnectionResetError", 12.6), ("ok", 1.02), ("response:TimeoutError", 20.0)]
    assert source_probe.summarize(rows) == {
        "n": 4, "ok": 2, "kinds": {"ok": 2, "connect:ConnectionResetError": 1, "response:TimeoutError": 1},
        "ok_seconds": [0.81, 1.02, 1.02], "fail_seconds": [12.6, 20.0, 20.0]}


def test_summary_of_all_failures_has_no_success_delay():
    assert source_probe.summarize([("connect:TimeoutError", 4.0)])["ok_seconds"] is None


def test_retry_stops_at_the_first_answer_and_adds_up_the_time():
    answers = iter([("connect:TimeoutError", 4.0), ("connect:ConnectionResetError", 4.0), ("ok", 0.8)])
    seen = []

    def call(index, *, connect_timeout):
        seen.append(connect_timeout)
        return next(answers)

    assert source_probe.until_ok(3, tries=8, connect_timeout=4.0, call=call) == ("ok", 8.8, 3)
    assert seen == [4.0, 4.0, 4.0]


def test_retry_gives_up_after_the_allowed_tries():
    assert source_probe.until_ok(0, tries=3, connect_timeout=4.0,
                                 call=lambda index, *, connect_timeout: ("connect:TimeoutError", 4.0)) == ("connect:TimeoutError", 12.0, 3)


def test_without_a_key_nothing_is_sent(monkeypatch, capsys):
    monkeypatch.delenv("LV_LAW_GO_KR_OC", raising=False)
    monkeypatch.setattr(source_probe, "attempt", lambda *a, **k: (_ for _ in ()).throw(AssertionError("보내면 안 된다")))
    assert source_probe.main() == 0
    assert "NOT_MEASURED" in capsys.readouterr().out


def test_the_key_never_reaches_the_printed_lines(monkeypatch, capsys):
    monkeypatch.setenv("LV_LAW_GO_KR_OC", "secret-key-value")
    monkeypatch.setattr(source_probe, "attempt", lambda index, *, connect_timeout, read_timeout=20.0: ("ok", 0.5))
    monkeypatch.setattr(source_probe.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(source_probe.socket, "getaddrinfo", lambda *a, **k: [(0, 0, 0, "", ("192.0.2.1", 443))])
    assert source_probe.main() == 0
    out = capsys.readouterr().out
    assert "secret-key-value" not in out and "192.0.2.1" not in out and "DRF" not in out
    assert "연결 제한 4초" in out


def test_workflow_runs_the_probe_without_model_keys_and_never_with_the_paid_scoring():
    text = (ROOT / ".github/workflows/online-score.yml").read_text(encoding="utf-8")
    job = text[text.index("\n  probe:"):]
    assert "python scripts/source_probe.py" in job
    for key in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY"):
        assert key not in job
    score = text[text.index("\n  score:"):text.index("\n  probe:")]
    assert "github.event.inputs.probe != 'on'" in score           # 진단만 부른 실행은 유료 채점을 돌리지 않는다


def test_quick_check_passes_when_the_source_answers(monkeypatch, capsys):
    monkeypatch.setenv("LV_LAW_GO_KR_OC", "k")
    monkeypatch.setattr(source_probe, "attempt", lambda index, *, connect_timeout, read_timeout=20.0: ("ok", 0.8))
    monkeypatch.setattr(source_probe.time, "sleep", lambda seconds: None)
    assert source_probe.main(["--quick"]) == 0
    assert "닿음" in capsys.readouterr().out


def test_quick_check_fails_fast_when_this_runner_cannot_connect(monkeypatch, capsys):
    """실행기에서 연결이 전혀 맺어지지 않으면 설치·유료 호출 전에 실패로 끝낸다(새 실행기에서 다시 돌리도록)."""
    calls = []
    monkeypatch.setenv("LV_LAW_GO_KR_OC", "k")
    monkeypatch.setattr(source_probe, "attempt",
                        lambda index, *, connect_timeout, read_timeout=20.0: calls.append(connect_timeout) or ("connect:TimeoutError", connect_timeout))
    monkeypatch.setattr(source_probe.time, "sleep", lambda seconds: None)
    assert source_probe.main(["--quick"]) == 1
    assert len(calls) == source_probe.QUICK_TRIES and max(calls) <= 6
    assert "닿지 않음" in capsys.readouterr().out


def test_quick_check_needs_most_attempts_to_succeed(monkeypatch):
    answers = iter([("ok", 0.8), ("connect:ConnectionResetError", 5.0)] * 3)
    monkeypatch.setenv("LV_LAW_GO_KR_OC", "k")
    monkeypatch.setattr(source_probe, "attempt", lambda index, *, connect_timeout, read_timeout=20.0: next(answers))
    monkeypatch.setattr(source_probe.time, "sleep", lambda seconds: None)
    assert source_probe.main(["--quick"]) == 1          # 절반만 닿는 실행기에서는 조회가 빠진다


def test_full_probe_stops_early_when_nothing_connects(monkeypatch, capsys):
    calls = []
    monkeypatch.setenv("LV_LAW_GO_KR_OC", "k")
    monkeypatch.setattr(source_probe, "attempt",
                        lambda index, *, connect_timeout, read_timeout=20.0: calls.append(1) or ("connect:TimeoutError", connect_timeout))
    monkeypatch.setattr(source_probe.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(source_probe.socket, "getaddrinfo", lambda *a, **k: [])
    assert source_probe.main([]) == 0
    assert len(calls) == 10                               # 첫 구간만 보내고 끝낸다
    assert "닿지 않음" in capsys.readouterr().out


def test_scoring_job_checks_the_connection_before_installing_anything():
    text = (ROOT / ".github/workflows/online-score.yml").read_text(encoding="utf-8")
    score = text[text.index("\n  score:"):text.index("\n  probe:")]
    assert score.index("python scripts/source_probe.py --quick") < score.index("pip install -r requirements.txt")

