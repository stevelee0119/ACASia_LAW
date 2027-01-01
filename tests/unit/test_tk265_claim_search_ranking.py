"""TK-265: 주장별 검색(search_claim)은 드문 핵심어를 담은 자료를 흔한 낱말만 겹치는 자료보다 앞에 둔다.

모든 자료·사건번호·법령명은 합성 값이다.
"""
from __future__ import annotations

import hashlib
from dataclasses import replace

import pytest

from packages.common.config import get_settings
from packages.rag_engine.library import ReferenceLibrary

ROOT = "synthetic_folder_tk265"


class _Drive:
    def __init__(self, bodies: dict[str, str]):
        self.bodies = bodies

    def _meta(self, fid):
        data = self.bodies[fid].encode()
        return {"id": fid, "name": f"{fid}.txt", "mimeType": "text/plain", "version": "1",
                "createdTime": "2026-07-01T00:00:00Z", "modifiedTime": "2026-10-15T00:00:00Z",
                "parents": [ROOT], "trashed": False, "size": str(len(data)),
                "capabilities": {"canDownload": True}, "md5Checksum": hashlib.md5(data).hexdigest(),
                "folder_path": "보관"}

    def __call__(self, **kwargs):
        return self

    def remaining(self):
        return 120

    def inventory(self, *args, **kwargs):
        return [self._meta(fid) for fid in self.bodies]

    def metadata(self, file_id):
        meta = self._meta(file_id)
        meta.pop("folder_path")
        return meta

    def search_fulltext(self, *args, **kwargs):
        return []

    def download(self, item, **kwargs):
        return self.bodies[item["id"]].encode(), f"{item['id']}.txt", "text/plain"

    def close(self):
        pass


def _library(tmp_path, bodies, **settings):
    lib = ReferenceLibrary(
        replace(get_settings(), storage_root=tmp_path / "cache", rag_drive_folder_id=ROOT, allow_network=True, **settings),
        client_factory=_Drive(bodies),
        extractor=lambda d, *_, **kw: {"sha256": hashlib.sha256(d).hexdigest(), "pages": 1, "read_pages": 1,
                                       "extracted_text_pages": 1, "completed_pages": 1, "partial": False,
                                       "chunks": [{"page": 1, "start": 0, "text": d.decode()}]})
    lib.sync(collect_all=True)
    return lib


# 어느 사건 서면에나 나오는 말(회사·직원·신청·경우·방법)로만 질문과 겹치는 자료들.
_COMMON = {
    f"common_{i:02d}": (
        f"회사 직원이 신청하는 경우 회사는 신청 방법과 받을 수 있는 서류를 직원에게 알려야 한다. "
        f"{topic}에 관한 신청을 받은 회사는 그 경우 직원의 신청 내용을 확인한다.")
    for i, topic in enumerate([
        "명함 제작", "주차권 발급", "사내 식당 이용", "동호회 등록", "사무용품 교체", "출장비 정산",
        "교육 과정 수강", "회의실 예약", "경조사 화환", "통근 버스 탑승", "도서 구입", "좌석 이동"])
}
_TARGET = ("육아휴직 급여는 휴직을 시작한 날 이후 한 달이 지난 때부터 고용센터에 청구한다. "
           "휴직 기간 중 지급액은 통상임금을 기준으로 정하고, 상한액과 하한액을 둔다. "
           "청구 기한은 휴직이 끝난 날부터 열두 달이며 그 뒤에는 권리가 소멸한다.")
_QUESTION = "회사 직원이 육아휴직 급여를 신청하는 경우 받을 수 있는 방법을 직원이 회사에 물었다."


@pytest.mark.parametrize("hybrid", [True, False])
def test_rare_subject_terms_outrank_common_word_overlap(tmp_path, hybrid):
    lib = _library(tmp_path, {**_COMMON, "target": _TARGET}, rag_hybrid_semantic=hybrid)
    hits = lib.search_claim(_QUESTION, limit=5)
    assert hits and hits[0]["file_id"] == "target", [h["file_id"] for h in hits]


def test_two_common_words_do_not_attach_unrelated_reference(tmp_path):
    """자료함 어디에나 나오는 낱말 두세 개가 같다는 이유만으로 무관 자료를 붙이지 않는다."""
    lib = _library(tmp_path, {
        **_COMMON, "related": "보험계약자가 고지의무를 위반하면 보험자는 보험계약을 해지할 수 있다."})
    hits = lib.search_claim("회사 직원이 신청서를 쓴 경우 보험계약자의 고지의무 위반을 이유로 보험계약을 해지할 수 있는지 다툰다.")
    assert [h["file_id"] for h in hits] == ["related"]


def test_exact_identifier_stays_ahead_of_better_word_match(tmp_path):
    lib = _library(tmp_path, {
        "exact": "대법원 2099다88123 판결은 장래 채권의 양도성을 인정한 사례로 소개된다.",
        "wordy": ("영업양도에서 상호를 계속 쓰는 양수인은 양도인의 영업상 채무를 변제할 책임을 진다. "
                  "상호를 계속 쓰는 영업양수인의 책임은 등기로 배제할 수 있다."),
    })
    hits = lib.search_claim("상호를 계속 쓰는 영업양수인은 영업상 채무를 변제할 책임을 진다(대법원 2099다88123 판결).")
    assert [h["file_id"] for h in hits] == ["exact", "wordy"]
    assert hits[0]["relevance"] > hits[1]["relevance"]
