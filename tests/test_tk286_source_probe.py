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
