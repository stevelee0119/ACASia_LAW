"""TK-285 잔여 결함: 공식 기록의 사건번호가 옛 꼴(연도 2자리 + 부호 1자 + 일련 4자리)이면 차량번호로 잡혀
단계적 판정 요청 전체가 보내기 전에 막혔다. 지어낸 자료만 쓴다."""
from __future__ import annotations

import json
from dataclasses import replace

import pytest

from packages.llm_router.cascade_source import build_cascade_request
from packages.llm_router.privacy import inspect_request
from packages.llm_router.providers import LLMRequest

QUESTION = "인용된 판결과 문서 주장을 대조하라."


def _evidence(number):
    return {"official": {"case_number": number, "source_excerpt": "금전을 대여한 사실이 인정되는 이상 반환을 청구할 수 있다.",
                         "confirmed_metadata": {"court": "대법원", "decision_type": "판결"}},
            "document": "본 서면은 위 판결의 법리를 인용한다."}


def _verdict(rationale, quotes=()):
    return {"status": "VERIFIED", "confidence": 0.9, "rationale": rationale, "evidence_quotes": list(quotes), "contradicts": False}


@pytest.mark.parametrize("number", ["87도2368", "99다7084", "94누4615", "60가0001", "05허1234"])
@pytest.mark.parametrize("stage", ["primary", "grounder"])
def test_old_style_official_case_number_does_not_block_the_request(number, stage):
    result = inspect_request(build_cascade_request(stage, QUESTION, _evidence(number)))
    assert result["status"] == "PASSED", result.get("detected_field_paths")


@pytest.mark.parametrize("rationale", [
    "대상 판결({n})은 문서 주장과 같은 취지이다.",
    "문서가 든 {n}은 같은 취지이다.",
    "{n} 사건의 판시는 문서 주장과 다르다.",
    "문서 주장은 판시와 일치한다. 대상: {n}",
])
def test_first_opinion_naming_the_same_case_number_reaches_the_critic(rationale):
    number = "87도2368"
    request = build_cascade_request("critic", QUESTION, _evidence(number), primary_verdict=_verdict(rationale.format(n=number)))
    assert inspect_request(request)["status"] == "PASSED"


def test_a_different_plate_shaped_string_is_still_blocked():
    request = build_cascade_request("critic", QUESTION, _evidence("87도2368"),
                                    primary_verdict=_verdict("피고는 84도2368을 몰고 갔다."))
    result = inspect_request(request)
    assert result["status"] == "BLOCKED" and result["detected_types"].get("VEHICLE")


@pytest.mark.parametrize("text", ["차량 서울 87도2368을 몰았다.", "차량 187도2368을 몰았다."])
def test_a_plate_that_only_contains_the_case_number_is_still_blocked(text):
    request = build_cascade_request("critic", QUESTION, _evidence("87도2368"), primary_verdict=_verdict(text))
    assert inspect_request(request)["status"] == "BLOCKED"


@pytest.mark.parametrize("value", ["010-2345-6789", "800101-1234567", "87도2368 010-2345-6789", "서울 87도2368"])
def test_other_personal_data_in_the_case_number_field_is_still_blocked(value):
    assert inspect_request(build_cascade_request("primary", QUESTION, _evidence(value)))["status"] == "BLOCKED"


def test_the_rule_applies_only_to_a_genuine_cascade_request():
    plain = LLMRequest("s", json.dumps({"official": {"case_number": "87도2368"}}, ensure_ascii=False))
    assert inspect_request(plain)["status"] == "BLOCKED"
    assert inspect_request(LLMRequest("s", "문서가 든 87도2368은 다르다."))["status"] == "BLOCKED"
    forged = replace(build_cascade_request("primary", QUESTION, _evidence("87도2368")), user="다른 글 87도2368을 보라")
    assert inspect_request(forged)["status"] == "BLOCKED"


def test_a_new_style_official_number_does_not_excuse_an_old_style_string():
    request = build_cascade_request("critic", QUESTION, _evidence("2011도1839"),
                                    primary_verdict=_verdict("문서가 든 87도2368은 다르다."))
    assert inspect_request(request)["status"] == "BLOCKED"
