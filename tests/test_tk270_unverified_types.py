"""TK-270: '확인하지 못한 항목'은 실제로 확인하지 못한 것만 유형별로 묶어 보인다.

사용자 지시(2027-01-01): 사건 적용 판단은 미확인이 아니다. 법령은 사건 기준일 이후 '그 조문의 내용'이 바뀐
경우에만 확인하도록 안내한다(법령의 다른 부분만 개정됐으면 안내하지 않는다). 아래 자료는 모두 합성이다.
"""
from copy import deepcopy

import httpx
import pytest

from packages.common.enums import VerificationStatus
from packages.common.unverified import group_unverified, revised_provisions, truly_unverified
from test_legal_completion import adapter, history_row, law_body, statute, verifier  # noqa: F401


def _install(monkeypatch, adapter, change=None, *, fail_current=False, old_change=None):  # noqa: F811
    """기준일 당시 판(MST 100)과 현행 판(MST 200)을 돌려준다. change(body)는 현행 판에만 준다."""
    rows = [history_row(), history_row("200", "20220101", "20210601")]
    calls = []

    def request(url, *, params):
        calls.append(deepcopy(params))
        if "MST" in params:
            row = next(r for r in rows if r["법령일련번호"] == params["MST"])
            body = law_body(row["법령일련번호"], row["시행일자"], row["공포일자"])
            if params["MST"] == "200":
                if fail_current:
                    return httpx.Response(500, json={}, request=httpx.Request("GET", url))
                if change:
                    change(body["법령"])
            elif old_change:
                old_change(body["법령"])
            payload = body
        else:
            payload = {"LawSearch": {"totalCnt": len(rows), "page": 1, "law": rows}}
        return httpx.Response(200, json=payload, request=httpx.Request("GET", url))
    monkeypatch.setattr(adapter, "_http_get", request)
    return calls


def _verify(adapter, **kw):  # noqa: F811
    return verifier(adapter).verify_citations([statute(**kw)], case_date="2020-01-01", current_date="2026-09-18")


def _edit_other_article(law):
    law["조문"]["조문단위"].append({"조문번호": "12", "조문여부": "조문", "조문시행일자": "20220101",
                                "조문내용": "제12조(신설) 새로 들어온 다른 조문이다."})
    law["조문"]["조문단위"][0]["항"][1]["항내용"] = "두 번째 항만 바뀐 문언이다."


def _edit_cited_subitem(law):
    law["조문"]["조문단위"][0]["항"][0]["호"][0]["목"][0]["목내용"] = "개정되어 요건이 더해진 첫 번째 조건이다."


def _old_transitional(law):
    law["부칙"]["부칙단위"] = [
        {"부칙공포일자": "19620120", "부칙공포번호": "3", "부칙내용": "제2조(경과조치) 종전의 규정에 따른다. 다만, 제3조는 공포한 날부터 시행한다."},
        law["부칙"]["부칙단위"]]


@pytest.mark.parametrize("change", [None, _edit_other_article], ids=["그대로", "다른 조문만 개정"])
def test_statute_is_not_flagged_when_the_cited_text_did_not_change(adapter, monkeypatch, change):  # noqa: F811
    _install(monkeypatch, adapter, change, old_change=_old_transitional)
    result = _verify(adapter)
    [verdict] = result.data["verdicts"]
    assert verdict["review"]["revision"]["status"] == "UNCHANGED"
    assert verdict["levels"]["temporal"] == "VERIFIED" and verdict["status"] == "VERIFIED"
    assert not [i for i in result.unverified_items if truly_unverified(i)]
    assert not revised_provisions(result.unverified_items)
    assert not any("부칙" in n or "확인이 필요" in n for n in verdict["notes"])


def test_revision_marks_alone_are_not_a_change(adapter, monkeypatch):  # noqa: F811
    def marks(law):
        item = law["조문"]["조문단위"][0]["항"][0]["호"][0]["목"][0]
        item["목내용"] = item["목내용"].replace(" 첫 번째", "  첫 번째") + " <개정 2021. 6. 1.>"
    _install(monkeypatch, adapter, marks)
    assert _verify(adapter).data["verdicts"][0]["review"]["revision"]["status"] == "UNCHANGED"


def test_changed_cited_text_is_reported_with_both_versions(adapter, monkeypatch):  # noqa: F811
    _install(monkeypatch, adapter, _edit_cited_subitem)
    result = _verify(adapter)
    revision = result.data["verdicts"][0]["review"]["revision"]
    assert revision["status"] == "CHANGED"
    assert revision["then_text"] == "원문에서 정확히 확인하는 첫 번째 조건이다."
    assert revision["now_text"] == "개정되어 요건이 더해진 첫 번째 조건이다."
    assert (revision["then_effective_from"], revision["now_effective_from"]) == ("2019-01-01", "2022-01-01")
    [row] = revised_provisions(result.unverified_items * 3)
    assert row["target"] == "검증법 제10조의2 제1항 제1호 가목" and row["count"] == 3
    # 개정 안내는 '확인하지 못함'이 아니다.
    assert not [i for i in result.unverified_items if truly_unverified(i)]


def test_deleted_later_is_a_change(adapter, monkeypatch):  # noqa: F811
    def delete(law):
        law["조문"]["조문단위"][0] = {"조문번호": "10", "조문가지번호": "2", "조문여부": "조문",
                                 "조문시행일자": "20220101", "조문내용": "제10조의2 삭제"}
    _install(monkeypatch, adapter, delete)
    revision = _verify(adapter).data["verdicts"][0]["review"]["revision"]
    assert revision["status"] == "CHANGED" and revision["now_text"] == "현행법에서 삭제됨"


def test_failed_lookup_of_the_current_text_is_said_not_hidden(adapter, monkeypatch):  # noqa: F811
    _install(monkeypatch, adapter, fail_current=True)
    result = _verify(adapter)
    assert result.data["verdicts"][0]["review"]["revision"]["status"] == "UNKNOWN"
    assert any("바뀌었는지 확인하지 못했다" in n for n in result.data["verdicts"][0]["notes"])


def test_current_text_is_fetched_once_for_repeated_citations(adapter, monkeypatch):  # noqa: F811
    calls = _install(monkeypatch, adapter, _edit_other_article)
    verifier(adapter).verify_citations([statute(), statute(), statute()], case_date="2020-01-01",
                                       current_date="2026-09-18")
    assert sum(1 for p in calls if p.get("MST") == "200") == 1


def _item(reason, status="UNVERIFIED", scope="UNVERIFIED", kind="citation", raw="합성 인용", **kw):
    return {"kind": kind, "raw_text": raw, "status": status, "scope": scope, "reason": reason, **kw}


APPLIES = [
    _item("공식 원문과 일치 확인 — 사건 적용성은 사람이 검토", "VERIFIED", "PARTIAL", "applicability"),
    _item("판례 존재·메타데이터 확인과 취지·사건 적용 가능성 검토는 별도이다", "PARTIALLY_VERIFIED", "PARTIAL"),
    # 이미 저장된 옛 결과: 확인 상태가 검토 기준일 묶음(incident)으로 덮여 있고 옛 부칙 안내가 붙어 있다.
    _item("기준일·조문 시행일 또는 부분 시행 조건 확인이 필요하다; 부칙·경과조치의 사건 적용 여부는 검토자가 확인해야 한다 "
          "(부칙 내용: 부칙 <제3호>\n제1조; 제2조 생략...); 시행 버전·본문 대조는 사건에 대한 법률 적용 결론이 아니다",
          "PARTIALLY_VERIFIED", "incident"),
]


def test_applicability_is_never_counted_as_unverified():
    assert not any(truly_unverified(i) for i in APPLIES)
    assert group_unverified(APPLIES) == []


def test_unverified_items_are_grouped_by_type_with_repeats_merged():
    items = APPLIES + [
        _item("결정례 DB에서 사건번호가 일치하는 결정을 확인하지 못했다 — 공개 DB 조회 범위에 없음(조회 DB x, 시도: x:nb=1 0건)", raw="합성 결정 1"),
        _item("결정례 DB에서 사건번호가 일치하는 결정을 확인하지 못했다 — 공개 DB 조회 범위에 없음(조회 DB x, 시도: x:nb=2 0건)", raw="합성 결정 2"),
        _item("결정례 DB에서 사건번호가 일치하는 결정을 확인하지 못했다 — 공개 DB 조회 범위에 없음(조회 DB x, 시도: x:nb=2 0건)", raw="합성 결정 2"),
        _item("자료 종류에 맞는 공식 어댑터와 정확한 안건·사건번호가 필요하다", raw="합성위원회 재결"),
        _item("공식 Source 조회 불가(TIMEOUT)", raw="합성 판결"),
        _item("조문 내용은 대조하지 않았다", "PARTIALLY_VERIFIED", raw="「합성 규정」 제3조"),
        {"kind": "reference_library", "reason": "Drive 참고자료 중 미확인·미처리 자료가 있음"},
    ]
    groups = {g["key"]: g for g in group_unverified(items)}
    assert set(groups) == {"notfound", "number", "connection", "content", "reference"}
    assert groups["notfound"]["title"] == "공개 DB 조회 범위에 없음" and groups["notfound"]["count"] == 3
    assert groups["notfound"]["targets"] == [{"name": "합성 결정 2", "count": 2}, {"name": "합성 결정 1", "count": 1}]
    assert groups["number"]["targets"][0]["name"] == "합성위원회 재결"
    assert all(g["action"] for g in groups.values())


def test_pipeline_keeps_the_confirmed_mark_and_finishes_completed(adapter, monkeypatch, registry):  # noqa: F811
    """검토 기준일 묶음 표시가 '원문 확인됨(PARTIAL)'을 덮어써 진행 상태·게이트가 미확인으로 세던 결함."""
    from packages.verification_engine.gate import evaluate_gate
    from packages.verification_engine.pipeline import DocumentResult, ProjectContext, VerificationPipeline
    _install(monkeypatch, adapter)
    registry.legal[0] = adapter
    document = DocumentResult("D", "sample")
    VerificationPipeline(registry=registry)._legal_reviews(
        document, [statute()], ProjectContext("P", case_date="2020-01-01"))
    assert document.unverified_items and all(i["scope"] == "PARTIAL" for i in document.unverified_items)
    gate = evaluate_gate([], unverified_items=document.unverified_items)
    assert not gate.review_reasons


def test_gate_names_revised_provisions_only():
    from packages.verification_engine.gate import evaluate_gate
    changed = {**APPLIES[0], "revision": {"status": "CHANGED"}}
    reasons = evaluate_gate([], unverified_items=[*APPLIES, changed]).review_reasons
    assert reasons == ["사건 기준일 이후 내용이 바뀐 조문 1건은 당시 조문과 현행 조문을 비교해야 한다."]


def test_status_unverified_is_kept_even_when_notes_mention_applicability():
    assert truly_unverified(_item("해석례의 사건 적용 가능성 판단은 별도이다", VerificationStatus.UNVERIFIED))
