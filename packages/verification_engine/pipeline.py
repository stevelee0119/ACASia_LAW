"""제18.2장 Job Workflow 및 제7-A.5장 파이프라인 순서.

QUEUED → PARSING → ADVERSARIAL_SCANNING → OCR/EXTRACTING → PII_PROCESSING
→ VERIFYING → CROSS_CHECKING → AGGREGATING → COMPLETED

핵심 순서 규칙(제24.3장 Release Gate):
- LLM 실행 전 Adversarial Scan, 실행 후 Output Scan을 수행한다.
- 문서 원문을 system prompt와 직접 결합하지 않는다.
- 의심 문서는 자동 Indexing하지 않는다.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from packages.adversarial_engine import AdversarialScanner
from packages.audit_engine import AuditChain
from packages.claim_engine import (
    CalculationEngine,
    analyze_timeline,
    build_timeline,
    cross_document_contradictions,
    claim_contradictions,
    extract_claims,
    extract_entities,
    extract_events,
    read_disputes,
    resolve_entities,
    verify_cross_document_entities,
)
from packages.claim_engine.korean_amount import words_digits_mismatches
from packages.claim_engine.date_verifier import verify_dates_in_document
from packages.claim_engine.vote_verifier import verify_vote_counts
from packages.common.config import get_settings
from packages.common.enums import (
    ADVERSARIAL_FINDING_TYPES,
    AuditEventType,
    CitationType,
    EvidenceGrade,
    ExternalAIPolicy,
    FindingType,
    JobState,
    MetaMessageType,
    Severity,
    VerificationProfile,
    VerificationStatus,
)
from packages.common.schemas import Claim, Finding, NormalizedDocument, SourceRecord
from packages.common.unverified import truly_unverified
from packages.document_engine import parse_document
from packages.document_engine.boundary_candidates import boundary_association_metadata
from packages.forensic_engine import ForensicContext, ForensicEngine
from packages.forensic_engine.advisory import AdvisoryContext
from packages.legal_engine import LegalVerifier, extract_citations, verify_argument_validity
from packages.claim_engine.attachments import analyze_attachments
from packages.claim_engine.classification import link_claim_evidence
from packages.legal_engine.components import affected_by_unavailable
from packages.legal_engine.norm_kind import official_source_expected
from packages.legal_engine.reference_dates import reference_date_candidates
from packages.legal_engine.temporal_review import (criminal_context, document_reference_date, official_versions,
                                                   reference_for, review_declared_amendments,
                                                   review_temporal_application)
from packages.legal_engine.source_review import case_applicability_review
from packages.legal_engine.spec_mapping import relevance_finding
from packages.source_adapters.legal_history import today_korea
from packages.llm_router import LLMRouter
from packages.pii_engine import PIIEngine, PseudonymStore
from packages.source_adapters import SourceRegistry
from packages.source_adapters.transport import prepare_source_document, source_lookup_session

from packages.claim_engine.assertion import analyze_assertions
from packages.claim_engine.evidence_consistency import check_document as check_evidence_consistency
from packages.claim_engine.evidence_consistency import cross_document_copies
from packages.claim_engine.fact_checks import check_periods
from packages.claim_engine.exhibit_values import exhibit_value_findings
from packages.claim_engine.fact_store import cross_document_facts
from packages.claim_engine.calendar_dates import calendar_date_findings
from packages.legal_engine.provision_form import provision_form_findings
from packages.legal_engine.pleading_structure import (
    check_cause_of_action_elements,
    pleading_structure_findings,
)
from packages.claim_engine.cross_document_entities import verify_cross_document_entities
from packages.legal_engine.legal_rules import review_legal_rules
from packages.legal_engine.claim_review import provision_texts, review_claims
from packages.legal_engine.internal_citation import (build_clause_index, check_references,
                                                    internal_citation_findings)
from packages.legal_engine.omission import analyze_omissions, omission_findings

from .checks import FACT_STAGES, FORM_STAGES, CheckContext, run_check_stages
from .document_run import DocumentRun
from .environment import preflight
from .ai_document_detector import create_ai_detector_findings, detect_ai_document, reconcile_model_fact_remarks
from .ai_residue import residue_findings, scan_residue
from .finalize import finalize_document_findings
from packages.document_engine.reading_text import SPACE_MAP, build_reading_text
from packages.document_engine.sanitized_input import injection_parts, strip_injections
from .authorship import analyze_authorship, authorship_findings
from .manifest import RunManifest, source_fingerprint
from .scoring import aggregate_scores

ENGINE_NAME = "verification_engine"

# 검사 등록부(checks.py)가 이름으로 부르는 함수는 이 모듈의 이름표에서 찾는다. 이 모듈에 들여온 이름이 곧
# 그 함수다. 쓰이지 않는 import처럼 보이는 위의 검사 함수들을 지우면 등록부가 그 이름을 찾지 못한다.
CHECK_FUNCTIONS = globals()

# 문서 하나를 검증하는 단계의 순서(VerificationPipeline의 메서드 이름). 순서가 계약이다.
# 읽기 단계와 검토 단계 사이에는 숨은 지시문 검사·포렌식 검사·격리 판정이 돈다(_run_document에 있다).
READING_STAGES = ("_stage_parse", "_stage_ocr_quality", "_stage_unreadable")
REVIEW_STAGES = (
    "_stage_pii",
    "_stage_citations",
    "_stage_semantic",
    "_stage_claims",
    "_stage_claim_review",
    "_stage_argument_validity",
    "_stage_authorship",
    "_stage_assertions",
    "_stage_overclaim",
    "_stage_form_checks",
    "_stage_finalize",
)

# RAG 자동 색인을 차단할 위험 수준 (제7.7장)
QUARANTINE_SEVERITIES = {Severity.CRITICAL, Severity.HIGH}


@dataclass
class ProjectContext:
    project_id: str
    case_number: Optional[str] = None
    court: Optional[str] = None
    parties: List[str] = field(default_factory=list)
    case_date: Optional[str] = None
    external_ai_policy: ExternalAIPolicy = ExternalAIPolicy.MASKED
    profile: VerificationProfile = VerificationProfile.STANDARD
    counterparty_document: bool = True
    org_block_reveal: bool = False
    enabled_advisory_signals: Optional[set] = None
    requested_issues: List[str] = field(default_factory=list)
    issue_dates: Dict[str, str] = field(default_factory=dict)


@dataclass
class DocumentInput:
    document_id: str
    path: str
    filename: str
    mime_type: str = ""
    sha256: str = ""
    is_own_document: Optional[bool] = None
    # 사용자가 지정한 문서 역할. "SOURCE_TEXT" = 조항 대조에 쓸 원문 첨부(계약서·규정·법령 사본)
    role: Optional[str] = None


@dataclass
class DocumentResult:
    document_id: str
    filename: str
    normalized: Optional[NormalizedDocument] = None
    findings: List[Finding] = field(default_factory=list)
    source_records: List[SourceRecord] = field(default_factory=list)
    unverified_items: List[Dict[str, Any]] = field(default_factory=list)
    citations: List[Dict[str, Any]] = field(default_factory=list)
    claims: List[Dict[str, Any]] = field(default_factory=list)
    entities: List[Dict[str, Any]] = field(default_factory=list)
    events: List[Dict[str, Any]] = field(default_factory=list)
    authorship: Dict[str, Any] = field(default_factory=dict)
    ai_detector_result: Dict[str, Any] = field(default_factory=dict)
    ai_hallucination_table: List[Dict[str, Any]] = field(default_factory=list)
    argument_validity_summary: str = ""
    masked_preview: Dict[str, Any] = field(default_factory=dict)
    quarantined: bool = False
    rag_indexable: bool = False
    warnings: List[str] = field(default_factory=list)
    engine_data: Dict[str, Any] = field(default_factory=dict)
    role: Optional[str] = None
    # F2: 통합 검토 항목 목록 (ReviewItem)
    review_items: List[Any] = field(default_factory=list)


@dataclass
class VerificationRunResult:
    run_id: str
    project_id: str
    state: JobState
    verification_key: str
    documents: List[DocumentResult] = field(default_factory=list)
    project_findings: List[Finding] = field(default_factory=list)
    scores: Dict[str, Any] = field(default_factory=dict)
    timeline: List[Dict[str, Any]] = field(default_factory=list)
    unavailable_sources: List[Dict[str, Any]] = field(default_factory=list)
    unverified_items: List[Dict[str, Any]] = field(default_factory=list)
    model_executions: List[Dict[str, Any]] = field(default_factory=list)
    run_manifest: Dict[str, Any] = field(default_factory=dict)
    started_at: datetime = field(default_factory=datetime.utcnow)
    finished_at: Optional[datetime] = None
    errors: List[str] = field(default_factory=list)

    @property
    def all_findings(self) -> List[Finding]:
        return [f for d in self.documents for f in d.findings] + self.project_findings


def verification_key(
    document_hashes: List[str],
    profile: VerificationProfile,
    *,
    rule_version: str,
    prompt_version: str,
    model_config_version: str,
    context_snapshot: Optional[Dict[str, Any]] = None,
) -> str:
    """제18.3장 Idempotency."""
    payload = "|".join([*sorted(document_hashes), str(profile), rule_version, prompt_version, model_config_version,
                        source_fingerprint()])
    if context_snapshot is not None:
        payload += "|" + json.dumps(context_snapshot, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


ProgressCallback = Callable[[JobState, str, float], None]


def reference_health(summary, documents, settings=None):
    """One block that answers "did the Drive connection work in this run?" from the run JSON.

    Always present, also when Drive is off, so a missing setting is visible instead of silent."""
    import os as _os

    diagnostics = summary.get("diagnostics") or {}
    enabled = bool(summary.get("folder_id"))
    configured = {"api_key": bool(_os.getenv("LV_DRIVE_API_KEY")),
                  "service_account_file": bool(_os.getenv("LV_DRIVE_SERVICE_ACCOUNT_FILE"))}
    disabled_reason = None if enabled else "LV_RAG_DRIVE_FOLDER_ID_NOT_SET"
    http = (diagnostics.get("http") or {}).get("totals") or {}
    statuses = http.get("by_status") or {}
    per_document = []
    for doc in documents:
        review = doc.engine_data.get("rag") or {}
        selection = review.get("selection") or {}
        per_document.append({"document_id": doc.document_id, "filename": doc.filename,
                             "status": review.get("status") or ("DISABLED" if not enabled else None),
                             "drive_used": bool(review.get("drive_used")),
                             "input": (review.get("input") or {}).get("mode"),
                             "reason": review.get("reason"), "files_selected": selection.get("files_selected", 0),
                             "sources_used": len(selection.get("sources_used") or []),
                             "model_executed": bool(review.get("model_executed"))})
    return {"enabled": enabled, "disabled_reason": disabled_reason,
            "credentials_configured": configured,
            "network_allowed": bool(getattr(settings, "allow_network", False)) if settings is not None else None,
            "library_status": summary.get("status"),
            "listing_succeeded": bool(summary.get("checked_at")),
            "credential_mode": diagnostics.get("credential_mode") or (
                "service_account" if configured["service_account_file"] else
                "api_key" if configured["api_key"] else "none"),
            "http_calls": http.get("count", 0),
            "http_errors": sum(n for code, n in statuses.items() if code != "200"),
            "files_seen": summary.get("files_seen", 0), "files_indexed": summary.get("files_indexed", 0),
            "files_reused": summary.get("files_reused", 0),
            "duplicate_groups": len(summary.get("duplicates") or []),
            "coverage_ledger": summary.get("coverage_ledger"),
            "sync_ms": diagnostics.get("elapsed_ms"), "documents": per_document}


def execution_summary(log):
    """공급자별 호출·성공·실패 수와 실패 사유(앞 80자)."""
    summary: Dict[str, Any] = {"calls": len(log), "providers": {}}
    for entry in log:
        provider = summary["providers"].setdefault(entry.get("provider") or "unknown",
                                                   {"calls": 0, "ok": 0, "failed": 0, "errors": {},
                                                    "reused": 0, "external_calls": 0})
        provider["calls"] += 1
        if entry.get("reused") or entry.get("cost_status") == "CACHED":
            provider["reused"] += 1
        elif entry.get("cost_status") not in {"LOCAL", "NOT_SENT"}:
            provider["external_calls"] += 1
        if entry.get("ok"):
            provider["ok"] += 1
        else:
            provider["failed"] += 1
            reason = str(entry.get("error") or "UNKNOWN")[:80]
            provider["errors"][reason] = provider["errors"].get(reason, 0) + 1
    return summary


def _summarize_legal_nli(documents: List[DocumentResult], *, mode: str = "shadow") -> Dict[str, Any]:
    """보고서 매니페스트용 Stage 2 Legal NLI 실행 건수·원문 확보 현황 집계 (TK-223, 비밀값·원문 미포함)."""
    executed_count = 0
    assisted_count = 0
    full_text_available_count = 0
    full_text_missing_count = 0
    verdict_counts: Dict[str, int] = {}

    for doc in documents:
        verdicts = (getattr(doc, "engine_data", None) or {}).get("legal_verdicts") or []
        for v in verdicts:
            vtype = str(v.get("type") or "")
            review = v.get("review") or {}
            official = v.get("official_record") or {}
            if vtype in ("CASE", "CONSTITUTIONAL", "CitationType.CASE", "CitationType.CONSTITUTIONAL"):
                if official.get("full_text"):
                    full_text_available_count += 1
                else:
                    full_text_missing_count += 1
            stage2 = review.get("stage2_nli")
            if isinstance(stage2, dict) and stage2:
                executed_count += 1
                nli_verdict = str(stage2.get("verdict") or "UNKNOWN")
                verdict_counts[nli_verdict] = verdict_counts.get(nli_verdict, 0) + 1
            if review.get("stage2_nli_assisted"):
                assisted_count += 1

    return {
        "mode": mode,
        "executed_count": executed_count,
        "assisted_count": assisted_count,
        "full_text_available_count": full_text_available_count,
        "full_text_missing_count": full_text_missing_count,
        "verdict_counts": verdict_counts,
    }


def source_lookup_summary(documents: List[DocumentResult]) -> Dict[str, Any]:
    """공식 DB(출처)별 조회 수·HTTP 시도·캐시 적중·상태별 건수·소요 시간 실행 단위 집계 (TK-78).

    기존 조회 기록(판정별 source_lookup, 문서별 lookup)을 모아 집계하며 새 네트워크 호출을 만들지 않는다.
    질의어·URL·인용 원문·API 키는 일절 포함하지 않고 건수와 상태 이름, 소요 시간 합계만 집계한다.
    """
    total_requests = 0
    total_http_attempts = 0
    total_cache_hits = 0
    total_retryable_failures = 0
    total_by_status: Dict[str, int] = {}

    adapters: Dict[str, Dict[str, Any]] = {}
    total_spent_seconds = 0.0
    recovery_used_documents = 0

    for doc in documents or []:
        doc_lookup = doc.engine_data.get("source_lookup") or {}
        spent = float(doc_lookup.get("spent_seconds") or 0.0)
        total_spent_seconds += spent
        if doc_lookup.get("recovery_used"):
            recovery_used_documents += 1

        verdicts = doc.engine_data.get("legal_verdicts") or []
        for v in verdicts:
            v_lookup = v.get("source_lookup") or {}
            requests = v_lookup.get("requests") or []
            for req in requests:
                raw_adapter = str(req.get("adapter") or "unknown")
                adapter_name = raw_adapter.split("/")[-1].split("?")[0].strip() or "unknown"

                attempts = int(req.get("attempts") or 0)
                cache_hit = int(req.get("cache_hit") or 0)

                raw_status = str(req.get("status") or "UNKNOWN")
                status = raw_status.split(".")[-1]

                retryable = bool(req.get("retryable"))
                is_failure = (status != "READY")

                ad = adapters.setdefault(adapter_name, {
                    "requests": 0,
                    "http_attempts": 0,
                    "cache_hits": 0,
                    "by_status": {},
                    "retryable_failures": 0,
                })
                ad["requests"] += 1
                ad["http_attempts"] += attempts
                ad["cache_hits"] += cache_hit
                ad["by_status"][status] = ad["by_status"].get(status, 0) + 1
                if retryable and is_failure:
                    ad["retryable_failures"] += 1

                total_requests += 1
                total_http_attempts += attempts
                total_cache_hits += cache_hit
                total_by_status[status] = total_by_status.get(status, 0) + 1
                if retryable and is_failure:
                    total_retryable_failures += 1

    return {
        "requests": total_requests,
        "total_requests": total_requests,
        "http_attempts": total_http_attempts,
        "total_http_attempts": total_http_attempts,
        "cache_hits": total_cache_hits,
        "total_cache_hits": total_cache_hits,
        "retryable_failures": total_retryable_failures,
        "total_retryable_failures": total_retryable_failures,
        "by_status": total_by_status,
        "spent_seconds": round(total_spent_seconds, 3),
        "recovery_used_documents": recovery_used_documents,
        "adapters": adapters,
    }


# 요청 크기 계산(TK-141). 라우터의 승인 검사(budget.estimate_call)와 같은 기준: UTF-8 바이트 + 1,024.
_REQUEST_OVERHEAD = 1024
_SYSTEM_ALLOWANCE = 2048      # 공통 시스템 문구 + 역할·단계 문구
_ESCALATION_ALLOWANCE = 4096  # 정밀 검토 단계가 붙이는 1차 판단(JSON)
_QUESTION_ALLOWANCE = 4096    # 과업 문구·형식 안내·메타데이터(예산 계산용 여유, 실제 크기는 보내기 직전에 다시 잰다)


def _looked_up_interpretations(citations, verdicts) -> List[str]:
    """공식 DB 조회를 마친 부처 해석 인용의 원문. 조회하지 못한 것과 날짜 형식만으로 판정한 것은 넣지 않는다(TK-260)."""
    done = {v.get("citation_id") for v in verdicts if v.get("status") == "PARTIALLY_VERIFIED" or v.get("official_record")
            or (v.get("review") or {}).get("absence_scope")}
    return [c.raw_text for c in citations if c.type == CitationType.INTERPRETATION and c.citation_id in done]


def _router_input_cap(router) -> int:
    from packages.llm_router.budget import budget_settings

    limits = getattr(router, "limits", None) or budget_settings(get_settings())
    return int(limits["max_input_tokens"])


def _request_bytes(question: str, evidence: Dict[str, Any]) -> int:
    """라우터가 만들 사용자 문구의 UTF-8 바이트에 시스템·1차 판단·고정 여유를 더한 값."""
    from packages.llm_router.router import _build_prompt

    return (len(_build_prompt(question, evidence).encode("utf-8"))
            + _SYSTEM_ALLOWANCE + _ESCALATION_ALLOWANCE + _REQUEST_OVERHEAD)


def _excerpt_budget_chars(input_cap: int, document_text: str) -> int:
    """발췌 외 부분을 뺀 남은 바이트를 글자 수로 바꾼다. 한글 3바이트·JSON 이스케이프·생략 표시를 감안해 4로 나눈다."""
    fixed = (len(document_text.encode("utf-8")) + _QUESTION_ALLOWANCE + _SYSTEM_ALLOWANCE
             + _ESCALATION_ALLOWANCE + _REQUEST_OVERHEAD)
    return max(0, (input_cap - fixed) // 4)


def _pack_summary(pack, projected):
    """리뷰에 남길 발췌 기록. 구간 글자는 남기지 않고 위치·이유만 남긴다. masked_* 는 가린 전문 기준 위치다."""
    segments = []
    for i, seg in enumerate(pack["segments"]):
        item = {k: v for k, v in seg.items() if k != "text"}
        if projected is not None:
            item.update(masked_start=projected[i]["masked_start"], masked_end=projected[i]["masked_end"])
        else:
            item.update(masked_start=seg["original_start"], masked_end=seg["original_end"])
        segments.append(item)
    return {k: v for k, v in pack.items() if k != "segments"} | {"segments": segments}


class VerificationPipeline:
    def __init__(
        self,
        *,
        registry: Optional[SourceRegistry] = None,
        router: Optional[LLMRouter] = None,
        audit: Optional[AuditChain] = None,
    ) -> None:
        self.settings = get_settings()
        self.registry = registry or SourceRegistry()
        self.router = router or LLMRouter()
        self.audit = audit or AuditChain()
        self.legal = LegalVerifier(self.registry)
        self.adversarial = AdversarialScanner()
        self.forensic = ForensicEngine()
        self.calculation = CalculationEngine()

    # -- 진입점 -----------------------------------------------------------
    def run(
        self, run_id: str, context: ProjectContext, documents: List[DocumentInput], *,
        progress: Optional[ProgressCallback] = None, check: Optional[Callable[[], None]] = None,
    ) -> VerificationRunResult:
        """모든 AI 호출을 라우터의 실행 훅에서 모아 결과의 model_executions로 남긴다.

        단계마다 따로 모으면 빠지는 단계가 생긴다(법리 교차검토·AI 작성 판별이 집계에서 빠졌다). 기존 훅
        (워커의 체크포인트)은 그대로 호출한다."""
        log: List[Dict[str, Any]] = []
        if hasattr(self.router, "clear_result_cache"):
            self.router.clear_result_cache()
        self._execution_document = None
        previous = getattr(self.router, "on_execution", None)

        def record(execution):
            entry = execution.to_dict()
            entry["document_id"] = self._execution_document
            log.append(entry)
            if previous:
                previous(execution)

        hooked = hasattr(self.router, "on_execution")
        if hooked:
            self.router.on_execution = record
        try:
            result = self._run_with_session(run_id, context, documents, progress=progress, check=check)
        finally:
            if hooked:
                self.router.on_execution = previous
        if hooked:
            result.model_executions = log
            result.run_manifest["model_execution_summary"] = execution_summary(log)
        result.run_manifest["source_lookup_summary"] = source_lookup_summary(result.documents)
        return result

    def _run_with_session(
        self, run_id: str, context: ProjectContext, documents: List[DocumentInput], *,
        progress: Optional[ProgressCallback] = None, check: Optional[Callable[[], None]] = None,
    ) -> VerificationRunResult:
        current_progress = [JobState.QUEUED, "검증 준비", 0.0]

        def emit(state, message, ratio):
            if check:
                check()
            if progress:
                progress(state, message, ratio)
            current_progress[:] = [state, message, ratio]

        def source_progress(message):
            if progress:
                state, stage, ratio = current_progress
                progress(state, f"{stage} · {message}", ratio)

        with source_lookup_session(self.settings.source_lookup_budget_seconds, check=check,
                                   notify=source_progress, max_attempts=self.settings.source_lookup_attempts,
                                   request_timeout=self.settings.http_timeout):
            return self._run(run_id, context, documents, progress=emit, check=check)

    def _run(
        self,
        run_id: str,
        context: ProjectContext,
        documents: List[DocumentInput],
        *,
        progress: Optional[ProgressCallback] = None,
        check: Optional[Callable[[], None]] = None,
    ) -> VerificationRunResult:
        def emit(state: JobState, message: str, ratio: float) -> None:
            if progress:
                progress(state, message, ratio)

        key = verification_key(
            [d.sha256 for d in documents],
            context.profile,
            rule_version=self.settings.rule_version,
            prompt_version=self.settings.prompt_version,
            model_config_version=self.settings.model_config_version(),
            context_snapshot={
                "case_date": context.case_date, "issue_dates": dict(context.issue_dates),
                "current_date": today_korea(), "external_ai_policy": str(context.external_ai_policy),
                "requested_issues": list(context.requested_issues),
                "document_ownership": {d.document_id: d.is_own_document for d in documents},
            },
        )
        result = VerificationRunResult(
            run_id=run_id, project_id=context.project_id, state=JobState.QUEUED, verification_key=key
        )
        store = PseudonymStore(project_id=context.project_id)
        pii = PIIEngine(store)
        manifest = RunManifest()
        manifest.environment = preflight(self.settings, self.registry, self.router)

        from packages.rag_engine.library import ReferenceLibrary
        from packages.rag_engine.review import incomplete_reason, review_document

        references = ReferenceLibrary(self.settings, check=check or (lambda: None),
            notify=lambda done, total: emit(JobState.VERIFYING, f"Drive 참고자료 확인 {done}/{total}건", 0.85))
        self.references = references
        self.legal.references = references
        total = max(1, len(documents))
        for index, document in enumerate(documents):
            self._execution_document = document.document_id
            base = 0.85 * index / total
            try:
                document_result = self._run_document(document, context, pii, emit, base, 0.85 / total,
                                                     source_run_id=run_id, run_inputs=documents, manifest=manifest)
                result.documents.append(document_result)
            except Exception as exc:  # 문서 하나의 실패가 Job 전체를 실패시키지 않는다
                result.errors.append(f"{document.filename}: {exc}")
                result.documents.append(
                    DocumentResult(document_id=document.document_id, filename=document.filename,
                                   warnings=[f"처리 실패: {exc}"], unverified_items=[{
                                       "kind": "document", "document_id": document.document_id, "reason": "처리 실패"}])
                )

        if self.settings.rag_drive_folder_id:
            from packages.document_engine.sanitized_input import sanitized_reading_text
            # Build priorities only after extraction and injection scanning, across every input document.
            # 문서마다 따로 넘긴다: 한 문서에 관련된 파일이 다른 문서들과 합친 질의에 묻히지 않게 한다.
            issues = "\n".join(context.requested_issues)
            query = [sanitized_reading_text(d.normalized, d.findings)[0][:12000] + "\n" + issues
                     for d in result.documents if d.normalized]
            emit(JobState.VERIFYING, "Drive 참고자료 전체 수집·색인 및 우선순위 정렬", 0.85)
            with manifest.stage("reference_sync", [], inputs=0, unit="참고자료") as stage:
                references._default_collect_all = bool(getattr(self.settings, "rag_decoupled_collection", True))
                references.sync(query=query)
                stage.inputs = references.summary["files_seen"]
                stage.note = references.summary["status"]
                if references.summary["status"] != "READY":
                    stage.error = "참고자료 전체 동기화·읽기를 완료하지 못함"
            for document_result in result.documents:
                self._execution_document = document_result.document_id
                emit(JobState.VERIFYING, f"{document_result.filename} Drive 근거 검색·대조", 0.85)
                with manifest.stage("reference_review", [], inputs=1, unit="문서",
                                    document_id=document_result.document_id) as stage:
                    try:
                        review = review_document(document_result, references, self.router, context, pii)
                    except Exception as exc:
                        err_name = type(exc).__name__
                        review = {
                            "status": "UNVERIFIED",
                            "reason": "REFERENCE_REVIEW_FAILED",
                            "advisory_only": True,
                            "drive_used": False,
                            "review_completed": False,
                            "error": err_name,
                            "error_detail": str(exc)[:200],
                            "unreviewed_scope": "DOCUMENT_REFERENCE_REVIEW",
                        }
                        document_result.engine_data["rag"] = review
                        stage.error = err_name
                    if review.get("search_interrupted"):
                        if review.get("status") == "NOT_RELEVANT":
                            review["status"] = "UNVERIFIED"
                            review["reason"] = "SQLITE_QUERY_INTERRUPTED"
                            review["review_completed"] = False
                            stage.error = stage.error or "SQLITE_QUERY_INTERRUPTED"
                        else:
                            review["review_completed"] = False
                    if review.get("status") == "UNVERIFIED" or review.get("reason") == "REFERENCE_REVIEW_FAILED":
                        stage.error = stage.error or str(review.get("error") or review.get("reason") or "REFERENCE_REVIEW_FAILED")
                        review.setdefault("unreviewed_scope", "DOCUMENT_REFERENCE_REVIEW")
                    stage.note = f"{review['status']} (PARTIAL_SEARCH_INTERRUPTED)" if review.get("search_interrupted") else review["status"]
                    # 실제 모델 비교를 실행한 경우 executed=True가 되도록 하고, 미실행 시에만 skip_reason 부여
                    if not review.get("model_executed") and review["status"] not in ("ADVISORY_REVIEWED", "REVIEWED_NO_ADVICE"):
                        stage.skip_reason = review.get("reason", "NOT_EXECUTED")
                    if not review.get("review_completed", True) and review["status"] != "NOT_RELEVANT":
                        reason_msg = (
                            "Drive 참고자료 SQLite 조회 시간 제한 초과로 일부 검색만 수행됨(SQLITE_QUERY_INTERRUPTED)"
                            if review.get("search_interrupted")
                            else "Drive 참고자료 AI 대조 미완료: " + incomplete_reason(review)
                        )
                        document_result.unverified_items.append({"kind": "reference_review",
                            "document_id": document_result.document_id,
                            "reason": reason_msg,
                            **({"search_diagnostics": review.get("search_diagnostics")} if review.get("search_diagnostics") else {})})
                    # TK-70: Drive 참고자료 '모순' 의견의 조건부 finding 승격 (D4 개정, 사용자 결정: 기본 켬)
                    from packages.common.config import get_settings
                    settings = get_settings()
                    if settings.rag_contradiction_promotion_enabled and review and review.get("observations") and document_result.normalized:
                        from packages.verification_engine.candidate_verifier import ModelCandidate, verify_rag_candidate
                        doc_text = document_result.normalized.visible_text
                        masked_doc_text = None
                        sources = review.get("sources", [])
                        claims_by_id = {c.get("claim_id"): c for c in getattr(document_result, "claims", []) if isinstance(c, dict) and c.get("claim_id")}

                        def _is_reported_claim_ctx(text_ctx: str, quote_str: str) -> bool:
                            try:
                                from packages.legal_engine.quote_attribution import assess_reported_quote_attribution
                                return bool(assess_reported_quote_attribution(text_ctx, quoted_text=quote_str).get("is_reported_opponent_quote"))
                            except ImportError:
                                import re as _re
                                subj = _re.search(r"(?<!본\s)(?<!당\s)(?:원고|피고|상대방|청구인|피청구인|신청인|피신청인|채권자|채무자|피고인|제3자)(?:\s*측)?(?:\s*(?:은|는|이|가|의))?", text_ctx)
                                rep = _re.search(
                                    r"(?:라고|다고|라는|다는|취지로)\s*(?:(?:주장|항변|진술|원용|인용|언급|해석|이해|판단)(?:하|합|했|하였|하고\s*있|한다)|다투|다툽|보|봅니)|"
                                    r"(?:라는|다는|한다는)\s*(?:입장|주장|취지|항변|견해)(?:이|입니)",
                                    text_ctx,
                                )
                                reb = _re.search(r"(?:그러나|하지만|다만|그렇지만)[^.!?\n]{0,120}(?:다르|타당하지\s*않|이유\s*없|맞지\s*않)|(?:주장|항변)(?:하나|하지만|하였으나|합니다만)", text_ctx)
                                return bool(subj and (rep or reb))

                        promoted_groups: Dict[str, Any] = {}
                        for obs in review.get("observations", []):
                            # exhibit_facts 등 결정론 정규식 관찰은 승격 대상에서 제외 (한국어 주석)
                            if obs.get("engine") == "exhibit_facts" or obs.get("source_type") == "deterministic":
                                continue
                            if obs.get("relationship") == "CONTRADICTS":
                                c_id = obs.get("claim_id") or ""
                                c_text = ""
                                if c_id and c_id in claims_by_id:
                                    c_text = claims_by_id[c_id].get("text", "")
                                if not c_text and getattr(document_result, "claims", []):
                                    c_quote_norm = " ".join((obs.get("claim_quote") or "").split())
                                    for cl in document_result.claims:
                                        if isinstance(cl, dict) and c_quote_norm and c_quote_norm in " ".join((cl.get("text") or "").split()):
                                            c_id = c_id or cl.get("claim_id", "")
                                            c_text = cl.get("text", "")
                                            break
                                if not c_text:
                                    c_text = obs.get("claim_quote", "")

                                claim_quote_str = obs.get("claim_quote", "")
                                if _is_reported_claim_ctx(c_text or doc_text, claim_quote_str):
                                    review.setdefault("rejected_observations", []).append({
                                        "candidate_id": obs.get("source_id", ""),
                                        "reason": "OPPONENT_REPORTED_SPEECH_ATTRIBUTED",
                                    })
                                    continue

                                candidate = ModelCandidate(
                                    candidate_id=obs.get("source_id", ""),
                                    claim_quote=claim_quote_str,
                                    defect_type="INTERNAL_REFERENCE_CONTRADICTION",
                                    basis_quote=obs.get("source_quote", ""),
                                    source_id=obs.get("source_id"),
                                    explanation=obs.get("explanation", ""),
                                    model_name=obs.get("model_name", "rag_primary_reasoner"),
                                )
                                f, rej = verify_rag_candidate(
                                    candidate, doc_text, sources,
                                    document_id=document_result.document_id,
                                    is_reference_contradiction=True,
                                    claim_id=c_id,
                                    claim_text=c_text,
                                )
                                if rej and rej.get("reason") == "CLAIM_QUOTE_NOT_GROUNDED_IN_DOCUMENT" and context.external_ai_policy != ExternalAIPolicy.ORIGINAL:
                                    if masked_doc_text is None:
                                        masked_doc_text = pii.mask_text(doc_text).masked_text
                                    f_masked, rej_masked = verify_rag_candidate(
                                        candidate, masked_doc_text, sources,
                                        document_id=document_result.document_id,
                                        is_reference_contradiction=True,
                                        claim_id=c_id,
                                        claim_text=c_text,
                                    )
                                    if f_masked:
                                        f, rej = f_masked, None
                                if f:
                                    # 주장 1건당 1건으로 병합하고 참고자료 목록·개별 의견은 그 안에 접어 넣는다(TK-241).
                                    group_key = c_id or " ".join(candidate.claim_quote.split())
                                    prov_entry = {
                                        "source_id": f.confidence_features.get("source_id"),
                                        "file_id": f.confidence_features.get("file_id"),
                                        "source_title": f.confidence_features.get("source_title"),
                                        "source_format": f.confidence_features.get("source_format"),
                                        "source_page": f.confidence_features.get("source_page"),
                                    }
                                    if group_key in promoted_groups:
                                        existing_f = promoted_groups[group_key]
                                        if candidate.explanation and candidate.explanation not in existing_f.detail:
                                            existing_f.detail += f" / [추가 참고자료({prov_entry.get('source_title') or ''})]: {candidate.explanation.strip()}"
                                        for ev in f.evidence:
                                            if not any(ev.excerpt == e.excerpt for e in existing_f.evidence):
                                                existing_f.evidence.append(ev)
                                        provs = existing_f.confidence_features.setdefault("source_provenances", [])
                                        if prov_entry not in provs:
                                            provs.append(prov_entry)
                                        if len(provs) > 1:
                                            existing_f.title = f"내부 참고자료 대조({len(provs)}건) — 법적 구속력 미판단"
                                    else:
                                        f.confidence_features["source_provenances"] = [prov_entry]
                                        promoted_groups[group_key] = f
                                elif rej:
                                    review.setdefault("rejected_observations", []).append(rej)

                        for pf in promoted_groups.values():
                            document_result.findings.append(pf)

                    elif settings.candidate_promotion_enabled and review and review.get("observations") and document_result.normalized:
                        # 기존 TK-09 일반 후보 승격 경로
                        from packages.verification_engine.candidate_verifier import ModelCandidate, verify_rag_candidate
                        doc_text = document_result.normalized.visible_text
                        masked_doc_text = None
                        sources = review.get("sources", [])
                        for obs in review.get("observations", []):
                            if obs.get("engine") == "exhibit_facts" or obs.get("source_type") == "deterministic":
                                continue
                            if obs.get("advisory_only", False):
                                continue
                            if obs.get("relationship") == "CONTRADICTS":
                                candidate = ModelCandidate(
                                    candidate_id=obs.get("source_id", ""),
                                    claim_quote=obs.get("claim_quote", ""),
                                    defect_type="FACT_CONTRADICTION",
                                    basis_quote=obs.get("source_quote", ""),
                                    source_id=obs.get("source_id"),
                                    explanation=obs.get("explanation", ""),
                                    model_name=obs.get("model_name", "rag_primary_reasoner"),
                                )
                                f, rej = verify_rag_candidate(candidate, doc_text, sources, document_id=document_result.document_id)
                                if rej and rej.get("reason") == "CLAIM_QUOTE_NOT_GROUNDED_IN_DOCUMENT" and context.external_ai_policy != ExternalAIPolicy.ORIGINAL:
                                    if masked_doc_text is None:
                                        masked_doc_text = pii.mask_text(doc_text).masked_text
                                    f_masked, rej_masked = verify_rag_candidate(
                                        candidate, masked_doc_text, sources, document_id=document_result.document_id)
                                    if f_masked:
                                        f, rej = f_masked, None
                                if f:
                                    document_result.findings.append(f)
                                elif rej:
                                    review.setdefault("rejected_observations", []).append(rej)


        self._execution_document = None
        # --- CROSS_CHECKING: 프로젝트 단위 교차검증 --------------------------
        emit(JobState.CROSS_CHECKING, "문서간 교차검증", 0.85)
        result.project_findings.extend(self._cross_check(result, manifest))
        self.audit.record(
            AuditEventType.VERIFICATION,
            {"run_id": run_id, "stage": "CROSS_CHECKING", "document_count": len(documents)},
            project_id=context.project_id,
        )

        # --- AGGREGATING ----------------------------------------------------
        emit(JobState.AGGREGATING, "결과 집계", 0.95)
        # F2: 후행 검증(RAG 승격 등)으로 추가된 findings를 반영하여 review_items 최종 갱신
        from .review_items import build_document_review_items
        for d in result.documents:
            d.review_items = build_document_review_items(d, d.normalized, context)
        result.unavailable_sources = annotate_unavailable_sources(self.registry.unavailable(), result.documents)
        broken = manifest.broken()
        for d in result.documents:
            d.unverified_items.extend(item for item in broken if item["document_id"] == d.document_id)
        result.unverified_items = [item for d in result.documents for item in d.unverified_items]
        result.unverified_items.extend(item for item in broken if item["document_id"] is None)
        if self.settings.rag_drive_folder_id and references.summary["status"] != "READY":
            result.unverified_items.append({"kind": "reference_library", "reason": "Drive 참고자료 중 미확인·미처리 자료가 있음",
                                            "status": references.summary["status"]})
        result.model_executions = [execution for d in result.documents
                                   for execution in d.engine_data.get("model_executions", [])]
        result.scores = aggregate_scores(result)
        env_info = preflight(self.settings, self.registry, self.router)
        result.run_manifest = manifest.to_dict(versions={
            "program": self.settings.version, "rule": self.settings.rule_version,
            "prompt": self.settings.prompt_version, "model_config": self.settings.model_config_version()},
            environment=env_info)
        result.run_manifest["reference_library"] = references.summary
        result.run_manifest["reference_library"]["health"] = reference_health(
            references.summary, result.documents, self.settings)
        result.run_manifest["source_lookup_summary"] = source_lookup_summary(result.documents)
        result.run_manifest["legal_nli_summary"] = _summarize_legal_nli(
            result.documents, mode=str(getattr(self.settings, "legal_nli_mode", "shadow") or "shadow").strip().lower()
        )
        from packages.verification_engine.environment import aggregate_run_feature_diagnostics
        next_gen_diag = aggregate_run_feature_diagnostics(
            env_info.get("next_gen_features") or {},
            result.documents,
            references.summary,
        )
        env_info["next_gen_features"] = next_gen_diag
        result.run_manifest["source_cassette"] = next_gen_diag.get("source_cassette") or {}
        result.run_manifest["rag_retrieval_diagnostics"] = dict(next_gen_diag.get("rag") or {})
        result.run_manifest["ocr_fallback_diagnostics"] = dict(next_gen_diag.get("ocr_fallback") or {})
        result.timeline = build_timeline(
            [e for d in result.documents for e in _events_from(d)],
            [x for d in result.documents if d.normalized is not None for x in read_disputes(d.normalized)],
        )
        result.finished_at = datetime.utcnow()

        # '일부 미확인'은 실제로 확인하지 못한 항목이 있을 때만이다. 공식 원문으로 확인했고
        # 취지·적용 검토만 남은 인용(PARTIAL)까지 세면 인용이 있는 모든 문서가 미확인이 된다.
        degraded = bool(result.errors or any(truly_unverified(item) for item in result.unverified_items))
        result.state = JobState.PARTIAL_COMPLETED if degraded else JobState.COMPLETED
        if all(d.normalized is None for d in result.documents) and result.documents:
            result.state = JobState.FAILED

        self.audit.record(
            AuditEventType.VERIFICATION,
            {
                "run_id": run_id,
                "state": str(result.state),
                "verification_key": key,
                "finding_count": len(result.all_findings),
                "unavailable_sources": [s["name"] for s in result.unavailable_sources],
            },
            project_id=context.project_id,
        )
        emit(result.state, "완료", 1.0)
        return result

    # -- 문서 단위 --------------------------------------------------------
    def _run_document(
        self,
        document: DocumentInput,
        context: ProjectContext,
        pii: PIIEngine,
        emit: Callable[[JobState, str, float], None],
        base: float,
        span: float,
        *,
        source_run_id: Optional[str] = None,
        run_inputs: Optional[List[DocumentInput]] = None,
        manifest: Optional[RunManifest] = None,
    ) -> DocumentResult:
        manifest = manifest or RunManifest()
        if document.is_own_document is not None:
            from dataclasses import replace
            context = replace(context, counterparty_document=not document.is_own_document)
        result = DocumentResult(document_id=document.document_id, filename=document.filename, role=document.role)

        from .ground_truth_filter import check_and_reject_ground_truth
        # 0) 정답지(Ground Truth) 파일명 입력 거부
        check_and_reject_ground_truth(document.filename)

        run = DocumentRun(document=document, context=context, pii=pii, emit=emit, base=base, span=span,
                          manifest=manifest, result=result, source_run_id=source_run_id, run_inputs=run_inputs)
        # 1) 읽기 단계. 순서는 READING_STAGES에 적혀 있다.
        for stage_name in READING_STAGES:
            getattr(self, stage_name)(run)
        doc = run.doc

        # 2) ADVERSARIAL_SCANNING — 반드시 모든 LLM 호출보다 먼저
        emit(JobState.ADVERSARIAL_SCANNING, f"{document.filename} 적대적 콘텐츠 검사", base + span * 0.2)
        with manifest.stage("adversarial_scan", result.findings, unit="블록(숨김 포함)", inputs=len([b for p in doc.pages for b in p.blocks]),
                            document_id=document.document_id) as stage:
            adversarial = self.adversarial.scan(doc)
            result.findings.extend(adversarial.findings)
            stage.note = ",".join(adversarial.data.get("scanned_layers", []) or []) or None
        result.engine_data["adversarial"] = adversarial.data
        self.audit.record(
            AuditEventType.ADVERSARIAL_SCAN,
            {"document_id": doc.document_id, "risk": adversarial.data.get("adversarial_risk"),
             "finding_count": len(adversarial.findings)},
            project_id=context.project_id,
            document_id=doc.document_id,
        )

        # 3) MM-2/MM-3 결정론적 포렌식 + MM-4 참고신호
        emit(JobState.EXTRACTING, f"{document.filename} 포렌식 검사", base + span * 0.35)
        forensic_context = ForensicContext(
            project_case_number=context.case_number,
            project_court=context.court,
            project_parties=context.parties,
            counterparty_document=context.counterparty_document,
            org_block_reveal=context.org_block_reveal,
            allow_reveal=self.settings.allow_sealed_reveal,
            enabled_advisory_signals=context.enabled_advisory_signals,
            advisory=AdvisoryContext(requested_issues=context.requested_issues or None),
            source_path=document.path,
        )
        with manifest.stage("forensic_scan", result.findings, inputs=len(doc.blocks), unit="블록(숨김 포함)",
                            document_id=document.document_id):
            forensic = self.forensic.scan(doc, forensic_context)
            result.findings.extend(forensic.findings)
        result.engine_data["forensic"] = {k: v for k, v in forensic.data.items() if k != "llm_safe_summary"}
        result.engine_data["forensic_llm_safe"] = forensic.data.get("llm_safe_summary", [])

        # 4) 격리 판정 — 의심 문서는 자동 Indexing하지 않는다 (제7.7장)
        result.quarantined = any(
            f.severity in QUARANTINE_SEVERITIES
            and f.meta_message_type == MetaMessageType.MM1_MACHINE_INSTRUCTION
            for f in result.findings
        )
        result.rag_indexable = not result.quarantined
        if result.quarantined:
            result.warnings.append(
                "적대적 콘텐츠가 탐지되어 QUARANTINED 상태이다. Vector Index 자동 등록을 하지 않는다."
            )

        # 5)~ 검토 단계. 위의 검사(숨은 지시문·포렌식·격리 판정)가 끝난 뒤에만 돈다. 순서는 REVIEW_STAGES에 적혀 있다.
        for stage_name in REVIEW_STAGES:
            getattr(self, stage_name)(run)
        emit(JobState.VERIFYING, f"{document.filename} 문서 분석 완료", base + span)
        return result

    def _stage_parse(self, run: DocumentRun) -> None:
        """파일을 읽어 블록으로 만들고, 읽은 쪽 범위를 결과에 적는다."""
        document, emit, base = run.document, run.emit, run.base
        span, manifest, result = run.span, run.manifest, run.result
        from .ground_truth_filter import check_and_reject_ground_truth
        # 1) PARSING
        emit(JobState.PARSING, f"{document.filename} 파싱", base + span * 0.05)
        with manifest.stage("parsing", result.findings, unit="쪽", document_id=document.document_id) as stage:
            doc = parse_document(
                document.path,
                document_id=document.document_id,
                filename=document.filename,
                mime_type=document.mime_type,
                sha256=document.sha256,
            )
            try:
                from packages.document_engine.table_structure import attach_table_grids
                attach_table_grids(doc)
            except Exception:  # pragma: no cover - defensive
                pass
            clause_norm_mode = str(getattr(get_settings(), "use_clause_normalizer", "shadow") or "shadow").strip().lower()
            if clause_norm_mode != "off":
                try:
                    from packages.korean_nlp import normalize_document_clauses
                    norm_clauses = normalize_document_clauses(doc)
                    result.engine_data["clause_normalizer"] = {
                        "mode": clause_norm_mode,
                        "clause_count": len(norm_clauses),
                        "backend": doc.structure.get("clause_normalizer_backend"),
                    }
                except Exception:  # pragma: no cover - defensive
                    pass
            stage.inputs = len(doc.pages)
            stage.note = doc.parser_name

        # 문서 내용에 'ground truth' 또는 '정답지'가 포함된 경우 입력 거부
        check_and_reject_ground_truth(document.filename, doc.visible_text)
        result.normalized = doc
        boundary_metadata = boundary_association_metadata(doc)
        if boundary_metadata is not None:
            result.engine_data['input_boundary_associations'] = boundary_metadata
        result.warnings.extend(doc.parse_warnings)
        result.engine_data["page_coverage"] = doc.structure.get("page_coverage", [])
        result.unverified_items.extend({"kind": "page", "document_id": doc.document_id, **item}
            for item in doc.structure.get("page_coverage", []) if item["status"] in ("UNVERIFIED", "OCR_LOW_QUALITY"))
        run.doc = doc

    def _stage_ocr_quality(self, run: DocumentRun) -> None:
        """쪽별 OCR 결과를 실행 기록에 남기고, 품질이 낮은 쪽을 미확인으로 알린다."""
        document, context, manifest, result, doc = run.document, run.context, run.manifest, run.result, run.doc
        # 쪽별 OCR 품질 미달(추가지시 G2). 읽은 글자로 검사는 하지만 그 쪽에 결함이 없다고 결론 내리지 않는다.
        coverage = doc.structure.get("page_coverage", [])
        low_pages = [item for item in coverage if item["status"] == "OCR_LOW_QUALITY"]
        ocr_pages = [item for item in coverage if str(item.get("status", "")).startswith("OCR_")]
        missing_pages = [item for item in coverage if item["status"] == "UNVERIFIED"]
        attempted = doc.structure.get("ocr_attempted_pages") or []
        failures = doc.structure.get("ocr_failures") or {}
        ocr_fallback_summary = doc.structure.get("ocr_fallback_summary")
        if ocr_fallback_summary:
            result.engine_data["ocr_fallback_summary"] = ocr_fallback_summary
        with manifest.stage("ocr", result.findings, inputs=len(attempted) or len(ocr_pages), unit="쪽(본문 OCR)",
                            document_id=document.document_id) as stage:
            if not ocr_pages and not attempted:
                stage.skip_reason = ("글자를 읽지 못한 쪽이 있으나 OCR을 수행하지 못함" if missing_pages
                                     else "모든 쪽에 텍스트 레이어가 있어 OCR 불필요" if coverage
                                     else "쪽 단위 문서가 아님")
            if failures:
                # 실행했으나 읽지 못한 쪽(시간 초과·엔진 오류·신뢰도 미달). 그 쪽은 미검증으로 남는다.
                stage.error = "OCR 실패: " + ", ".join(f"{page}면 {reason}" for page, reason in sorted(failures.items()))
            note_parts = []
            if low_pages:
                note_parts.append(f"저품질 {len(low_pages)}쪽")
            if ocr_fallback_summary and ocr_fallback_summary.get("attempted_pages"):
                note_parts.append(
                    f"폴백 시도 {len(ocr_fallback_summary['attempted_pages'])}쪽(채택 {len(ocr_fallback_summary.get('adopted_pages') or [])}쪽)"
                )
            stage.note = ", ".join(note_parts) if note_parts else None
        if low_pages:
            pages = ", ".join(str(item["page"]) for item in low_pages[:20])
            reasons = "; ".join(f"{item['page']}면 " + ", ".join((item.get("ocr_quality") or {}).get("reasons") or [])
                                for item in low_pages[:5])
            fb_features = {str(i["page"]): i.get("ocr_fallback") for i in low_pages if i.get("ocr_fallback")}
            result.findings.append(Finding.create(
                type=FindingType.OCR_LOW_QUALITY, status=VerificationStatus.UNVERIFIED, severity=Severity.MEDIUM,
                evidence_grade=EvidenceGrade.U,
                title=f"OCR 품질이 낮아 내용을 확정할 수 없는 쪽: {pages}면",
                detail=(f"스캔 쪽의 OCR 결과가 기준에 못 미친다({reasons}). 읽은 글자로 날짜·사건번호·인용 검사를 "
                        "했지만, 이 쪽에 대한 '결함 없음'은 결론이 아니라 '확인하지 못함'이다. 원본 대조나 더 선명한 "
                        "스캔으로 다시 검증해야 한다."),
                confidence=0.9, confidence_features={"pages": [item["page"] for item in low_pages],
                                                     "ocr_quality": {str(i["page"]): i.get("ocr_quality") for i in low_pages},
                                                     **({"ocr_fallback": fb_features} if fb_features else {})},
                document_id=doc.document_id, engine=ENGINE_NAME, rule_id="PARSE.OCR_LOW_QUALITY",
                tags=["UNVERIFIED", "OCR_QUALITY"]))
        self.audit.record(
            AuditEventType.OCR if doc.structure.get("scanned_pdf") else AuditEventType.UPLOAD,
            {"document_id": doc.document_id, "parser": doc.parser_name, "sha256": doc.sha256,
             "warnings": doc.parse_warnings},
            project_id=context.project_id,
            document_id=doc.document_id,
        )

    def _stage_unreadable(self, run: DocumentRun) -> None:
        """본문을 읽지 못한 문서, 지원하지 않는 형식, 파서 이상을 알린다."""
        document, result, doc = run.document, run.result, run.doc
        # 본문을 한 글자도 읽지 못한 경우. 파싱 자체는 성공했으므로 parse_error가 아니지만,
        # 검증 관점에서는 아무것도 확인하지 못한 것이다. 조용히 넘어가면 모든 위험 축이
        # "문제 없음"으로 보고되어, 검증한 결과 깨끗한 문서와 구별되지 않는다.
        if (doc.structure.get("body_extraction_failed") or doc.structure.get("unsupported_body")) and not doc.body_blocks():
            result.findings.append(
                Finding.create(
                    type=FindingType.PARSE_ERROR,
                    status=VerificationStatus.UNVERIFIED,
                    severity=Severity.MEDIUM,
                    evidence_grade=EvidenceGrade.U,
                    title=f"본문을 읽지 못해 내용 검증을 수행하지 못했다: {document.filename}",
                    detail=(
                        "; ".join(doc.parse_warnings)
                        + " 본 문서에 대한 인용·주장·적대적 콘텐츠 검사 결과는 '이상 없음'이 아니라 "
                        "'확인하지 못함'이다."
                    ),
                    document_id=doc.document_id,
                    engine=ENGINE_NAME,
                    rule_id="PARSE.BODY_UNREADABLE",
                    tags=["UNVERIFIED"],
                )
            )
            result.unverified_items.append(
                {"kind": "document_body", "document_id": doc.document_id,
                 "reason": "본문 추출 실패로 내용 검증 미수행"}
            )

        if doc.structure.get("unsupported_format") or doc.structure.get("parse_error"):
            result.findings.append(
                Finding.create(
                    type=FindingType.UNSUPPORTED_FORMAT if doc.structure.get("unsupported_format") else FindingType.PARSE_ERROR,
                    status=VerificationStatus.SKIPPED,
                    severity=Severity.INFO,
                    evidence_grade=EvidenceGrade.U,
                    title=f"본문을 추출하지 못했다: {document.filename}",
                    detail="; ".join(doc.parse_warnings) or "파서를 적용할 수 없다.",
                    document_id=doc.document_id,
                    engine=ENGINE_NAME,
                    rule_id=("PARSE.UNSUPPORTED_FORMAT" if doc.structure.get("unsupported_format")
                             else "PARSE.PARSER_FAILED"),
                    tags=["UNVERIFIED"],
                )
            )
            result.unverified_items.append(
                {"kind": "document", "document_id": doc.document_id, "reason": "본문 추출 실패"}
            )

        result.findings.extend(parser_integrity_findings(doc))

    def _stage_pii(self, run: DocumentRun) -> None:
        """비식별화와 가림 실패 검사."""
        document, context, pii, emit, base = run.document, run.context, run.pii, run.emit, run.base
        span, manifest, result, doc = run.span, run.manifest, run.result, run.doc
        # 5) PII_PROCESSING
        emit(JobState.PII_PROCESSING, f"{document.filename} 비식별화", base + span * 0.5)
        masked = pii.mask_document(doc, policy=context.external_ai_policy)
        result.masked_preview = {
            "policy": masked.policy,
            "match_count": masked.match_count,
            "kinds": masked.kinds,
            "block_count": len(masked.blocks),
        }
        self.audit.record(
            AuditEventType.PII_MASKING,
            {"document_id": doc.document_id, "match_count": masked.match_count, "policy": masked.policy},
            project_id=context.project_id,
            document_id=doc.document_id,
        )
        # 비식별화 산출물에도 마스킹 실패 검사를 반복 적용한다(제7-A.2장)
        from packages.forensic_engine.redaction import scan_redaction

        with manifest.stage("redaction_check", result.findings, inputs=len(doc.blocks), unit="블록(숨김 포함)",
                            document_id=document.document_id, optional=True):
            result.findings.extend(scan_redaction(doc))

    def _stage_citations(self, run: DocumentRun) -> None:
        """인용 추출, 공식 원문 대조, 관련 근거, 판례 변경, 법령 적용 시점."""
        document, context, emit, base = run.document, run.context, run.emit, run.base
        span, manifest, result, doc = run.span, run.manifest, run.result, run.doc
        # 6) VERIFYING — 인용 검증(결정론 우선)
        emit(JobState.VERIFYING, f"{document.filename} 인용 항목 추출", base + span * 0.55)
        with manifest.stage("citation_extraction", [], unit="본문 블록", document_id=document.document_id) as stage:
            citations = extract_citations(doc)
            result.citations = [c.to_dict() for c in citations]
            stage.inputs = len(doc.body_blocks())
            stage.note = f"인용 {len(citations)}건"
        with manifest.stage("citation_verification", result.findings, inputs=len(citations), unit="인용",
                            document_id=document.document_id) as stage:
            if not citations:
                stage.skip_reason = "인용이 없음"
            self._legal_reviews(result, citations, context, doc=doc, progress=lambda done, total: emit(
                JobState.VERIFYING, f"{document.filename} 법률 인용 확인 {done}/{total}건",
                base + span * (0.55 + 0.20 * done / max(1, total))))
        # 형식 검사(날짜·법원–사건부호·연도)는 인용 검증 안에서 DB 조회와 무관하게 실행된다. 따로 센다.
        with manifest.stage("citation_format_check", [], document_id=document.document_id, unit="판례·결정 인용",
                            inputs=sum(1 for c in citations if c.type in (CitationType.CASE, CitationType.CONSTITUTIONAL))) as stage:
            stage.findings = sum(1 for v in result.engine_data.get("legal_verdicts", [])
                                 if (v.get("review") or {}).get("format_violations"))
            if not stage.inputs:
                stage.skip_reason = "판례·결정 인용이 없음"
        self._attach_reference_dates(result, doc, context)
        from packages.legal_engine.related_authorities import review_related_authorities
        with manifest.stage("related_authorities", [], inputs=0, unit="추가 검토 근거",
                            document_id=doc.document_id) as stage:
            try:
                verdicts = result.engine_data.get("legal_verdicts") or []
                related, records = review_related_authorities(doc, citations, self.legal,
                    case_date=context.case_date, quick=context.profile == VerificationProfile.QUICK,
                    verdicts=verdicts)
                if related:
                    result.engine_data["related_authorities"] = related
                    result.source_records.extend(records)
                    stage.inputs = len(related["candidates"])
                    stage.note = related["status"]
                else:
                    stage.skip_reason = "관련 근거 탐색 대상 쟁점 없음"
            except Exception as exc:
                stage.error = type(exc).__name__
                result.engine_data["related_authorities"] = {
                    "status": "UNVERIFIED", "reason": "RELATED_AUTHORITY_LOOKUP_FAILED", "advisory_only": True}
                result.unverified_items.append({"kind": "related_authority", "reason": "관련 법조문 추가 조회 미완료"})
        # TK-162 판례 효력 확인: 공식 원문으로 확인된 대법원 판례가 뒤의 전원합의체 판결에서 변경 대상으로 적혔는지
        # 역조회한다. 인용 확인 엔진 밖의 별도 단계라 인용 조회·재조회 횟수에 끼지 않는다. 빠른 검토에서는 건너뛴다.
        from packages.legal_engine.precedent_change import review_precedent_changes
        with manifest.stage("precedent_change", result.findings, inputs=0, unit="역조회한 판례",
                            document_id=doc.document_id) as stage:
            if context.profile == VerificationProfile.QUICK:
                stage.skip_reason = "빠른 검토에서는 판례 변경 역조회를 하지 않음"
            else:
                try:
                    change = review_precedent_changes(self.legal, citations,
                                                      result.engine_data.get("legal_verdicts") or [])
                    stage.inputs = change["looked_up"]
                    if not change["targets"]:
                        stage.skip_reason = "공식 원문으로 확인된 대법원 판례 인용이 없음"
                    elif change["status"] == "SOURCE_UNAVAILABLE":
                        stage.skip_reason = "공식 판례 검색을 쓸 수 없음"
                    result.findings.extend(change["findings"])
                    result.engine_data["precedent_change"] = {k: v for k, v in change.items() if k != "findings"}
                except Exception as exc:
                    stage.error = type(exc).__name__
                    result.unverified_items.append({"kind": "precedent_change", "reason": "판례 변경 역조회 미완료"})
        # 법령 적용 시점(행위시법): 시행 버전이 둘 이상인 조문에 대한 주장을 버전별로 대조한다(v4 P3)
        found = {"findings": []}
        with manifest.stage("temporal_review", result.findings, inputs=0, unit="검토한 조문 주장", document_id=document.document_id, optional=True) as stage:
            found = self._temporal_reviews(doc, citations, context)
            # 서면이 스스로 적은 개정 이력(공포번호·시행일)이 행위일 뒤인데 그 조항을 행위에 적용하라는 주장
            declared = self._declared_amendment_reviews(doc, context)
            found["findings"].extend(declared)
            found["reviewed"] += len(declared)
            stage.inputs = found["reviewed"]
            if not found["reviewed"]:
                stage.skip_reason = found["reason"]
            elif found.get("unavailable"):
                stage.note = f"연혁 미확보 {len(found['unavailable'])}건"
            result.engine_data["temporal_review"] = {"reviewed": found["reviewed"],
                                                     "unavailable": found.get("unavailable", [])}
            result.findings.extend(found["findings"])
        if not context.case_date:
            self._promote_inferred_current_statutes(result, citations, found["findings"])
        run.citations = citations

    def _stage_semantic(self, run: DocumentRun) -> None:
        """판례 의미·적용 검토(참고 의견)와 출처 조회 기록."""
        document, context, pii, emit, base = run.document, run.context, run.pii, run.emit, run.base
        span, manifest, result, doc, citations = run.span, run.manifest, run.result, run.doc, run.citations
        emit(JobState.VERIFYING, f"{document.filename} 판례 의미·적용 검토", base + span * 0.75)
        with manifest.stage("semantic_review", result.findings, inputs=0, unit="검토한 인용", document_id=document.document_id, optional=True) as stage:
            self._semantic_review(result, citations, context, pii, progress=lambda done, total: emit(
                JobState.VERIFYING, f"{document.filename} 판례 의미·적용 검토 {done}/{total}건",
                base + span * (0.75 + 0.05 * done / max(1, total))))
            reviews = result.engine_data.get("semantic_reviews", [])
            stage.inputs = len(reviews)
            if reviews:
                # 의미·적용 검토는 참고 의견이라 finding을 만들지 않는다. 결과는 검토 결과 구분으로 남긴다.
                grounded = sum(1 for r in reviews if r.get("source_quotes_validated"))
                ran = sum(1 for r in reviews if r.get("model_executed"))
                stage.note = (f"공식 전문 근거가 확인된 AI 의견 {grounded}건, 모델 실행했으나 근거 미확인 {ran - grounded}건, "
                              f"모델 미실행 {len(reviews) - ran}건")
            if not reviews:
                stage.skip_reason = "공식 원문으로 확인된 판례 인용이 없음"
            elif not any(r.get("model_executed") for r in reviews):
                stage.skip_reason = sorted({r.get("reason", "") for r in reviews})[0] or "AI 검토를 수행하지 않음"
        # 출처 조회 기록은 한 문서에 수천 건이 나온다. 건수는 줄이지 않되
        # 한 번에 잇는다. 건마다 트랜잭션을 열면 그 쓰기가 DB 쓰기 잠금을
        # 독차지해 임차 갱신이 밀리고, 작업이 정상 실행 중에 회수된다.
        self.audit.record_many([
            (AuditEventType.API_QUERY,
             {"adapter": record.adapter, "query": record.query, "status": str(record.status),
              "response_hash": record.response_hash},
             {"project_id": context.project_id, "document_id": doc.document_id})
            for record in result.source_records
        ])

    def _stage_claims(self, run: DocumentRun) -> None:
        """주장·개체·사건 추출, 첨부 대조, 사실 검사(등록부)."""
        document, context, emit = run.document, run.context, run.emit
        base, span, source_run_id = run.base, run.span, run.source_run_id
        run_inputs, manifest, result = run.run_inputs, run.manifest, run.result
        doc, citations = run.doc, run.citations
        # 7) Claim / Entity / Event / 계산 검증
        emit(JobState.VERIFYING, f"{document.filename} 주장·사건·금액 분석", base + span * 0.81)
        with manifest.stage("claim_entity_event_extraction", [], unit="본문 블록", document_id=document.document_id) as stage:
            claims = extract_claims(doc, citations, project_id=context.project_id, source_run_id=source_run_id)
            entities = resolve_entities(extract_entities(doc, project_id=context.project_id),
                                        project_id=context.project_id)
            events = extract_events(doc, project_id=context.project_id, source_run_id=source_run_id)
            stage.inputs = len(doc.body_blocks())
            stage.note = f"주장 {len(claims)}·개체 {len(entities)}·사건 {len(events)}"
        # 문서가 근거로 든 첨부·증거를 입력 파일과 대조하고, 관련 주장에 그 상태를 붙인다.
        uploads = [{"document_id": d.document_id, "filename": d.filename, "sha256": d.sha256}
                   for d in (run_inputs or [document])]
        with manifest.stage("attachment_evidence", result.findings, unit="증거·첨부 항목", document_id=document.document_id) as stage:
            attachments = analyze_attachments(doc, uploads, claims)
            result.findings.extend(attachments.pop("findings"))
            stage.inputs = len(attachments.get("items", []))
        result.engine_data["attachments"] = attachments
        result.engine_data["tables"] = [
            {k: v for k, v in table.items() if k != "cells"} | {"parsed": bool(table.get("cells"))}
            for table in doc.structure.get("tables", [])]
        link_claim_evidence(claims, attachments["items"])
        result.claims = [c.to_dict() for c in claims]
        result.entities = [e.to_dict() for e in entities]
        result.events = [e.to_dict() for e in events]
        # 금액·기간·날짜·법리 규칙·증거 정합성 검사. 순서와 단계 이름, 오류 처리는 등록부(checks.py)에 있다.
        check_context = CheckContext(doc=doc, document_id=document.document_id, findings=result.findings,
                                     events=events, attachments=attachments, calculation=self.calculation)
        run_check_stages(FACT_STAGES, check_context, manifest, result.warnings, CHECK_FUNCTIONS)
        run.claims = claims
        run.check_context = check_context

    def _stage_claim_review(self, run: DocumentRun) -> None:
        """모델 입력 가림 준비와 법리 주장 검토."""
        document, context, pii, manifest = run.document, run.context, run.pii, run.manifest
        result, doc, citations, claims = run.result, run.doc, run.citations, run.claims
        # 외부 모델에 보내는 본문은 의미·적용 검토와 같은 기준으로 가린다. 문서 속 지시문 구간은 정책과 무관하게
        # 모델 입력에서 뺀다(v6 P3: 격리 문서도 지시문을 뺀 나머지 본문은 검토한다).
        _, instruction_texts = injection_parts(result.findings, doc)
        result.engine_data["model_input"] = {"instructions_removed": len(instruction_texts),
                                             "quarantined": result.quarantined}

        from packages.common.source_trace import model_input_renderer
        mask_for_models = model_input_renderer(pii, instruction_texts,
                                              original=context.external_ai_policy == ExternalAIPolicy.ORIGINAL)

        # 법리 주장 검토: 주장 유형 분류 → 근거 조회 → 판단(추가지시 G4). 조문 요건 대조에는 위에서 조회한
        # 공식 조문 원문을, 위헌 주장에는 헌재 결정 이력을 쓴다. 기존 규칙이 이미 판정한 문장은 다시 보지 않는다.
        with manifest.stage("claim_review", result.findings, inputs=len(claims), unit="주장", document_id=document.document_id) as stage:
            try:
                judged = [str((f.confidence_features or {}).get("claim") or "") for f in result.findings
                          if f.engine == "legal_engine.legal_rules"]
                result.findings.extend(review_claims(
                    doc, lookup=getattr(self.registry.law, "constitutional_history", None),
                    provisions=provision_texts(result.engine_data.get("legal_verdicts", []), citations),
                    skip_sentences=judged,
                    checked_interpretations=_looked_up_interpretations(
                        citations, result.engine_data.get("legal_verdicts", []))))
            except Exception as exc:  # pragma: no cover - 방어
                stage.error = type(exc).__name__
                result.warnings.append(f"법리 주장 검토 경고: {exc}")
        run.instruction_texts = instruction_texts
        run.mask_for_models = mask_for_models

    def _stage_argument_validity(self, run: DocumentRun) -> None:
        """허위·미확인 판례에 기댄 주장의 타당성 검토."""
        document, context, emit = run.document, run.context, run.emit
        base, span, manifest = run.base, run.span, run.manifest
        result, doc, citations = run.result, run.doc, run.citations
        claims, mask_for_models = run.claims, run.mask_for_models
        # 8) 허위 판례 인용 기반 법률적 주장 타당성 검토 및 AI 임의 생성 대조표 생성
        emit(JobState.VERIFYING, f"{document.filename} 법률 주장 타당성 검토", base + span * 0.85)
        with manifest.stage("argument_validity", result.findings, inputs=len(citations), unit="인용", document_id=document.document_id) as stage:
            try:
              arg_validity = asyncio.run(
                  verify_argument_validity(
                      doc,
                      citations,
                      result.engine_data.get("legal_verdicts", []),
                      claims,
                      router=self.router,
                      external_ai_policy=context.external_ai_policy,
                      mask=mask_for_models,
                      semantic_reviews=result.engine_data.get("semantic_reviews", []),
                      related_authorities=result.engine_data.get("related_authorities"),
                  )
              )
              result.findings.extend(arg_validity.findings)
              result.ai_hallucination_table = [r.to_dict() for r in arg_validity.rows]
              from packages.legal_engine.argument_validity_verifier import summarize_argument_findings

              argument_review = summarize_argument_findings(result.findings, arg_validity.overall_validity_summary)
              result.argument_validity_summary = argument_review["summary"]
              result.engine_data["argument_review"] = argument_review
              result.engine_data["ai_hallucination_table"] = result.ai_hallucination_table
              result.engine_data["argument_validity_summary"] = result.argument_validity_summary
              if not arg_validity.rows:
                  stage.skip_reason = "허위·미확인 판례에 기댄 주장이 없음"
            except Exception as e:
              stage.error = type(e).__name__
              result.warnings.append(f"법률 주장 타당성 검토 경고: {e}")

    def _stage_authorship(self, run: DocumentRun) -> None:
        """작성 이력, AI 잔재, AI 작성 정황 판별."""
        document, context, emit, base, span = run.document, run.context, run.emit, run.base, run.span
        manifest, result, doc = run.manifest, run.result, run.doc
        instruction_texts, mask_for_models = run.instruction_texts, run.mask_for_models
        # 9) 작성자 분석 및 AI 문서 전체 생성 여부 심층 판별
        emit(JobState.VERIFYING, f"{document.filename} 작성 이력 분석", base + span * 0.9)
        assessment = None
        with manifest.stage("authorship", result.findings, inputs=1, unit="문서", document_id=document.document_id, optional=True):
            assessment = analyze_authorship(doc)
            result.authorship = assessment.to_dict()
            result.findings.extend(authorship_findings(doc, assessment))

        # 메타데이터 AI 힌트는 생성 도구 이름(ChatGPT 등)만 쓴다. C2PA 존재 자체는 AI 사용 증거가 아니다.
        # '생성·저장 도구가 다름',
        # 양식 필드·첨부 같은 일반 메타데이터 이상은 AI 관여의 근거가 아니다(v4 P6: 모든 문서에 0.35가 붙던 원인).
        metadata_hint = bool(assessment and assessment.signals.get("provenance_metadata"))
        emit(JobState.VERIFYING, f"{document.filename} AI 작성 정황 분석", base + span * 0.92)
        # 문서 속 지시문은 공격 탐지의 근거일 뿐 작성 주체의 근거가 아니다.
        injection_texts = instruction_texts
        with manifest.stage("ai_residue", result.findings, inputs=len(doc.body_blocks()), unit="본문 블록",
                            document_id=document.document_id, optional=True) as stage:
            residues = scan_residue(build_reading_text(doc).text)
            stage.note = f"잔재 후보 {len(residues)}건" if residues else None
            result.findings.extend(residue_findings(doc, residues, exclude_texts=injection_texts))
        with manifest.stage("ai_detection", result.findings, inputs=1, unit="문서", document_id=document.document_id) as stage:
            try:
              ai_detector_res = asyncio.run(
                  detect_ai_document(
                      doc,
                      result.findings,
                      router=self.router,
                      external_ai_policy=context.external_ai_policy,
                      metadata_indications=metadata_hint,
                      mask=mask_for_models,
                      exclude_texts=injection_texts,
                      exclude_block_ids=[block_id for f in result.findings
                                         if f.type in ADVERSARIAL_FINDING_TYPES and not f.advisory_only
                                         for block_id in ((f.confidence_features or {}).get("block_ids")
                                                          or ([f.block_id] if f.block_id else []))],
                  )
              )
              result.ai_detector_result = ai_detector_res.to_dict()
              opinions = (result.ai_detector_result or {}).get("model_opinions") or (
                  result.ai_detector_result or {}).get("signals", {}).get("llm_opinions") or []
              result.ai_detector_result["model_opinions"] = opinions
              result.ai_detector_result["opinions"] = opinions
              result.engine_data["ai_detector_result"] = result.ai_detector_result
              result.findings.extend(create_ai_detector_findings(doc, ai_detector_res))
              stage.note = f"모델 의견 {len(opinions)}건"
              if not any(o.get("available", True) for o in opinions if isinstance(o, dict)) and opinions:
                  stage.note = "AI 모델 의견 없음(규칙 기반 신호만)"
            except Exception as e:
              stage.error = type(e).__name__
              result.warnings.append(f"AI 문서 생성 판별 경고: {e}")

    def _stage_assertions(self, run: DocumentRun) -> None:
        """초안 흔적, 불확실성 미고지, 누락 후보."""
        document, emit, base, span = run.document, run.emit, run.base, run.span
        manifest, result, doc, citations = run.manifest, run.result, run.doc, run.citations
        # 10) 명세 v1.0 제1.2장: 초안 흔적, 불확실성 미고지, 과잉 일반화, 출처 위계
        #     확신 표현 자체는 결함이 아니다. 원문을 확보하지 못한 채 그렇게 쓴 것이
        #     결함이므로, 미검증 인용 목록을 함께 넘긴다.
        emit(JobState.VERIFYING, f"{document.filename} 표현·검토 누락 검사", base + span * 0.96)
        with manifest.stage("assertions_omissions", result.findings, inputs=len(doc.body_blocks()), unit="본문 블록",
                            document_id=document.document_id) as stage:
            try:
              # 불확실성 미고지는 최종 판정이 NOT_FOUND·UNVERIFIED인 인용에만 낸다(v3 D5). 원문을 조회해 불일치까지
              # 판정한 인용에 "원문 미확보 상태에서 확정적으로 서술"을 함께 내면 서로 모순된다.
              unverified_ids = {v.get("citation_id") for v in result.engine_data.get("legal_verdicts", [])
                                if v.get("status") in ("NOT_FOUND", "UNVERIFIED")}
              unverified_ids |= {item.get("citation_id") for item in result.unverified_items
                                 if item.get("kind") == "citation" and item.get("status") == "UNVERIFIED"}
              # 원문이 공식 DB에 있을 규범만 본다. 회사·당사자의 규정은 공식 DB에 없는 것이 정상이고 근거는 서증이다.
              unverified_citations = [c for c in citations
                                      if c.citation_id in unverified_ids and official_source_expected(c)]
              # 인용 원문(raw_text)은 NBSP를 일반 공백으로 바꾼 읽기 본문에서 뽑았으므로 같은 기준으로 맞춘다.
              body = "\n".join(block.text for page in doc.pages for block in page.blocks
                                if block.source_layer == "visible_text" and block.text).translate(SPACE_MAP)
              result.findings.extend(analyze_assertions(
                  body, citations=citations, unverified_citations=unverified_citations,
                  document_id=doc.document_id,
              ))
              # 제7.2장 누락 탐지. 결론을 확정하지 않고 누락 후보만 제시한다.
              reports = analyze_omissions(body)
              result.engine_data["omission_reports"] = [r.to_dict() for r in reports]
              result.findings.extend(omission_findings(reports, document_id=doc.document_id))
            except Exception as e:
              stage.error = type(e).__name__
              result.warnings.append(f"표현·초안흔적 검사 경고: {e}")

    def _stage_overclaim(self, run: DocumentRun) -> None:
        """과장·단정 표현의 모델 합의 판정(설정으로 켠다)."""
        document, context, emit, base, span = run.document, run.context, run.emit, run.base, run.span
        manifest, result, doc, mask_for_models = run.manifest, run.result, run.doc, run.mask_for_models
        # 과장·단정 표현: 모델 둘 이상이 같은 문장을 짚을 때만 확인 대상으로 낸다(TK-281). 기본은 꺼져 있다.
        overclaim_mode = str(getattr(self.settings, "overclaim_review_mode", "off") or "off").strip().lower()
        if overclaim_mode in ("on", "shadow"):
            emit(JobState.VERIFYING, f"{document.filename} 과장·단정 표현 검토", base + span * 0.97)
            with manifest.stage("overclaim_review", result.findings, inputs=len(doc.body_blocks()), unit="본문 블록",
                                document_id=document.document_id, optional=True) as stage:
                try:
                    from .overclaim_review import overclaim_findings, review_overclaims
                    review = asyncio.run(review_overclaims(
                        doc, router=self.router, external_ai_policy=context.external_ai_policy, mask=mask_for_models,
                        exclude_block_ids=[block_id for f in result.findings
                                           if f.type in ADVERSARIAL_FINDING_TYPES and not f.advisory_only
                                           for block_id in ((f.confidence_features or {}).get("block_ids")
                                                            or ([f.block_id] if f.block_id else []))]))
                    found = overclaim_findings(doc, review, result.findings)
                    result.engine_data["overclaim_review"] = {**review.to_dict(), "mode": overclaim_mode}
                    if overclaim_mode == "on":
                        result.findings.extend(found)
                    if review.status == "NOT_RUN":
                        stage.skip_reason = review.note
                    else:
                        stage.note = (f"문장 {review.sentences}개, 모델 {review.answering_models}곳 응답, "
                                      f"둘 이상 일치 {review.flagged}건" + ("(기록만)" if overclaim_mode == "shadow" else ""))
                except Exception as exc:
                    stage.error = type(exc).__name__
                    result.warnings.append(f"과장·단정 표현 검토 경고: {type(exc).__name__}")

    def _stage_form_checks(self, run: DocumentRun) -> None:
        """표기 형식 검사(등록부)와 모델의 사실 모순 지적 맞추기."""
        document, context, manifest = run.document, run.context, run.manifest
        result, doc, check_context = run.result, run.doc, run.check_context
        for finding in result.findings:
            finding.document_id = finding.document_id or doc.document_id
        # 인용마다 최종 판정 하나, 모든 finding에 필수 필드(v2 Phase 1)
        # 달력에 없는 날짜·조문 표기 형식. 앞 단계에서 나온 지적을 읽으므로 지금의 지적 목록을 넘긴다.
        check_context.findings = result.findings
        run_check_stages(FORM_STAGES, check_context, manifest, result.warnings, CHECK_FUNCTIONS)
        # AI 판별 모델의 사실 모순 지적을 결정론 재계산 결과와 맞춘다(추가지시 J2 및 TK-09).
        with manifest.stage("model_fact_reconcile", [], unit="모델의 사실 모순 지적", document_id=document.document_id) as stage:
            remarks = [f for f in result.findings if f.type == FindingType.MODEL_FACT_REMARK]
            stage.inputs = len(remarks)
            counts: Dict[str, int] = {}
            ref_candidates = result.engine_data.get("reference_date_candidates") or []
            ref_date = context.case_date or (ref_candidates[0].get("date") if ref_candidates else None)
            result.findings = reconcile_model_fact_remarks(
                result.findings, counts, doc_text=doc.visible_text, reference_date=ref_date
            )
            # 결과 건수 = 결정론 판정으로 확인된 지적(전부·일부). 확인하지 못한 지적은 사람 확인 항목으로 남는다.
            stage.findings = counts.get("confirmed", 0) + counts.get("partial", 0)
            if remarks:
                stage.note = (f"확인 {counts.get('confirmed', 0)}건, 일부 확인 {counts.get('partial', 0)}건, "
                              f"사람 확인 {counts.get('unconfirmed', 0)}건")
            else:
                stage.skip_reason = "AI 모델의 사실 모순 지적이 없음"

    def _stage_finalize(self, run: DocumentRun) -> None:
        """근거 그래프, 판정 뒤처리, 평가 차원, 검토 항목."""
        document, context, result, doc = run.document, run.context, run.result, run.doc
        statuses = {v.get("citation_id"): v.get("status") for v in result.engine_data.get("legal_verdicts", [])}
        graph_mode = str(getattr(get_settings(), "evidence_graph_mode", "shadow") or "shadow").strip().lower()
        active_graph = None
        if graph_mode != "off":
            try:
                from packages.evidence_graph import analyze_evidence_graph, build_evidence_graph, default_requirement_rules
                active_graph = build_evidence_graph(
                    document.document_id,
                    claims=getattr(result, "claims", None) or result.engine_data.get("claims") or [],
                    citations=getattr(result, "citations", None) or result.engine_data.get("citations") or [],
                    exhibits=getattr(result, "exhibits", None) or result.engine_data.get("exhibits") or [],
                    findings=result.findings,
                    requirement_rules=default_requirement_rules(),
                )
                result.engine_data["evidence_graph"] = active_graph.to_dict()
                result.engine_data["evidence_graph_analysis"] = analyze_evidence_graph(active_graph)
            except Exception as exc:  # pragma: no cover - defensive
                result.warnings.append(f"증거 그래프 구축 경고: {exc}")
                active_graph = None
        result.findings = finalize_document_findings(
            result.findings,
            doc,
            document.document_id,
            statuses,
            evidence_graph=active_graph if graph_mode in ("canary", "default") else None,
        )
        result.engine_data.setdefault(
            "fact_triples",
            {"count": 0, "asserted_self_count": 0, "conflict_finding_count": 0, "stages": {}, "triples": []},
        )
        from .eval_contract import build_evaluation_dimensions
        result.engine_data["evaluation_dimensions"] = build_evaluation_dimensions(
            result, doc_sha256=getattr(doc, "sha256", "") or ""
        )
        # F2: 통합 검토 항목(review_items) 생성 (단일 판정 및 Finding 누락 0 보장)
        from .review_items import build_document_review_items
        result.review_items = build_document_review_items(result, doc, context)

    @staticmethod
    def _promote_inferred_current_statutes(result, citations, temporal_findings) -> None:
        """기준일 미입력 상태에서 자동 추정 기준일로 조회됐으나 시점 쟁점이 없는 현행 실정법을 VERIFIED_PROVISION으로 승격한다."""
        from packages.legal_engine.components import component_summary
        from packages.legal_engine.verification_labels import provision_label

        verdicts = result.engine_data.get("legal_verdicts") or []
        if not verdicts:
            return
        cit_by_id = {c.citation_id: c for c in citations}
        disputed_cids = set()
        disputed_laws = set()
        for f in list(temporal_findings or []) + list(result.findings or []):
            feats = getattr(f, "confidence_features", None) or {}
            cid = feats.get("citation_id")
            if cid and (
                getattr(f, "type", None) in (FindingType.TEMPORAL_LAW_MISMATCH, FindingType.LAW_CITATION_ERROR, FindingType.STATUTE_NONEXISTENT)
                or getattr(f, "status", None) in (VerificationStatus.CONTRADICTED, VerificationStatus.NOT_FOUND)
            ):
                disputed_cids.add(cid)
            if getattr(f, "type", None) == FindingType.TEMPORAL_LAW_MISMATCH:
                law = feats.get("law") or feats.get("law_name")
                art = feats.get("article")
                if law:
                    disputed_laws.add((str(law), str(art or "")))

        promoted_map: Dict[str, tuple[str, str]] = {}
        for v in verdicts:
            if not v.get("inferred_reference_applied") or v.get("type") != "STATUTE":
                continue
            if v.get("status") != "PARTIALLY_VERIFIED":
                continue
            review = v.get("review") or {}
            if review.get("temporal_review_needed"):
                continue
            cid = v.get("citation_id")
            if not cid or cid in disputed_cids:
                continue
            cit = cit_by_id.get(cid)
            if cit and ((cit.law_name, str(cit.article or "")) in disputed_laws or (cit.law_name, "") in disputed_laws):
                continue
            if any(
                vf.get("type") in ("TEMPORAL_LAW_MISMATCH", "LAW_CITATION_ERROR", "STATUTE_NONEXISTENT")
                for vf in (v.get("findings") or [])
            ):
                continue
            levels = v.get("levels") or {}
            if levels.get("temporal") == "CONTRADICTED":
                continue
            new_status, label, advisory = provision_label(levels, VerificationStatus.PARTIALLY_VERIFIED, None)
            if new_status != VerificationStatus.VERIFIED or not label:
                continue
            v["status"] = str(new_status)
            v["verification_label"] = label
            review["verification_label"] = label
            if advisory:
                advisories = v.setdefault("advisories", [])
                if advisory not in advisories:
                    advisories.append(advisory)
                r_advisories = review.setdefault("advisories", [])
                if advisory not in r_advisories:
                    r_advisories.append(advisory)
                levels["temporal_basis"] = "CURRENT_VERSION"
            v["review"] = review
            promoted_map[cid] = (label, advisory)

        if not promoted_map:
            return
        for group in result.engine_data.get("legal_reviews") or []:
            if group.get("scope") != "incident":
                continue
            for gv in group.get("verdicts") or []:
                cid = gv.get("citation_id")
                if cid in promoted_map:
                    label, advisory = promoted_map[cid]
                    gv["status"] = "VERIFIED"
                    gv["verification_label"] = label
                    gv.setdefault("review", {})["verification_label"] = label
                    if advisory:
                        gv.setdefault("advisories", [])
                        if advisory not in gv["advisories"]:
                            gv["advisories"].append(advisory)
                        gv.setdefault("levels", {})["temporal_basis"] = "CURRENT_VERSION"
        for item in result.unverified_items:
            cid = item.get("citation_id")
            if cid in promoted_map and item.get("scope") in ("PARTIAL", "UNVERIFIED"):
                label, advisory = promoted_map[cid]
                item["kind"] = "applicability"
                item["status"] = "VERIFIED"
                item["scope"] = "PARTIAL"
                item["verification_label"] = label
                item["applicability"] = "APPLICABILITY_UNREVIEWED"
                if advisory:
                    advs = item.setdefault("advisories", [])
                    if advisory not in advs:
                        advs.append(advisory)
                item["reason"] = "공식 원문과 일치 확인(현행 기준) — 사건 기준일·적용성은 사람이 검토"
        legal_meta = result.engine_data.get("legal")
        if isinstance(legal_meta, dict):
            incident_verdicts = [v for v in verdicts if v.get("scope", "incident") == "incident"]
            legal_meta["component_summary"] = component_summary(incident_verdicts)
            legal_meta["verified_count"] = sum(1 for v in incident_verdicts if v.get("status") == "VERIFIED")
            legal_meta["unverified_count"] = sum(1 for v in incident_verdicts if v.get("status") == "UNVERIFIED")

    @staticmethod
    def _attach_reference_dates(result, doc, context):
        """문서의 날짜를 기준일 후보로 붙인다. 특정된 행위일이 있으면 안내를 보강한다."""
        candidates = reference_date_candidates(doc.visible_text)
        result.engine_data["reference_date_candidates"] = candidates
        usable = [c for c in candidates if c["candidate_for_reference"]]
        if context.case_date or not usable:
            return

        applied_date = None
        applied_label = None
        for v in result.engine_data.get("legal_verdicts", []):
            if v.get("inferred_reference_applied"):
                applied_date = v.get("reference_date")
                applied_label = v.get("inferred_label")
                break

        if applied_date:
            note = (f"문서에서 특정된 {applied_label or '법률행위일'}({applied_date})을 기준일로 특정하여 당시 시행 법령 연혁을 대조했습니다. "
                    "사건 설정에서 다른 기준일을 지정하면 해당 시점 기준으로 재검토할 수 있습니다.")
        else:
            note = (f"문서에서 기준일 후보 {len(usable)}건(" + ", ".join(
                f"{c['label']} {c['date']}" for c in usable[:3]) + ")을 찾았으나 자동 적용하지 않았다. "
                "사건 설정에서 기준일을 확인해 입력하면 시간적 적용을 검토한다")

        for verdict in result.engine_data.get("legal_verdicts", []):
            temporal = next((c for c in verdict.get("components") or [] if c["key"] == "temporal_applicability"), None)
            if temporal and temporal["status"] != "CONFIRMED":
                verdict["reference_date_candidates"] = usable[:5]
                temporal["meaning"] = ("기준일 적용 — " if applied_date else "기준일 미입력 — ") + note
        for item in result.unverified_items:
            if item.get("type") == "STATUTE":
                item["reference_date_candidates"] = usable[:5]

    OFFICIAL_HISTORY_LIMIT = 5  # 문서당 공식 연혁을 조회할 조문 수 상한(요청 수를 묶는다)

    def _declared_amendment_reviews(self, doc, context) -> List[Any]:
        """서면이 밝힌 개정 시행일과 기준일(입력 또는 문서에서 하나로 정해지는 행위일)을 대조한다."""
        text = build_reading_text(doc).text
        criminal = criminal_context(text)
        reference = ({"date": context.case_date, "basis": "EXPLICIT_REVIEW_DATE"} if context.case_date
                     else document_reference_date(text, criminal=criminal))
        return review_declared_amendments(text, reference, criminal=criminal, adapter=self.registry.law,
                                          document_id=doc.document_id)

    def _temporal_reviews(self, doc, citations, context, inferred_case_date=None) -> Dict[str, Any]:
        """조문 내용을 주장한 법령 인용마다 적용 기준일을 정하고(입력·문서 서술·문서 추정), 시행 버전별 조문과 대조한다.

        버전은 내부 Mirror 연혁을 먼저 쓰고, 없으면 국가법령정보 법령 연혁(eflaw)에서 기준일 시행본(구법)과
        현행본을 받는다(v4 검토 4항). 연혁을 확보하지 못한 조문은 사유와 함께 남기고 판정하지 않는다.
        """
        statutes = [c for c in citations if c.type == CitationType.STATUTE and c.article
                    and (c.attributes or {}).get("claim_text")]
        if not statutes:
            return {"reviewed": 0, "reason": "조문 내용을 주장한 법령 인용이 없음", "findings": []}
        mirror_versions = getattr(getattr(self.registry.law, "mirror", None), "all_versions", None)
        text = build_reading_text(doc).text  # 줄바꿈으로 끊긴 문장을 이어 읽는다
        blocks = {b.block_id: b.text for b in doc.blocks}
        criminal = criminal_context(text)
        findings, reviewed, unavailable, cache, official_calls = [], 0, [], {}, 0
        today = today_korea()
        for citation in statutes:
            sentence = blocks.get(citation.block_id) or ""
            reference = reference_for(citation, sentence, text, context.case_date or inferred_case_date, criminal=criminal)
            versions = mirror_versions(citation.law_name, citation.article) if mirror_versions else []
            for version in versions:
                version.setdefault("source", "MIRROR")
            if len(versions) < 2:
                if official_calls >= self.OFFICIAL_HISTORY_LIMIT:
                    unavailable.append({"citation": citation.raw_text, "reason": "문서당 공식 연혁 조회 상한 초과"})
                    continue
                official_calls += 1
                fetched = official_versions(self.registry.law, citation, reference.get("date"), today, cache)
                if fetched["status"] != "READY":
                    unavailable.append({"citation": citation.raw_text, "reason": fetched["reason"]})
                    continue
                versions = fetched["versions"]
            earliest_start = min((v.get("effective_from") for v in versions if v.get("effective_from")), default=None)
            is_not_yet_enacted = bool(reference.get("date") and earliest_start and earliest_start > reference.get("date"))
            if len(versions) < 2 and not is_not_yet_enacted:
                continue
            reviewed += 1
            finding = review_temporal_application(citation, versions, reference, criminal=criminal)
            if finding is not None:
                findings.append(finding)
        reason = ("시행 버전이 둘 이상인 조문이 없음" if not unavailable
                  else "법령 연혁을 확보하지 못함: " + "; ".join(f"{u['citation']}({u['reason']})" for u in unavailable[:3]))
        return {"reviewed": reviewed, "reason": reason, "findings": findings, "unavailable": unavailable}

    def _legal_reviews(self, result, citations, context, doc=None, *, progress=None):
        """Keep the incident-date review and every issue-date review distinct."""
        current = today_korea()

        # 법률행위 시기(행위시) 자동 특정:
        # 사용자가 기준일(case_date)을 수동 입력하지 않은 경우, 소장/서면 본문에서 특정된 행위일 후보(계약일, 처분일 등)를 자동 채택
        inferred_case_date = context.case_date
        inferred_label = None
        if not inferred_case_date and doc:
            candidates = result.engine_data.get("reference_date_candidates") or reference_date_candidates(doc.visible_text)
            usable = [c for c in candidates if c.get("candidate_for_reference")]
            # 계약·합의일(CONTRACT) 최우선, 그 다음 행위일(CONDUCT), 처분일(DISPOSITION), 불법행위일(TORT) 순서
            for pref in ("CONTRACT", "CONDUCT", "DISPOSITION", "TORT"):
                matched = next((c for c in usable if c.get("meaning") == pref), None)
                if matched:
                    inferred_case_date = matched["date"]
                    inferred_label = matched.get("label") or matched.get("meaning")
                    break
            if not inferred_case_date and usable:
                inferred_case_date = usable[0]["date"]
                inferred_label = usable[0].get("label") or usable[0].get("meaning")

        effective_reference = context.case_date or inferred_case_date
        scopes = [("incident", None, effective_reference, citations)]
        statutes = [c for c in citations if c.type == CitationType.STATUTE]
        scopes.extend(("issue", issue_id, when, statutes)
                      for issue_id, when in sorted(context.issue_dates.items()))
        grouped, verdicts, applicability = [], [], []
        by_id = {c.citation_id: c for c in citations}
        completed = 0
        total = sum(len(scope[3]) for scope in scopes)
        lookup = prepare_source_document(total,
            base_seconds=self.settings.source_lookup_budget_seconds,
            max_seconds=self.settings.source_lookup_max_document_seconds,
            recovery_seconds=self.settings.source_lookup_recovery_seconds)
        for scope, issue_id, when, review_citations in scopes:
            review_id = f"issue:{issue_id}" if issue_id is not None else "incident"
            legal = self.legal.verify_citations(
                review_citations, case_date=when, incident_date=effective_reference, current_date=current,
                progress=(lambda done, count: progress(completed + done, total)) if progress else None)
            completed += len(review_citations)
            label = {"review_id": review_id, "scope": scope, "issue_id": issue_id,
                     "reference_date": when, "incident_date": effective_reference,
                     "inferred_case_date": inferred_case_date if not context.case_date else None,
                     "inferred_label": inferred_label, "current_date": current}
            for verdict in legal.data.get("verdicts", []):
                verdict.update(label)
                if not context.case_date and inferred_case_date and when == inferred_case_date:
                    verdict["inferred_reference_applied"] = True
                citation = by_id.get(verdict["citation_id"])
                if citation and citation.type in (CitationType.CASE, CitationType.CONSTITUTIONAL):
                    review = case_applicability_review(
                        citation, verdict.get("official_record"),
                        source_record_ids=verdict.get("source_record_ids", []))
                    review.update(label)
                    applicability.append(review)
                    # 제4.2장. 존재 확인과 관련성은 별개다. 관련성 축이 채워진
                    # 경우에만 판정하고, 재지 않은 축을 약하다고 말하지 않는다.
                    weak = relevance_finding(
                        review.get("relevance") or {},
                        case_number=citation.case_number or "",
                        citation_id=citation.citation_id,
                        document_id=citation.document_id, page=citation.page)
                    if weak is not None:
                        result.findings.append(weak)
                verdicts.append(verdict)
            for finding in legal.findings:
                finding.confidence_features["legal_review"] = dict(label)
                if issue_id is not None:
                    finding.tags.extend(["ISSUE_DATE_REVIEW", f"ISSUE:{issue_id}"])
                    finding.detail = f"쟁점 {issue_id}, 검토 기준일 {when or '미입력'}. " + finding.detail
            result.findings.extend(legal.findings)
            result.source_records.extend(legal.source_records)
            # 검토 기준일 묶음(incident·issue)은 review_id에 있다. 확인 상태를 나타내는 scope는 덮어쓰지 않는다(TK-270).
            result.unverified_items.extend({**item, **label, "scope": item["scope"]} for item in legal.unverified_items)
            grouped.append({
                **label, "advisory_only": True,
                "citation_ids": [c.citation_id for c in review_citations],
                "finding_ids": [f.finding_id for f in legal.findings],
                "source_record_ids": [r.source_record_id for r in legal.source_records],
                "verdicts": legal.data.get("verdicts", []),
            })
            if scope == "incident":
                result.engine_data["legal"] = {k: v for k, v in legal.data.items() if k != "verdicts"}
        result.engine_data["legal"]["dated_review_count"] = len(grouped)
        # grouped의 판정은 legal_verdicts와 겹쳐 보이지만 중복이 아니다.
        # 같은 인용이라도 기준일이 다르면 적용 법령 버전이 달라진다(제4.2장).
        # 기준일별 스냅샷이므로 줄이지 않는다.
        result.engine_data["legal_reviews"] = grouped
        result.engine_data["legal_verdicts"] = verdicts
        result.engine_data["case_applicability_reviews"] = applicability
        if lookup:
            result.engine_data["source_lookup"] = {
                "spent_seconds": round(lookup.spent_seconds, 3),
                "budget_seconds": lookup.budget_seconds,
                "max_attempts": lookup.max_attempts,
                "recovery_used": lookup.recovery_used,
                "retry_exhausted_count": sum(bool(v.get("source_lookup", {}).get("retryable")) for v in verdicts),
            }
        if doc is not None:
            from collections import Counter as _Counter
            from packages.claim_engine.fact_triples import extract_fact_triples, verify_fact_triples
            _triples = extract_fact_triples(doc)
            _triple_findings = verify_fact_triples(doc, _triples, existing_findings=result.findings)
            result.engine_data["fact_triples"] = {
                "count": len(_triples),
                "asserted_self_count": sum(
                    1 for t in _triples if t.attribution == "SELF" and t.modality == "ASSERTED"
                ),
                "conflict_finding_count": len(_triple_findings),
                "stages": dict(sorted(_Counter(t.action_stage for t in _triples).items())),
                "triples": [t.to_dict() for t in _triples[:100]],
            }
            result.findings.extend(_triple_findings)
        else:
            result.engine_data.setdefault(
                "fact_triples",
                {"count": 0, "asserted_self_count": 0, "conflict_finding_count": 0, "stages": {}, "triples": []},
            )
        from .eval_contract import build_evaluation_dimensions
        result.engine_data["evaluation_dimensions"] = build_evaluation_dimensions(
            result, doc_sha256=getattr(doc, "sha256", "") if doc is not None else ""
        )

    @staticmethod
    def _provider_reason(text: str) -> str:
        """공급자 오류를 결과에 남기되 자격증명 조각이 섞이지 않게 한다.

        오류 본문에는 키 일부가 그대로 실려 오는 경우가 있다. 검증 결과는
        보고서로 내보내지므로 여기서 지운다.
        """
        import re as _re

        if not text:
            return "사유 미기재"
        cleaned = _re.sub(r"(sk-[A-Za-z0-9_\-]{8,}|AIza[A-Za-z0-9_\-]{8,}|[A-Za-z0-9_\-]{40,})",
                          "[REDACTED]", str(text))
        cleaned = _re.sub(r"\s+", " ", cleaned).strip()
        limit = 360 if ("INPUT_PRIVACY_BLOCKED" in cleaned or "입력 개인정보" in cleaned) else 160
        return cleaned[:limit]

    async def _sized_cascade(self, input_cap: int, budget_note: Dict[str, Any], **kwargs):
        """요청 크기가 공급자 입력 한도 안이면 부르고, 넘으면 None(공급자 '예산 승인 실패'로 남기지 않는다, TK-141)."""
        needed = _request_bytes(kwargs["question"], kwargs["evidence"])
        budget_note["estimated_bytes"] = needed
        if needed > input_cap:
            return None
        return await self.router.cascade(**kwargs)

    def _recheck_stage_quotes(
        self,
        outcome,
        *,
        grounding: Dict[str, Any],
        segments: List[str],
        official_doc_evidence: Dict[str, Any],
        input_cap: int,
        policy: ExternalAIPolicy,
        attested_tokens: Any = None,
        opinion_text: str = "",
        segments_meta: Sequence[Dict[str, Any]] = (),
    ) -> Dict[str, Any]:
        """빈 인용·표지 태그·미완결 조각·미발견 인용으로 근거가 부족한 모델 단계에 한해 유한(단계당 최대 1회) 인용 재확인을 수행한다."""
        if not hasattr(self.router, "run"):
            return {"attempted": False, "recovered": False, "stages": []}
        from packages.common.enums import LLMRole
        from packages.legal_engine.evidence_pack import validate_quotes_by_stage
        from packages.llm_router.cascade_source import build_cascade_request

        stage_roles = {
            "primary": LLMRole.PRIMARY_REASONER,
            "critic": LLMRole.INDEPENDENT_CRITIC,
            "grounder": LLMRole.WEB_GROUNDER,
        }
        # stages와 stage_checks는 used=True이고 verdict가 dict인 단계 순서를 공유한다.
        used_stages = [
            s for s in outcome.stages
            if s.get("used") and isinstance(s.get("verdict"), dict)
        ]

        # 각 역할의 성공 실행 공급자를 찾아 같은 공급자에게 재확인을 요청한다.
        role_providers: Dict[str, str] = {}
        for ex in outcome.executions:
            if getattr(ex, "ok", False) and getattr(ex, "provider", ""):
                role_providers[str(getattr(ex, "role", ""))] = str(ex.provider)

        assertive_statuses = {"VERIFIED", "SUPPORTED", "PARTIALLY_VERIFIED", "CONTRADICTED", "DISTORTED"}
        rechecked: List[Dict[str, Any]] = []
        any_recovered = False
        providers_map = getattr(self.router, "providers", None)
        for stage, sc in zip(used_stages, grounding.get("stage_checks", [])):
            if stage.get("name") not in stage_roles:
                continue
            verdict = stage["verdict"]
            status = str(verdict.get("status", "")).upper()
            if status not in assertive_statuses:
                continue
            if sc.get("all_valid"):
                continue
            if hasattr(self.router, "budget_exhausted") and self.router.budget_exhausted():
                rechecked.append({"stage": stage["name"], "attempted": False, "reason": "BUDGET_EXHAUSTED"})
                continue

            failure_codes = sorted({c["reason"] for c in sc.get("checks", []) if not c.get("valid")})
            if sc.get("empty_quotes"):
                failure_codes.append("NO_QUOTES_PROVIDED")
            recheck_question = (
                f"직전 응답의 evidence_quotes 검증이 다음 사유로 통과하지 못했습니다({', '.join(failure_codes) or 'UNGROUNDED_QUOTES'}). "
                "주장 대조 결과를 다시 확인하되, evidence_quotes에는 반드시 제공된 source_excerpt의 "
                "한 구간 본문 안에 있는 완결된 실제 판결 문장 전체(문장 시작부터 종결부호까지)만 글자 그대로 복사해 넣으십시오. "
                "문장 일부 조각·제목·번호 표지·'[구간 S...]' 표지·'…(공식 원문 일부 생략)…' 생략 표시는 절대 넣지 마십시오. "
                "직접 뒷받침·반박 문장을 찾을 수 없으면 status를 UNVERIFIED로, evidence_quotes를 []로 답하십시오."
            )
            if _request_bytes(recheck_question, official_doc_evidence) > input_cap:
                rechecked.append({"stage": stage["name"], "attempted": False, "reason": "INPUT_CAP_EXCEEDED"})
                continue

            stage_name = str(stage["name"])
            role = stage_roles[stage_name]
            target_provider = role_providers.get(str(role))
            exclude = (
                [p for p in providers_map if p != target_provider]
                if isinstance(providers_map, dict) and target_provider
                else []
            )
            req = build_cascade_request(
                stage_name,
                recheck_question,
                official_doc_evidence,
                primary_verdict={} if stage_name == "critic" else None,
            )
            if attested_tokens is not None:
                from packages.llm_router.router import bind_cascade_provenance

                req = bind_cascade_provenance(
                    req,
                    question=recheck_question,
                    evidence=official_doc_evidence,
                    attested=attested_tokens,
                )
            retry_res = asyncio.run(self.router.run(
                role,
                req,
                policy=policy,
                exclude=exclude,
                expected_task=recheck_question,
            ))
            outcome.executions.extend(getattr(retry_res, "executions", []) or [])
            stage["initial_verdict"] = dict(verdict)
            if getattr(retry_res, "used", False) and isinstance(getattr(retry_res, "parsed", None), dict):
                stage["verdict"] = retry_res.parsed
                stage_grounding = validate_quotes_by_stage(
                    [stage],
                    segments,
                    opinion_text=opinion_text,
                    segments_meta=segments_meta,
                )
                recovered = bool(stage_grounding["grounded"])
                if recovered:
                    any_recovered = True
                stage["quote_recheck"] = {"attempted": True, "recovered": recovered, "failure_codes": failure_codes}
                rechecked.append({"stage": stage_name, "attempted": True, "recovered": recovered,
                                  "failure_codes": failure_codes})
            else:
                stage["quote_recheck"] = {"attempted": True, "recovered": False, "failure_codes": failure_codes,
                                          "note": str(getattr(retry_res, "note", ""))}
                rechecked.append({"stage": stage_name, "attempted": True, "recovered": False,
                                  "failure_codes": failure_codes})
        return {"attempted": any(r.get("attempted") for r in rechecked), "recovered": any_recovered, "stages": rechecked}

    def _semantic_review(self, result, citations, context, pii, *, progress=None):
        """Source-grounded model advice never replaces deterministic findings."""
        by_id = {c.citation_id: c for c in citations}
        reviews = []
        verdicts = result.engine_data.get("legal_verdicts", [])
        for index, verdict in enumerate(verdicts):
            if progress:
                progress(index, len(verdicts))
            citation = by_id.get(verdict.get("citation_id"))
            official = verdict.get("official_record") or {}
            if not citation or not any(k in verdict.get("levels", {}) for k in ("level4", "level5")):
                continue
            reason = ""
            instruction_blocks, instruction_texts = injection_parts(result.findings)
            if result.quarantined and citation.block_id in instruction_blocks:
                reason = "문서 속 지시문과 같은 블록의 인용이므로 AI 검토를 수행하지 않음"
            elif context.profile == VerificationProfile.QUICK:
                reason = "빠른 검토에서는 의미·적용 검토를 수행하지 않음"
            elif not official.get("full_text"):
                reason = "공식 판결 전문이 없어 의미·적용 검토를 수행하지 않음"
            if reason:
                reviews.append({"citation_id": citation.citation_id, "status": "UNVERIFIED", "reason": reason,
                                "review_id": verdict.get("review_id"), "advisory_only": True})
                continue
            # 전문 앞부분을 자르지 않고, 전문 전체에서 인용 대응 구간·주장 관련 문장·판시사항을 먼저 고른다(TK-131).
            from packages.legal_engine.evidence_pack import (DEFAULT_BUDGET, build_evidence_pack,
                                                             quote_in_one_segment, render_sections,
                                                             validate_quotes_by_stage)
            # 격리 문서는 지시문 구간을 뺀 인용 주변 문장만 보낸다(v6 P3).
            document_text = strip_injections(citation.context[:8000], instruction_texts)
            # 공급자 입력 한도 안에 들도록 발췌 예산을 정한다(TK-141). 기본 한도에서는 기존 예산(24,000자) 그대로다.
            input_cap = _router_input_cap(self.router)
            pack_budget = min(DEFAULT_BUDGET, _excerpt_budget_chars(input_cap, document_text))
            pack = build_evidence_pack(
                str(official["full_text"]), quotes=[q for q in [citation.quoted_text] if q],
                claim=citation.context[:2000], structured=[str(official.get(k) or "") for k in ("holding", "summary")],
                budget=pack_budget)
            budget_note = {"input_cap": input_cap, "pack_budget_chars": pack_budget}
            if pack["coverage_status"] == "PARTIAL":
                # 인용 대응 구간과 필수 주변 문맥이 예산 안에 들어가지 않는다. 잘린 근거로 모델을 부르지 않는다.
                reviews.append({"citation_id": citation.citation_id, "status": "UNVERIFIED", "advisory_only": True,
                                "review_id": verdict.get("review_id"), "model_executed": False,
                                "source_truncated": True, "evidence_pack": _pack_summary(pack, None),
                                "input_budget": budget_note,
                                "reason": "인용 대응 구간과 필수 문맥이 전송 한도를 넘어 의미·적용 검토를 수행하지 않음"
                                          + ("" if pack_budget >= DEFAULT_BUDGET else
                                             f"(공급자 입력 한도 {input_cap}에 맞춘 발췌 예산 {pack_budget}자)")})
                continue
            projected = None
            attested_tokens = None
            if context.external_ai_policy != ExternalAIPolicy.ORIGINAL:
                # 전문 전체를 한 번 가리고 구간을 옮긴다. 뒤의 맥락 검토가 전문을 가려 다시 대조할 때와 결과가 같다.
                from packages.legal_engine.evidence_pack import project_masked, projected_token_spans
                from packages.pii_engine.pseudonym import PseudonymSequenceLimitError, PseudonymStore
                try:
                    official_mask = pii.mask_text(str(official["full_text"]))
                    opinion_text, projected = project_masked(str(official["full_text"]), official_mask, pack["segments"])
                    segments = [seg["text"] for seg in projected]
                    doc_mask = pii.mask_text(document_text)
                    document_text = doc_mask.masked_text
                except PseudonymSequenceLimitError:
                    reviews.append({"citation_id": citation.citation_id, "status": "UNVERIFIED", "advisory_only": True,
                                    "review_id": verdict.get("review_id"), "model_executed": False,
                                    "reason": "가명 생성 상한(종류별 999건)을 초과하여 의미·적용 검토를 수행하지 않음"})
                    continue
                if type(getattr(pii, "store", None)) is PseudonymStore:
                    attested_tokens = {
                        "official_excerpt_spans": projected_token_spans(
                            official_mask, projected, segments_meta=pack["segments"]
                        ),
                        "document_spans": doc_mask.token_spans,
                    }
            else:
                opinion_text = str(official["full_text"])
                segments = [seg["text"] for seg in pack["segments"]]
            excerpt_sections = [
                {
                    "segment_id": seg["segment_id"],
                    "opinion_kinds": seg["opinion_kinds"],
                    "original_start": seg["original_start"],
                    "original_end": seg["original_end"],
                }
                for seg in pack["segments"]
            ]
            opinion_sections = [{"segment_id": seg["segment_id"], "opinion_kinds": seg["opinion_kinds"]}
                                for seg in pack["segments"] if seg["opinion_kinds"] != ["MAJORITY"]]
            source_text = render_sections(pack["segments"], segments)
            pack_hash = hashlib.sha256(source_text.encode("utf-8")).hexdigest()
            official_doc_evidence = {
                "official": {
                    "case_number": official.get("case_number"),
                    "source_excerpt": source_text,
                    "excerpt_coverage": pack["coverage_status"],
                    "excerpt_sections": excerpt_sections,
                    "opinion_sections": opinion_sections,
                    "confirmed_metadata": {k: official.get(k) for k in (
                        "court", "decision_date", "decision_type", "case_name")},
                    "metadata_scope": "OFFICIAL_RECORD_NOT_FULL_TEXT_INFERENCE",
                },
                "document": document_text,
            }
            question = (
                "인용된 판결과 문서 주장을 대조하라. rationale에서 ① 띄어쓰기·어절 등 문구의 차이 "
                "② 핵심 법리와 취지·맥락(부정·예외·적용 조건 포함)의 동일 여부 "
                "③ 사실관계·적용 요건의 차이와 확인 한계를 구분하라. "
                "표현 차이만으로 곧바로 취지 왜곡이라 단정하는 대신, 부정·예외·적용 조건을 확인하라. "
                "source_excerpt는 excerpt_sections에 표시된 판결 원문 구간이며 각 구간 앞의 "
                "'[구간 S0 · ...]'와 '…(공식 원문 일부 생략)…'은 안내 표시일 뿐 원문이 아니다. "
                "evidence_quotes에는 반드시 한 구간 본문 안에 있는 실제 문장만 글자 그대로 인용하고, "
                "'[구간 S...]' 표지나 생략 표시를 인용문에 넣지 말라. "
                "opinion_sections에 적힌 반대의견·별개의견 구간의 문장은 판결의 판시가 아니므로 문서 주장을 "
                "지지하는 근거로 인용하지 말라."
            )
            # 보내기 직전 실제 요청 크기를 다시 잰다(가림으로 길어진 경우 등). 넘으면 부르지 않는다(TK-141).
            _cascade_extra = {"attested_tokens": attested_tokens} if attested_tokens is not None else {}
            outcome = asyncio.run(self._sized_cascade(
                input_cap, budget_note, question=question, evidence=official_doc_evidence,
                profile=context.profile, policy=context.external_ai_policy, **_cascade_extra))
            if outcome is None:
                reviews.append({"citation_id": citation.citation_id, "status": "UNVERIFIED", "advisory_only": True,
                                "review_id": verdict.get("review_id"), "model_executed": False,
                                "source_truncated": pack["coverage_status"] != "FULL",
                                "evidence_pack": _pack_summary(pack, projected) | {"sent_sha256": None},
                                "input_budget": budget_note,
                                "reason": f"공급자 입력 한도({input_cap})를 넘어 의미·적용 검토를 수행하지 않음"})
                continue
            grounding_segments_meta = (
                [
                    {
                        **meta,
                        "masked_start": projected[idx]["masked_start"],
                        "masked_end": projected[idx]["masked_end"],
                    }
                    for idx, meta in enumerate(pack["segments"])
                ]
                if projected is not None
                else pack["segments"]
            )
            grounding = validate_quotes_by_stage(
                outcome.stages, segments, opinion_text=opinion_text, segments_meta=grounding_segments_meta)
            recheck_meta = {"attempted": False, "recovered": False, "stages": []}
            if not grounding["grounded"] and not grounding["minority_opinion_only"]:
                recheck_meta = self._recheck_stage_quotes(
                    outcome,
                    grounding=grounding,
                    segments=segments,
                    official_doc_evidence=official_doc_evidence,
                    input_cap=input_cap,
                    policy=context.external_ai_policy,
                    attested_tokens=attested_tokens,
                    opinion_text=opinion_text,
                    segments_meta=grounding_segments_meta,
                )
                if recheck_meta["attempted"]:
                    grounding = validate_quotes_by_stage(
                        outcome.stages, segments, opinion_text=opinion_text, segments_meta=grounding_segments_meta)
            result.engine_data.setdefault("model_executions", []).extend(e.to_dict() for e in outcome.executions)
            model_verdicts = [s["verdict"] for s in outcome.stages if s.get("used") and s.get("verdict")]
            quotes = [q for v in model_verdicts for q in v.get("evidence_quotes", [])]
            grounded = grounding["grounded"]
            minority_only = grounding["minority_opinion_only"]
            ambiguous_opinion = bool(grounding.get("ambiguous_opinion_only"))
            # 모델이 한 번도 실행되지 않은 것과, 실행됐으나 근거 인용이 확인되지
            # 않은 것은 전혀 다르다. 둘을 같은 문구로 적으면 공급자 키·모델 ID가
            # 잘못되어 AI가 아무 일도 하지 않는 동안에도 "검토했으나 채택하지
            # 않았다"로 읽힌다. 실제로 세 공급자가 모두 실패하는 동안 그렇게
            # 기록되고 있었다.
            model_ran = any(s.get("used") for s in outcome.stages)
            if grounded:
                reason = outcome.rationale
            elif minority_only:
                reason = "AI가 근거로 든 원문이 반대의견·별개의견 구간에만 있어 판시 근거로 채택하지 않음"
            elif ambiguous_opinion:
                reason = "AI가 근거로 든 인용의 의견 귀속이 다수·소수의견 사이에 모호하거나 확인되지 않아 판시 근거로 채택하지 않음"
            elif model_ran:
                reason = "보낸 공식 원문 구간에 있는 근거 인용이 확인되지 않아 AI 의견을 채택하지 않음"
            else:
                reason = (f"AI 공급자를 사용하지 못해 의미·적용 검토를 수행하지 못함"
                          f"({self._provider_reason(outcome.rationale)})")
            from packages.legal_engine.semantic_consensus import semantic_consensus
            consensus = semantic_consensus(outcome.stages, grounded=grounded, executions=outcome.executions)
            sem_status = consensus["status"]
            if consensus["disagreement"] or consensus["incomplete_models"]:
                reason = "모델 의견 불일치 또는 일부 미완료로 전문가 검토 필요. " + reason

            additional_advice = []
            for stage in outcome.stages:
                advice = stage.get("advisory_verdict") or {}
                advice_quotes = advice.get("evidence_quotes") or []
                if (stage.get("name") == "escalation" and stage.get("used") and advice_quotes
                        and all(quote_in_one_segment(q, segments) for q in advice_quotes)):
                    additional_advice.append({"rationale": str(advice.get("rationale", ""))[:800],
                                              "evidence_quotes": advice_quotes, "advisory_only": True})
                    reason += " 추가 정밀 검토 의견(참고): " + str(advice.get("rationale", ""))[:800]

            applicability_status = (
                sem_status if sem_status in {"DISTINGUISHABLE", "CONTRADICTED"} else "REVIEW_NEEDED"
            )
            review = {
                "citation_id": citation.citation_id,
                "status": sem_status,
                "semantic_status": sem_status,
                "review_id": verdict.get("review_id"),
                "source_record_ids": verdict.get("source_record_ids", []),
                "advisory_only": True,
                "source_quotes_validated": grounded,
                "minority_opinion_evidence": minority_only,
                "model_executed": model_ran,
                "consensus": consensus,
                # TK-191: 문구 일치(quote_grounding) / 핵심 법리 합의(legal_principle_consensus) / 사건 적용(case_applicability)을 분리해 보존한다.
                "quote_grounding": {
                    "grounded": grounded,
                    "minority_opinion_only": minority_only,
                    "ambiguous_opinion_only": ambiguous_opinion,
                    "validated_quotes": grounding["validated_quotes"],
                    "rejected_quotes": grounding["rejected_quotes"],
                    "stage_checks": grounding["stage_checks"],
                    "section_map": excerpt_sections,
                    "recheck_attempted": recheck_meta["attempted"],
                    "recheck_recovered": recheck_meta["recovered"],
                    "recheck_stages": recheck_meta["stages"],
                },
                "legal_principle_consensus": {
                    "status": sem_status,
                    "raw_model_statuses": consensus["model_statuses"],
                    "disagreement": consensus["disagreement"],
                    "incomplete_models": consensus["incomplete_models"],
                    "advisory_only": True,
                },
                "case_applicability": {
                    "status": applicability_status,
                    "advisory_only": True,
                    "requires_human_check": True,
                    "applies_to_case": None,
                    "incomplete_models": consensus["incomplete_models"],
                    "disagreement": consensus["disagreement"],
                },
                # 절단 여부는 마스킹 전 원문 기준 발췌 범위로 정한다(마스킹으로 줄어든 길이를 절단으로 보지 않는다).
                "source_truncated": pack["coverage_status"] != "FULL",
                "evidence_pack": _pack_summary(pack, projected) | {"sent_sha256": pack_hash},
                "input_budget": budget_note,
                "reason": reason,
                "additional_advice": additional_advice,
                "stages": outcome.stages,
                "evidence_quotes": quotes if grounded else [],
            }
            reviews.append(review)
            verdict["semantic_status"] = sem_status
            if sem_status == "CONTRADICTED":
                verdict["levels"]["level4"] = "CONTRADICTED"
                verdict["status"] = "CONTRADICTED"
            else:
                for level in ("level4", "level5"):
                    verdict["levels"][level] = "ADVISORY_REVIEWED" if grounded else "UNVERIFIED"
            from packages.legal_engine.components import citation_components
            verdict["components"] = citation_components(str(citation.type), verdict["levels"])
        result.engine_data["semantic_reviews"] = reviews
        if progress:
            progress(len(verdicts), len(verdicts))

    # -- 프로젝트 단위 ----------------------------------------------------
    def _cross_check(self, result: VerificationRunResult, manifest: Optional[RunManifest] = None) -> List[Finding]:
        from dataclasses import fields
        from packages.common.finding_identity import project_finding_identity

        events_by_document: Dict[str, List[Any]] = {}
        claims = []
        claim_fields = {item.name for item in fields(Claim)}
        for document in result.documents:
            if document.quarantined:
                continue
            events = _events_from(document)
            if events:
                events_by_document[document.document_id] = events
            claims.extend(Claim(**{key: value for key, value in raw.items() if key in claim_fields})
                          for raw in document.claims)
        manifest = manifest or RunManifest()
        readable = [d.normalized for d in result.documents if not d.quarantined and d.normalized is not None]
        candidates: List[Finding] = []
        with manifest.stage("claim_contradiction", candidates, inputs=len(claims), unit="주장", optional=True):
            candidates.extend(claim_contradictions(claims, project_id=result.project_id))
        with manifest.stage("cross_document_events", candidates, unit="사건(날짜)",
                            inputs=sum(len(v) for v in events_by_document.values()), optional=True) as stage:
            if len(events_by_document) < 2:
                stage.skip_reason = "사건(날짜)을 추출한 문서가 2건 미만"
            candidates.extend(cross_document_contradictions(events_by_document))
        with manifest.stage("internal_citation", candidates, inputs=len(readable), unit="문서", optional=True):
            candidates.extend(self._internal_citation_check(result))
        with manifest.stage("cross_document_copies", candidates, inputs=len(readable), unit="문서", optional=True) as stage:
            if len(readable) < 2:
                stage.skip_reason = "읽을 수 있는 문서가 2건 미만"
            candidates.extend(cross_document_copies(readable))
        # 사건 단위 사실 저장소: 문서 간·문서 안 섹션 간 사실 불일치(추가지시 G5, v4 P1)
        with manifest.stage("fact_store", candidates, inputs=len(readable), unit="문서", optional=True) as stage:
            candidates.extend(cross_document_facts(readable))
        # 본문이 호증을 들며 적은 값 ↔ 그 호증 원문의 값(TK-280)
        with manifest.stage("exhibit_values", candidates, inputs=len(readable), unit="문서", optional=True):
            candidates.extend(exhibit_value_findings(readable))
        # 서면 간 엔티티 교차 일치성 검증 (v0.9.0 과제 3: XDOC)
        with manifest.stage("cross_document_entities", candidates, inputs=len(readable), unit="문서", optional=True) as stage:
            if len(readable) < 2:
                stage.skip_reason = "읽을 수 있는 문서가 2건 미만"
            candidates.extend(verify_cross_document_entities(readable))
        with manifest.stage("fact_triples", candidates, inputs=len(readable), unit="문서", optional=True) as stage:
            if len(readable) < 2:
                stage.skip_reason = "읽을 수 있는 문서가 2건 미만"
            else:
                from packages.claim_engine.fact_triples import extract_fact_triples, verify_project_fact_triples
                candidates.extend(verify_project_fact_triples([(d, extract_fact_triples(d)) for d in readable]))
        # 같은 지적은 하나만 남긴다. 무엇이 같은 지적인지는 common.finding_identity가 정한다.
        findings, seen = [], set()
        for finding in candidates:
            key = project_finding_identity(finding)
            if key not in seen:
                seen.add(key)
                findings.append(finding)
        return findings


    def _internal_citation_check(self, result: VerificationRunResult) -> List[Finding]:
        """제4.4장. 첨부문서의 조항 색인으로 다른 문서의 조항 참조를 대조한다.

        어느 문서가 참조이고 어느 문서가 원본인지 미리 알 수 없으므로,
        조항 색인이 잡히는 문서를 모두 원본 후보로 두고 교차 대조한다.
        참조한 문서 자신의 조항은 대조 대상에서 뺀다.
        """
        from packages.common.enums import CitationType as _CitationType
        from packages.legal_engine.citation_extractor import extract_from_text
        from packages.legal_engine.internal_citation import clause_source_eligible, source_pointers

        indices: Dict[str, Dict[str, Any]] = {}
        pointers: Dict[str, List[str]] = {}
        bodies: Dict[str, Tuple[str, List[Tuple[int, int]]]] = {}
        for document in result.documents:
            if document.quarantined or document.normalized is None:
                continue
            text = build_reading_text(document.normalized).text
            # 법령·행정규칙 인용 안의 "제N조"는 첨부문서가 아니라 그 법령의 조문이다.
            statute_spans = [c.span for c in extract_from_text(text)
                             if c.span and c.type in (_CitationType.STATUTE, _CitationType.ADMIN_RULE)]
            bodies[document.document_id] = (text, statute_spans)
            if not clause_source_eligible(document.normalized, role=getattr(document, "role", None)):
                continue
            index = build_clause_index(document.normalized)
            if len(index) >= 2:  # 조항이 하나뿐이면 색인으로 보지 않는다
                indices[document.document_id] = index
                pointers[document.document_id] = source_pointers(document.normalized, document.filename)

        findings: List[Finding] = []
        for document_id, (text, statute_spans) in bodies.items():
            for source_id, index in indices.items():
                if source_id == document_id or not text:
                    continue
                label = next((d.filename for d in result.documents
                              if d.document_id == source_id), "첨부문서")
                checks = [c for c in check_references(text, index, exclude_spans=statute_spans,
                                                      pointers=pointers[source_id])
                          if c.matches_concept is False]
                findings.extend(internal_citation_findings(
                    checks, source_label=label, document_id=document_id))
        return findings


def annotate_unavailable_sources(sources: List[Dict[str, Any]], documents: List[Any]) -> List[Dict[str, Any]]:
    """사용하지 못한 출처마다 이번 실행에서 영향을 받은 인용을 연결한다.

    학술자료가 없는 법령·판례 문서에서 KCI 키가 없다는 사실은 검증 결과에 영향이 없다.
    영향이 없는 출처는 'NOT_NEEDED'로 표시해 결과를 불필요하게 낮춰 보이지 않게 한다.
    """
    citations = [c for d in documents for c in (d.citations or [])]
    types = sorted({str(c.get("type")) for c in citations})
    out = []
    for source in sources:
        affected_types = affected_by_unavailable(str(source.get("name", "")), types)
        ids = [c.get("citation_id") for c in citations if str(c.get("type")) in (affected_types or [])]
        out.append({**source, "impact": "AFFECTS_VERIFICATION" if ids else "NOT_NEEDED",
                    "affected_citation_types": affected_types or [], "affected_citation_ids": ids,
                    "impact_note": (f"이번 실행의 인용 {len(ids)}건 검증에 영향" if ids else
                                    "이번 문서에 이 출처로 확인할 인용이 없어 검증 결과에 영향 없음")})
    return out


def parser_integrity_findings(doc) -> List[Finding]:
    """PDF 구조 손상(MALFORMED_PDF)과 파서 간 추출 불일치(PARSER_DISAGREEMENT)를 알린다(v4 P8).

    복구해 읽은 본문으로 검사는 계속하지만, 손상 사실과 어느 파서로 읽었는지를 보고서에 남긴다.
    """
    out: List[Finding] = []
    chain = " → ".join(doc.structure.get("parser_chain") or [doc.parser_name])
    problems = doc.structure.get("malformed") or []
    if problems:
        out.append(Finding.create(
            type=FindingType.PARSE_ERROR, status=VerificationStatus.SUSPICIOUS, severity=Severity.LOW,
            evidence_grade=EvidenceGrade.A,
            title=f"PDF 구조가 손상되어 복구 읽기로 처리했다(MALFORMED_PDF): {doc.filename}",
            detail=("손상 내용: " + "; ".join(problems) + f". 읽은 경로: {chain}. 복구해 읽은 본문으로 검사를 계속했으나, "
                    "손상된 부분의 글자가 빠졌을 수 있으므로 원본 파일을 확인해야 한다."),
            confidence=0.9, confidence_features={"deterministic_rule": True, "defect_code": "MALFORMED_PDF",
                                                 "rule_id": "PARSE.MALFORMED_PDF", "problems": problems,
                                                 "parser_chain": doc.structure.get("parser_chain")},
            document_id=doc.document_id, engine=ENGINE_NAME, rule_id="PARSE.MALFORMED_PDF",
            tags=["PARSER", "MALFORMED_PDF"]))
    for item in doc.structure.get("parser_disagreement") or []:
        out.append(Finding.create(
            type=FindingType.PARSE_ERROR, status=VerificationStatus.SUSPICIOUS, severity=Severity.LOW,
            evidence_grade=EvidenceGrade.B,
            title=f"{item['page']}쪽의 글자 추출 결과가 파서마다 다르다(PARSER_DISAGREEMENT)",
            detail=(f"pdfplumber {item['pdfplumber_chars']}자, pypdf {item['pypdf_chars']}자, 글자 구성 겹침 "
                    f"{item['overlap']:.0%}. 글자층 손상이나 조작일 수 있으므로 화면과 대조해야 한다."),
            confidence=0.6, confidence_features={"deterministic_rule": True, "defect_code": "PARSER_DISAGREEMENT",
                                                 "rule_id": "PARSE.PARSER_DISAGREEMENT", **item},
            document_id=doc.document_id, page=item["page"], engine=ENGINE_NAME,
            rule_id="PARSE.PARSER_DISAGREEMENT", tags=["PARSER"]))
    return out


def _events_from(document: DocumentResult) -> List[Any]:
    from dataclasses import fields
    from datetime import date as date_cls

    from packages.common.schemas import Event

    out: List[Event] = []
    for raw in document.events:
        value = None
        if raw.get("date"):
            try:
                y, m, d = (int(x) for x in raw["date"].split("-"))
                value = date_cls(y, m, d)
            except Exception:
                value = None
        preserved = {item.name for item in fields(Event)} - {"date"}
        out.append(Event(date=value, **{key: val for key, val in raw.items() if key in preserved}))
    return out
