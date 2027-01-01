"""프로그램 버전 정책 점검(평가 에이전트 소관, 보호 경로). 정책: docs/scorecards/VERSION_POLICY.md

버전(`packages/common/config.py`의 `Settings.version`, X.Y.Z)은 **커밋이 아니라 평가 측 판정서**로만 올린다.
2026-10-24 개정(사용자 채택): 자리는 수용된 변경의 분류(`basis`) 가운데 가장 높은 것으로 정한다.
- 정수 X: breaking·milestone (사용자 승인 필요)
- 소수점 첫째 자리 Y: added·changed·deprecated·removed·performance_minor(합산 오류 감소율 10% 이상)
- 소수점 둘째 자리 Z: fixed·security·performance_patch·known_open
이 도구는 기준 커밋 이후 버전이 바뀐 모든 커밋을 찾아 다음을 확인한다.
1. 바뀐 버전은 **한 단계만** 오른다(내려가기·단계 건너뛰기 불가). 올린 자리 아래 자리는 0으로 되돌린다(예: 0.9.13 → 0.9.14 / 0.10.0 / 1.0.0).
2. `docs/scorecards/version_verdicts.json`에 그 버전의 **판정서**(평가 측이 작성)가 있고, 판정서의 `from`·`level`이 실제 상향과 같다.
3. 판정서에 측정 커밋·측정 조건·근거 수치가 있다. 정수 상향은 `user_approved: true`다.
4. 판정서 하나는 한 번만 쓰인다(같은 버전을 두 번 올리거나 한 판정으로 두 단계를 올릴 수 없다).
5. `decided_at`이 2026-10-24 이후인 판정서는 `basis`가 있고, 그 가장 높은 분류의 자리가 `level`과 같다.
   `performance_minor`이면 `rer` 0.10 이상, `performance_patch`이면 0 초과 0.10 미만.
버전이 바뀌지 않은 커밋은 통과다. 즉 **판정서 없는 상향(커밋마다 올리기)은 실패**한다.
6. `--require-review`(배포 PR, 즉 main으로 가는 PR): 제품 코드가 바뀌었으면 이번 배포의 버전 판정이 있어야 한다.
   올리는 판정은 version_verdicts.json, 유지하는 판정은 deploy_reviews.json(`decision: keep`)에 새로 적는다.
   판정의 `measured_commit`과 배포본의 제품 코드가 같아야 한다(버전 줄은 뺀다). 문서·시험·잠금 파일만 바뀐 배포는 대상이 아니다.

    python scripts/check_version_policy.py --base HEAD~1        # 종료 코드: 0 통과, 1 위반, 2 측정 못 함
    python scripts/check_version_policy.py --base origin/main   # 범위 안 모든 커밋을 본다
    python scripts/check_version_policy.py --base origin/main --require-review   # 배포 PR: 판정 누락도 본다
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parents[1]
CONFIG = "packages/common/config.py"
VERDICTS = ROOT / "docs" / "scorecards" / "version_verdicts.json"
REVIEWS = "docs/scorecards/deploy_reviews.json"
REVIEW_REQUIRED = ("version", "measured_commit", "reason", "decided_by", "decided_at")
PRODUCT_PATHS = ("packages", "apps", "workers", "config", "migrations", "docker")
VERSION_RE = re.compile(r'^\s*version:\s*str\s*=\s*"(\d+)\.(\d+)\.(\d+)"', re.M)
LEVELS = ("major", "minor", "patch")
REQUIRED = ("version", "from", "level", "measured_commit", "conditions", "evidence", "decided_by", "decided_at")
BASIS_SINCE = "2026-10-24"  # 변경 분류 기준 개정일(VERSION_POLICY 5절). 이전 판정서에는 적용하지 않는다.
BASIS_LEVEL = {
    "breaking": "major", "milestone": "major",
    "added": "minor", "changed": "minor", "deprecated": "minor", "removed": "minor", "performance_minor": "minor",
    "fixed": "patch", "security": "patch", "performance_patch": "patch", "known_open": "patch",
}
MINOR_RER = 0.10


def check_basis(verdict: Dict, level: str) -> List[str]:
    """개정 기준의 판정서 분류 점검. 위반 사유 목록."""
    if str(verdict.get("decided_at") or "") < BASIS_SINCE:
        return []
    basis = verdict.get("basis")
    if not isinstance(basis, list) or not basis:
        return ["판정서에 basis(변경 분류 목록)가 없다"]
    unknown = [b for b in basis if b not in BASIS_LEVEL]
    if unknown:
        return [f"알 수 없는 분류 {unknown}"]
    problems: List[str] = []
    highest = min((BASIS_LEVEL[b] for b in basis), key=LEVELS.index)
    if highest != level:
        problems.append(f"분류 {basis}의 가장 높은 자리({highest})와 상향 자리({level})가 다르다")
    rer = verdict.get("rer")
    if "performance_minor" in basis and not (isinstance(rer, (int, float)) and rer >= MINOR_RER):
        problems.append(f"performance_minor는 합산 오류 감소율(rer) {MINOR_RER} 이상이어야 한다(rer={rer})")
    if "performance_patch" in basis and not (isinstance(rer, (int, float)) and 0 < rer < MINOR_RER):
        problems.append(f"performance_patch는 rer가 0 초과 {MINOR_RER} 미만이어야 한다(rer={rer})")
    return problems


def parse_version(text: str) -> Optional[Tuple[int, int, int]]:
    match = VERSION_RE.search(text or "")
    return tuple(int(part) for part in match.groups()) if match else None  # type: ignore[return-value]


def fmt(version: Tuple[int, int, int]) -> str:
    return ".".join(str(part) for part in version)


def bump_level(old: Tuple[int, int, int], new: Tuple[int, int, int]) -> Optional[str]:
    """한 단계 상향이면 'major'|'minor'|'patch', 같으면 None, 그 밖에는 'invalid'."""
    if new == old:
        return None
    if new[0] == old[0] + 1 and new[1:] == (0, 0):
        return "major"
    if new[0] == old[0] and new[1] == old[1] + 1 and new[2] == 0:
        return "minor"
    if new[:2] == old[:2] and new[2] == old[2] + 1:
        return "patch"
    return "invalid"


def load_verdicts(path: Path = VERDICTS) -> List[Dict]:
    if not path.is_file():
        return []
    return json.loads(path.read_text(encoding="utf-8"))


def check_bump(old: Tuple[int, int, int], new: Tuple[int, int, int], verdicts: List[Dict], used: set) -> List[str]:
    """한 번의 상향을 판정서와 대조한다. 위반 사유 목록(비어 있으면 통과)."""
    problems: List[str] = []
    level = bump_level(old, new)
    if level is None:
        return problems
    label = f"{fmt(old)} → {fmt(new)}"
    if level == "invalid":
        return [f"{label}: 한 단계 상향이 아니다(내려가기·건너뛰기·아래 자리 미초기화). 허용: "
                f"{old[0]}.{old[1]}.{old[2] + 1} / {old[0]}.{old[1] + 1}.0 / {old[0] + 1}.0.0"]
    matches = [v for v in verdicts if v.get("version") == fmt(new)]
    if not matches:
        return [f"{label}: 판정서가 없다(docs/scorecards/version_verdicts.json). 버전은 평가 측 판정 뒤에만 올린다"]
    verdict = matches[-1]
    missing = [key for key in REQUIRED if not verdict.get(key)]
    if missing:
        problems.append(f"{label}: 판정서에 빠진 항목 {missing}")
    if verdict.get("from") != fmt(old):
        problems.append(f"{label}: 판정서의 from({verdict.get('from')})이 실제 이전 버전과 다르다")
    if verdict.get("level") != level:
        problems.append(f"{label}: 판정서의 등급({verdict.get('level')})과 실제 상향 자리({level})가 다르다")
    problems.extend(f"{label}: {p}" for p in check_basis(verdict, level))
    if level == "major" and verdict.get("user_approved") is not True:
        problems.append(f"{label}: 정수 상향은 사용자 승인(user_approved: true)이 필요하다")
    if fmt(new) in used:
        problems.append(f"{label}: 같은 판정서로 이미 상향했다")
    used.add(fmt(new))
    return problems


def git(*args: str) -> Optional[str]:
    try:
        proc = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return None
    return proc.stdout if proc.returncode == 0 else None


def version_at(rev: str) -> Optional[Tuple[int, int, int]]:
    return parse_version(git("show", f"{rev}:{CONFIG}") or "")


def parent_versions(sha: str) -> Optional[List[Optional[Tuple[int, int, int]]]]:
    """커밋의 부모들의 버전. 부모를 읽지 못하면 None(이때는 범위 순서로 앞 커밋과 비교한다).

    2026-10-04 보완: 버전 상향 전에 갈라진 브랜치를 상향 뒤 기준과 비교하면, 범위 순서로는 기준(새 버전) 다음에
    옛 버전 커밋이 와서 '내려감'으로 잘못 잡혔다(F1 병합 후보). 각 커밋은 자기 부모와 비교하고,
    병합 커밋이 어느 부모의 버전을 그대로 가져오면 변경으로 보지 않는다.
    """
    out = git("log", "--format=%P", "-n", "1", sha)
    if not out or not out.strip():
        return None
    return [version_at(parent) for parent in out.split()]


def product_changes(old: str, new: str) -> Optional[List[str]]:
    """두 커밋 사이에 바뀐 제품 파일. 설정 파일에서 버전 줄만 바뀐 것은 세지 않는다. 읽지 못하면 None."""
    out = git("diff", "--name-only", "--no-renames", old, new, "--", *PRODUCT_PATHS)
    if out is None:
        return None
    files = out.splitlines()
    if CONFIG in files:
        before, after = (re.sub(VERSION_RE.pattern + r".*$", "", git("show", f"{rev}:{CONFIG}") or "", flags=re.M)
                         for rev in (old, new))
        if before == after:
            files.remove(CONFIG)
    return files


def check_deploy_review(base: str, head: str) -> List[str]:
    """배포 PR이 바꾼 제품 코드에 이번 배포의 버전 판정이 있는지 본다. 위반 사유 목록."""
    changed = product_changes(base, head)
    if changed is None:
        return ["제품 코드의 변경을 읽지 못했다"]
    if not changed:
        return []

    def entries(rev: str) -> List[Dict]:
        found: List[Dict] = []
        for path in ("docs/scorecards/version_verdicts.json", REVIEWS):
            found += json.loads(git("show", f"{rev}:{path}") or "[]")
        return found

    earlier, current = entries(base), fmt(version_at(head) or (0, 0, 0))
    reasons: List[str] = []
    for item in (entry for entry in entries(head) if entry not in earlier):
        keep = item.get("decision") == "keep"
        missing = [key for key in (REVIEW_REQUIRED if keep else REQUIRED) if not item.get(key)]
        measured = str(item.get("measured_commit") or "")
        if missing:
            reasons.append(f"판정에 빠진 항목 {missing}")
        elif item["version"] != current:
            reasons.append(f"판정의 버전({item['version']})이 배포본 버전({current})과 다르다")
        else:
            later = product_changes(measured, head)
            if later == []:
                return []
            reasons.append(f"판정한 커밋 {measured[:7]}을 읽지 못했다" if later is None
                           else f"판정한 커밋 {measured[:7]} 뒤에 제품 코드가 바뀌었다: {', '.join(later[:3])}")
    listed = ", ".join(changed[:3]) + (f" 외 {len(changed) - 3}개" if len(changed) > 3 else "")
    return [f"제품 코드가 바뀌었는데 이번 배포의 버전 판정이 없다({listed}). "
            f"올리면 version_verdicts.json, 유지하면 {REVIEWS}에 적는다", *reasons]


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--base", default="HEAD~1", help="이 커밋 이후(제외) HEAD까지의 모든 커밋을 본다")
    parser.add_argument("--head", default="HEAD")
    parser.add_argument("--require-review", action="store_true", help="배포 PR: 제품 코드 변경에 버전 판정이 있는지도 본다")
    args = parser.parse_args(argv)
    commits_out = git("rev-list", "--reverse", f"{args.base}..{args.head}")
    previous = version_at(args.base)
    if commits_out is None or previous is None:
        print("측정하지 못했다: 기준 커밋·버전을 읽지 못했다", file=sys.stderr)
        return 2
    verdicts = load_verdicts()
    problems: List[str] = []
    used: set = set()
    steps: List[str] = []
    for sha in commits_out.split():
        current = version_at(sha)
        if current is None:
            print(f"측정하지 못했다: {sha[:7]}에서 버전을 읽지 못했다", file=sys.stderr)
            return 2
        parents = parent_versions(sha)
        if parents and all(v is not None for v in parents):
            if current in parents:  # 부모의 버전을 그대로 가져옴(브랜치 커밋·병합) — 변경 아님
                previous = current
                continue
            reference = parents[0]
        else:
            reference = previous
        found = check_bump(reference, current, verdicts, used)
        if current != reference:
            steps.append(f"{sha[:7]} {fmt(reference)} → {fmt(current)}")
        problems.extend(f"{sha[:7]} {p}" for p in found)
        previous = current
    if args.require_review:
        problems.extend(check_deploy_review(args.base, args.head))
    if problems:
        print("버전 정책 위반:")
        for p in problems:
            print("  - " + p)
        return 1
    print("버전 정책: 위반 없음" + (f" (상향 {len(steps)}건: " + "; ".join(steps) + ")" if steps else " (버전 변경 없음)"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
