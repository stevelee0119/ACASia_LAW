"""완전 온라인 채점 (평가 에이전트 소관, 보호 경로). TK-282, 2027-01-01 사용자 지시.

공식 법령·판례 DB와 AI 모델 3종을 모두 켜고, 오프라인 성적표와 같은 시험문서·같은 채점기로 잰다. 운영에서 실제로 도는
경로(인용 대조, 모델 판정)의 성능을 보는 지표다. 오프라인·공식 DB 점수와 조건이 다르므로 증감으로 비교하지 않는다.

- 모델 응답은 실행마다 달라질 수 있다. 하한 게이트가 아니라 추이 지표로만 쓴다(한 번의 차이를 개선·회귀로 적지 않는다).
- 공식 DB 조회가 실패했거나 모델 공급자 셋 중 성공한 호출이 없는 곳이 있으면 점수를 내지 않는다(NOT_MEASURED).
- 개발 세트만 놓친 항목을 보인다. 홀드아웃·은퇴 세트는 총점·오탐만 낸다(EVALUATION_GOVERNANCE_TWO_TIER 2-A).
- 서면 내용·모델 응답은 출력하지 않는다. 모델 이름, 호출 수, 실패 수, 비용 합계만 적는다.
사용: python scripts/score_online.py --set dev --out online.json
종료 코드: 0 측정 또는 미측정(사유 출력), 3 실행 조건 부족
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.score_official_db import set_path, source_problem  # noqa: E402

REQUIRED = ("LV_LAW_GO_KR_OC", "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY")
PROVIDERS = ("openai", "anthropic", "gemini")


def missing_conditions() -> List[str]:
    """실행 조건 중 없는 것의 이름(값은 다루지 않는다)."""
    missing = [name for name in REQUIRED if not os.environ.get(name)]
    if os.environ.get("LV_ALLOW_NETWORK", "1") == "0":
        missing.append("LV_ALLOW_NETWORK=1")
    return missing


def model_summary(executions: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """공급자별 호출 수·실패 수·모델 이름·비용. 프롬프트와 응답은 담지 않는다."""
    rows: Dict[str, Dict[str, Any]] = defaultdict(lambda: {"calls": 0, "failed": 0, "reused": 0, "models": set(),
                                                           "cost_usd": 0.0})
    for item in executions or []:
        row = rows[str(item.get("provider") or "-")]
        row["calls"] += 1
        row["failed"] += 0 if item.get("ok") else 1
        row["reused"] += 1 if item.get("reused") else 0
        if item.get("model"):
            row["models"].add(str(item["model"]))
        row["cost_usd"] += float(item.get("cost_usd") or 0.0)
    return {name: {**row, "models": sorted(row["models"]), "cost_usd": round(row["cost_usd"], 4)}
            for name, row in sorted(rows.items())}


def model_problem(models: Dict[str, Dict[str, Any]]) -> Optional[str]:
    """세 공급자 모두 성공한 호출이 있어야 '모델 3종을 켠 측정'이다."""
    dead = [name for name in PROVIDERS if (models.get(name) or {}).get("calls", 0) - (models.get(name) or {}).get("failed", 0) <= 0]
    return f"성공한 호출이 없는 모델 공급자: {', '.join(dead)}" if dead else None


def build_card(name: str, result: Dict[str, Any], report: Dict[str, Any], *, seconds: float = 0.0,
               product_ref: str = "") -> Dict[str, Any]:
    models = model_summary(result.get("model_executions") or [])
    card: Dict[str, Any] = {"set": name, "condition": "공식 DB 켬, AI 모델 3종 켬", "status": "MEASURED", "reason": None,
                            "product_ref": product_ref, "overall": None, "models": models, "seconds": round(seconds)}
    problem = source_problem(result) or model_problem(models)
    if problem:
        return {**card, "status": "NOT_MEASURED", "reason": problem}
    card.update(overall=report["overall"], defect_items=report["defect_items"],
                false_positives=report["false_positives_total"], a_grade_fp=report["a_grade_false_positives"])
    if name == "dev":
        card["missed"] = [{k: row.get(k) for k in ("doc", "type", "target", "credit", "how")}
                          for row in report["items"] if row["credit"] < 1]
    return card


def render(card: Dict[str, Any]) -> str:
    calls = ", ".join(f"{name} {row['calls']}회(실패 {row['failed']}) {'/'.join(row['models'])}"
                      for name, row in card["models"].items()) or "모델 호출 없음"
    cost = round(sum(row["cost_usd"] for row in card["models"].values()), 2)
    tail = f"  - 모델: {calls}\n  - 보고된 비용 합계 ${cost}, {card['seconds']}초, 제품 {card['product_ref'] or '현재 커밋'}"
    if card["status"] != "MEASURED":
        return f"{card['set']}: {card['status']} — {card['reason']}\n{tail}"
    lines = [f"{card['set']}: {card['overall']} (결함 {card['defect_items']}건, 확인 오탐 {card['false_positives']}, "
             f"A등급 오탐 {card['a_grade_fp']})", tail]
    lines += [f"  - 놓침 {m['doc']} {m['type']} {m['credit']}: {m['target'][:60]}" for m in card.get("missed", [])]
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--set", required=True, help="dev, holdout 또는 은퇴 세트 이름")
    parser.add_argument("--product-ref", default="", help="제품 코드를 바꿔 넣은 커밋(기록용)")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    testset = set_path(args.set)
    if not (testset / "ground_truth.json").is_file():
        print(f"세트를 찾지 못했다: {args.set}")
        return 3
    missing = missing_conditions()
    if missing:
        print(f"{args.set}: NOT_MEASURED — 실행 조건이 없다({', '.join(missing)})")
        return 3
    from scripts import eval_testset

    started = time.monotonic()
    try:
        result = eval_testset.run_pipeline(testset)
        report = eval_testset.score(result, testset, db_available=True)
    except Exception as exc:  # 공개 로그에 서면 내용이 섞이지 않게 종류만 적는다
        print(f"{args.set}: NOT_MEASURED — 실행 오류({type(exc).__name__})")
        return 0
    card = build_card(args.set, result, report, seconds=time.monotonic() - started, product_ref=args.product_ref)
    if args.out:
        args.out.write_text(json.dumps(card, ensure_ascii=False, indent=1), encoding="utf-8")
    print(render(card))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
