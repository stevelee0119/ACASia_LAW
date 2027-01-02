"""완전 환경 평가 워크플로가 홀드아웃의 상세를 공개 기록·아티팩트에 남기지 않는다(TK-282 평가 인프라)."""
import json
from pathlib import Path

import pytest

from scripts import holdout_summary

ROOT = Path(__file__).resolve().parents[1]


def _reports(tmp_path):
    graded = {"overall": 91.2, "weighted_recall": 0.912, "defect_items": 54, "false_positives_total": 1,
              "a_grade_false_positives": 0, "per_document": {"HO-01": {"missed": ["비공개 문장"]}},
              "items": [{"target": "비공개 문장"}], "per_type": {"OVR": {"recall": 0.5}}}
    (tmp_path / "eval_holdout_20270102_000000.json").write_text(json.dumps(graded, ensure_ascii=False), encoding="utf-8")
    (tmp_path / "eval_holdout_20270102_000000.md").write_text("비공개 문장", encoding="utf-8")
    (tmp_path / "result_holdout.json").write_text('{"findings": ["비공개 문장"]}', encoding="utf-8")
    (tmp_path / "eval_legal_verifier_testset_20270102_000000.md").write_text("dev 상세", encoding="utf-8")
    return tmp_path


def test_only_aggregates_remain_for_holdout(tmp_path):
    folder = _reports(tmp_path)
    summary = holdout_summary.summarize(folder)
    assert summary == {"overall": 91.2, "weighted_recall": 0.912, "defect_items": 54, "false_positives_total": 1,
                       "a_grade_false_positives": 0}
    left = sorted(p.name for p in folder.iterdir())
    assert left == ["eval_legal_verifier_testset_20270102_000000.md", "holdout_summary.json"]
    assert "비공개" not in (folder / "holdout_summary.json").read_text(encoding="utf-8")


def test_details_are_removed_even_without_a_graded_report(tmp_path):
    (tmp_path / "result_holdout.json").write_text("{}", encoding="utf-8")
    assert holdout_summary.summarize(tmp_path) is None
    assert list(tmp_path.iterdir()) == []


def test_printed_line_carries_no_detail(tmp_path, capsys):
    holdout_summary.main(["holdout_summary.py", str(_reports(tmp_path))])
    assert "비공개" not in capsys.readouterr().out


def test_workflow_strips_holdout_detail_before_any_publishing_step():
    text = (ROOT / ".github/workflows/eval-testset.yml").read_text(encoding="utf-8")
    strip = text.index("python scripts/holdout_summary.py reports-ci")
    for later in ("GITHUB_STEP_SUMMARY", "upload-artifact", "git add docs/eval_ci"):
        assert strip < text.index(later), later
    step = text[text.rindex("- name:", 0, strip):strip]
    assert "if: always()" in step                      # 평가가 중간에 실패해도 상세를 지운다


def test_no_holdout_detail_is_committed_in_the_results_folder():
    names = [p.name for p in (ROOT / "docs/eval_ci").iterdir()]
    assert not [n for n in names if "holdout" in n and n != "holdout_summary.json"], names


def test_folder_outside_the_working_and_temp_folders_is_refused(monkeypatch, tmp_path):
    """결과 폴더 인자는 현재 폴더나 임시 폴더 안이어야 한다(다른 곳의 파일을 지우지 않게)."""
    work = tmp_path / "work"
    outside = tmp_path / "outside"
    work.mkdir()
    outside.mkdir()
    (outside / "result_holdout.json").write_text("{}", encoding="utf-8")
    monkeypatch.chdir(work)
    monkeypatch.setattr(holdout_summary.tempfile, "gettempdir", lambda: str(work))
    with pytest.raises(SystemExit):
        holdout_summary.main(["holdout_summary.py", str(outside)])
    with pytest.raises(SystemExit):
        holdout_summary.main(["holdout_summary.py", "../outside"])
    assert (outside / "result_holdout.json").exists()


def test_folder_inside_the_working_folder_is_accepted(monkeypatch, tmp_path):
    (tmp_path / "reports-ci").mkdir()
    (tmp_path / "reports-ci" / "result_holdout.json").write_text("{}", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    assert holdout_summary.main(["holdout_summary.py", "reports-ci"]) == 0
    assert list((tmp_path / "reports-ci").iterdir()) == []

