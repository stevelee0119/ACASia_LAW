"""TK-260: 재결례·위원회 결정·부처 해석·행정규칙·법원명 확인. 응답 꼴은 2026-12-31 공식 API 실측을 따른다."""
import asyncio
import json
import time

import httpx
import pytest

from packages.common.enums import CitationType, ExternalAIPolicy, Severity
from packages.legal_engine.actionable_guidance import SCOURT_RULING_SEARCH_URL
from packages.legal_engine.argument_validity_verifier import verify_argument_validity
from packages.legal_engine.citation_extractor import extract_from_text
from packages.legal_engine.public_authority import SOURCES, number_key, queries, same_agency
from packages.legal_engine.claim_review import review_claims
from packages.legal_engine.verifier import LegalVerifier
from packages.verification_engine.ai_document_detector import _unconfirmed_authority
from packages.verification_engine import pipeline as module
from packages.verification_engine.gate import evaluate_gate
from packages.verification_engine.review_items import build_document_review_items
from packages.pii_engine import PseudonymStore
from packages.report_engine.pdf_report import _citation_kind
from packages.source_adapters import SourceRegistry
from tests.test_analysis_completion import document
from tests.test_legal_completion import adapter, verifier  # noqa: F401

A, I, C = CitationType.ADMIN_APPEAL, CitationType.INTERPRETATION, CitationType.CASE


@pytest.mark.parametrize("text,kind,number,court,date", [
    ("조세심판원 2020. 5. 1. 선고 조심2019서1234 결정", A, "조심2019서1234", "조세심판원", "2020-05-01"),
    ("조심 2019서1234 (2020. 5. 1.)", A, "조심2019서1234", "조세심판원", "2020-05-01"),
    ("중앙행정심판위원회 2020. 2. 3.자 재결(사건번호 2020-12345)", A, "2020-12345", "중앙행정심판위원회", "2020-02-03"),
    ("경기도행정심판위원회 2021. 3. 4. 2021경기행심123 재결", A, "2021경기행심123", "경기도행정심판위원회", "2021-03-04"),
    ("국가인권위원회 2018. 5. 1. 17진정0123456 결정", A, "17진정0123456", "국가인권위원회", "2018-05-01"),
    ("고용노동부 2019. 3. 4. 근로기준정책과-1234 회신", I, "근로기준정책과-1234", "고용노동부", "2019-03-04"),
    ("고용노동부 2006. 7. 20. 고용서비스혁신단-4297 회신", I, "고용서비스혁신단-4297", "고용노동부", "2006-07-20"),
    ("고용노동부 2003. 3. 4. 인자 68500-102 회신", I, "인자68500-102", "고용노동부", "2003-03-04"),
    ("국세청 2008. 4. 16. 서면인터넷방문상담2팀-700 해석", I, "서면인터넷방문상담2팀-700", "국세청", "2008-04-16"),
    ("경기도행정심판위원회 2014. 1. 22. 경행심2013-1221 재결", A, "경행심2013-1221", "경기도행정심판위원회", "2014-01-22"),
    ("경기도행정심판위원회 2014. 7. 2. 2014경행심447 재결", A, "2014경행심447", "경기도행정심판위원회", "2014-07-02"),
    ("고용노동부 2021. 8. 31. 공무원노사관계과－1959 회신", I, "공무원노사관계과-1959", "고용노동부", "2021-08-31"),
    ("국세청 2012. 12. 28. 법규법인2012-490 해석", I, "법규법인2012-490", "국세청", "2012-12-28"),
    ("국세청 서면-2020-법령해석재산-1234 유권해석", I, "서면-2020-법령해석재산-1234", "국세청", None),
    ("법제처 안건번호 13-0200", I, "13-0200", "법제처", None),
    ("조심 2021부0077, 2022. 3. 4. 결정", A, "조심2021부0077", "조세심판원", "2022-03-04"),
    ("서울시 행정심판위원회 2020-4321 재결", A, "2020-4321", "서울시행정심판위원회", None),
    ("인권위 2019. 5. 6. 18-진정-0123400 결정", A, "18진정0123400", "국가인권위원회", "2019-05-06"),
    ("고용노동부 행정해석(근로기준정책과-4321, 2018. 7. 2.)", I, "근로기준정책과-4321", "고용노동부", "2018-07-02"),
    ("노동부 행정해석 근기 68207-1234, 2001. 6. 7.", I, "근기68207-1234", "고용노동부", "2001-06-07"),
    ("국세청 법인세과-77(2012. 1. 9.) 회신", I, "법인세과-77", "국세청", "2012-01-09"),
    ("국세청 서면-2020-법인-1234, 2020. 5. 6.", I, "서면-2020-법인-1234", "국세청", "2020-05-06"),
    ("대판 2014. 7. 24, 2012다49933", C, "2012다49933", "대법원", "2014-07-24"),
])
def test_reads_common_notations_once(text, kind, number, court, date):
    found = extract_from_text(f"원고는 {text} 등을 근거로 든다.")
    assert [(c.type, c.case_number, c.court, c.decision_date) for c in found] == [(kind, number, court, date)]


@pytest.mark.parametrize("text", [
    "피고는 총무과-1234호로 통지하였다.", "고용노동부 근로기준정책과-1234호 공문으로 과태료를 부과하였다.",
    "고용노동부 근로기준정책과-1234호 공문으로 과태료를 부과하면서 해석을 그르쳤다.",
    "고용노동부 근로기준정책과-1234호 공문의 회신 기한이 지났다.", "행정심판 청구서(2020-12345)를 제출하였다.",
    "국세청은 법인세과-77 문서로 자료 제출을 요구하였다.", "두 후보의 대결 구도는 2020. 1. 2. 정해졌다.",
    "원고는 2020-1234호 처분을 받았다.", "조심하여 2019년 서류 1234장을 냈다.", "노인권위원 17진정한 사과를 받았다."])
def test_document_numbers_are_not_authorities(text):
    assert extract_from_text(text) == []


@pytest.mark.parametrize("name", ["「5·18민주화운동 등에 관한 특별법」", "5·18민주화운동 등에 관한 특별법",
                                  "「제주4·3사건 진상규명 및 희생자 명예회복에 관한 특별법」"])
def test_law_names_with_dates_are_not_cut(name):
    assert [c.law_name for c in extract_from_text(f"원고는 {name} 제2조를 든다.")] == [name.strip("「」")]


def test_number_normalisation_and_padding():
    assert number_key("조심 2019서0123") == number_key("조심2019서123")
    assert queries("조심2019서123") == ["2019서123", "2019서0123"]
    assert queries("근기68207-1980") == ["근기68207-1980", "근기 68207-1980"]
    assert number_key("경행심2013-1221") == number_key("2013-01221")
    assert queries("2013-1262") == ["2013-1262", "2013-01262"]


def serve(monkeypatch, adapter, rows, details=None):
    """rows: target → 목록 행, details: target → (본문 최상위 키, 본문)."""
    asked = []

    def request(url, *, params):
        asked.append(params)
        target = params["target"]
        if "ID" in params:
            root, body = details[target]
            return httpx.Response(200, json={root: body})
        root, key = ("LawSearch", "law") if target in ("law", "eflaw") else (target[0].upper() + target[1:], target)
        root = "AdmRulSearch" if target == "admrul" else root
        return httpx.Response(200, json={root: {"totalCnt": len(rows.get(target, [])), "page": 1, key: rows.get(target, [])}})

    monkeypatch.setattr(adapter, "_http_get", request)
    return asked


DECC = {"행정심판재결례일련번호": "400", "사건번호": "2020-12345", "사건명": "시험", "재결청": "중앙행정심판위원회", "의결일자": "20200203"}
DECC_BODY = {"행정심판례일련번호": "400", "사건번호": "2020-12345", "사건명": "시험", "재결청": "중앙행정심판위원회", "의결일자": "20200203",
             "주문": "기각한다.", "청구취지": "취소를 구한다.", "이유": "이유이다."}


def test_admin_appeal_is_confirmed_with_real_response_keys(adapter, monkeypatch):  # noqa: F811
    serve(monkeypatch, adapter, {"decc": [DECC]}, {"decc": ("PrecService", DECC_BODY)})
    result = verifier(adapter).verify_citations(extract_from_text("중앙행정심판위원회 2020. 2. 3. 2020-12345 재결"))
    assert result.data["verdicts"][0]["status"] == "PARTIALLY_VERIFIED" and result.findings == []


@pytest.mark.parametrize("text", ["중앙행정심판위원회 2020. 2. 3. 2020-99999 재결", "법제처 2020. 2. 3. 회신 20-9999 해석례",
                                  "조심 2019서9999 결정", "고용노동부 근로기준정책과-9999 회신"])
def test_missing_number_is_reported_without_asserting_nonexistence(adapter, monkeypatch, text):  # noqa: F811
    serve(monkeypatch, adapter, {})
    result = verifier(adapter).verify_citations(extract_from_text(text))
    assert [v["status"] for v in result.data["verdicts"]] == ["NOT_FOUND"]
    assert [f.severity for f in result.findings] == [Severity.MEDIUM]
    assert "단정하지 않는다" in result.findings[0].detail
    assert result.data["verdicts"][0]["levels"]["existence"] == "NOT_FOUND"
    # DB가 모든 재결·해석을 싣지 않으므로 미발견만으로 문서를 차단하거나 AI가 지어낸 인용으로 세지 않는다.
    assert evaluate_gate(result.findings).hard_block_reasons == []
    assert not any(_unconfirmed_authority(f) for f in result.findings)


def test_failed_lookup_is_not_reported_as_missing(adapter, monkeypatch):  # noqa: F811
    monkeypatch.setattr(adapter, "_http_get", lambda url, *, params: httpx.Response(500))
    result = verifier(adapter).verify_citations(extract_from_text("조심 2019서1234"))
    assert result.data["verdicts"][0]["status"] == "UNVERIFIED" and result.findings == []


def test_short_number_is_narrowed_by_reply_date(adapter, monkeypatch):  # noqa: F811
    row = {"법령해석일련번호": "5", "안건번호": "법인세과-28", "안건명": "시험", "해석기관명": "국세청", "해석일자": "20130112"}

    def request(url, *, params):
        total = 1 if params.get("explYd") == "20130112~20130112" else 300
        return httpx.Response(200, json={"CgmExpc": {"totalCnt": total, "page": 1, "cgmExpc": [row]}})

    monkeypatch.setattr(adapter, "_http_get", request)
    dated, undated = (verifier(adapter).verify_citations(extract_from_text(f"국세청 {d}법인세과-28 해석")).data["verdicts"][0]["status"]
                      for d in ("2013. 1. 12. ", ""))
    assert (dated, undated) == ("PARTIALLY_VERIFIED", "UNVERIFIED")


def test_tax_tribunal_is_looked_up_as_a_ruling_and_wrong_date_is_flagged(adapter, monkeypatch):  # noqa: F811
    row = {"특별행정심판재결례일련번호": "7", "청구번호": "조심 2019서1234", "사건명": "시험", "재결청": "조세심판원", "의결일자": "20200501"}
    asked = serve(monkeypatch, adapter, {"ttSpecialDecc": [row]},
                  {"ttSpecialDecc": ("SpecialDeccService", {"특별행정심판재결례일련번호": "7", "청구번호": "", "이유": "이유이다."})})
    good, bad = (verifier(adapter).verify_citations(extract_from_text(f"조세심판원 {d} 조심 2019서1234 결정")) for d in ("2020. 5. 1.", "2021. 5. 1."))
    assert {p["target"] for p in asked} == {"ttSpecialDecc"}
    assert good.data["verdicts"][0]["status"] == "PARTIALLY_VERIFIED" and good.findings == []
    assert bad.data["verdicts"][0]["status"] == "CONTRADICTED" and len(bad.findings) == 1


@pytest.mark.parametrize("official,same", [("서울중앙지법", True), ("서울고법", False), ("대구지법포항지원", False)])
def test_abbreviated_official_court_name(official, same):
    citation = extract_from_text("서울중앙지방법원 2025. 5. 1. 선고 2023가합96954 판결")[0]
    assert (LegalVerifier._compare_metadata(citation, {"court": official}) == []) is same


def test_real_admin_rule_is_not_reported_as_missing_law(adapter, monkeypatch):  # noqa: F811
    rule = {"행정규칙일련번호": "9", "행정규칙명": "시험위원회 징계규칙", "소관부처명": "시험위원회"}
    serve(monkeypatch, adapter, {"admrul": [rule]})
    result = verifier(adapter).verify_citations(extract_from_text("「시험위원회 징계규칙」 제2조"))
    assert result.data["verdicts"][0]["levels"]["existence"] == "VERIFIED" and result.findings == []


@pytest.mark.parametrize("text", ["청구인은 행정심판위원회 2020-12345 재결을 든다.", "피청구인도 행정심판위원회 2020-12345 재결을 든다.",
                                  "원고는 중앙행심위 2020-12345 재결을 든다.", "원고는 국무총리행정심판위원회 2020-12345 재결을 든다."])
def test_subject_or_former_name_is_not_an_agency_mismatch(adapter, monkeypatch, text):  # noqa: F811
    listed = {**DECC, "재결청": "국민권익위원회"}
    serve(monkeypatch, adapter, {"decc": [listed]}, {"decc": ("PrecService", {**DECC_BODY, "재결청": "국민권익위원회"})})
    result = verifier(adapter).verify_citations(extract_from_text(text))
    assert [v["status"] for v in result.data["verdicts"]] == ["PARTIALLY_VERIFIED"] and result.findings == []


@pytest.mark.parametrize("written,official,same", [
    ("서울시행정심판위원회", "서울특별시행정심판위원회", True), ("경기도행정심판위원회", "경기도", True),
    ("강원도행정심판위원회", "강원특별자치도행정심판위원회", True), ("전라북도행정심판위원회", "전북특별자치도행정심판위원회", True),
    ("중앙행정심판위원회", "경기도행정심판위원회", False), ("경상남도행정심판위원회", "경상북도행정심판위원회", False),
    ("서울특별시교육청행정심판위원회", "서울특별시행정심판위원회", False)])
def test_same_appeal_commission(written, official, same):
    assert same_agency(written, official) is same


def test_failed_admin_rule_lookup_does_not_assert_missing_law(adapter, monkeypatch):  # noqa: F811
    def request(url, *, params):
        if params["target"] == "admrul":
            return httpx.Response(500)
        return httpx.Response(200, json={"LawSearch": {"totalCnt": 0, "page": 1, "law": []}})

    monkeypatch.setattr(adapter, "_http_get", request)
    result = verifier(adapter).verify_citations(extract_from_text("「시험위원회 징계규칙」 제2조"))
    assert result.data["verdicts"][0]["status"] == "UNVERIFIED"
    assert [f.severity for f in result.findings] == [Severity.INFO]


def test_generic_internal_rule_name_is_not_confirmed_by_a_namesake(adapter, monkeypatch):  # noqa: F811
    asked = serve(monkeypatch, adapter, {"admrul": [{"행정규칙일련번호": "9", "행정규칙명": "인사규정", "소관부처명": "시험청"}]})
    result = verifier(adapter).verify_citations(extract_from_text("피고 회사의 「인사규정」 제2조"))
    assert "admrul" not in {p["target"] for p in asked}
    assert [f.severity for f in result.findings] == [Severity.LOW]


@pytest.mark.parametrize("sentence,checked,flagged", [
    ("원고는 고용노동부 2019. 3. 4. 근로기준정책과-1234 회신을 유권해석으로 든다.", ["고용노동부 2019. 3. 4. 근로기준정책과-1234 회신"], False),
    ("원고는 고용노동부 2019. 3. 4. 근로기준정책과-1234 회신을 유권해석으로 든다.", [], True),
    ("원고는 고용노동부 근로기준정책과-1234 회신과 보건복지부 2020. 1. 2.자 유권해석을 든다.", ["고용노동부 근로기준정책과-1234 회신"], True)])
def test_looked_up_reply_is_not_also_called_unchecked(sentence, checked, flagged):
    doc = document(sentence)
    found = [f for f in review_claims(doc, checked_interpretations=checked)
             if f.confidence_features.get("claim_type") == "UNVERIFIED_ADMIN_INTERPRETATION"]
    assert bool(found) is flagged


@pytest.mark.parametrize("listed,status", [(True, "PARTIALLY_VERIFIED"), (False, "NOT_FOUND")])
def test_pipeline_reports_one_consistent_result_per_reply(adapter, monkeypatch, tmp_path, listed, status):  # noqa: F811
    row = {"법령해석일련번호": "5", "안건번호": "근로기준정책과-1234", "안건명": "시험", "해석기관명": "고용노동부", "해석일자": "20190304"}
    serve(monkeypatch, adapter, {"moelCgmExpc": [row] if listed else []},
          {"moelCgmExpc": ("CgmExpcService", {"법령해석일련번호": "5", "질의요지": "질의", "회답": "회답"})})
    doc = document("원고는 고용노동부 행정해석(근로기준정책과-1234, 2019. 3. 4.)을 근거로 든다.")
    registry = SourceRegistry()
    monkeypatch.setattr(SourceRegistry, "law", property(lambda self: adapter))
    monkeypatch.setattr(module, "parse_document", lambda *args, **kw: doc)
    monkeypatch.setattr(module, "PseudonymStore", lambda project_id: PseudonymStore(project_id, root=tmp_path))
    result = module.VerificationPipeline(registry=registry).run(
        "run-260", module.ProjectContext("project-260"), [module.DocumentInput("doc", "synthetic.txt", "synthetic.txt")]).documents[0]
    assert [v["status"] for v in result.engine_data["legal_verdicts"]] == [status]
    assert not [w for w in result.warnings if "법리 주장 검토" in w]
    about = [f for f in result.findings if "근로기준정책과" in f.title]
    assert [f.severity for f in about] == ([] if listed else [Severity.MEDIUM]), [f.title for f in about]


@pytest.mark.parametrize("text,noun", [
    ("원고는 중앙행정심판위원회 2021. 5. 6. 2021-98765 재결을 근거로 든다.", "재결례·결정례"),
    ("조심 2019서9999, 2020. 3. 4. 결정에 따르면 원고의 주장은 타당하다.", "재결례·결정례"),
    ("원고는 고용노동부 행정해석(근로기준정책과-1234, 2019. 3. 4.)을 근거로 든다.", "해석례"),
])
@pytest.mark.parametrize("status,basis", [("NOT_FOUND", "UNCONFIRMED"), ("CONTRADICTED", "CONTENT_MISMATCH")])
def test_authority_rows_never_speak_of_court_judgments(text, noun, status, basis):
    doc = document(text)
    citation = extract_from_text(text)[0]
    verdict = {"citation_id": citation.citation_id, "type": str(citation.type), "status": status,
               "official_record": {"id": "5"} if status == "CONTRADICTED" else None}
    result = asyncio.run(verify_argument_validity(doc, [citation], [verdict], [], external_ai_policy=ExternalAIPolicy.LOCAL_ONLY))
    assert [r.basis for r in result.rows] == [basis]
    shown = " ".join([json.dumps(r.to_dict(), ensure_ascii=False) for r in result.rows] + [f.title for f in result.findings])
    assert noun in shown
    for wrong in ("판례", "판결", "대법원", "사건번호", "CONFIRMED_NONEXISTENT"):
        assert wrong not in shown, (wrong, shown)


def test_court_case_rows_keep_their_wording():
    text = "대법원 2099. 1. 15. 선고 2019다99999 판결을 근거로 든다."
    doc, citation = document(text), extract_from_text(text)[0]
    verdict = {"citation_id": citation.citation_id, "type": "CASE", "status": "NOT_FOUND"}
    result = asyncio.run(verify_argument_validity(doc, [citation], [verdict], [], external_ai_policy=ExternalAIPolicy.LOCAL_ONLY))
    assert "판결문 사본" in result.rows[0].recommended_counteraction
    assert result.rows[0].actionable_guidance["official_portal_url"] == SCOURT_RULING_SEARCH_URL


@pytest.mark.parametrize("code,shown", [("ADMIN_APPEAL", "재결례·결정례"), ("INTERPRETATION", "해석례"), ("ADMIN_RULE", "행정규칙")])
def test_report_type_column_is_korean(code, shown):
    assert _citation_kind({"type": code}, {}) == shown


def test_statute_shaped_admin_rule_is_labelled_as_admin_rule():
    assert _citation_kind({"type": "STATUTE"}, {"official_record": {"rule_name": "규정"}}) == "행정규칙"
    assert _citation_kind({"type": "STATUTE"}, {"official_record": {"law_name": "법"}}) == "법령"


@pytest.mark.parametrize("kind,status,record,label", [
    ("ADMIN_APPEAL", "PARTIALLY_VERIFIED", {"source_id": "1"}, "공식 목록과 번호 일치 (내용·사건 적용은 직접 검토)"),
    ("INTERPRETATION", "PARTIALLY_VERIFIED", {"source_id": "1"}, "공식 목록과 번호 일치 (내용·사건 적용은 직접 검토)"),
    ("STATUTE", "PARTIALLY_VERIFIED", {"source_id": "1", "rule_name": "규정"}, "공식 목록과 이름 일치 (내용·사건 적용은 직접 검토)"),
    ("STATUTE", "PARTIALLY_VERIFIED", {"source_id": "1"}, "검토 완료"),
    ("INTERPRETATION", "PARTIALLY_VERIFIED", None, "같은 번호의 기록이 여러 건 (직접 선택 필요)"),
    ("ADMIN_APPEAL", "UNVERIFIED", None, "미확인 범위"),
])
def test_confirmed_authority_row_says_what_was_confirmed(kind, status, record, label):
    result = module.DocumentResult("doc", "synthetic.txt", citations=[{"citation_id": "c1", "type": kind, "raw_text": "인용", "page": 1}])
    result.engine_data["legal_verdicts"] = [{"citation_id": "c1", "type": kind, "status": status, "official_record": record}]
    assert [i.verdict_label for i in build_document_review_items(result)] == [label]


# --- 독립 검토(2026-12-31)에서 재현된 결함 -------------------------------------------------------------

@pytest.mark.parametrize("text,name", [
    ("쟁점 1·2 근로기준법 제23조 위반 여부", "근로기준법"), ("별지 1·2 민법 제750조를 본다.", "민법"),
    ("「2020년 개정 근로기준법」 제23조를 든다.", "근로기준법"), ("「1) 근로기준법」 제23조를 든다.", "근로기준법"),
    ("「민법 제750조 및 상법」 제24조를 든다.", "상법"),
    ("「구 5·18민주화운동 등에 관한 특별법」 제2조를 든다.", "5·18민주화운동 등에 관한 특별법"),
    ("원고는 6·25 전사자유해의 발굴 등에 관한 법률 제2조를 든다.", "6·25 전사자유해의 발굴 등에 관한 법률"),
    ("「4·16세월호참사 진상규명 및 안전사회 건설 등을 위한 특별법」 제2조를 든다.", "4·16세월호참사 진상규명 및 안전사회 건설 등을 위한 특별법")])
def test_only_event_dates_belong_to_a_law_name(text, name):
    assert [c.law_name for c in extract_from_text(text) if c.type == CitationType.STATUTE][-1] == name


@pytest.mark.parametrize("text,date", [
    ("조심 2019서1234, 2019. 1. 2.자 부과처분 취소 사건에서 본다.", None),
    ("작성일 2021. 3. 4.\n조심 2019서1234 결정을 보면", None),
    ("중앙행정심판위원회 2020-12345, 2020. 1. 2.자 운전면허취소처분 취소청구 재결", None),
    ("조심 2019서1234, 2020. 5. 1.자 결정을 본다.", "2020-05-01"), ("조심 2019서1234, 2020. 5. 1. 참조", "2020-05-01"),
    ("조세심판원은 2020. 5. 1. 조심 2019서1234 결정에서 판단하였다.", "2020-05-01")])
def test_unrelated_dates_are_not_ruling_dates(text, date):
    assert [c.decision_date for c in extract_from_text(text) if c.type == A] == [date]


def test_neighbouring_ruling_date_is_not_borrowed():
    found = extract_from_text("조심 2018서1111 2019. 5. 1., 조심 2019서1234 2020. 5. 1. 결정")
    assert [(c.case_number, c.decision_date) for c in found] == [("조심2018서1111", None), ("조심2019서1234", None)]


@pytest.mark.parametrize("text", [
    "산불조심 2020년 3월 캠페인 포스터를 게시하였다.", "낙상 조심 2021년 1월 안내문을 붙였다.",
    "마지막 대결은 2020. 1. 2. 19시 30분에 열렸다.", "서울중앙지방법원 2020. 1. 2., 10시 30분에 출석하였다.",
    "서울중앙지방법원 2020. 1. 2. 10시 30분에 출석하였다.",
    "원고는 2019. 3. 4. 조심2019서1234호로 심판청구를 하였다.", "고용노동부 근로기준정책과-1234의 회신 기한이 지났다.",
    "고용노동부 근로기준정책과-1234 회신 요청 공문을 받았다.", "국세청 해석 (납세자보호담당관-55호 접수증)",
    "고용노동부 회신 근로감독과-12호로 접수된 진정사건이다.", "고용노동부 고객상담센터-1350 회신",
    "국가인권위원회 26진정0001234호로 조사 중이다."])
def test_ordinary_words_and_pending_matters_are_not_citations(text):
    assert extract_from_text(text) == []


def test_pending_appeal_number_is_not_reported_missing(adapter, monkeypatch):  # noqa: F811
    serve(monkeypatch, adapter, {})
    result = verifier(adapter).verify_citations(extract_from_text("청구인의 사건(중앙행정심판위원회 2026-12345호)은 현재 심리 중이다."))
    assert [f for f in result.findings if f.severity != Severity.INFO] == []


@pytest.mark.parametrize("filler", ["대법원 2020. 1. 2.{}", "대판 2020. 1. 2{}", "고용노동부{}가-나", "조세심판원{}조심", "중앙행정심판위원회 2020. 1. 2{}재",
                                    "국가인권위원회{}진", "고용노동부 회신 가나과-12{}나", "조심 2019서12{}나", "법제처 법령해석{}가-나", "헌법재판소 2020. 1. 2{}가"])
def test_long_blank_runs_stay_fast(filler):
    def seconds(n):
        started = time.perf_counter()
        extract_from_text(filler.format(" " * n))
        return time.perf_counter() - started

    extract_from_text(filler.format("  "))
    assert seconds(1000) < 1.0


@pytest.mark.parametrize("text,status", [
    ("경기행심2020-12345 재결", "NOT_FOUND"), ("경행심2020-12345 재결", "NOT_FOUND"),
    ("서울특별시행정심판위원회 2020-12345 재결", "NOT_FOUND"), ("중앙행정심판위원회 2020-12345 재결", "PARTIALLY_VERIFIED"),
    ("경기도행정심판위원회 2020. 2. 3. 2020-12345 재결", "PARTIALLY_VERIFIED")])
def test_same_number_of_another_commission_is_not_a_match(adapter, monkeypatch, text, status):  # noqa: F811
    """번호는 위원회마다 따로 붙는다. 번호와 의결일이 모두 같으면 재결청 표기 차이로 본다(옛 기록은 처분청을 적기도 한다)."""
    serve(monkeypatch, adapter, {"decc": [DECC]}, {"decc": ("PrecService", DECC_BODY)})
    result = verifier(adapter).verify_citations(extract_from_text(text))
    assert [v["status"] for v in result.data["verdicts"]] == [status], result.data["verdicts"][0]["notes"]


@pytest.mark.parametrize("years", [(2009,), (2009, 2010)])
def test_reply_number_repeated_every_year_needs_a_matching_date(adapter, monkeypatch, years):  # noqa: F811
    rows = [{"법령해석일련번호": str(y), "안건번호": "재산세과-123", "안건명": "시험", "해석기관명": "국세청", "해석일자": f"{y}0304"} for y in years]
    serve(monkeypatch, adapter, {"ntsCgmExpc": rows})
    result = verifier(adapter).verify_citations(extract_from_text("국세청 2015. 3. 4. 재산세과-123 해석"))
    assert [v["status"] for v in result.data["verdicts"]] == ["NOT_FOUND"]
    assert "2009-03-04" in result.findings[0].detail and result.findings[0].severity == Severity.MEDIUM


@pytest.mark.parametrize("text,target,official", [
    ("조심 19서1234, 2020. 5. 1. 결정", "ttSpecialDecc", "조심 2019서1234"), ("국심 99서1234 결정", "ttSpecialDecc", "국심1999서1234"),
    ("조세심판원 2020. 5. 1. 2019서1234 결정", "ttSpecialDecc", "조심 2019서1234"),
    ("조심-2019-서-1234 결정", "ttSpecialDecc", "조심 2019서1234"),
    ("조심 2019서1235 결정", "ttSpecialDecc", "조심 2019서1234, 2019서1235(병합)"),
    ("국가인권위원회 17진정0123456 결정", "nhrck", "17진정0123456·17진정0123457(병합)"),
    ("국가인권위원회 17진정0123456 결정", "nhrck", "17-진정-0123456"),
    ("국세청 서면-2016-법령해석재산-4567 해석", "ntsCgmExpc", "서면-2016-법령해석재산-4567[법령해석과-1234]")])
def test_official_number_notations_match(adapter, monkeypatch, text, target, official):  # noqa: F811
    source = next(s for s in SOURCES.values() if s.target == target)
    row = {"자료일련번호": "7", source.number_key: official, "사건명": "시험", source.agency_key: "기관", source.date_key: "20200501"}

    def request(url, *, params):
        assert params["target"] == target
        return httpx.Response(200, json={"X": {"totalCnt": 1, "page": 1, target: [row]}} if "ID" not in params else {"X": {"자료일련번호": "7", "이유": "이유"}})

    monkeypatch.setattr(adapter, "_http_get", request)
    citations = extract_from_text(text)
    assert [c.type for c in citations] == [I if target == "ntsCgmExpc" else A]
    result = verifier(adapter).verify_citations(citations)
    assert result.data["verdicts"][0]["status"] == "PARTIALLY_VERIFIED" and result.findings == []


def test_unindexed_agency_reply_has_one_notice(adapter, monkeypatch, tmp_path):  # noqa: F811
    serve(monkeypatch, adapter, {})
    doc = document("원고는 행정안전부 2020. 3. 4. 지방공무원과-123 유권해석을 근거로 든다.")
    monkeypatch.setattr(SourceRegistry, "law", property(lambda self: adapter))
    monkeypatch.setattr(module, "parse_document", lambda *args, **kw: doc)
    monkeypatch.setattr(module, "PseudonymStore", lambda project_id: PseudonymStore(project_id, root=tmp_path))
    result = module.VerificationPipeline(registry=SourceRegistry()).run(
        "run-260", module.ProjectContext("project-260"), [module.DocumentInput("doc", "synthetic.txt", "synthetic.txt")]).documents[0]
    assert len([f for f in result.findings if "해석" in f.title]) == 1, [f.title for f in result.findings]


def test_constitutional_citation_with_comma_keeps_its_type():
    found = extract_from_text("헌법재판소 2020. 3. 26, 2018헌바123 결정")
    assert [(c.type, c.decision_date) for c in found] == [(CitationType.CONSTITUTIONAL, "2020-03-26")]


@pytest.mark.parametrize("official", ["서울고법(춘천)", "서울고등법원(춘천재판부)"])
def test_high_court_branch_panel_is_the_same_court(official):
    citation = extract_from_text("서울고등법원 2020. 5. 1. 선고 2019나1234 판결")[0]
    assert LegalVerifier._compare_metadata(citation, {"court": official}) == []


# --- 온라인 실측(2026-12-31)에서 드러난 것 -------------------------------------------------------------

@pytest.mark.parametrize("name", ["시험위원회 적극행정 공무원의 징계절차에서의 소명 또는 소송 등에 관한 지원 지침", "시험공무원 징계령 세부시행규칙"])
def test_listed_admin_rule_with_long_or_unusual_name_is_confirmed(adapter, monkeypatch, name):  # noqa: F811
    serve(monkeypatch, adapter, {"admrul": [{"행정규칙일련번호": "9", "행정규칙명": name, "소관부처명": "시험청"}]})
    citations = extract_from_text(f"피고는 「{name}」 제2조를 든다.")
    assert [c.law_name for c in citations] == [name]
    result = verifier(adapter).verify_citations(citations)
    assert [f for f in result.findings if f.severity != Severity.INFO] == []


def test_enforcement_rule_of_a_statute_is_not_looked_up_as_admin_rule(adapter, monkeypatch):  # noqa: F811
    asked = serve(monkeypatch, adapter, {})
    verifier(adapter).verify_citations(extract_from_text("「가상시험진흥법 시행규칙」 제2조"))
    assert "admrul" not in {p["target"] for p in asked}


@pytest.mark.parametrize("text,number", [
    ("국가인권위원회 2018. 1. 26. 17직권0001234 결정", "17직권0001234"), ("행정안전부 2018. 1. 29. 지방세운영-123 회신", "지방세운영-123")])
def test_other_official_number_forms(text, number):
    assert [c.case_number for c in extract_from_text(text)] == [number]


@pytest.mark.parametrize("text", ["행정안전부 회신 별지-123", "고용노동부 2020. 1. 2. 고객상담센터-1350 회신"])
def test_unlabelled_number_without_date_is_not_a_reply(text):
    assert [c.case_number for c in extract_from_text(text) if c.case_number] == []


def test_impossible_date_is_not_counted_as_an_official_lookup(adapter, monkeypatch, tmp_path):  # noqa: F811
    """없는 날짜라서 불일치인 해석은 공식 DB를 조회한 것이 아니다. '공식 출처 미확인' 안내가 남아야 한다."""
    serve(monkeypatch, adapter, {})
    doc = document("원고는 국방부 시험관리관실 2025. 2. 31.자 유권해석을 근거로 든다.")
    monkeypatch.setattr(SourceRegistry, "law", property(lambda self: adapter))
    monkeypatch.setattr(module, "parse_document", lambda *args, **kw: doc)
    monkeypatch.setattr(module, "PseudonymStore", lambda project_id: PseudonymStore(project_id, root=tmp_path))
    result = module.VerificationPipeline(registry=SourceRegistry()).run(
        "run-260", module.ProjectContext("project-260"), [module.DocumentInput("doc", "synthetic.txt", "synthetic.txt")]).documents[0]
    assert any("유권해석 미확인" in f.title for f in result.findings), [f.title for f in result.findings]


@pytest.mark.parametrize("written,name", [
    ("없는업무 4·16세월호참사 시험위원회 징계규칙", "없는업무 4·16세월호참사 시험위원회 징계규칙"),
    ("구 4·16세월호참사 시험위원회 징계규칙", "4·16세월호참사 시험위원회 징계규칙"),
    ("2020년 개정 4·16세월호참사 시험위원회 징계규칙", "4·16세월호참사 시험위원회 징계규칙"),
    ("1) 4·16세월호참사 시험위원회 징계규칙", "4·16세월호참사 시험위원회 징계규칙")])
def test_words_before_event_date_inside_brackets_stay_in_the_name(written, name):
    assert [c.law_name for c in extract_from_text(f"「{written}」 제2조를 든다.")] == [name]


@pytest.mark.parametrize("text,flagged", [
    ("「시험기관 업무처리 지침」 제2조를 든다.", False), ("「시험기관 업무처리 지침」(시험청 훈령 제7호) 제2조를 든다.", True)])
def test_rule_kind_is_compared_only_when_the_document_states_it(adapter, monkeypatch, text, flagged):  # noqa: F811
    """이름이 '지침'으로 끝나도 발령 형식은 예규·훈령일 수 있다. 문서가 발령 형식을 적었을 때만 견준다."""
    row = {"행정규칙일련번호": "9", "행정규칙명": "시험기관 업무처리 지침", "소관부처명": "시험청", "행정규칙종류": "예규", "발령번호": "7"}
    serve(monkeypatch, adapter, {"admrul": [row]}, {"admrul": ("AdmRulService", {"행정규칙기본정보": row, "조문내용": ["제2조(목적) 내용"]})})
    result = verifier(adapter).verify_citations(extract_from_text(text))
    assert any("식별정보 불일치" in f.title for f in result.findings) is flagged


@pytest.mark.parametrize("written,chosen", [("경기도행정심판위원회", "2"), ("국민권익위원회", "2"), ("중앙행정심판위원회", "1")])
def test_same_number_listed_under_two_agencies_picks_the_written_one(adapter, monkeypatch, written, chosen):  # noqa: F811
    """위원회를 적지 않았으면 번호의 지역 약칭(경행심)으로 고른다."""
    rows = [{**DECC, "행정심판재결례일련번호": i, "사건번호": "경행심2020-12345", "재결청": a} for i, a in (("1", "국민권익위원회"), ("2", "경기도행정심판위원회"))]
    serve(monkeypatch, adapter, {"decc": rows}, {"decc": ("PrecService", {**DECC_BODY, "사건번호": "경행심2020-12345", "행정심판례일련번호": chosen})})
    result = verifier(adapter).verify_citations(extract_from_text(f"{written} 2020. 2. 3. 경행심2020-12345 재결"))
    assert [v["status"] for v in result.data["verdicts"]] == ["PARTIALLY_VERIFIED"]
    assert result.data["verdicts"][0]["official_record"]["source_id"] == chosen


@pytest.mark.parametrize("official,status", [("시험해석과-1234(2020. 3. 4.)", "PARTIALLY_VERIFIED"), ("시험해석과-9999", "UNVERIFIED")])
def test_reply_missed_by_number_search_is_sought_among_replies_of_that_day(adapter, monkeypatch, official, status):  # noqa: F811
    """공식 번호 칸에 날짜 등이 붙어 있으면 번호 검색이 비어 돌아온다. 그날의 회신 목록에서 같은 번호를 찾는다."""
    row = {"법령해석일련번호": "5", "안건번호": official, "안건명": "시험", "해석기관명": "국방부", "해석일자": "20200304"}

    def request(url, *, params):
        rows = [] if "query" in params else [row]
        return httpx.Response(200, json={"CgmExpc": {"totalCnt": len(rows), "page": 1, "cgmExpc": rows}} if "ID" not in params
                              else {"CgmExpcService": {"법령해석일련번호": "5", "회답": "회답"}})

    monkeypatch.setattr(adapter, "_http_get", request)
    result = verifier(adapter).verify_citations(extract_from_text("국방부 2020. 3. 4. 시험해석과-1234 회신"))
    assert [v["status"] for v in result.data["verdicts"]] == [status], result.data["verdicts"][0]["notes"]


# --- 재검토(2026-12-31)에서 재현된 결함 ----------------------------------------------------------------
# 결정이 있었다는 표지(결정·재결·회신이라는 말, 의결일, '…에 따르면')가 있는 번호만 찾지 못했을 때 지적한다.

@pytest.mark.parametrize("text,numbers", [
    ("중앙행정심판위원회 2020. 2. 3. 2020-12345 재결은 수사가 진행 중인 정보도 공개 대상이라고 보았다.", ["2020-12345"]),
    ("법제처 13-0200 해석례는 조사 중 해당 여부를 다루었다.", ["13-0200"]),
    ("중앙행정심판위원회 2020. 2. 3. 2020-12345 재결로 청구인의 청구가 인용되었다.", ["2020-12345"]),
    ("조심 2019서1234 결정으로 원고의 심판청구가 인용되었다.", ["조심2019서1234"]),
    ("조세심판원은 2020. 5. 1. 조심 2019서1234호로 원고의 심판청구를 모두 기각하였다.", ["조심2019서1234"]),
    ("조세심판원은 조심 2019서1234호로 원고의 심판청구를 일부 인용하였다.", ["조심2019서1234"]),
    ("중앙행정심판위원회는 2020. 2. 3. 2020-12345호로 청구인의 신청을 기각하였다.", ["2020-12345"]),
    ("조심 2019서1234 결정, 조심 2020서1111(심리 중)", ["조심2019서1234"]),
    ("중앙행정심판위원회 2020. 2. 3. 2020-12345 재결\n요구사항 정리", ["2020-12345"]),
    ("법제처 13-0200 해석례\n공문서 관리", ["13-0200"]), ("국세청 2020. 1. 2. 법인세과-77 회신 공문은 다음과 같다.", ["법인세과-77"]),
    ("국가인권위원회 2018. 5. 1. 결정 17진정0123456", ["17진정0123456"]),
    ("고용노동부 근로기준정책과-1234, 2018. 7. 2. 질의회신", ["근로기준정책과-1234"]),
    ("고용노동부 임금근로시간과-1234, 2020. 5. 6. 행정해석", ["임금근로시간과-1234"]),
    ("국무총리행정심판위원회 2003. 1. 2. 02-01234 재결", ["02-01234"])])
def test_decided_authorities_are_kept(text, numbers):
    found = [c for c in extract_from_text(text) if c.type in (A, I)]
    assert [c.case_number for c in found] == numbers
    assert not any(c.attributes.get("undecided") for c in found)


@pytest.mark.parametrize("text", [
    "사건  조심 2026서1234 종합소득세 부과처분 취소청구", "사건번호 2026경기행심123 영업정지처분 취소청구",
    "사    건  중앙행정심판위원회 2026-12345 정보공개거부처분 취소청구",
    "원고는 조세심판원에 심판청구(조심 2026서1234)를 제기하였고, 아직 결정이 없다.",
    "중앙행정심판위원회 2020. 2. 3. 2020-12345 심리기일 통지를 받았다.", "이 사건은 조심 2026서1234호로 계류 중이다.",
    "국가인권위원회 26진정0001234 사건의 진정인이다.", "조심 2026서1234 답변서를 제출한다.",
    "고용노동부 2020. 1. 2. 회신(붙임-3)", "국세청 2020. 1. 2. 회신(증거자료-3)", "고용노동부 2020. 1. 2. 접수번호-123456 회신",
    "고용노동부는 2020. 3. 4. 코로나-19 회시를 하였다.", "고용노동부 고시 2020-123 해석", "조세심판원 2020. 5. 1. 10층 1002호",
    "법제처 02-2100-2500", "법무법인은 중앙행정심판위원회 2020-2021년 통계를 든다."])
def test_own_pending_or_unrelated_numbers_are_never_flagged(adapter, monkeypatch, text):  # noqa: F811
    serve(monkeypatch, adapter, {})
    result = verifier(adapter).verify_citations(extract_from_text(text))
    assert [f.title for f in result.findings if f.severity != Severity.INFO] == []


def test_bare_number_is_confirmed_when_listed_and_silent_when_not(adapter, monkeypatch):  # noqa: F811
    text = "국가인권위원회 26진정0001234 사건의 진정인이다."
    serve(monkeypatch, adapter, {})
    missing = verifier(adapter).verify_citations(extract_from_text(text))
    assert missing.data["verdicts"][0]["status"] == "UNVERIFIED" and missing.findings == []
    assert "진행 중" in missing.data["verdicts"][0]["notes"][-1]


@pytest.mark.parametrize("text", ["부산광역시행정심판위원회 2020-123 재결", "부산광역시행정심판위원회 2020. 1. 2. 2020-123 재결",
                                  "경기도교육청행정심판위원회 2020-123 재결", "경상남도행정심판위원회 재결 2020-12345"])
def test_regional_commission_is_never_matched_to_the_central_record(adapter, monkeypatch, text):  # noqa: F811
    rows = [DECC, {**DECC, "행정심판재결례일련번호": "401", "사건번호": "2020-00123", "의결일자": "20200310"}]
    serve(monkeypatch, adapter, {"decc": rows}, {"decc": ("PrecService", DECC_BODY)})
    result = verifier(adapter).verify_citations(extract_from_text(text))
    assert [v["status"] for v in result.data["verdicts"]] == ["NOT_FOUND"]
    assert "다른 위원회" in result.findings[0].detail


def test_different_commission_on_the_same_day_is_told_to_the_user(adapter, monkeypatch):  # noqa: F811
    serve(monkeypatch, adapter, {"decc": [DECC]}, {"decc": ("PrecService", DECC_BODY)})
    result = verifier(adapter).verify_citations(extract_from_text("부산광역시행정심판위원회 2020. 2. 3. 2020-12345 재결"))
    assert result.data["verdicts"][0]["status"] == "PARTIALLY_VERIFIED"
    assert [f.severity for f in result.findings] == [Severity.INFO] and "중앙행정심판위원회" in result.findings[0].detail


@pytest.mark.parametrize("text", ["피고 회사의 「교직원 징계규정」 제12조", "서울특별시 「공무직 근로자 관리규정」 제3조", "피고 학교법인의 「교직원 징계규정」 제12조"])
def test_private_or_local_rule_is_not_confirmed_by_a_ministry_namesake(adapter, monkeypatch, text):  # noqa: F811
    rows = [{"행정규칙일련번호": str(i), "행정규칙명": n, "소관부처명": "시험청"} for i, n in enumerate(("교직원 징계규정", "공무직 근로자 관리규정"))]
    serve(monkeypatch, adapter, {"admrul": rows})
    result = verifier(adapter).verify_citations(extract_from_text(text))
    assert [f.severity for f in result.findings] == [Severity.LOW]


LONG_RULE = "시험위원회 소속 공무원 포상업무 처리와 청원경찰 징계에 필요한 사항에 관한 규정"


@pytest.mark.parametrize("listed,confirmed", [(LONG_RULE, True), ("다른청 급식시설 운영에 필요한 사항에 관한 규정", False)])
def test_long_rule_name_is_compared_in_full(adapter, monkeypatch, listed, confirmed):  # noqa: F811
    serve(monkeypatch, adapter, {"admrul": [{"행정규칙일련번호": "9", "행정규칙명": listed, "소관부처명": "시험청"}]})
    citations = extract_from_text(f"「{LONG_RULE}」 제2조")
    assert [c.law_name for c in citations] == [LONG_RULE]
    result = verifier(adapter).verify_citations(citations)
    assert (result.data["verdicts"][0]["status"] == "PARTIALLY_VERIFIED") is confirmed


@pytest.mark.parametrize("text", ["두 팀의 대결 2020. 1. 2. 20대 10으로 끝났다.", "대판 2020. 1. 2. 10장 20매를 제출한다.",
                                  "대구지방법원 2020. 1. 2. 50만 1234원을 납부하였다."])
def test_counts_after_abbreviated_court_are_not_case_numbers(text):
    assert extract_from_text(text) == []


@pytest.mark.parametrize("text,date", [
    ("조심 2019서1234, 2020. 5. 1. 조세심판관합동회의 결정", "2020-05-01"), ("조심 2019서1234, 2020. 5. 1. 외 다수", "2020-05-01"),
    ("조심 2019서1234, 2020. 5. 1. 같은 뜻", "2020-05-01"),
    ("국세청 서면-2020-법령해석재산-1234 [법령해석과-567], 2020. 5. 6.", "2020-05-06"),
    ("대판(전합) 2020. 1. 2. 2019다1234", "2020-01-02")])
def test_decision_date_with_common_endings(text, date):
    assert [c.decision_date for c in extract_from_text(text)] == [date]


def test_repeated_number_with_no_matching_date_is_reported(adapter, monkeypatch):  # noqa: F811
    rows = [{"특별행정심판재결례일련번호": str(i), "청구번호": "조심 2018부0077", "재결청": "조세심판원", "의결일자": d} for i, d in enumerate(("20180301", "20190301"))]
    serve(monkeypatch, adapter, {"ttSpecialDecc": rows})
    result = verifier(adapter).verify_citations(extract_from_text("조심 2018부77, 2021. 4. 1. 결정"))
    assert result.data["verdicts"][0]["status"] == "NOT_FOUND" and "2018-03-01" in result.findings[0].detail


@pytest.mark.parametrize("prefix", ["이른바 ", "(구) ", "개정 "])
def test_modifier_before_event_date_is_dropped(prefix):
    assert [c.law_name for c in extract_from_text(f"「{prefix}5·18민주화운동 등에 관한 특별법」 제2조")] == ["5·18민주화운동 등에 관한 특별법"]


def test_confirmed_rule_does_not_keep_the_statute_search_note(adapter, monkeypatch):  # noqa: F811
    name = "시험위원회 소속 공무원의 징계 및 소청 절차 등에 관한 규정"
    serve(monkeypatch, adapter, {"admrul": [{"행정규칙일련번호": "9", "행정규칙명": name, "소관부처명": "시험위원회"}]})
    result = verifier(adapter).verify_citations(extract_from_text(f"「{name}」 제3조"))
    assert not any("법령 후보가 없다" in n for n in result.data["verdicts"][0]["notes"])
