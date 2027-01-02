"""설정 로딩. 제21.2장에 따라 API Key는 코드/DB 평문에 두지 않고 환경변수·Secret에서 읽는다."""
from __future__ import annotations

import json
import hashlib
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Optional

REPO_ROOT = Path(__file__).resolve().parents[2]
CONFIG_DIR = REPO_ROOT / "config"
def data_dir() -> Path:
    """LV_DATA_DIR을 매번 읽는다. 설정 초기화 후 변경이 반영되어야 한다."""
    return Path(os.getenv("LV_DATA_DIR") or (REPO_ROOT / "data"))


DATA_DIR = data_dir()


FALSE_VALUES = {"0", "false", "no", "off", ""}
RAG_PROVIDERS = {"anthropic", "openai", "gemini"}
RAG_EFFORTS = {"low", "medium", "high", "xhigh", "max"}
RAG_UNLIMITED_OUTPUT_TOKENS = 128000  # Claude Sonnet 5.5·Haiku 5.5·Opus 5.5 최대 출력(Anthropic 모델 표)
RAG_ANTHROPIC_THINKING = {"adaptive", "between_tools", "disabled"}


def _choice(name: str, allowed: set) -> str:
    """허용 값 중 하나만 받는다. 미설정·오타는 빈 값(=적용하지 않음, 지금 동작 유지)."""
    raw = (os.getenv(name) or "").strip().lower()
    return raw if raw in allowed else ""


def _flag(name: str, default: bool) -> bool:
    """환경변수를 불리언으로 읽는다. 미설정이면 default를 쓴다."""
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() not in FALSE_VALUES


# PaaS는 보통 DATABASE_URL·REDIS_URL이라는 이름으로 접속정보를 주입한다.
# 또 PostgreSQL URL을 postgres:// 형식으로 주는데 SQLAlchemy는 이를 인식하지 못하고,
# postgresql:// 은 기본 드라이버로 psycopg2를 찾는다(본 프로젝트는 psycopg3를 쓴다).
# 배포처마다 손으로 고치지 않아도 되도록 여기서 정규화한다.
# ── 규칙 기능 스위치 ──────────────────────────────────────────────────────────────────────────────
# 규칙을 켜고 끄는 환경 값은 여기에서만 읽는다. Settings 칸과 달리 부를 때마다 환경 값을 읽는다
# (실행 중에 값을 바꿔 가며 쓰는 시험·점검이 있어, 처음 읽은 값을 붙들어 두면 행동이 달라진다).
RULE_SWITCHES: Dict[str, str] = {
    # 이름: 환경 변수. 값이 "1"일 때만 켜진다(기본 끔).
    "cause_of_action_review": "LV_ENABLE_CAUSE_OF_ACTION_REVIEW",      # 청구원인 요건사실 점검(LV-06)
    "perception_structure_l1": "LV_ENABLE_PERCEPTION_STRUCTURE_L1",    # 앞 문장 다른 장소 + 다음 문장 직접 지각(TK-151)
}


def rule_switch(name: str) -> bool:
    """이름 붙은 규칙 스위치가 켜져 있는가. 모르는 이름은 오류다(오타로 조용히 꺼지지 않게)."""
    return os.environ.get(RULE_SWITCHES[name], "0") == "1"


def clause_normalizer_mode() -> str:
    """단정·부정 판별을 절 정규화기에 맡기는 방식: default · canary · shadow · off."""
    return (os.getenv("LV_CLAUSE_NORMALIZER_MODE") or "default").strip().lower()


def normalize_database_url(url: str) -> str:
    if not url:
        return url
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://") :]
    if url.startswith("postgresql://"):
        url = "postgresql+psycopg://" + url[len("postgresql://") :]
    return url


def resolve_database_url() -> str:
    raw = os.getenv("LV_DATABASE_URL") or os.getenv("DATABASE_URL") or ""
    if raw:
        return normalize_database_url(raw)
    return f"sqlite:///{data_dir()}/legal_verifier.db"


def resolve_broker_url() -> str:
    """LV_CELERY_BROKER가 없으면 PaaS가 주는 REDIS_URL을 쓴다."""
    return os.getenv("LV_CELERY_BROKER") or os.getenv("REDIS_URL") or ""


def _load_json(path: Path) -> Dict[str, Any]:
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return {}


def _model_overrides() -> Dict[str, str]:
    purposes = ("openai", "anthropic", "gemini", "local", "anthropic_review", "openai_review",
                "openai_extraction", "anthropic_escalation")
    return {purpose: os.environ[f"LV_{purpose.upper()}_MODEL"] for purpose in purposes
            if os.getenv(f"LV_{purpose.upper()}_MODEL")}


def _provider_model_defaults() -> Dict[str, str]:
    return {name: config.get("model", "") for name, config in _load_json(CONFIG_DIR / "providers.json").items()}


@dataclass
class ProviderConfig:
    name: str
    enabled: bool = False
    api_key_env: str = ""
    model: str = ""
    base_url: str = ""
    kind: str = "cloud"  # cloud | local

    @property
    def api_key(self) -> Optional[str]:
        return os.getenv(self.api_key_env) if self.api_key_env else None

    @property
    def has_key(self) -> bool:
        if self.kind == "local":
            return True
        return bool(self.api_key)


@dataclass
class Settings:
    app_name: str = "ACASia_LAW"
    version: str = "0.37.0"  # 버전 0.37.0 (평가 측 판정서 및 VERSION_POLICY 기준)
    database_url: str = field(default_factory=resolve_database_url)
    storage_root: Path = field(
        default_factory=lambda: Path(os.getenv("LV_STORAGE_ROOT") or str(data_dir() / "storage"))
    )
    max_upload_mb: int = field(default_factory=lambda: int(os.getenv("LV_MAX_UPLOAD_MB", "80")))
    default_external_ai_policy: str = field(default_factory=lambda: os.getenv("LV_DEFAULT_AI_POLICY", "LOCAL_ONLY"))
    default_profile: str = field(default_factory=lambda: os.getenv("LV_DEFAULT_PROFILE", "STANDARD"))
    pseudonym_secret: str = field(
        default_factory=lambda: os.getenv("LV_PSEUDONYM_SECRET", "dev-only-not-for-production")
    )
    allow_network: bool = field(default_factory=lambda: _flag("LV_ALLOW_NETWORK", True))
    http_timeout: float = field(default_factory=lambda: float(os.getenv("LV_HTTP_TIMEOUT", "12")))
    rag_drive_folder_id: str = field(default_factory=lambda: os.getenv("LV_RAG_DRIVE_FOLDER_ID", "").strip())
    rag_sync_seconds: int = field(default_factory=lambda: max(1, min(600, int(os.getenv("LV_RAG_SYNC_SECONDS", "120")))))
    rag_max_files: int = field(default_factory=lambda: max(1, min(5000, int(os.getenv("LV_RAG_MAX_FILES", "1000")))))
    rag_inventory_max_files: int = field(default_factory=lambda: max(1, min(100000, int(os.getenv("LV_RAG_INVENTORY_MAX_FILES", "20000")))))
    rag_metadata_first: bool = field(default_factory=lambda: os.getenv("LV_RAG_METADATA_FIRST", "1") == "1")
    rag_decoupled_collection: bool = field(default_factory=lambda: _flag("LV_RAG_DECOUPLED_COLLECTION", True))
    rag_claim_multisearch: bool = field(default_factory=lambda: _flag("LV_RAG_CLAIM_MULTISEARCH", True))
    rag_hybrid_semantic: bool = field(default_factory=lambda: _flag("LV_RAG_HYBRID_SEMANTIC", True))
    rag_download_mb: int = field(default_factory=lambda: max(1, min(512, int(os.getenv("LV_RAG_DOWNLOAD_MB", "128")))))
    # --- RAG 주장 단위 대조 예산형 상한 (TK-63, 한국어 주석) ---
    rag_claim_max_per_document: int = field(
        default_factory=lambda: max(1, min(100, int(os.getenv("LV_RAG_CLAIM_MAX_PER_DOCUMENT", "30"))))
    )
    rag_claim_budget_seconds: float = field(
        default_factory=lambda: max(1.0, float(os.getenv("LV_RAG_CLAIM_BUDGET_SECONDS", "240")))
    )
    rag_claim_budget_usd: float = field(
        default_factory=lambda: max(0.0, float(os.getenv("LV_RAG_CLAIM_BUDGET_USD", "1.00")))
    )
    source_lookup_budget_seconds: float = field(
        default_factory=lambda: float(os.getenv("LV_SOURCE_LOOKUP_BUDGET_SECONDS", "120")))
    source_lookup_max_document_seconds: float = field(
        default_factory=lambda: float(os.getenv("LV_SOURCE_LOOKUP_MAX_DOCUMENT_SECONDS", "900")))
    source_lookup_recovery_seconds: float = field(
        default_factory=lambda: float(os.getenv("LV_SOURCE_LOOKUP_RECOVERY_SECONDS", "120")))
    source_lookup_attempts: int = field(
        default_factory=lambda: int(os.getenv("LV_SOURCE_LOOKUP_ATTEMPTS", "3")))
    law_go_kr_oc: Optional[str] = field(default_factory=lambda: os.getenv("LV_LAW_GO_KR_OC"))
    kci_key: Optional[str] = field(default_factory=lambda: os.getenv("LV_KCI_KEY"))
    semantic_scholar_key: Optional[str] = field(default_factory=lambda: os.getenv("LV_SEMANTIC_SCHOLAR_KEY"))
    crossref_mailto: Optional[str] = field(default_factory=lambda: os.getenv("LV_CROSSREF_MAILTO"))
    monthly_budget_usd: float = field(default_factory=lambda: float(os.getenv("LV_MONTHLY_BUDGET_USD", "0")))
    # --- OCR (제3.2장 교체 가능한 OCR Adapter) ---
    ocr_lang: str = field(default_factory=lambda: os.getenv("LV_OCR_LANG", "kor+eng"))
    ocr_psm: int = field(default_factory=lambda: int(os.getenv("LV_OCR_PSM", "6")))
    ocr_dpi: int = field(default_factory=lambda: int(os.getenv("LV_OCR_DPI", "200")))
    ocr_min_confidence: float = field(default_factory=lambda: float(os.getenv("LV_OCR_MIN_CONFIDENCE", "0.55")))
    ocr_max_pages: int = field(default_factory=lambda: int(os.getenv("LV_OCR_MAX_PAGES", "20")))
    # 쪽별 OCR 품질(추가지시 G2): 평균 신뢰도와 한글 비율이 이 값에 못 미치면 OCR_LOW_QUALITY
    ocr_quality_min_confidence: float = field(
        default_factory=lambda: float(os.getenv("LV_OCR_QUALITY_MIN_CONFIDENCE", "0.70")))
    ocr_min_hangul_ratio: float = field(default_factory=lambda: float(os.getenv("LV_OCR_MIN_HANGUL_RATIO", "0.5")))
    ocr_timeout_seconds: float = field(default_factory=lambda: float(os.getenv("LV_OCR_TIMEOUT_SECONDS", "30")))
    independent_ocr_pages: int = field(default_factory=lambda: int(os.getenv("LV_INDEPENDENT_OCR_PAGES", "3")))
    independent_ocr_mode: str = field(default_factory=lambda: os.getenv("LV_INDEPENDENT_OCR", "auto"))
    """auto: 위험 신호가 있는 문서에만 수행 / always / off (제7.3장 독립 OCR)."""
    # --- Worker (제3.1장) ---
    celery_broker: str = field(default_factory=resolve_broker_url)
    celery_backend: str = field(
        default_factory=lambda: os.getenv("LV_CELERY_BACKEND") or resolve_broker_url()
    )
    worker_mode: str = field(default_factory=lambda: os.getenv("LV_WORKER_MODE", "auto"))
    # all=사용 가능한 전체 공급자(0.13.0 기본), off=1차 판단만 사용.
    # 효율 라우팅 ON + auto에서 법리 독립 검토·작성 정황 표본 검토를 적용한다.
    # 공급자 수만큼 호출 비용이 늘어나므로 예산 설정과 함께 본다.
    llm_cross_check: str = field(
        default_factory=lambda: (os.getenv("LV_LLM_CROSS_CHECK") or "all").strip().lower())
    llm_efficient_routing: bool = field(default_factory=lambda: _flag("LV_LLM_EFFICIENT_ROUTING", False))
    # Stateless claim prompts change each time; automatic cache writes can add 25%
    # without hits. Run-local exact reuse requires efficient routing; API caching is opt-in.
    llm_prompt_caching: bool = field(default_factory=lambda: _flag("LV_LLM_PROMPT_CACHING", False))
    # TK-258: RAG 대조(drive/claim) 단계에만 적용하는 모델 비교 설정. 모두 미설정이면 지금 동작과 같다.
    # rag_provider: 먼저 시도할 공급자(실패하면 기존 순서로 넘어간다). rag_model: 그 공급자의 모델.
    rag_provider: str = field(default_factory=lambda: _choice("LV_RAG_PROVIDER", RAG_PROVIDERS))
    rag_model: str = field(default_factory=lambda: (os.getenv("LV_RAG_MODEL") or "").strip())
    # 사고 수준: Anthropic output_config.effort, OpenAI reasoning_effort, Gemini thinkingLevel로 옮긴다.
    rag_effort: str = field(default_factory=lambda: _choice("LV_RAG_EFFORT", RAG_EFFORTS))
    # Anthropic thinking 형식(adaptive|between_tools|disabled). 빈 값이면 보내지 않는다.
    rag_anthropic_thinking: str = field(
        default_factory=lambda: _choice("LV_RAG_ANTHROPIC_THINKING", RAG_ANTHROPIC_THINKING))
    # 한국어 법률 검토 지시문을 공급자와 관계없이 적용한다(공급자 간 같은 지시문으로 비교).
    rag_uniform_profile: bool = field(default_factory=lambda: _flag("LV_RAG_UNIFORM_PROFILE", False))
    # 출력 상한(사고 토큰 포함). 기본 4000은 지금 값. LV_LLM_MAX_OUTPUT_TOKENS보다 크면 예산 단계에서 막히므로 함께 올린다.
    rag_max_tokens: int = field(default_factory=lambda: max(1000, min(64000,
        int(os.getenv("LV_RAG_MAX_TOKENS", "4000")))))
    # 1이면 출력 한도를 두지 않는다(2026-12-12 사용자 지시: 측정 중 출력 한도 미적용). OpenAI·Gemini는 한도 값을 보내지 않아
    # 모델 최대치가 적용되고, max_tokens가 필수인 Anthropic은 모델 최대 출력(RAG_UNLIMITED_OUTPUT_TOKENS)을 보낸다.
    # 예산 예약도 이 값으로 하므로 LV_LLM_MAX_OUTPUT_TOKENS를 같은 값 이상으로 올린다.
    rag_unlimited_output: bool = field(default_factory=lambda: _flag("LV_RAG_UNLIMITED_OUTPUT", False))
    # 호출 한 건의 응답 대기 상한(초). 0이면 지금처럼 LV_HTTP_TIMEOUT×3.
    rag_llm_timeout_seconds: float = field(default_factory=lambda: max(0.0, min(1800.0,
        float(os.getenv("LV_RAG_LLM_TIMEOUT_SECONDS", "0")))))
    llm_review_sample_percent: int = field(default_factory=lambda: max(0, min(100,
        int(os.getenv("LV_LLM_REVIEW_SAMPLE_PERCENT", "10")))))
    llm_routing: Dict[str, Any] = field(default_factory=dict)
    llm_model_overrides: Dict[str, str] = field(default_factory=_model_overrides)
    llm_default_models: Dict[str, str] = field(default_factory=_provider_model_defaults)
    authorship_max_chars: int = field(default_factory=lambda: max(6000, min(48000,
        int(os.getenv("LV_AUTHORSHIP_MAX_CHARS", "24000")))))
    rule_version: str = "2026.09.30.1"
    prompt_version: str = "v0.2"
    korean_law_review_profile: bool = field(
        default_factory=lambda: os.getenv("LV_KOREAN_LAW_REVIEW_PROFILE", "0").strip() == "1"
    )
    seal_meta_message_content: bool = field(default_factory=lambda: _flag("LV_SEAL_META", True))
    allow_sealed_reveal: bool = field(default_factory=lambda: _flag("LV_ALLOW_SEALED_REVEAL", True))
    candidate_promotion_enabled: bool = field(
        default_factory=lambda: _flag("LV_CANDIDATE_PROMOTION_ENABLED", False)
    )
    """TK-09 모델 의견 후보 승격 기능 활성화 여부 (사용자 승인 전 기본 꺼짐: False)."""
    # TK-70: Drive 참고자료 '모순' 의견의 조건부 승격 (D4 개정, 사용자 결정: 기본 켬)
    rag_contradiction_promotion_enabled: bool = field(
        default_factory=lambda: _flag("LV_RAG_CONTRADICTION_PROMOTION", True)
    )
    """TK-70 Drive 참고자료 '모순' 의견의 조건부 LOW/C등급 Finding 승격 여부 (기본 켬: True)."""
    evidence_graph_mode: str = field(
        default_factory=lambda: (os.getenv("LV_EVIDENCE_GRAPH_MODE", "default") or "default").strip().lower()
    )
    legal_nli_mode: str = field(
        default_factory=lambda: (os.getenv("LV_LEGAL_NLI_MODE", "shadow") or "shadow").strip().lower()
    )
    # 과장·단정 표현의 모델 합의 판정(TK-281). 유료 모델을 문서마다 더 부르므로 기본은 끈다: off · shadow(기록만) · on
    overclaim_review_mode: str = field(
        default_factory=lambda: (os.getenv("LV_OVERCLAIM_REVIEW_MODE", "off") or "off").strip().lower()
    )
    use_clause_normalizer: str = field(
        default_factory=lambda: (os.getenv("LV_USE_CLAUSE_NORMALIZER", "default") or "default").strip().lower()
    )
    providers: Dict[str, ProviderConfig] = field(default_factory=dict)
    pricing: Dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        # 켬/끔 결과를 동일 verification_key로 재사용하지 않는다. 프로그램 버전은 유지한다.
        if self.korean_law_review_profile and not self.prompt_version.endswith("+kr2"):
            self.prompt_version = self.prompt_version.removesuffix("+kr1") + "+kr2"
        data_dir().mkdir(parents=True, exist_ok=True)
        self.storage_root.mkdir(parents=True, exist_ok=True)
        if not self.providers:
            self.providers = _default_providers()
        if not self.pricing:
            self.pricing = _load_json(CONFIG_DIR / "pricing.json")
        if not self.llm_routing:
            self.llm_routing = _load_json(CONFIG_DIR / "llm_routing.json")
            for purpose, model in list(self.llm_routing.items()):
                self.llm_routing[purpose] = self.llm_model_overrides.get(purpose) or model

    def rag_output_tokens(self) -> int:
        """RAG 대조 요청의 max_tokens(출력 한도 미적용이면 모델 최대 출력)."""
        return RAG_UNLIMITED_OUTPUT_TOKENS if self.rag_unlimited_output else self.rag_max_tokens

    def model_config_version(self) -> str:
        active = sorted(p.name + ":" + p.model for p in self.providers.values() if p.enabled and p.has_key)
        identity = json.dumps({"routing": self.llm_routing, "efficient": self.llm_efficient_routing,
            "overrides": self.llm_model_overrides, "model_defaults": self.llm_default_models,
            "cross_check": self.llm_cross_check, "sample": self.llm_review_sample_percent,
            "cache": self.llm_prompt_caching, "rag": [self.rag_provider, self.rag_model, self.rag_effort,
                self.rag_anthropic_thinking, self.rag_uniform_profile, self.rag_max_tokens,
                self.rag_llm_timeout_seconds, self.rag_unlimited_output]}, sort_keys=True)
        return ("|".join(active) or "none") + "|routing:" + hashlib.sha256(identity.encode()).hexdigest()[:12]


def _default_providers() -> Dict[str, ProviderConfig]:
    """providers.json을 읽고 LV_<PROVIDER>_MODEL 환경변수로 모델을 덮어쓴다.

    모델 ID는 공급자 사정으로 바뀌므로 배포본 수정 없이 교체할 수 있어야 한다.
    """
    raw = _load_json(CONFIG_DIR / "providers.json")
    out: Dict[str, ProviderConfig] = {}
    for name, cfg in raw.items():
        config = ProviderConfig(name=name, **cfg)
        override = os.getenv(f"LV_{name.upper()}_MODEL")
        if override:
            config.model = override
        out[name] = config
    return out


_settings: Optional[Settings] = None


def get_settings() -> Settings:
    global _settings
    if _settings is None:
        _settings = Settings()
    return _settings


def reset_settings() -> None:  # 테스트용
    global _settings
    _settings = None
