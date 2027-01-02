"""확인 실측 — 현행 법령의 공식 이름을 문장에 넣었을 때 인용 추출이 이름을 온전히 뽑는지 센다(평가 측 도구).

배경: 법령 이름의 시작을 낱말의 끝 글자로 정하는 규칙 때문에, 띄어 쓴 실제 법령명이 잘리는 꼴을 지어낸 글에서
확인했다(docs/architecture/TECH_STACK_REVIEW.md 2절). 이 도구는 그 결함이 현행 법령 목록에서 얼마나 넓은지를 잰다.
공식 법령명 색인을 공용 자료로 들일지 정하기 전의 확인 실측이며, 제품 코드를 바꾸지 않는다.

잰 것: 국가법령정보 목록 API(lawSearch, target=law)의 현행 법령 이름마다 문장 틀 셋에 낫표 없이 넣고
`extract_from_text`가 뽑은 이름을 공식 이름과 견준다(공백 무시).
- 온전: 같은 이름 하나가 뽑힘 / 잘림: 이름의 뒷부분만 / 넘침: 앞 낱말이 이름에 붙음 / 못 뽑음 / 다름
못 재는 것: 잘린 이름이 온라인 검증에서 실제로 어떤 지적이 되는지(완전 온라인 채점에서 따로 본다).

사용: LV_LAW_GO_KR_OC와 LV_ALLOW_NETWORK=1이 있는 곳에서
  python scripts/measure_law_name_boundary.py --out law-name-boundary.json [--max-pages N]
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any, Dict, Iterable, List

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

FRAMES = (
    "피고는 {x} 제5조를 위반하였습니다.",
    "{x} 제5조는 이를 정하고 있습니다.",
    "원고의 주장과 달리 {x} 제5조가 적용됩니다.",
)
PAGE = 100


def compact(text: str) -> str:
    return "".join(ch for ch in (text or "") if ch not in " 「」『』")


def _rows(payload: Any) -> Iterable[Dict[str, Any]]:
    """목록 응답에서 법령 줄을 꺼낸다. 한 건이면 사전, 여러 건이면 목록으로 온다."""
    body = payload.get("LawSearch") if isinstance(payload, dict) else None
    rows = (body or {}).get("law") if isinstance(body, dict) else None
    if isinstance(rows, dict):
        return [rows]
    return rows or []


def official_names(max_pages: int) -> List[str]:
    from packages.source_adapters.law_go_kr import SEARCH_URL, LawGoKrAdapter

    adapter = LawGoKrAdapter()
    if not adapter.api_key:
        raise SystemExit("LV_LAW_GO_KR_OC가 없다")
    names: List[str] = []
    total = None
    for page in range(1, max_pages + 1):
        response = adapter._http_get(SEARCH_URL, params={"OC": adapter.api_key, "target": "law", "type": "JSON",
                                                         "display": PAGE, "page": page})
        if response.status_code >= 400:
            raise SystemExit(f"목록 조회 실패: HTTP {response.status_code} (쪽 {page})")
        payload = response.json()
        rows = list(_rows(payload))
        if total is None:
            try:
                total = int((payload.get("LawSearch") or {}).get("totalCnt") or 0)
            except (TypeError, ValueError):
                total = 0
        names += [str(row.get("법령명한글") or "").strip() for row in rows]
        if not rows or (total and page * PAGE >= total):
            break
        time.sleep(0.3)
    return sorted({name for name in names if name})


def outcome(name: str, frame: str) -> str:
    from packages.legal_engine.citation_extractor import extract_from_text

    want = compact(name)
    got = [compact(c.law_name) for c in extract_from_text(frame.format(x=name))]
    if not got:
        return "못 뽑음"
    if got == [want]:
        return "온전"
    if any(g and g != want and want.endswith(g) for g in got):
        return "잘림"
    if any(g != want and g.endswith(want) for g in got):
        return "넘침"
    return "다름"


def measure(names: List[str]) -> Dict[str, Any]:
    per_frame = [Counter() for _ in FRAMES]
    worst = Counter()
    cut_examples: List[str] = []
    for name in names:
        results = [outcome(name, frame) for frame in FRAMES]
        for counter, result in zip(per_frame, results):
            counter[result] += 1
        verdict = next((r for r in ("잘림", "넘침", "다름", "못 뽑음") if r in results), "온전")
        worst[verdict] += 1
        if verdict == "잘림" and len(cut_examples) < 40:
            cut_examples.append(name)
    spaced = [name for name in names if " " in name]
    spaced_cut = sum(1 for name in spaced if any(outcome(name, frame) == "잘림" for frame in FRAMES))
    return {
        "names": len(names),
        "spaced_names": len(spaced),
        "by_name": dict(worst),
        "spaced_names_cut": spaced_cut,
        "by_frame": [{"frame": frame, **dict(counter)} for frame, counter in zip(FRAMES, per_frame)],
        "cut_examples": cut_examples,
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default="law-name-boundary.json")
    parser.add_argument("--max-pages", type=int, default=120)
    parser.add_argument("--names-file", help="목록 API 대신 쓸 이름 파일(한 줄에 하나, 시험용)")
    args = parser.parse_args(argv)
    if args.names_file:
        names = sorted({line.strip() for line in Path(args.names_file).read_text(encoding="utf-8").splitlines() if line.strip()})
    else:
        names = official_names(args.max_pages)
    result = measure(names)
    Path(args.out).write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    by_name = result["by_name"]
    print(f"현행 법령 이름 {result['names']}건(띄어 쓴 이름 {result['spaced_names']}건), 문장 틀 {len(FRAMES)}개")
    print("이름 단위(틀 하나라도 해당): " + " · ".join(f"{key} {by_name.get(key, 0)}" for key in ("온전", "잘림", "넘침", "다름", "못 뽑음")))
    print(f"띄어 쓴 이름 가운데 잘림: {result['spaced_names_cut']}건")
    for row in result["by_frame"]:
        print("  틀 '" + row["frame"][:14] + "…': " + " · ".join(f"{k} {v}" for k, v in row.items() if k != "frame"))
    if result["cut_examples"]:
        print("잘린 이름 예(공식 이름): " + " / ".join(result["cut_examples"][:12]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
