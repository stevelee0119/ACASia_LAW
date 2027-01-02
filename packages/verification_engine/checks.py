"""문서 단위 결정론 검사의 등록부.

검사를 어떤 순서로, 어느 단계 이름으로, 오류가 났을 때 어떻게 다룰지를 코드 흐름이 아니라 선언으로 둔다
(구조 개편 계획 1.2 — docs/architecture/REFACTORING_PLAN.md).

- `Check`: 지적을 내는 함수 하나. 한 함수가 여러 판단 경로(`Finding.rule_id`)의 지적을 낼 수 있다.
- `CheckStage`: 실행 기록(RunManifest)의 단계 하나. 검사를 적힌 순서대로 돌린다.
- 순서가 계약이다. 뒤 검사가 앞 검사의 지적을 읽는 곳이 있다(예: `calendar_dates`는 이미 나온 지적의
  날짜를 건너뛴다). 순서를 바꾸는 변경은 결과가 달라지는 변경으로 다룬다.
- 검사 함수는 **이름으로** 적는다. 실제 함수는 부르는 쪽(파이프라인 모듈)이 넘긴 이름표에서 찾는다.
  파이프라인 모듈의 그 이름을 바꿔 끼워 단계 고장을 지어내는 시험이 있어서, 함수를 여기서 직접 쥐면
  그 시험이 아무것도 확인하지 못하게 된다.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Tuple

from packages.common.config import rule_switch
from packages.common.schemas import Finding, NormalizedDocument


@dataclass
class CheckContext:
    """검사 하나가 읽을 수 있는 것. 검사는 이것을 읽기만 한다(지적은 돌려주고, 쌓는 일은 실행기가 한다)."""

    doc: NormalizedDocument
    document_id: str                        # 실행 기록에 적는 문서 번호(입력 문서의 번호)
    findings: List[Finding]                 # 이 문서에서 지금까지 나온 지적(앞 단계의 결과)
    events: List[Any] = field(default_factory=list)
    attachments: Dict[str, Any] = field(default_factory=dict)
    calculation: Any = None                 # 계산 검증기(파이프라인이 가진 인스턴스)


def _on_document(function: Callable[..., Iterable[Finding]], ctx: CheckContext) -> Iterable[Finding]:
    return function(ctx.doc)


@dataclass(frozen=True)
class Check:
    name: str
    function: Optional[str] = None          # 부르는 쪽 이름표에서 찾을 함수 이름. 없으면 `call`이 알아서 부른다
    call: Callable[[Any, CheckContext], Iterable[Finding]] = _on_document
    enabled: Callable[[CheckContext], bool] = lambda ctx: True


@dataclass(frozen=True)
class CheckStage:
    name: str                               # 실행 기록의 단계 이름
    unit: str
    inputs: Callable[[CheckContext], int]
    checks: Tuple[Check, ...]
    optional: bool = False                  # 오류가 나도 문서의 나머지 결과를 남긴다(오류는 실행 기록에 남는다)
    warning: Optional[str] = None           # 있으면 오류를 잡아 이 이름의 경고로 남긴다


def _body_blocks(ctx: CheckContext) -> int:
    return len(ctx.doc.body_blocks())


# 주장·사건·금액 분석 뒤에 도는 사실 검사(금액·기간·날짜·법리 규칙·증거 정합성)
FACT_STAGES: Tuple[CheckStage, ...] = (
    CheckStage(
        "arithmetic", "본문 블록(표 포함)", _body_blocks, optional=True, checks=(
            Check("calculation", call=lambda _, ctx: ctx.calculation.verify_document(ctx.doc)),
            # 한글·숫자 병기 금액 대조(v4 P4)
            Check("words_digits", "words_digits_mismatches"),
        )),
    # 날짜 구간 일수·기간 경과 만료일 재계산(추가지시 G5)
    CheckStage(
        "period_recalculation", "본문 블록", _body_blocks, warning="기간 재계산", checks=(
            Check("periods", "check_periods"),
        )),
    CheckStage(
        "timeline", "사건(날짜)", lambda ctx: len(ctx.events), optional=True, checks=(
            Check("timeline", "analyze_timeline", call=lambda function, ctx: function(ctx.events)),
            Check("dates", "verify_dates_in_document"),
            Check("vote_counts", "verify_vote_counts"),
        )),
    # 법리 규칙 검토: 공식 원문 근거로 청구취지·주장의 형태를 점검한다(v2 Phase 6).
    # 판례 취지·조문 인용문은 공식 원문 대조(verifier·source_review)와 의미 검토가 맡는다. 특정 사건번호·조문
    # 원문을 코드에 넣어 두고 대조하던 정적 규칙(precedent_verifier)은 하드코딩이라 제거했다(v6 P0-2·3).
    CheckStage(
        "legal_rules", "본문 블록", _body_blocks, warning="법리 규칙 검토", checks=(
            Check("legal_rules", "review_legal_rules"),
            # 청구 구조: 전제가 반대인 청구의 단순 병합 여부 확인 요청(대립쌍 표, v6 P11)
            Check("pleading_structure", "pleading_structure_findings"),
            # 청구원인 요건사실 점검(LV-06)은 개발·검증 때만 켠다
            Check("cause_of_action", "check_cause_of_action_elements",
                  enabled=lambda ctx: rule_switch("cause_of_action_review")),
        )),
    # 증거 정합성: 호증 목록의 작성일·결번·인적사항, 진술서 형식(v2 R9)
    CheckStage(
        "evidence_consistency", "증거·첨부 항목", lambda ctx: len(ctx.attachments.get("items", [])),
        warning="증거 정합성 점검", checks=(
            Check("evidence_consistency", "check_evidence_consistency"),
        )),
)

# 모든 검토가 끝난 뒤 도는 표기 형식 검사
FORM_STAGES: Tuple[CheckStage, ...] = (
    # 본문의 달력에 없는 날짜(v5 3-8). 인용·증거표가 이미 판정한 날짜는 빼고, OCR 글자는 숫자 보정·신뢰도 반영.
    CheckStage(
        "calendar_dates", "본문 블록", _body_blocks, warning="날짜 형식 검사", checks=(
            Check("calendar_dates", "calendar_date_findings",
                  call=lambda function, ctx: function(ctx.doc, ctx.findings)),
        )),
    # 법령 조문 표기 형식(0번 조문·항/목의 가지번호). 공식 조회 없이 알 수 있는 형식만 본다.
    CheckStage(
        "provision_form", "본문 블록", _body_blocks, warning="조문 표기 형식 검사", checks=(
            Check("provision_form", "provision_form_findings"),
        )),
)

ALL_STAGES: Tuple[CheckStage, ...] = FACT_STAGES + FORM_STAGES


def run_check_stages(stages: Iterable[CheckStage], ctx: CheckContext, manifest: Any, warnings: List[str],
                     functions: Mapping[str, Any]) -> None:
    """단계를 적힌 순서대로 돌려 지적을 `ctx.findings`에 쌓는다. `functions`는 검사 함수를 이름으로 찾을 이름표다.

    검사 하나가 오류를 내도 같은 단계의 나머지 검사는 돈다(한 검사의 고장이 다른 검사의 지적을 지우지 않는다).
    오류는 숨기지 않는다. 단계 선언에 따라 남긴다.
    - `warning`이 있으면 실행 기록의 오류와 문서 경고로 남기고 다음 단계로 간다.
    - 없으면 나머지 검사를 돌린 뒤 첫 오류를 실행 기록 쪽으로 올린다(`optional`이면 거기서 기록만 남고,
      아니면 문서 검증이 멈춘다).
    """
    for stage in stages:
        with manifest.stage(stage.name, ctx.findings, inputs=stage.inputs(ctx), unit=stage.unit,
                            document_id=ctx.document_id, optional=stage.optional) as handle:
            failures = _run_checks(stage, ctx, functions)
            if not failures:
                continue
            if stage.warning is None:
                raise failures[0]
            handle.error = ", ".join(dict.fromkeys(type(exc).__name__ for exc in failures))
            warnings.extend(f"{stage.warning} 경고: {exc}" for exc in failures)


def _run_checks(stage: CheckStage, ctx: CheckContext, functions: Mapping[str, Any]) -> List[Exception]:
    failures: List[Exception] = []
    for check in stage.checks:
        try:
            if check.enabled(ctx):
                function = functions[check.function] if check.function else None
                # 목록으로 받은 뒤에 쌓는다. 돌다가 오류가 난 검사의 지적이 절반만 들어가지 않는다.
                ctx.findings.extend(list(check.call(function, ctx)))
        except Exception as exc:
            failures.append(exc)
    return failures
