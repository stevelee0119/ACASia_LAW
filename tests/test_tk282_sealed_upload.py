# -*- coding: utf-8 -*-
"""새 봉인 세트를 저장소에 올려 온라인 채점으로 재는 경로 (TK-282, 2027-01-02 사용자 결정).

사용자가 `sealed_upload/<세트 이름>/`에 올린 세트를 채점 도구가 찾고, 아직 올라오지 않은 세트는 실패가 아니라
건너뛴다. 측정이 끝나면 평가 측이 `tests/fixtures/retired_sealed/`로 옮겨 은퇴 세트로 등록한다.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from scripts import score_official_db as official

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github/workflows/online-score.yml"


def _make(folder: Path) -> Path:
    folder.mkdir(parents=True)
    (folder / "ground_truth.json").write_text("{}", encoding="utf-8")
    return folder


def test_uploaded_set_is_found(monkeypatch, tmp_path):
    monkeypatch.setattr(official, "UPLOADS", tmp_path)
    made = _make(tmp_path / "sealed_29990101")
    assert official.set_path("sealed_29990101") == made


def test_fixed_and_retired_sets_keep_their_folders(monkeypatch, tmp_path):
    monkeypatch.setattr(official, "UPLOADS", tmp_path)
    for name in ("dev", "holdout", "sealed_20261025"):
        _make(tmp_path / name)
    assert official.set_path("dev") == official.FIXTURES / "legal_verifier_testset"
    assert official.set_path("holdout") == official.FIXTURES / "holdout"
    assert official.set_path("sealed_20261025") == official.FIXTURES / "retired_sealed" / "sealed_20261025"


def test_missing_set_still_points_at_the_retired_folder(monkeypatch, tmp_path):
    monkeypatch.setattr(official, "UPLOADS", tmp_path)
    assert official.set_path("sealed_29990101") == official.FIXTURES / "retired_sealed" / "sealed_29990101"


@pytest.mark.parametrize("name", ["../outside", "a/b", "Sealed", "sealed 1", ""])
def test_upload_lookup_takes_plain_set_names_only(monkeypatch, tmp_path, name):
    monkeypatch.setattr(official, "UPLOADS", tmp_path / "uploads")
    _make(tmp_path / "outside")
    assert tmp_path not in official.set_path(name).parents


def test_workflow_measures_the_new_set_and_skips_it_until_uploaded():
    text = WORKFLOW.read_text(encoding="utf-8")
    score = text[text.index("\n  score:"):text.index("\n  probe:")]
    assert "sealed_20270102" in score[score.index("matrix:"):score.index("env:")]
    assert score.index("세트 폴더 확인") < score.index("python scripts/source_probe.py --quick")
    assert score.index("세트 폴더 확인") < score.index("pip install -r requirements.txt")


def test_upload_folder_explains_what_to_put_there():
    text = (ROOT / "sealed_upload" / "README.md").read_text(encoding="utf-8")
    for needed in ("ground_truth.json", "match_spec.json", "sealed_20270102", "공개"):
        assert needed in text
