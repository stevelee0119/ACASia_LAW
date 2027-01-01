"""실행 매니페스트(run_manifest, v4 P0).

엔진마다 '실행했는지, 무엇을 몇 건 넣었는지, finding을 몇 건 만들었는지, 얼마나 걸렸는지, 건너뛰었다면 왜인지'를
남긴다. 결과가 0건일 때 '실행했는데 없음'과 '실행하지 않음'을 구분하기 위해서다.
- 문서 단위 엔진은 문서마다 기록하고 엔진별로 합산한다(documents에 문서별 내역).
- finding 수는 그 단계가 결과 목록에 더한 건수다. 뒤의 병합·중복 제거(finalize) 전 값이다.
"""
from __future__ import annotations

import time
import hashlib
import os
import re
import subprocess
from functools import lru_cache
from pathlib import Path
from contextlib import contextmanager
from typing import Any, Dict, Iterator, List, Optional


@lru_cache(maxsize=1)
def implementation_identity():
    root = Path(__file__).resolve().parents[2]
    commit = os.getenv("RENDER_GIT_COMMIT") or os.getenv("GITHUB_SHA") or ""
    if not re.fullmatch(r"[0-9a-fA-F]{40}", commit):
        try:
            commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=root, capture_output=True,
                                    text=True, timeout=2, check=True).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            commit = ""
    files = ("packages/pii_engine/detector.py", "packages/llm_router/privacy.py",
             "packages/document_engine/docx_parser.py", "packages/document_engine/analysis_text.py",
             "packages/claim_engine/classification.py", "packages/claim_engine/attachments.py",
             "packages/rag_engine/review.py", "packages/rag_engine/contract_facts.py",
             "packages/rag_engine/provision_quotes.py",
             "packages/legal_engine/semantic_consensus.py", "packages/legal_engine/normalize.py")
    hashes = {name: hashlib.sha256((root / name).read_bytes()).hexdigest() for name in files if (root / name).is_file()}
    return {"git_commit": commit if re.fullmatch(r"[0-9a-fA-F]{40}", commit) else None,
            "implementation_hashes": hashes, "masking_policy": "payload-pii-v1",
            "analysis_text_contract": "analysis-text-v1"}


def fingerprint(root: Path) -> str:
    """결과를 만드는 코드와 규칙의 해시. 문서만 바뀐 배포에서는 그대로다."""
    digest = hashlib.sha256()
    for folder in ("packages", "config"):
        for path in sorted((root / folder).rglob("*")):
            if path.is_file() and "__pycache__" not in path.parts:
                digest.update(str(path.relative_to(root)).encode())
                digest.update(path.read_bytes())
    return digest.hexdigest()


@lru_cache(maxsize=1)
def source_fingerprint() -> str:
    return fingerprint(Path(__file__).resolve().parents[2])


class StageHandle:
    """한 번의 단계 실행. 본문에서 입력 건수·건너뛴 사유·오류를 채운다."""

    def __init__(self, inputs: Optional[int], unit: Optional[str] = None) -> None:
        self.inputs = inputs
        self.unit = unit  # 입력 건수의 단위(쪽·본문 블록·인용·문서 …)
        self.skip_reason: Optional[str] = None
        self.error: Optional[str] = None
        self.findings: Optional[int] = None  # 결과 목록 길이로 셀 수 없는 단계가 직접 적는다
        self.note: Optional[str] = None


STAGE_LABELS = {
    "redaction_check": "가림 처리", "temporal_review": "법령 적용 시점", "semantic_review": "판례 의미·적용",
    "arithmetic": "금액 계산", "period_recalculation": "기간 계산", "timeline": "사건 순서", "legal_rules": "법리 규칙",
    "evidence_consistency": "증거 정합성", "claim_review": "법리 주장", "argument_validity": "법률 주장 타당성",
    "authorship": "작성 이력", "ai_residue": "AI 작성 잔재", "ai_detection": "AI 작성 판별",
    "assertions_omissions": "표현·검토 누락", "calendar_dates": "날짜 형식", "provision_form": "조문 표기",
    "claim_contradiction": "주장 사이 모순", "cross_document_events": "문서 사이 사건", "internal_citation": "내부 인용",
    "cross_document_copies": "문서 사이 중복", "fact_store": "문서 사이 사실", "cross_document_entities": "문서 사이 당사자",
    "fact_triples": "문서 사이 사실관계",
}


class RunManifest:
    def __init__(self) -> None:
        self.engines: Dict[str, Dict[str, Any]] = {}
        self.order: List[str] = []
        self.environment: Dict[str, Any] = {}
        self.warning: Optional[str] = None

    def _record(self, name: str) -> Dict[str, Any]:
        if name not in self.engines:
            self.order.append(name)
            self.engines[name] = {"executed": False, "runs": 0, "skipped_runs": 0, "inputs": 0, "input_unit": None,
                                  "findings": 0,
                                  "seconds": 0.0, "skip_reasons": [], "errors": [], "documents": []}
        return self.engines[name]

    @contextmanager
    def stage(self, name: str, findings: List[Any], *, inputs: Optional[int] = None, unit: Optional[str] = None,
              document_id: Optional[str] = None, optional: bool = False) -> Iterator[StageHandle]:
        """optional: 이 단계가 고장 나도 문서의 나머지 결과를 남긴다. 고장은 broken()으로 드러난다."""
        record = self._record(name)
        handle = StageHandle(inputs, unit)
        before = len(findings)
        started = time.perf_counter()
        try:
            yield handle
        except Exception as exc:
            handle.error = f"{type(exc).__name__}"
            if not optional:
                raise
        finally:
            elapsed = time.perf_counter() - started
            added = handle.findings if handle.findings is not None else max(0, len(findings) - before)
            entry: Dict[str, Any] = {"document_id": document_id, "inputs": handle.inputs, "findings": added,
                                     "seconds": round(elapsed, 3)}
            if handle.skip_reason:
                record["skipped_runs"] += 1
                entry["skipped"] = handle.skip_reason
                if handle.skip_reason not in record["skip_reasons"]:
                    record["skip_reasons"].append(handle.skip_reason)
            else:
                record["executed"] = True
                record["runs"] += 1
            if handle.error:
                entry["error"] = handle.error
                record["errors"].append(f"{document_id or 'project'}: {handle.error}")
            if handle.note:
                entry["note"] = handle.note
            if handle.unit:
                entry["input_unit"] = handle.unit
                record["input_unit"] = record["input_unit"] or handle.unit
            if handle.inputs is None:
                # 입력 건수를 적지 않은 단계는 매니페스트에서 드러나게 한다(0건과 구분)
                record.setdefault("inputs_missing", 0)
                record["inputs_missing"] += 1
            record["inputs"] += int(handle.inputs or 0)
            record["findings"] += added
            record["seconds"] += elapsed
            record["documents"].append(entry)

    def broken(self) -> List[Dict[str, Any]]:
        """고장으로 결과를 내지 못한 단계. 스스로 미확인 항목을 남기는 단계(STAGE_LABELS에 없음)는 뺀다."""
        return [{"kind": "engine", "document_id": entry["document_id"], "stage": name,
                 "reason": f"'{STAGE_LABELS[name]}' 검사가 오류로 끝나 결과가 없다. '이상 없음'이 아니다."}
                for name in self.order if name in STAGE_LABELS
                for entry in self.engines[name]["documents"] if entry.get("error")]

    def skip(self, name: str, reason: str, *, document_id: Optional[str] = None) -> None:
        with self.stage(name, [], inputs=0, document_id=document_id) as handle:
            handle.skip_reason = reason

    def to_dict(self, versions: Optional[Dict[str, str]] = None,
                environment: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """versions: 이 실행에 쓰인 프로그램·규칙·프롬프트·모델 설정 버전. 같은 문서의 결과가 달라졌을 때
        어느 버전 변화 때문인지 매니페스트만으로 추적할 수 있게 함께 남긴다."""
        engines = {}
        for name in self.order:
            record = dict(self.engines[name])
            record["seconds"] = round(record["seconds"], 3)
            engines[name] = record
        from .environment import incomplete_banner
        effective_environment = dict(environment if environment is not None else self.environment)
        complete = bool(effective_environment.get("complete", False))
        out = {
            "schema": 1,
            "warning": incomplete_banner(effective_environment),
            "regression_comparable": complete,
            "sources": effective_environment.get("sources", {}),
            "ocr_engine_available": bool((effective_environment.get("resources") or {}).get("korean_ocr")),
            "missing_resources": effective_environment.get("missing_required", []),
            "versions": dict(versions or {}),
            "implementation": implementation_identity(),
            # 실행 환경 점검 결과와 환경 지문(v5 2-1). 두 실행의 지문이 같아야 결과를 곧바로 비교할 수 있다.
            "environment": effective_environment,
            "engines": engines,
            "not_executed": [name for name in self.order if not self.engines[name]["executed"]],
            # 입력 건수를 적지 않은 엔진(있으면 결함). inputs 0은 '검사 대상 없음'이고 누락과 다르다.
            "inputs_missing": [name for name in self.order if self.engines[name].get("inputs_missing")],
            "note": ("findings는 각 단계가 결과 목록에 더한 건수(병합·중복 제거 전)다. executed=false는 그 엔진이 "
                     "어떤 문서에서도 실행되지 않았다는 뜻이고, 사유는 skip_reasons에 있다."),
        }
        return out
