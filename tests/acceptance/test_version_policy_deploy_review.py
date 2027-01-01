"""배포 PR의 버전 판정 누락 점검 시험(평가 에이전트 소관, 보호 경로). 정책: docs/scorecards/VERSION_POLICY.md 5.2

2026-12-31 #517과 2027-01-01 #518은 제품 코드를 바꾸고도 버전 판정 없이 배포됐다. 기존 점검은 근거 없는 상향만 막았다.
"""
from __future__ import annotations

import importlib.util
import json
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("check_version_policy_deploy", ROOT / "scripts" / "check_version_policy.py")
tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tool)


class Repo:
    def __init__(self, path: Path):
        self.path = path
        self.git("init", "-q")
        self.write("packages/common/config.py", 'class S:\n    version: str = "0.1.0"\n')
        self.write("packages/engine.py", "A = 1\n")
        self.write("docs/scorecards/version_verdicts.json", "[]")
        self.base = self.commit()

    def git(self, *args: str) -> str:
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false", *args],
                              cwd=self.path, check=True, capture_output=True, text=True).stdout.strip()

    def write(self, name: str, text: str) -> None:
        target = self.path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")

    def commit(self) -> str:
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "x")
        return self.git("rev-parse", "HEAD")

    def keep(self, measured: str, **extra) -> None:
        item = {"decision": "keep", "version": "0.1.0", "measured_commit": measured, "reason": "표시 문구만 바뀜",
                "decided_by": "평가", "decided_at": "2027-01-01", **extra}
        self.write("docs/scorecards/deploy_reviews.json", json.dumps([item], ensure_ascii=False))

    def bump(self, measured: str) -> None:
        item = {"version": "0.2.0", "from": "0.1.0", "level": "minor", "basis": ["added"], "measured_commit": measured,
                "conditions": "offline", "evidence": ["x"], "decided_by": "평가", "decided_at": "2027-01-01"}
        self.write("docs/scorecards/version_verdicts.json", json.dumps([item], ensure_ascii=False))


@pytest.fixture()
def repo(tmp_path, monkeypatch):
    made = Repo(tmp_path)
    monkeypatch.setattr(tool, "ROOT", tmp_path)
    monkeypatch.setattr(tool, "load_verdicts", lambda: json.loads(
        (tmp_path / "docs" / "scorecards" / "version_verdicts.json").read_text(encoding="utf-8")))
    return made


def run(repo, *flags: str) -> int:
    return tool.main(["--base", repo.base, *flags])


def test_product_change_without_review_fails_only_on_deploy(repo, capsys):
    repo.write("packages/engine.py", "A = 2\n")
    repo.commit()
    assert run(repo) == 0
    assert run(repo, "--require-review") == 1
    assert "packages/engine.py" in capsys.readouterr().out


def test_documents_and_dependency_updates_need_no_review(repo):
    repo.write("docs/note.md", "x")
    repo.write("requirements.txt", "a==2")
    repo.commit()
    assert run(repo, "--require-review") == 0


def test_keep_decision_for_this_product_passes(repo):
    repo.write("packages/engine.py", "A = 2\n")
    repo.keep(repo.commit())
    repo.commit()
    assert run(repo, "--require-review") == 0


def test_bump_verdict_and_version_commit_pass(repo):
    repo.write("packages/engine.py", "A = 2\n")
    repo.bump(repo.commit())
    repo.commit()
    repo.write("packages/common/config.py", 'class S:\n    version: str = "0.2.0"  # 판정서 기준\n')
    repo.commit()
    assert run(repo, "--require-review") == 0


def test_product_changed_after_the_review_fails(repo):
    repo.write("packages/engine.py", "A = 2\n")
    repo.keep(repo.commit())
    repo.commit()
    repo.write("packages/engine.py", "A = 3\n")
    repo.commit()
    assert run(repo, "--require-review") == 1


def test_config_change_besides_the_version_line_still_needs_review(repo):
    repo.write("packages/common/config.py", 'class S:\n    version: str = "0.1.0"\n    limit: int = 5\n')
    repo.commit()
    assert run(repo, "--require-review") == 1


def test_review_already_used_by_an_earlier_deploy_does_not_count(repo):
    repo.write("packages/engine.py", "A = 2\n")
    repo.keep(repo.commit())
    repo.base = repo.commit()
    repo.write("packages/engine.py", "A = 3\n")
    repo.commit()
    repo.write("packages/engine.py", "A = 2\n")  # 내용은 옛 판정과 같아도 이번 배포의 판정은 아니다
    repo.write("packages/other.py", "B = 1\n")
    repo.commit()
    assert run(repo, "--require-review") == 1


@pytest.mark.parametrize("extra", [{"reason": ""}, {"decided_by": ""}, {"version": "9.9.9"}, {"measured_commit": "0" * 40}])
def test_incomplete_or_wrong_review_fails(repo, extra):
    repo.write("packages/engine.py", "A = 2\n")
    repo.keep(repo.commit(), **extra)
    repo.commit()
    assert run(repo, "--require-review") == 1
