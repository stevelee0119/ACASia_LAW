"""TK-285·286 평가 도구: 막힌 호출의 검출 종류·자리 집계, 연결 진단의 통신 길. 실제 호출 없이 집계와 설정 읽기만 확인한다."""
import importlib.util
from pathlib import Path

from scripts import source_probe

ROOT = Path(__file__).resolve().parents[1]


def _load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _call(provider, ok=True, **extra):
    return {"provider": provider, "model": f"{provider}-model", "ok": ok, "cost_usd": 0.01, **extra}


def _result(executions):
    adapters = {"law_go_kr": {"requests": 10, "by_status": {"READY": 10}, "retryable_failures": 0}}
    return {"model_executions": executions, "run_manifest": {"source_lookup_summary": {"adapters": adapters}}}


REPORT = {"overall": 70.0, "defect_items": 3, "false_positives_total": 0, "a_grade_false_positives": 0, "items": []}
BLOCKED = ("INPUT_PRIVACY_BLOCKED [MASKING_PII_DETECTED:PII_INPUT_BLOCKED] types=VEHICLE:1; "
           "paths=cascade_source.official.case_number; mask=unrecorded(len=900); sha=0123456789ab; stage=PRIMARY_REASONER; sent=false")
CRITIC = ("INPUT_PRIVACY_BLOCKED [MASKING_PII_DETECTED:PII_INPUT_BLOCKED] types=PERSON:1,VEHICLE:2; "
          "paths=cascade_source.primary_verdict.rationa..,user; mask=unrecorded(len=900); sha=0123456789ab; "
          "stage=INDEPENDENT_CRITIC; sent=false")


def test_blocked_calls_report_kind_and_field_without_any_sentence():
    scorer = _load("score_online")
    unsafe = "INPUT_PRIVACY_BLOCKED 원고 김민수의 차량 12가3456; types=김민수; paths=원고 김민수; stage=primary; sent=false"
    calls = [_call("openai", ok=False, error=BLOCKED), _call("gemini", ok=False, error=BLOCKED),
             _call("anthropic", ok=False, error=CRITIC), _call("anthropic", ok=False, error=unsafe),
             _call("anthropic"), _call("openai"), _call("gemini")]
    card = scorer.build_card("holdout", _result(calls), REPORT)
    assert card["privacy_block_kinds"] == {
        "PERSON:1,VEHICLE:2 @ cascade_source.primary_verdict.rationa..,user": 1,
        "VEHICLE:1 @ cascade_source.official.case_number": 2}
    text = scorer.render(card)
    assert "막힌 호출에 남은 검출(종류:건수 @ 자리)" in text and "VEHICLE:1 @ cascade_source.official.case_number ×2" in text
    assert "김민수" not in text and "12가3456" not in text


def test_a_run_without_blocked_calls_prints_no_diagnostic_line():
    scorer = _load("score_online")
    card = scorer.build_card("holdout", _result([_call("openai"), _call("anthropic"), _call("gemini")]), REPORT)
    assert card["privacy_block_kinds"] == {} and "막힌 호출" not in scorer.render(card)


def test_probe_follows_the_proxy_setting_the_product_lookup_follows(monkeypatch):
    for name in ("HTTPS_PROXY", "https_proxy", "NO_PROXY", "no_proxy"):
        monkeypatch.delenv(name, raising=False)
    assert source_probe.proxy_target() is None                       # 설정이 없으면(GitHub Actions) 직접 연결
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:40315")
    assert source_probe.proxy_target() == ("127.0.0.1", 40315)
    monkeypatch.setenv("NO_PROXY", "localhost,.law.go.kr")
    assert source_probe.proxy_target() is None                       # 제외 목록에 든 호스트는 직접
    monkeypatch.setenv("NO_PROXY", "localhost,example.com")
    assert source_probe.proxy_target() == ("127.0.0.1", 40315)


def test_probe_neither_uses_nor_bypasses_a_proxy_it_does_not_handle(monkeypatch, capsys):
    monkeypatch.setenv("LV_LAW_GO_KR_OC", "secret-key-value")
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.example.com:3128")
    monkeypatch.delenv("NO_PROXY", raising=False)
    monkeypatch.delenv("no_proxy", raising=False)
    monkeypatch.setattr(source_probe, "attempt", lambda *a, **k: (_ for _ in ()).throw(AssertionError("보내면 안 된다")))
    assert source_probe.main(["--quick"]) == 1 and source_probe.main([]) == 0
    out = capsys.readouterr().out
    assert "NOT_MEASURED" in out and "proxy.example.com" not in out and "secret-key-value" not in out


def test_probe_opens_a_tunnel_through_the_proxy_and_does_not_connect_directly(monkeypatch):
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:40315")
    monkeypatch.delenv("NO_PROXY", raising=False)
    monkeypatch.delenv("no_proxy", raising=False)
    connection = source_probe._connection(4.0)
    assert (connection.host, connection.port) == ("127.0.0.1", 40315)
    assert (connection._tunnel_host, connection._tunnel_port) == (source_probe.HOST, 443)
    monkeypatch.delenv("HTTPS_PROXY")
    monkeypatch.delenv("https_proxy", raising=False)
    direct = source_probe._connection(4.0)
    assert direct.host == source_probe.HOST and direct._tunnel_host is None
