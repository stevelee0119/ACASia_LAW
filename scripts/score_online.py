"""완전 온라인 채점 (평가 에이전트 소관, 보호 경로). TK-282, 2027-01-01 사용자 지시.

공식 법령·판례 DB와 AI 모델 3종을 모두 켜고, 오프라인 성적표와 같은 시험문서·같은 채점기로 잰다. 운영에서 실제로 도는
경로(인용 대조, 모델 판정)의 성능을 보는 지표다. 오프라인·공식 DB 점수와 조건이 다르므로 증감으로 비교하지 않는다.

- 모델 응답은 실행마다 달라질 수 있다. 하한 게이트가 아니라 추이 지표로만 쓴다(한 번의 차이를 개선·회귀로 적지 않는다).
- 공식 DB 조회가 실패한 문서가 있으면 그 문서만 다시 돌려 결과를 바꿔 넣는다(두 번까지). 실패는 대개 일시 장애다
  (같은 세트를 다시 돌리면 0건). 전체 검사를 마쳐야 점수이므로, 다시 돌린 뒤에도 실패가 남으면 그 점수는
  참고값으로만 적고(MEASURED_WITH_GAPS) 남은 실패가 5%를 넘으면 점수를 내지 않는다(NOT_MEASURED).
- 모델 공급자 셋 중 성공한 호출이 없는 곳이 있으면 점수를 내지 않는다.
- 공식 DB에 닿을 때만 모델을 부른다. 시작 전과 다시 돌리기 전에 짧은 조회를 다섯 번 보내 네 번 이상 답해야 진행한다.
  몇 분을 기다려도 닿지 않으면 모델을 부르지 않고 끝낸다(종료 코드 4). 조회가 통째로 막힌 채 돌면 돈만 쓰고
  점수가 나오지 않기 때문이다(2027-01-01 holdout: 조회 42건 모두 시간 초과, 30분).
- 과장·단정 모델 판정(TK-281)을 켠 실행이면 그 지적의 수, 정답과 맞은 수, 정답 밖의 수, 그 지적을 뺀 점수를 함께 적는다.
- 개발 세트만 놓친 항목을 보인다. 홀드아웃·은퇴 세트는 총점·오탐만 낸다(EVALUATION_GOVERNANCE_TWO_TIER 2-A).
- 서면 내용·모델 응답은 출력하지 않는다. 모델 이름, 호출 수, 실패 수, 비용 합계만 적는다.
사용: python scripts/score_online.py --set dev --out online.json
종료 코드: 0 측정 또는 미측정(사유 출력), 3 실행 조건 부족
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.parse
import urllib.request
import time
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.score_official_db import SOURCE, set_path  # noqa: E402

GAP_LIMIT = 0.05
RERUN_ROUNDS = 2
EXIT_SOURCE_DOWN = 4
SOURCE_WAITS = (60, 120, 180, 240)     # 닿지 않을 때 다시 확인하기 전 기다리는 시간(초)
OVERCLAIM_RULE = "OVR.MODEL_CONSENSUS"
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
                                                           "cost_usd": 0.0, "errors": defaultdict(int)})
    for item in executions or []:
        row = rows[str(item.get("provider") or "-")]
        row["calls"] += 1
        row["failed"] += 0 if item.get("ok") else 1
        row["reused"] += 1 if item.get("reused") else 0
        if item.get("model"):
            row["models"].add(str(item["model"]))
        row["cost_usd"] += float(item.get("cost_usd") or 0.0)
        if not item.get("ok"):
            row["errors"][error_code(item.get("error"))] += 1
    return {name: {**row, "models": sorted(row["models"]), "cost_usd": round(row["cost_usd"], 4),
                   "errors": dict(sorted(row["errors"].items()))}
            for name, row in sorted(rows.items())}


def error_code(error: Any) -> str:
    """실패 사유에서 부호만 남긴다(대문자 부호나 HTTP 상태). 문장은 서면 내용이 섞일 수 있어 싣지 않는다."""
    text = str(error or "")
    found = re.search(r"\b[A-Z][A-Z0-9_]{4,40}\b", text) or re.search(r"\bHTTP \d{3}\b|\b[1-5]\d{2}\b", text)
    return found.group(0) if found else "OTHER"


def _lookup_statuses(document: Dict[str, Any]) -> List[str]:
    """한 문서의 공식 DB 조회 상태들(제품의 실행 집계와 같은 기록을 읽는다)."""
    out = []
    for verdict in (document.get("engine_data") or {}).get("legal_verdicts") or []:
        for request in (verdict.get("source_lookup") or {}).get("requests") or []:
            adapter = str(request.get("adapter") or "").split("/")[-1].split("?")[0].strip()
            if adapter == SOURCE:
                out.append(str(request.get("status") or "UNKNOWN").split(".")[-1])
    return out


def _document_key(document: Dict[str, Any]) -> str:
    from scripts import eval_testset

    return eval_testset.doc_key(document.get("filename") or document.get("document_id") or "")


def failed_lookup_documents(result: Dict[str, Any]) -> set:
    return {_document_key(d) for d in result.get("documents") or [] if any(s != "READY" for s in _lookup_statuses(d))}


def probe_source() -> bool:
    """공식 DB에 짧은 조회 하나를 보내 답이 오는지 본다. 주소와 인증값은 어디에도 찍지 않는다."""
    query = urllib.parse.urlencode({"OC": os.getenv("LV_LAW_GO_KR_OC", ""), "target": "law", "type": "XML",
                                    "query": "민법", "display": "1"})
    try:
        request = urllib.request.Request("https://www.law.go.kr/DRF/lawSearch.do?" + query)
        with urllib.request.urlopen(request, timeout=20) as response:
            return b"<totalCnt>" in response.read(4000)
    except Exception:
        return False


def source_ready(probe: Any = probe_source, pause: Any = time.sleep, tries: int = 5, need: int = 4) -> bool:
    answered = 0
    for index in range(tries):
        answered += bool(probe())
        if index + 1 < tries:
            pause(2)
    return answered >= need


def wait_for_source(ready: Any = source_ready, pause: Any = time.sleep) -> bool:
    """닿을 때까지 몇 분 기다린다. 끝내 닿지 않으면 False."""
    for seconds in (*SOURCE_WAITS, None):
        if ready():
            return True
        if seconds is not None:
            pause(seconds)
    return False


def complete_lookups(result: Dict[str, Any], rerun: Any, ready: Any = lambda: True) -> Dict[str, Any]:
    """조회가 실패한 문서만 다시 돌려 결과를 바꿔 넣는다. 다시 돌린 모델 호출도 비용에 합산한다."""
    info: Dict[str, Any] = {"rounds": 0, "documents": 0}
    for _ in range(RERUN_ROUNDS):
        failed = failed_lookup_documents(result)
        if not failed:
            break
        if not ready():  # 닿지 않는데 다시 돌리면 모델 비용만 든다
            info["source_down"] = True
            break
        info["rounds"] += 1
        info["documents"] += len(failed)
        try:
            again = rerun(failed)
        except Exception:  # 다시 돌리다 난 오류로 첫 결과까지 버리지 않는다
            break
        fresh = {_document_key(d): d for d in again.get("documents") or []}
        result["documents"] = [fresh.get(_document_key(d), d) for d in result.get("documents") or []]
        result["model_executions"] = (result.get("model_executions") or []) + (again.get("model_executions") or [])
    result["lookup_reruns"] = info
    return result


def lookup_summary(result: Dict[str, Any]) -> Dict[str, Any]:
    """공식 DB 조회 수와 실패 수(상태 이름별). 문서별 기록이 있으면 그것으로, 없으면 실행 집계로 센다."""
    statuses = [s for d in result.get("documents") or [] for s in _lookup_statuses(d)]
    if statuses:
        failed: Dict[str, int] = {}
        for status in statuses:
            if status != "READY":
                failed[status] = failed.get(status, 0) + 1
        return {"requests": len(statuses), "failed": sum(failed.values()), "by_status": dict(sorted(failed.items()))}
    manifest = result.get("run_manifest") or {}
    lookup = ((manifest.get("source_lookup_summary") or {}).get("adapters") or {}).get(SOURCE) or {}
    failed = {k: v for k, v in (lookup.get("by_status") or {}).items() if k != "READY" and v}
    return {"requests": int(lookup.get("requests") or 0), "failed": sum(failed.values()), "by_status": failed}


def purpose_summary(executions: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """용도(입력 계약 이름)별 호출 수·실패·비용·응답 시간 합. 기능 하나가 더 쓰는 비용을 가르는 데 쓴다."""
    rows: Dict[str, Dict[str, Any]] = defaultdict(lambda: {"calls": 0, "failed": 0, "cost_usd": 0.0, "seconds": 0.0})
    for item in executions or []:
        purpose = str(item.get("purpose") or "")
        row = rows[purpose if re.fullmatch(r"[A-Za-z0-9_.:-]{1,48}", purpose) else "other"]
        row["calls"] += 1
        row["failed"] += 0 if item.get("ok") else 1
        row["cost_usd"] += float(item.get("cost_usd") or 0.0)
        row["seconds"] += float(item.get("latency_ms") or 0) / 1000
    return {name: {**row, "cost_usd": round(row["cost_usd"], 4), "seconds": round(row["seconds"], 1)}
            for name, row in sorted(rows.items())}


_BLOCK = re.compile(r"^INPUT_PRIVACY_BLOCKED (\[[A-Za-z0-9_:/,.-]{1,120}\])?.*?stage=([A-Za-z0-9_.:-]{1,48})")


def privacy_blocks(executions: List[Dict[str, Any]]) -> Dict[str, int]:
    """보내기 전 개인정보 검사에서 막힌 호출을 단계와 사유 부호별로 센다. 제품이 만든 안전 요약만 옮긴다."""
    out: Dict[str, int] = defaultdict(int)
    for item in executions or []:
        error = str(item.get("error") or "")
        if not error.startswith("INPUT_PRIVACY_BLOCKED"):
            continue
        found = _BLOCK.match(error)
        out[f"{found.group(2) if found else 'unknown'} {(found.group(1) if found else None) or '[OTHER]'}"] += 1
    return dict(sorted(out.items()))


_BLOCK_KINDS = re.compile(r"types=([A-Z][A-Z0-9_]{1,31}:\d{1,6}(?:,[A-Z][A-Z0-9_]{1,31}:\d{1,6}){0,15});")
_BLOCK_PATHS = re.compile(r"paths=([A-Za-z0-9_.\[\]()+,-]{1,200});")


def privacy_block_kinds(executions: List[Dict[str, Any]]) -> Dict[str, int]:
    """막힌 호출에서 남은 검출의 종류와 자리(칸 이름)를 센다(TK-285). 제품이 만든 안전 요약의 부호만 옮기고 글은 옮기지 않는다."""
    out: Dict[str, int] = defaultdict(int)
    for item in executions or []:
        error = str(item.get("error") or "")
        if not error.startswith("INPUT_PRIVACY_BLOCKED"):
            continue
        kinds, paths = _BLOCK_KINDS.search(error), _BLOCK_PATHS.search(error)
        if kinds or paths:
            out[f"{kinds.group(1) if kinds else '-'} @ {paths.group(1) if paths else '-'}"] += 1
    return dict(sorted(out.items()))


def lookup_problem(lookup: Dict[str, Any]) -> Optional[str]:
    if not lookup["requests"]:
        return "공식 DB 조회 기록이 없다"
    if lookup["failed"] > lookup["requests"] * GAP_LIMIT:
        return f"공식 DB 조회 {lookup['requests']}건 중 {lookup['failed']}건 실패({lookup['by_status']})"
    return None


def overclaim_summary(result: Dict[str, Any], report: Dict[str, Any], testset: Path, *,
                      reveal: bool = False) -> Optional[Dict[str, Any]]:
    """과장·단정 모델 판정을 돌린 실행이면 그 지적을 센다. 같은 실행에서 그 지적만 빼고 다시 채점해 기여를 가른다."""
    from scripts import eval_testset

    reviews = [(d.get("engine_data") or {}).get("overclaim_review") for d in result.get("documents") or []]
    reviews = [r for r in reviews if isinstance(r, dict)]
    if not reviews:
        return None
    gt = json.loads((testset / "ground_truth.json").read_text(encoding="utf-8"))["documents"]
    spec = json.loads((testset / "match_spec.json").read_text(encoding="utf-8"))["tokens"]
    is_ours = lambda f: (f.get("confidence_features") or {}).get("rule_id") == OVERCLAIM_RULE  # noqa: E731
    counts = {"findings": 0, "on_control_docs": 0, "matched_answer": 0, "matched_trap": 0, "beyond_answer": 0}
    listed: List[Dict[str, Any]] = []
    for document in result.get("documents") or []:
        key = eval_testset.doc_key(document.get("filename") or document.get("document_id"))
        meta = gt.get(key)
        for finding in [f for f in document.get("findings") or [] if is_ours(f)]:
            counts["findings"] += 1
            if meta is None:
                continue
            counts["on_control_docs"] += str(meta.get("expected") or "").upper() == "PASS"
            text = eval_testset.finding_text(finding)
            hits = [meta["items"][i][0] for i, groups in enumerate(spec[key])
                    if groups and eval_testset.matches(text, groups) == len(groups)
                    and eval_testset.type_allowed(meta["items"][i][0], finding)]
            where = ("matched_answer" if any(kind != "FP-TRAP" for kind in hits) else
                     "matched_trap" if hits else "beyond_answer")
            counts[where] += 1
            if reveal:  # 공개된 개발 세트에서만 문장을 적는다(정답 밖 지적이 맞는 지적인지 사람이 읽고 가리기 위해)
                features = finding.get("confidence_features") or {}
                listed.append({"doc": key, "where": where, "kinds": features.get("kinds") or [],
                               "agreeing": features.get("agreeing_models"), "answering": features.get("answering_models"),
                               "sentence": ((finding.get("evidence") or [{}])[0].get("excerpt") or "")[:200]})
    stripped = json.loads(json.dumps(result, ensure_ascii=False, default=str))
    for document in stripped.get("documents") or []:
        document["findings"] = [f for f in document.get("findings") or [] if not is_ours(f)]
    without = eval_testset.score(stripped, testset, db_available=True)
    return {**counts, "listed": listed, "mode": reviews[0].get("mode"), "documents_reviewed": sum(r.get("status") == "REVIEWED" for r in reviews),
            "documents": len(reviews), "sentences": sum(int(r.get("sentences") or 0) for r in reviews),
            "single_votes": sum(int(r.get("single_votes") or 0) for r in reviews),
            "duplicates": sum(int(r.get("duplicates") or 0) for r in reviews),
            "overall_without": without["overall"], "overall_with": report["overall"]}


def model_problem(models: Dict[str, Dict[str, Any]]) -> Optional[str]:
    """세 공급자 모두 성공한 호출이 있어야 '모델 3종을 켠 측정'이다."""
    dead = [name for name in PROVIDERS if (models.get(name) or {}).get("calls", 0) - (models.get(name) or {}).get("failed", 0) <= 0]
    return f"성공한 호출이 없는 모델 공급자: {', '.join(dead)}" if dead else None


def build_card(name: str, result: Dict[str, Any], report: Dict[str, Any], *, seconds: float = 0.0,
               product_ref: str = "", testset: Optional[Path] = None) -> Dict[str, Any]:
    models = model_summary(result.get("model_executions") or [])
    lookup = lookup_summary(result)
    card: Dict[str, Any] = {"set": name, "condition": "공식 DB 켬, AI 모델 3종 켬", "status": "MEASURED", "reason": None,
                            "product_ref": product_ref, "overall": None, "models": models, "lookup": lookup,
                            "privacy_blocks": privacy_blocks(result.get("model_executions") or []),
                            "privacy_block_kinds": privacy_block_kinds(result.get("model_executions") or []),
                            "by_purpose": purpose_summary(result.get("model_executions") or []),
                            "reruns": result.get("lookup_reruns") or {"rounds": 0, "documents": 0},
                            "seconds": round(seconds)}
    problem = lookup_problem(lookup) or model_problem(models)
    if problem:
        return {**card, "status": "NOT_MEASURED", "reason": problem}
    if lookup["failed"]:
        card["status"] = "MEASURED_WITH_GAPS"
        card["reason"] = (f"참고값 — 공식 DB 조회 {lookup['requests']}건 중 {lookup['failed']}건이 다시 돌린 뒤에도 실패"
                          "(그 인용은 검사하지 못했으므로 전체 검사를 마친 점수가 아니다)")
    if testset is not None:
        card["overclaim"] = overclaim_summary(result, report, testset, reveal=name == "dev")
    card.update(overall=report["overall"], defect_items=report["defect_items"],
                false_positives=report["false_positives_total"], a_grade_fp=report["a_grade_false_positives"])
    if name == "dev":
        card["missed"] = [{k: row.get(k) for k in ("doc", "type", "target", "credit", "how")}
                          for row in report["items"] if row["credit"] < 1]
    return card


def render(card: Dict[str, Any]) -> str:
    def failures(row: Dict[str, Any]) -> str:
        codes = ", ".join(f"{code} {n}" for code, n in (row.get("errors") or {}).items())
        return f"실패 {row['failed']}" + (f": {codes}" if codes else "")

    calls = ", ".join(f"{name} {row['calls']}회({failures(row)}) {'/'.join(row['models'])}"
                      for name, row in card["models"].items()) or "모델 호출 없음"
    cost = round(sum(row["cost_usd"] for row in card["models"].values()), 2)
    reruns = card.get("reruns") or {}
    again = f", 조회 실패 문서 다시 돌림 {reruns['documents']}건({reruns['rounds']}회)" if reruns.get("rounds") else ""
    if reruns.get("source_down"):
        again += ", 공식 DB에 닿지 않아 다시 돌리지 못함"
    tail = (f"  - 모델: {calls}\n  - 공식 DB 조회 {card['lookup']['requests']}건 중 실패 {card['lookup']['failed']}건{again}\n"
            f"  - 보고된 비용 합계 ${cost}, {card['seconds']}초, 제품 {card['product_ref'] or '현재 커밋'}")
    if card.get("by_purpose"):
        tail += "\n  - 용도별(공급자 합계): " + ", ".join(
            f"{name} {row['calls']}회 ${row['cost_usd']} {row['seconds']}초" + (f"(실패 {row['failed']})" if row["failed"] else "")
            for name, row in card["by_purpose"].items())
    blocks = card.get("privacy_blocks") or {}
    if blocks:
        tail += (f"\n  - 보내기 전 개인정보 검사에서 막힌 호출 {sum(blocks.values())}회(그 단계의 모델 검토는 하지 못함): "
                 + ", ".join(f"{name} {n}" for name, n in blocks.items()))
        kinds = card.get("privacy_block_kinds") or {}
        if kinds:
            tail += "\n  - 막힌 호출에 남은 검출(종류:건수 @ 자리): " + ", ".join(f"{name} ×{n}" for name, n in kinds.items())
    if card["status"] == "NOT_MEASURED":
        return f"{card['set']}: {card['status']} — {card['reason']}\n{tail}"
    lines = [f"{card['set']}: {card['overall']} (결함 {card['defect_items']}건, 확인 오탐 {card['false_positives']}, "
             f"A등급 오탐 {card['a_grade_fp']})" + (f" — {card['status']}: {card['reason']}" if card["reason"] else ""), tail]
    over = card.get("overclaim")
    if over:
        lines.append(f"  - 과장·단정 모델 판정({over['mode']}): 검토 문서 {over['documents_reviewed']}/{over['documents']}, "
                     f"문장 {over['sentences']}개, 지적 {over['findings']}건(정답과 맞음 {over['matched_answer']}, "
                     f"정답 밖 {over['beyond_answer']}, 함정 {over['matched_trap']}, 대조 문서 {over['on_control_docs']}), "
                     f"한 곳만 짚어 버린 것 {over['single_votes']}, 규칙과 겹쳐 뺀 것 {over['duplicates']}, "
                     f"이 지적을 뺀 점수 {over['overall_without']}")
        label = {"matched_answer": "정답과 맞음", "matched_trap": "함정", "beyond_answer": "정답 밖"}
        for item in over.get("listed") or []:
            lines.append(f"    · {item['doc']} {label[item['where']]} ({'·'.join(item['kinds'])}, "
                         f"{item['agreeing']}/{item['answering']}): {item['sentence']}")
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

    if not wait_for_source():
        print(f"{args.set}: NOT_MEASURED — 공식 DB에 닿지 않는다(모델을 부르지 않고 끝냄). 다른 실행기에서 다시 돌린다")
        return EXIT_SOURCE_DOWN
    started = time.monotonic()
    try:
        result = complete_lookups(eval_testset.run_pipeline(testset),
                                  lambda keys: eval_testset.run_pipeline(testset, only=set(keys)), ready=wait_for_source)
        report = eval_testset.score(result, testset, db_available=True)
    except Exception as exc:  # 공개 로그에 서면 내용이 섞이지 않게 종류만 적는다
        print(f"{args.set}: NOT_MEASURED — 실행 오류({type(exc).__name__})")
        return 0
    card = build_card(args.set, result, report, seconds=time.monotonic() - started, product_ref=args.product_ref,
                      testset=testset)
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
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
