"""공식 DB만 켠 채점 (평가 에이전트 소관, 보호 경로). TK-278, 2027-01-01 사용자 지시.

오프라인 성적표(`scorecard.py`)는 공식 법령·판례 원문이 없어 인용 대조 기능을 재지 못한다. 이 도구는 같은 시험문서·같은
채점기로 **국가법령정보센터만 켜고 AI 모델은 부르지 않은 채** 잰다. 오프라인 점수와 조건이 다르므로 증감으로 비교하지 않는다.

- 공식 DB 조회가 하나라도 실패하면 점수를 내지 않는다(NOT_MEASURED). 외부 장애를 제품 회귀로 적지 않기 위해서다.
- 개발 세트만 놓친 항목을 보인다. 홀드아웃·은퇴 세트는 총점·오탐만 낸다(EVALUATION_GOVERNANCE_TWO_TIER 2-A).
- 기준: docs/scorecards/official_db_baseline.json. 기준이 없는 세트는 합격으로 적지 않는다.
사용: python scripts/score_official_db.py --set dev --out official.json
종료 코드: 0 통과·기준 없음·미측정(경고 출력), 1 하락·오탐 증가·모델 호출, 3 실행 조건 부족
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Dict, Optional

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

FIXTURES = ROOT / "tests" / "fixtures"
# 새 봉인 세트를 사용자가 올리는 자리. 측정이 끝나면 평가 측이 은퇴 세트 폴더로 옮긴다.
UPLOADS = ROOT / "sealed_upload"
BASELINE = ROOT / "docs" / "scorecards" / "official_db_baseline.json"
SOURCE = "law_go_kr"
MODEL_KEYS = ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY")


def set_path(name: str) -> Path:
    """세트 이름의 폴더. 은퇴 세트에 없으면 사용자가 올린 새 세트(`sealed_upload/<이름>`)를 본다."""
    fixed = {"dev": FIXTURES / "legal_verifier_testset", "holdout": FIXTURES / "holdout"}
    if name in fixed:
        return fixed[name]
    retired = FIXTURES / "retired_sealed" / name
    if not (retired / "ground_truth.json").is_file() and re.fullmatch(r"[a-z0-9_]+", name):
        uploaded = UPLOADS / name
        if (uploaded / "ground_truth.json").is_file():
            return uploaded
    return retired


def prepare_environment() -> Optional[str]:
    """모델 키를 지우고 실행 조건을 본다. 부족하면 사유를 돌려준다."""
    for key in MODEL_KEYS:
        os.environ.pop(key, None)
    if os.environ.get("LV_ALLOW_NETWORK", "1") == "0":
        return "네트워크가 꺼져 있다(LV_ALLOW_NETWORK=0)"
    if not os.environ.get("LV_LAW_GO_KR_OC"):
        return "국가법령정보센터 인증값(LV_LAW_GO_KR_OC)이 없다"
    return None


def source_problem(result: Dict[str, Any]) -> Optional[str]:
    """공식 DB 조회가 온전했는지. 조회가 없거나 실패가 있으면 사유."""
    manifest = result.get("run_manifest") or {}
    lookup = ((manifest.get("source_lookup_summary") or {}).get("adapters") or {}).get(SOURCE) or {}
    if not lookup.get("requests"):
        return "공식 DB 조회 기록이 없다"
    failed = {k: v for k, v in (lookup.get("by_status") or {}).items() if k != "READY" and v}
    if failed or lookup.get("retryable_failures"):
        return f"공식 DB 조회 {lookup['requests']}건 중 실패가 있다({failed or lookup['retryable_failures']})"
    return None


def build_card(name: str, result: Dict[str, Any], report: Dict[str, Any], floors: Dict[str, Any]) -> Dict[str, Any]:
    card: Dict[str, Any] = {"set": name, "condition": "공식 DB 켬, AI 모델 끔", "status": "MEASURED", "reason": None,
                            "passed": None, "overall": None, "floor": None}
    if result.get("model_executions"):
        return {**card, "status": "INVALID_MODEL_CALLED", "reason": "AI 모델 호출 기록이 있다", "passed": False}
    problem = source_problem(result)
    if problem:
        return {**card, "status": "NOT_MEASURED", "reason": problem}
    card.update(overall=report["overall"], defect_items=report["defect_items"],
                false_positives=report["false_positives_total"], a_grade_fp=report["a_grade_false_positives"])
    floor = floors.get(name)
    if floor:
        card["floor"] = floor
        card["passed"] = (report["overall"] >= floor["overall"]
                          and report["false_positives_total"] <= floor.get("false_positives", 0)
                          and report["a_grade_false_positives"] <= floor.get("a_grade_fp", 0))
    if name == "dev":
        card["missed"] = [{k: row.get(k) for k in ("doc", "type", "target", "credit", "how")}
                          for row in report["items"] if row["credit"] < 1]
    return card


def render(card: Dict[str, Any]) -> str:
    if card["status"] != "MEASURED":
        return f"{card['set']}: {card['status']} — {card['reason']}"
    verdict = {True: "통과", False: "**실패**", None: "기준 없음"}[card["passed"]]
    lines = [f"{card['set']}: {card['overall']} (결함 {card['defect_items']}건, 확인 오탐 {card['false_positives']}, "
             f"A등급 오탐 {card['a_grade_fp']}) — {verdict}"]
    lines += [f"  - 놓침 {m['doc']} {m['type']} {m['credit']}: {m['target'][:60]}" for m in card.get("missed", [])]
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--set", required=True, help="dev, holdout 또는 은퇴 세트 이름")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    testset = set_path(args.set)
    if not (testset / "ground_truth.json").is_file():
        print(f"세트를 찾지 못했다: {args.set}")
        return 3
    missing = prepare_environment()
    if missing:
        print(f"NOT_MEASURED — {missing}")
        return 3
    from scripts import eval_testset

    floors = json.loads(BASELINE.read_text(encoding="utf-8"))["sets"] if BASELINE.is_file() else {}
    try:
        result = eval_testset.run_pipeline(testset)
        report = eval_testset.score(result, testset, db_available=True)
    except Exception as exc:  # 공개 로그에 서면 내용이 섞이지 않게 종류만 적는다
        print(f"{args.set}: NOT_MEASURED — 실행 오류({type(exc).__name__})")
        return 3
    card = build_card(args.set, result, report, floors)
    if args.out:
        args.out.write_text(json.dumps(card, ensure_ascii=False, indent=1), encoding="utf-8")
    print(render(card))
    try:  # 어느 규칙의 오탐인지 — 규칙 이름과 수만(정답·글은 적지 않는다)
        from scripts.rule_scorecard import false_positive_line, false_positive_profile

        if card.get("status", "MEASURED") == "MEASURED":
            print(false_positive_line(result, testset))
            for line in false_positive_profile(result, testset):
                print(line)
    except Exception as exc:
        print(f"  - 확인 오탐을 낸 규칙: 집계 실패({type(exc).__name__})")
    return 1 if card["passed"] is False else 0


if __name__ == "__main__":
    raise SystemExit(main())
