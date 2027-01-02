"""문서 하나를 검증하는 동안 단계 사이에 넘기는 값.

`VerificationPipeline._run_document`가 한 함수 안의 지역 변수로 들고 있던 것을 단계 메서드로 나누면서 여기에 실었다
(구조 개편 계획 3.4 — docs/architecture/REFACTORING_PLAN.md). 지적·경고·엔진 자료는 지금처럼 `result`에 쌓인다.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, List, Optional


@dataclass
class DocumentRun:
    # 부른 쪽이 준 것
    document: Any                           # DocumentInput
    context: Any                            # ProjectContext(자기 문서 여부를 반영한 것)
    pii: Any                                # 가명 처리기
    emit: Callable[..., None]               # 진행 알림
    base: float
    span: float
    manifest: Any                           # RunManifest
    result: Any                             # DocumentResult — 단계들이 여기에 쌓는다
    source_run_id: Optional[str] = None
    run_inputs: Optional[List[Any]] = None
    # 단계가 만들어 뒤 단계에 넘기는 것
    doc: Any = None                         # NormalizedDocument(읽기 단계)
    citations: List[Any] = field(default_factory=list)      # 인용 추출 단계
    claims: List[Any] = field(default_factory=list)         # 주장 추출 단계
    check_context: Any = None               # 검사 등록부의 문맥(사실 검사에서 만들고 표기 형식 검사에서 다시 쓴다)
    instruction_texts: List[str] = field(default_factory=list)   # 문서 속 지시문 구간(모델 입력에서 뺀다)
    mask_for_models: Optional[Callable[..., Any]] = None         # 모델에 보낼 글을 가리는 함수
