"""참고자료 검색이 외부 임베딩을 부를 때도 프로젝트의 외부 AI 전송 정책과 마스킹을 지킨다."""
import asyncio
from dataclasses import replace

import pytest

from packages.common.config import get_settings
from packages.common.enums import ExternalAIPolicy, VerificationProfile
from packages.common.schemas import Block, NormalizedDocument, Page
from packages.pii_engine.engine import PIIEngine
from packages.pii_engine.pseudonym import PseudonymStore
from packages.rag_engine import relevance
from packages.rag_engine.library import ReferenceLibrary
from packages.rag_engine.review import review_document
from packages.verification_engine.pipeline import DocumentResult, ProjectContext

REFERENCE = ("시험자료 대표자 김시험(전화 010-9876-5432). 임대차 종료 후 임대인의 보증금 반환의무와 임차인의 목적물 인도의무는 "
             "동시이행관계에 있다. 임대인은 보증금에서 연체차임을 공제할 수 있다.")
DOCUMENTS = [
    "원고 홍길동(주민등록번호 800101-1234567, 전화 010-1234-5678)은 임대인에게 임대차보증금 반환을 청구한다. 임대차 종료 후 임대인은 "
    "보증금 반환의무를 지고 임차인의 목적물 인도의무와 동시이행관계에 있다.",
    "임대차 종료 후 임대인의 보증금 반환의무와 임차인의 목적물 인도의무는 동시이행관계에 있다. 원고 홍길동의 연락처는 010-1234-5678이고 "
    "주민등록번호는 800101-1234567이다.",
]


@pytest.fixture
def sent(monkeypatch):
    """외부로 나간 글. 실제 전송은 하지 않는다."""
    import httpx

    texts = []

    class Client:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def post(self, path, json=None, headers=None):
            texts.extend(json["input"])
            vectors = [{"index": i, "embedding": [1.0, 0.1 * i]} for i in range(len(json["input"]))]
            return type("Response", (), {"status_code": 200, "json": lambda self: {"data": vectors}})()

    monkeypatch.setattr(httpx, "Client", Client)
    monkeypatch.setenv("OPENAI_API_KEY", "dummy")
    monkeypatch.delenv("LV_RAG_RETRIEVAL_MODE", raising=False)
    return texts


def reference_library(tmp_path):
    library = ReferenceLibrary(replace(get_settings(), rag_drive_folder_id="folder_id_1234567890", storage_root=tmp_path,
                                       allow_network=True))
    library.directory.mkdir(parents=True, exist_ok=True)
    library.summary.update(status="READY", snapshot_hash="x", inventory=[])
    with library.connect() as db:
        db.execute("INSERT INTO chunks (file_id, revision, page, start, text, terms) VALUES (?,?,?,?,?,?)",
                   ("f1", "r1", 1, 0, REFERENCE, " ".join(relevance.tokens(REFERENCE))))
        db.commit()
    library.eligible = {"f1": {"file_id": "f1", "title": "임대차 보증금 해설.txt", "folder_path": "", "format": "txt",
                               "mime_type": "text/plain", "revision": "r1", "chunk_count": 1, "metadata_score": 10}}
    return library


def run(tmp_path, text, policy, profile=VerificationProfile.STANDARD):
    library = reference_library(tmp_path)

    class Router:
        settings = get_settings()

        def has_available_provider(self, **kwargs):
            return False

    document = NormalizedDocument("d1", "b.txt", "text/plain", "h", pages=[Page(1, blocks=[Block("b1", text, 1)])])
    result = DocumentResult("d1", "b.txt", normalized=document, claims=[])
    out = review_document(result, library, Router(), ProjectContext("p", external_ai_policy=policy, profile=profile),
                          PIIEngine(PseudonymStore("test-secret")))
    return asyncio.run(out) if asyncio.iscoroutine(out) else out


@pytest.mark.parametrize("text", DOCUMENTS)
def test_masked_policy_never_sends_identifiers(tmp_path, sent, text):
    review = run(tmp_path, text, ExternalAIPolicy.MASKED)
    assert review["sources"] and sent  # 자료를 찾았고 임베딩도 불렀다
    for value in ("800101-1234567", "010-1234-5678", "010-9876-5432", "홍길동", "김시험"):
        assert not any(value in t for t in sent), value


def test_long_document_is_masked_as_a_whole_before_it_is_cut(tmp_path, sent):
    """잘린 앞부분만 가리면 전송 경계에 걸친 값이 조각으로 나간다."""
    text = "임차인의 목적물 인도의무와 보증금 반환의무는 동시이행관계에 있다. "
    text = (text * 200)[:5993] + " 800101-1234567 원고 홍길동"
    run(tmp_path, text, ExternalAIPolicy.MASKED)
    assert len(sent[0]) == 6000 and "800101" not in sent[0]


@pytest.mark.parametrize("text", DOCUMENTS)
@pytest.mark.parametrize("policy,profile", [(ExternalAIPolicy.LOCAL_ONLY, VerificationProfile.STANDARD),
                                            (ExternalAIPolicy.MASKED, VerificationProfile.QUICK)])
def test_no_text_leaves_when_external_ai_is_off(tmp_path, sent, text, policy, profile):
    review = run(tmp_path, text, policy, profile)
    assert review["sources"] and sent == []
    assert "EXTERNAL_TEXT_NOT_ALLOWED" in review["selection"]["retrieval_telemetry"]["fallback_reasons"]


@pytest.mark.parametrize("text", DOCUMENTS)
def test_original_policy_and_selected_sources_are_unchanged(tmp_path, sent, text):
    original = run(tmp_path / "a", text, ExternalAIPolicy.ORIGINAL)
    assert text[:200] in sent[0]
    local = run(tmp_path / "b", text, ExternalAIPolicy.LOCAL_ONLY)
    assert [s["file_id"] for s in original["sources"]] == [s["file_id"] for s in local["sources"]] == ["f1"]


def test_library_used_without_a_policy_sends_nothing(tmp_path, sent):
    assert reference_library(tmp_path).select(DOCUMENTS[0])["sources"] and sent == []
