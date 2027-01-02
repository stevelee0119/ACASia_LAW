#!/usr/bin/env python3
"""이 푸시가 문서만 바꿨는지 판단해 자동 검사의 범위를 정한다 (2027-01-02 사용자 승인 '자동 검사 줄이기').

왜 필요한가
-----------
문서만 바꾼 푸시에도 전체 시험 두 벌·점수 게이트·Docker 확인이 돌아 푸시마다 38~51분이 걸렸다
(`docs/scorecards/EVALUATION_V3_PROPOSAL.md` 8절). 제품·시험·도구가 그대로면 그 결과는 직전 커밋과 같다.

규칙
----
1. 수동 실행, 판단에 필요한 값이 없는 경우, 강제 푸시처럼 직전 커밋이 조상이 아닌 경우는 **전체 검사**다.
2. 이 푸시가 바꾼 파일이 하나라도 문서가 아니면 전체 검사다. 문서는 `docs/`와 저장소 맨 위의 `.md`,
   `docs/`의 그림, 그리고 기록용 JSON 둘(티켓 등록부·버전 판정)뿐이다. 기준선·은퇴 세트 목록·변경 이력
   (`docs/releases.json`)처럼 게이트·릴리스가 읽는 값 파일은 문서로 보지 않는다.
3. 문서만 바꿨더라도 **직전 커밋의 같은 검사가 성공으로 끝나 있어야** 가벼운 검사로 간다. 직전 커밋의 검사가
   실패·취소·진행 중이면 전체 검사다. 그래야 실패한 코드 뒤에 문서 커밋을 얹어 초록으로 만드는 일이 없다.
4. 어떤 오류든 나면 전체 검사다.

쓰는 법
-------
    python scripts/ci_change_scope.py --check-name "점수 하락 게이트"   # GITHUB_OUTPUT에 heavy=true|false, GITHUB_ENV에 HEAVY=1|0
    python scripts/ci_change_scope.py --list-doc-tests                   # 문서를 읽는 시험 파일 목록(가벼운 검사용)
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from scripts.path_guard import runner_file  # noqa: E402 — 표준 라이브러리만 쓴다(의존성 설치 전에 돈다)

SHA_RE = re.compile(r"[0-9a-f]{40}")
REPO_RE = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")

# 기록용 JSON. 게이트가 값을 읽는 파일(기준선·은퇴 세트 목록 등)은 넣지 않는다.
DOC_JSON = frozenset({
    "docs/scorecards/ticket_registry.json",
    "docs/scorecards/version_verdicts.json",   # 가벼운 검사에서도 버전 정책 점검이 이 파일을 읽는다
})
DOC_SUFFIXES = (".md", ".png", ".jpg", ".jpeg", ".gif", ".svg")

# 시험 파일이 문서를 읽는지 가르는 낱말. 넓게 잡는다(우연히 걸린 시험이 더 도는 쪽이 안전하다).
DOC_REF_RE = re.compile(
    r"\"docs\"|'docs'|docs/|README|CLAUDE\.md|AGENT_ROLES|ticket_registry|version_verdicts|releases\.json|"
    r"RELEASE_HISTORY|DAILY_TREND|\.md\""
)


def is_doc_path(path: str) -> bool:
    path = path.strip().replace("\\", "/")
    if not path:
        return False
    if path in DOC_JSON:
        return True
    lowered = path.lower()
    if path.startswith("docs/"):
        return lowered.endswith(DOC_SUFFIXES)
    return "/" not in path and lowered.endswith(".md")


def decide(event_name: str, payload: Dict, *, changed: Callable[[str, str, bool], Sequence[str]],
           is_ancestor: Callable[[str, str], bool],
           predecessor_ok: Callable[[str], bool]) -> Tuple[bool, str]:
    """(전체 검사인가, 까닭). `changed(old, new, from_merge_base)`는 바뀐 파일 목록을 돌려준다."""
    if event_name not in ("pull_request", "push"):
        return True, f"{event_name or '알 수 없는 실행'}: 전체 검사"
    from_merge_base = False
    if event_name == "pull_request":
        pull = payload.get("pull_request") or {}
        new = (pull.get("head") or {}).get("sha")
        if payload.get("action") == "synchronize" and payload.get("before"):
            old = payload.get("before")
        else:
            old = (pull.get("base") or {}).get("sha")
            from_merge_base = True   # PR 전체 변경분(기준 브랜치와의 공통 조상부터)
    else:
        old, new = payload.get("before"), payload.get("after")
    if not old or not new or set(str(old)) <= {"0"} or set(str(new)) <= {"0"}:
        return True, "직전 커밋을 알 수 없음: 전체 검사"
    if not from_merge_base and not is_ancestor(old, new):
        return True, "직전 커밋이 조상이 아님(강제 푸시 등): 전체 검사"
    files = [f for f in changed(old, new, from_merge_base) if f.strip()]
    if not files:
        return True, "바뀐 파일을 읽지 못함: 전체 검사"
    others = [f for f in files if not is_doc_path(f)]
    if others:
        return True, f"문서가 아닌 파일 {len(others)}개가 바뀜(예: {others[0]}): 전체 검사"
    if not predecessor_ok(old):
        return True, f"문서만 바뀌었지만 직전 커밋 {str(old)[:7]}의 같은 검사가 성공으로 끝나 있지 않음: 전체 검사"
    return False, f"문서 {len(files)}개만 바뀌었고 직전 커밋 {str(old)[:7]}의 같은 검사가 성공: 가벼운 검사"


def _git(*args: str) -> Tuple[int, str]:
    r = subprocess.run(["git", *args], capture_output=True, text=True, check=False, cwd=ROOT)
    return r.returncode, r.stdout


def git_changed(old: str, new: str, from_merge_base: bool) -> List[str]:
    span = f"{old}...{new}" if from_merge_base else f"{old}..{new}"
    code, out = _git("diff", "--name-only", "--no-renames", "-z", span)
    return [f for f in out.split("\0") if f] if code == 0 else []


def git_is_ancestor(old: str, new: str) -> bool:
    return _git("merge-base", "--is-ancestor", old, new)[0] == 0


def latest_conclusion(runs: Sequence[Dict], check_name: str) -> Optional[str]:
    """같은 이름의 검사 가운데 가장 늦게 시작한 것의 결론."""
    same = [r for r in runs if r.get("name") == check_name]
    if not same:
        return None
    same.sort(key=lambda r: str(r.get("started_at") or ""))
    return same[-1].get("conclusion")


def api_predecessor_ok(repo: str, token: str, check_name: str) -> Callable[[str], bool]:
    def ok(sha: str) -> bool:
        # 주소에 넣는 값은 꼴을 확인한다(커밋 해시 40자, 소유자/저장소 이름)
        if not token or not REPO_RE.fullmatch(repo or "") or not SHA_RE.fullmatch(str(sha)):
            return False
        url = (f"https://api.github.com/repos/{repo}/commits/{sha}/check-runs?per_page=100&check_name="
               + urllib.parse.quote(check_name))
        request = urllib.request.Request(url, headers={
            "Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "ci-change-scope"})
        with urllib.request.urlopen(request, timeout=20) as response:  # noqa: S310 — 고정된 api.github.com 주소
            runs = json.load(response).get("check_runs") or []
        return latest_conclusion(runs, check_name) == "success"
    return ok


def doc_tests(root: Path = ROOT) -> List[str]:
    found = []
    for path in sorted((root / "tests").rglob("test_*.py")):
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            continue
        if DOC_REF_RE.search(text):
            found.append(path.relative_to(root).as_posix())
    return found


def _write(env_name: str, line: str) -> None:
    target = runner_file(env_name)   # 러너 임시 폴더 안의 파일에만 쓴다
    if target:
        with open(target, "a", encoding="utf-8") as handle:
            handle.write(line + "\n")


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check-name", help="직전 커밋에서 성공을 확인할 검사 이름")
    parser.add_argument("--list-doc-tests", action="store_true")
    args = parser.parse_args(argv)
    if args.list_doc_tests:
        print("\n".join(doc_tests()))
        return 0
    try:
        event_file = runner_file("GITHUB_EVENT_PATH")
        if event_file is None:
            raise FileNotFoundError("GITHUB_EVENT_PATH")
        payload = json.loads(event_file.read_text(encoding="utf-8"))
        heavy, reason = decide(
            os.environ.get("GITHUB_EVENT_NAME", ""), payload, changed=git_changed, is_ancestor=git_is_ancestor,
            predecessor_ok=api_predecessor_ok(os.environ.get("GITHUB_REPOSITORY", ""),
                                              os.environ.get("GITHUB_TOKEN", ""), args.check_name or ""))
    except Exception as error:  # noqa: BLE001 — 어떤 오류든 전체 검사로 간다
        heavy, reason = True, f"판단 중 오류({type(error).__name__}): 전체 검사"
    print(f"검사 범위: {reason}")
    _write("GITHUB_OUTPUT", f"heavy={'true' if heavy else 'false'}")
    _write("GITHUB_ENV", f"HEAVY={'1' if heavy else '0'}")
    _write("GITHUB_STEP_SUMMARY", f"검사 범위: {reason}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
