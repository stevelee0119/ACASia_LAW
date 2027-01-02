"""홀드아웃 평가 결과에서 집계 숫자만 남긴다(문서별·항목별 상세는 공개 기록·아티팩트에 두지 않는다).

    python scripts/holdout_summary.py <평가 결과 폴더>

`eval_holdout_*.json`에서 아래 집계만 뽑아 `holdout_summary.json`으로 쓰고, 상세 파일(`eval_holdout_*.json`·
`eval_holdout_*.md`·`result_holdout.json`·`result_holdout.json.gz`)은 지운다. 상세 내용은 출력하지 않는다.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

AGGREGATE_KEYS = ("overall", "weighted_recall", "defect_items", "fp_trap_false_positives", "control_false_positives",
                  "false_positives_total", "a_grade_false_positives", "models_called", "db_available", "scoring_version")
DETAIL_PATTERNS = ("eval_holdout_*.json", "eval_holdout_*.md", "result_holdout.json", "result_holdout.json.gz")


def summarize(folder: Path) -> dict | None:
    reports = sorted(folder.glob("eval_holdout_*.json"))
    summary = None
    if reports:
        graded = json.loads(reports[-1].read_text(encoding="utf-8"))
        summary = {key: graded[key] for key in AGGREGATE_KEYS if key in graded}
        (folder / "holdout_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    for pattern in DETAIL_PATTERNS:
        for path in folder.glob(pattern):
            path.unlink()
    return summary


def results_folder(raw: str) -> Path:
    """결과 폴더 경로를 풀어 현재 폴더나 임시 폴더 안인지 확인한다. 밖이면 아무것도 지우지 않고 끝낸다."""
    full = os.path.realpath(raw)
    for root in (os.getcwd(), tempfile.gettempdir()):
        if full.startswith(os.path.join(os.path.realpath(root), "")):
            return Path(full)
    raise SystemExit("결과 폴더는 현재 폴더나 임시 폴더 안의 경로여야 한다")


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(__doc__)
        return 2
    summary = summarize(results_folder(argv[1]))
    print("홀드아웃 집계:", json.dumps(summary, ensure_ascii=False) if summary else "결과 없음")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
