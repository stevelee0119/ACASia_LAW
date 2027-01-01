"""온라인 채점 실행을 차례로 돌리는 운전 도구 (평가 측, TK-282·286).

    python scripts/online_measure_driver.py <상태 파일.json> [브랜치]      # 상태 파일은 현재 폴더나 임시 폴더 안에 둔다

상태 파일: {"items": [{"label": "...", "inputs": {"only": "...", "overclaim": "off", "product_ref": ""}}, ...]}
이미 만든 실행을 이어받으려면 그 항목에 "run_id"를 적는다. 끝난 항목에는 "result"가 적힌다(다시 띄우면 이어서 한다).

- 조건마다 '완전 온라인 채점' 워크플로를 실행하고 끝나기를 기다린다.
- 작업이 '공식 DB 연결 확인'에서 끝났으면(그 실행기에서 법령정보센터에 닿지 않음) 실패한 작업만 다시 돌린다.
- 다른 단계에서 실패하면 멈춘다. 유료 호출이 섞였을 수 있으므로 사람이 본다.
- 같은 줄(concurrency)에는 대기 실행이 하나만 남으므로 한 번에 하나씩만 실행한다. 이 도구를 두 곳에서 함께 돌리지 않는다.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Dict, List, Tuple

REPO = "repos/stevelee0119/ACASia_LAW"
WORKFLOW = "online-score.yml"
CONNECT_STEP = "공식 DB 연결 확인"
MAX_RERUNS = 14


def next_step(failed: List[Tuple[str, List[str]]], *, reruns: int) -> Tuple[str, str]:
    """실패한 작업 목록(이름, 실패한 단계들)을 보고 할 일을 정한다: ok, rerun, stop."""
    if not failed:
        return "ok", ""
    other = [(name, steps) for name, steps in failed if steps != [CONNECT_STEP]]
    if other:
        return "stop", f"연결 확인이 아닌 단계에서 실패: {other}"
    if reruns >= MAX_RERUNS:
        return "stop", f"재실행 {MAX_RERUNS}회 소진"
    return "rerun", ""


def dispatch_fields(branch: str, inputs: Dict[str, str]) -> List[str]:
    fields = ["-f", f"ref={branch}"]
    for key, value in inputs.items():
        fields += ["-f", f"inputs[{key}]={value}"]
    return fields


def state_file(raw: str) -> Path:
    """상태 파일 경로를 풀어 현재 폴더나 임시 폴더 안인지 확인한다. 밖이면 시작하지 않는다."""
    full = os.path.realpath(raw)
    for root in (os.getcwd(), tempfile.gettempdir()):
        if full.startswith(os.path.join(os.path.realpath(root), "")):
            return Path(full)
    raise SystemExit("상태 파일은 현재 폴더나 임시 폴더 안의 경로여야 한다")


def gh(*args: str, method: str = "") -> str:
    cmd = ["gh", "api"] + (["-X", method] if method else []) + list(args)
    result = None
    for attempt in range(5):
        result = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if result.returncode == 0:
            return result.stdout
        time.sleep(15 * (attempt + 1))
    raise RuntimeError(f"gh 실패: {' '.join(cmd[:6])} — {result.stderr[:200] if result else ''}")


def log(*parts: object) -> None:
    print(time.strftime("%H:%MZ", time.gmtime()), *parts, flush=True)


def wait_done(run_id: int) -> None:
    while json.loads(gh(f"{REPO}/actions/runs/{run_id}"))["status"] != "completed":
        time.sleep(45)


def failed_jobs(run_id: int) -> List[Tuple[str, List[str]]]:
    jobs = json.loads(gh(f"{REPO}/actions/runs/{run_id}/jobs?per_page=50"))["jobs"]
    return [(job["name"], [s["name"] for s in job.get("steps") or [] if s.get("conclusion") == "failure"])
            for job in jobs if job["conclusion"] == "failure"]


def settle(run_id: int, item: dict, save) -> str:
    while True:
        wait_done(run_id)
        action, why = next_step(failed_jobs(run_id), reruns=item.get("reruns", 0))
        if action == "ok":
            return "ok"
        if action == "stop":
            return why
        item["reruns"] = item.get("reruns", 0) + 1
        save()
        log(f"  법령정보센터에 닿지 않은 작업 재실행 {item['reruns']}회차")
        gh(f"{REPO}/actions/runs/{run_id}/rerun-failed-jobs", method="POST")
        time.sleep(30)


def _dispatch_runs() -> set:
    listed = json.loads(gh(f"{REPO}/actions/workflows/{WORKFLOW}/runs?event=workflow_dispatch&per_page=10"))
    return {run["id"] for run in listed["workflow_runs"]}


def dispatch(branch: str, inputs: Dict[str, str]) -> int:
    before = _dispatch_runs()
    gh(f"{REPO}/actions/workflows/{WORKFLOW}/dispatches", *dispatch_fields(branch, inputs), method="POST")
    for _ in range(20):
        time.sleep(6)
        new = _dispatch_runs() - before
        if new:
            return max(new)
    raise RuntimeError("실행이 만들어지지 않았다")


def main(argv: List[str]) -> int:
    if len(argv) < 2:
        print(__doc__)
        return 2
    state_path = state_file(argv[1])
    branch = argv[2] if len(argv) > 2 else "claude/kind-wozniak-9qn6p5"
    state = json.loads(state_path.read_text(encoding="utf-8"))

    def save() -> None:
        state_path.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")

    for item in state["items"]:
        if item.get("result") == "ok":
            continue
        if item.get("result"):
            log("멈춤 상태:", item["label"], item["result"])
            return 1
        if not item.get("run_id"):
            item["run_id"] = dispatch(branch, item.get("inputs") or {})
            save()
            log("실행 시작:", item["label"], item["run_id"])
        else:
            log("이어서 기다림:", item["label"], item["run_id"])
        item["result"] = settle(item["run_id"], item, save)
        save()
        log("끝:", item["label"], item["run_id"], item["result"], f"재실행 {item.get('reruns', 0)}회")
        if item["result"] != "ok":
            return 1
    log("모든 조건 끝")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
