#!/usr/bin/env python3
"""규칙별 성적표 — 규칙마다 득점·확인 오탐·정답지 밖 지적을 세고, 그 규칙을 뺐을 때의 점수 변화를 잰다.

구조 개편 계획(docs/architecture/REFACTORING_PLAN.md 4.2절)의 '바꾸기' 단계 수용 기준이다.
채점기(scripts/eval_testset.py)와 같은 규칙으로 지적 하나하나를 분류하고, 분류 합계를 채점기와 검산한다.

  python scripts/rule_scorecard.py run --out 성적표.json          # 여덟 세트를 오프라인으로 돌려 성적표를 만든다
  python scripts/rule_scorecard.py compare 앞.json 뒤.json         # 규칙별 변화와 합격 여부

- 은퇴·holdout 세트는 규칙별 건수만 다룬다(문장·항목 없음). 표는 은퇴 세트를 합쳐서 낸다.
- 오프라인 값이다. 모델·공식 DB가 만드는 지적은 이 표에 없다.
- compare의 합격 기준: 세트별 종합점수 하락 0, 규칙별 확인 오탐 증가 0, 규칙별 득점 감소 0.
"""
from __future__ import annotations

import argparse
import copy
import json
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

SETS = {
    "dev": "tests/fixtures/legal_verifier_testset",
    "holdout": "tests/fixtures/holdout",
}
RETIRED_ROOT = "tests/fixtures/retired_sealed"
COLUMNS = ("지적", "득점", "확인 오탐", "A 오탐", "정답지 밖", "비주장", "채점 제외")


def testsets(root: Path = ROOT) -> Dict[str, Path]:
    out = {name: root / rel for name, rel in SETS.items()}
    retired = root / RETIRED_ROOT
    for path in sorted(retired.iterdir()) if retired.is_dir() else []:
        if (path / "ground_truth.json").is_file():
            out[path.name] = path
    return out


def rule_of(finding: Dict[str, Any]) -> str:
    features = finding.get("confidence_features") or {}
    return str(finding.get("rule_id") or features.get("rule_id") or f"(없음):{finding.get('type')}")


def categorized(result: Dict[str, Any], testset: Path) -> Iterable[Tuple[Dict[str, Any], str, str]]:
    """지적마다 (지적, 갈래, 오탐의 자리)를 낸다. 채점기와 같은 순서로 갈래를 정한다:
    채점 제외 → 비주장 → 대조 문서 오탐 → 득점 → 함정 오탐 → 정답지 밖. 오탐의 자리는 '대조 문서'·'함정'·''."""
    from scripts import eval_testset as E

    truth = json.loads((testset / "ground_truth.json").read_text(encoding="utf-8"))
    spec = json.loads((testset / "match_spec.json").read_text(encoding="utf-8"))["tokens"]
    by_doc: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for document in result.get("documents", []):
        by_doc[E.doc_key(document.get("filename") or document.get("document_id"))] += document.get("findings") or []
    for finding in result.get("project_findings") or []:
        owner = next((E.doc_key(d.get("filename", "")) for d in result.get("documents", [])
                      if d.get("document_id") == finding.get("document_id")), None)
        if owner:
            by_doc[owner].append(finding)
    for doc, meta in truth["documents"].items():
        items, groups_list = meta["items"], spec[doc]
        control = str(meta.get("expected") or "").upper() == "PASS"
        for finding in by_doc.get(doc, []):
            if str(finding.get("type") or "").split(".")[-1] in E.NOT_EVALUATED_TYPES:
                yield finding, "채점 제외", ""
                continue
            if not E.is_defect_claim(finding):
                yield finding, "비주장", ""
                continue
            text = E.finding_text(finding)
            full = [(E.matches(text, groups), index) for index, groups in enumerate(groups_list)
                    if groups and E.type_allowed(items[index][0], finding) and E.matches(text, groups) == len(groups)]
            target = max(full, key=lambda pair: (pair[0], items[pair[1]][0] != "FP-TRAP"))[1] if full else -1
            trap = target >= 0 and items[target][0] == "FP-TRAP"
            if control and E.is_control_false_positive(finding) and not trap:
                yield finding, "확인 오탐", "대조 문서"
            elif target >= 0 and not trap:
                yield finding, "득점", ""
            elif trap:
                yield finding, "확인 오탐", "함정"
            else:
                yield finding, "정답지 밖", ""


def classify(result: Dict[str, Any], testset: Path) -> Dict[str, Dict[str, int]]:
    """규칙마다 갈래별 지적 수."""
    out: Dict[str, Dict[str, int]] = defaultdict(lambda: {column: 0 for column in COLUMNS})
    for finding, column, _ in categorized(result, testset):
        row = out[rule_of(finding)]
        row["지적"] += 1
        row[column] += 1
        if column == "확인 오탐":
            row["A 오탐"] += int(str(finding.get("evidence_grade")) == "A")
    return {rule: dict(row) for rule, row in out.items()}


# 값이 엔진이 붙인 이름표인 칸(문서의 글이 아니다). 이 칸만 값째로 센다.
LABEL_FEATURES = frozenset({"verdict_label", "closest", "holding_direction", "claim_direction"})


def _flat_features(features: Any, prefix: str = "") -> Iterable[Tuple[str, Any]]:
    if not isinstance(features, dict):
        return
    for key, value in features.items():
        if isinstance(value, dict):
            yield from _flat_features(value, f"{prefix}{key}.")
        else:
            yield f"{prefix}{key}", value


def false_positive_profile(result: Dict[str, Any], testset: Path) -> List[str]:
    """확인 오탐을 낸 규칙마다 그 지적들의 집계: 자리·등급·상태와, 참·거짓·수·이름표 칸의 분포.
    글이 든 칸은 세지 않는다(봉인 세트의 글을 기록에 남기지 않는다)."""
    groups: Dict[str, List[Tuple[Dict[str, Any], str]]] = defaultdict(list)
    for finding, column, place in categorized(result, testset):
        if column == "확인 오탐":
            groups[rule_of(finding)].append((finding, place))
    lines = []
    for rule, rows in sorted(groups.items()):
        counts: Dict[str, Dict[str, int]] = defaultdict(lambda: defaultdict(int))
        numbers: Dict[str, List[float]] = defaultdict(list)
        for finding, place in rows:
            counts["자리"][place] += 1
            counts["등급"][str(finding.get("evidence_grade"))] += 1
            counts["상태"][str(finding.get("status")).split(".")[-1]] += 1
            for key, value in _flat_features(finding.get("confidence_features")):
                if isinstance(value, bool) or value is None:
                    counts[key][str(value)] += 1
                elif isinstance(value, (int, float)):
                    numbers[key].append(float(value))
                elif isinstance(value, str) and key.split(".")[-1] in LABEL_FEATURES and len(value) <= 40:
                    counts[key][value] += 1
        parts = [f"{key} " + "·".join(f"{name} {count}" for name, count in sorted(values.items()))
                 for key, values in counts.items()]
        parts += [f"{key} {min(values):.2f}~{max(values):.2f}" for key, values in sorted(numbers.items())]
        lines.append(f"  - {rule} {len(rows)}건의 집계: " + " | ".join(parts))
    return lines


def false_positive_line(result: Dict[str, Any], testset: Path) -> str:
    """확인 오탐을 낸 규칙과 건수 한 줄(채점 도구의 요약에 붙인다). 규칙 이름과 수만 적는다."""
    rows = {rule: row["확인 오탐"] for rule, row in classify(result, testset).items() if row["확인 오탐"]}
    if not rows:
        return "  - 확인 오탐을 낸 규칙: 없음"
    return "  - 확인 오탐을 낸 규칙: " + ", ".join(f"{rule} {count}" for rule, count in sorted(rows.items()))


def without(result: Dict[str, Any], rule: str) -> Dict[str, Any]:
    trimmed = copy.copy(result)
    trimmed["documents"] = [dict(d, findings=[f for f in d.get("findings") or [] if rule_of(f) != rule])
                            for d in result.get("documents", [])]
    trimmed["project_findings"] = [f for f in result.get("project_findings") or [] if rule_of(f) != rule]
    return trimmed


def card_for(result: Dict[str, Any], testset: Path) -> Dict[str, Any]:
    from scripts import eval_testset as E

    base = E.score(result, testset, db_available=False)
    counts = classify(result, testset)
    # 검산: 분류 합계가 채점기와 같아야 한다
    scored = sum(v["true_positive_findings"] for v in base["per_document"].values())
    wrong = sum(v["false_positive_findings"] for v in base["per_document"].values())
    mine = (sum(c["득점"] for c in counts.values()), sum(c["확인 오탐"] + c["정답지 밖"] for c in counts.values()))
    if (scored, wrong) != mine or sum(c["확인 오탐"] for c in counts.values()) != base["false_positives_total"]:
        raise RuntimeError(f"분류 합계가 채점기와 다르다: {testset.name} 채점기 {(scored, wrong)} / 분류 {mine}")
    rules = {}
    for rule, row in counts.items():
        delta = 0.0
        if row["득점"] or row["확인 오탐"] or row["비주장"]:
            delta = round(E.score(without(result, rule), testset, db_available=False)["overall"] - base["overall"], 1)
        rules[rule] = dict(row, **{"빼면": delta})
    return {"overall": base["overall"], "false_positives": base["false_positives_total"], "rules": rules}


def build(sets: Optional[Dict[str, Path]] = None, *, results_dir: Optional[Path] = None) -> Dict[str, Any]:
    from scripts import eval_testset as E

    card: Dict[str, Any] = {}
    for name, testset in (sets or testsets()).items():
        saved = results_dir / f"{name}.json" if results_dir else None
        if saved and saved.is_file():
            result = json.loads(saved.read_text(encoding="utf-8"))
        else:
            result = E.run_pipeline(testset)
            if saved:
                saved.parent.mkdir(parents=True, exist_ok=True)
                saved.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
        card[name] = card_for(result, testset)
        print(f"  {name}: 종합 {card[name]['overall']} · 규칙 {len(card[name]['rules'])}", file=sys.stderr, flush=True)
    return card


def _public(name: str) -> bool:
    return name == "dev"


def merged(card: Dict[str, Any]) -> Dict[str, Dict[str, Dict[str, float]]]:
    """규칙 → {'dev': 줄, '그 밖': 줄}. dev가 아닌 세트는 합쳐서 낸다."""
    out: Dict[str, Dict[str, Dict[str, float]]] = defaultdict(
        lambda: {"dev": defaultdict(float), "그 밖": defaultdict(float)})
    for name, entry in card.items():
        side = "dev" if _public(name) else "그 밖"
        for rule, row in entry["rules"].items():
            for key, value in row.items():
                out[rule][side][key] += value
    return out


def summary(card: Dict[str, Any]) -> Dict[str, Any]:
    rules = merged(card)
    total: Dict[str, float] = defaultdict(float)
    for sides in rules.values():
        for row in sides.values():
            for key in COLUMNS:
                total[key] += row.get(key, 0)
    return {
        "세트별 종합": {name: entry["overall"] for name, entry in card.items()},
        "규칙 수": len(rules),
        "자동 이름 규칙 수": sum(1 for rule in rules if _auto_named(rule)),
        "합계": {key: int(total[key]) for key in COLUMNS},
        "빼면 오르는 규칙": sorted(rule for rule, sides in rules.items()
                              if any(row.get("빼면", 0) > 0 for row in sides.values())),
    }


def _auto_named(rule: str) -> bool:
    """`엔진:유형` 꼴의 자동 이름인가(지적을 만든 쪽이 이름을 붙이지 않은 것)."""
    if rule.startswith("(없음):"):
        return True
    engine, _, kind = rule.partition(":")
    return bool(kind) and "." not in kind and kind.isupper() and (engine.islower() or "_engine" in engine)


def compare(before: Dict[str, Any], after: Dict[str, Any]) -> List[str]:
    """합격 기준을 어긴 줄. 비어 있으면 합격."""
    problems: List[str] = []
    for name in sorted(set(before) | set(after)):
        if name not in before or name not in after:
            problems.append(f"{name}: 한쪽에만 있는 세트")
            continue
        if after[name]["overall"] < before[name]["overall"]:
            problems.append(f"{name}: 종합 {before[name]['overall']} → {after[name]['overall']}")
    old, new = merged(before), merged(after)
    for rule in sorted(set(old) | set(new)):
        for side in ("dev", "그 밖"):
            was = old.get(rule, {}).get(side, {})
            now = new.get(rule, {}).get(side, {})
            if now.get("확인 오탐", 0) > was.get("확인 오탐", 0):
                problems.append(f"{rule} [{side}]: 확인 오탐 {int(was.get('확인 오탐', 0))} → {int(now.get('확인 오탐', 0))}")
            if now.get("득점", 0) < was.get("득점", 0):
                problems.append(f"{rule} [{side}]: 득점 {int(was.get('득점', 0))} → {int(now.get('득점', 0))}")
    return problems


def changes(before: Dict[str, Any], after: Dict[str, Any]) -> List[str]:
    """규칙별로 달라진 칸 전부(합격 여부와 무관하게 보여 준다)."""
    lines: List[str] = []
    old, new = merged(before), merged(after)
    for rule in sorted(set(old) | set(new)):
        for side in ("dev", "그 밖"):
            was = old.get(rule, {}).get(side, {})
            now = new.get(rule, {}).get(side, {})
            moved = [f"{key} {int(was.get(key, 0))}→{int(now.get(key, 0))}" for key in COLUMNS
                     if was.get(key, 0) != now.get(key, 0)]
            if moved:
                lines.append(f"{rule} [{side}]: " + ", ".join(moved))
    return lines


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run")
    run.add_argument("--out", required=True)
    run.add_argument("--results-dir", help="파이프라인 결과를 두는 폴더(있으면 다시 돌리지 않는다). 저장소 밖에 둔다.")
    cmp_cmd = sub.add_parser("compare")
    cmp_cmd.add_argument("before")
    cmp_cmd.add_argument("after")
    args = parser.parse_args(argv)

    if args.command == "run":
        card = build(results_dir=Path(args.results_dir) if args.results_dir else None)
        Path(args.out).write_text(json.dumps(card, ensure_ascii=False, indent=1), encoding="utf-8")
        print(json.dumps(summary(card), ensure_ascii=False, indent=1))
        return 0

    before = json.loads(Path(args.before).read_text(encoding="utf-8"))
    after = json.loads(Path(args.after).read_text(encoding="utf-8"))
    moved = changes(before, after)
    print(f"달라진 규칙 줄: {len(moved)}")
    for line in moved:
        print("  " + line)
    problems = compare(before, after)
    if not problems:
        print("합격: 종합 하락 0 · 확인 오탐 증가 0 · 득점 감소 0")
        return 0
    print(f"불합격: {len(problems)}건")
    for line in problems:
        print("  " + line)
    return 1


if __name__ == "__main__":
    sys.exit(main())
