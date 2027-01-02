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
from typing import Any, Dict, Iterable, List, Optional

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


# 검색어 없이 전체를 주지 않으면 이름 끝말로 나눠 받아 합친다(법률·시행령·시행규칙·규칙·규정이 거의 전부다).
FALLBACK_QUERIES = ("법", "령", "규칙", "규정")


def _page(adapter: Any, url: str, query: Optional[str], page: int) -> Dict[str, Any]:
    params = {"OC": adapter.api_key, "target": "law", "type": "JSON", "display": PAGE, "page": page}
    if query:
        params["query"] = query
    failure = "알 수 없음"
    for attempt in range(4):  # 실행기가 법령정보센터에 닿지 않는 때가 있다(TK-286). 몇 번 다시 해 본다.
        try:
            response = adapter._http_get(url, params=params)
        except Exception as exc:  # 연결 실패의 종류만 남긴다(주소·인증값은 적지 않는다)
            failure = type(exc).__name__
            time.sleep(5 * (attempt + 1))
            continue
        if response.status_code >= 400:
            raise SystemExit(f"목록 조회 실패: HTTP {response.status_code} (쪽 {page})")
        try:
            payload = response.json()
        except ValueError:
            raise SystemExit(f"목록 조회 실패: 응답이 JSON이 아니다(쪽 {page})")
        return payload if isinstance(payload, dict) else {}
    raise SystemExit(f"목록 조회 실패: 연결 오류({failure}) (쪽 {page})")


def _names_for(adapter: Any, url: str, query: Optional[str], max_pages: int) -> List[str]:
    names: List[str] = []
    total = 0
    for page in range(1, max_pages + 1):
        payload = _page(adapter, url, query, page)
        rows = list(_rows(payload))
        if page == 1:
            try:
                total = int((payload.get("LawSearch") or {}).get("totalCnt") or 0)
            except (TypeError, ValueError, AttributeError):
                total = 0
            if not rows:  # 응답의 꼴만 적는다(값은 적지 않는다)
                print(f"  (검색어 {'없음' if not query else repr(query)}: 줄 0, 응답 열쇠 {sorted(payload)[:4]}, 전체 {total})")
        names += [str(row.get("법령명한글") or "").strip() for row in rows if isinstance(row, dict)]
        if not rows or (total and page * PAGE >= total):
            break
        time.sleep(0.3)
    return names


def official_names(max_pages: int) -> List[str]:
    from packages.source_adapters.law_go_kr import SEARCH_URL, LawGoKrAdapter

    adapter = LawGoKrAdapter()
    if not adapter.api_key:
        raise SystemExit("LV_LAW_GO_KR_OC가 없다")
    names = _names_for(adapter, SEARCH_URL, None, max_pages)
    if not names:
        for query in FALLBACK_QUERIES:
            names += _names_for(adapter, SEARCH_URL, query, max_pages)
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
    # 요약은 표준 출력으로만 나간다(작업 기록에는 표준 오류를 남기지 않는다). 못 잰 까닭도 여기에 적는다.
    try:
        if args.names_file:
            names = sorted({line.strip() for line in Path(args.names_file).read_text(encoding="utf-8").splitlines() if line.strip()})
        else:
            names = official_names(args.max_pages)
    except SystemExit as exc:
        print(f"NOT_MEASURED — {exc}")
        return 3
    except Exception as exc:
        print(f"NOT_MEASURED — 목록을 읽지 못했다({type(exc).__name__})")
        return 3
    if not names:
        print("NOT_MEASURED — 목록이 비어 있다(목록 API가 검색어 없이 전체를 주지 않는 것일 수 있다)")
        return 3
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
