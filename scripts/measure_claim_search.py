"""주장별 검색(ReferenceLibrary.search_claim)의 상위 5건 재현율을 공개 자료로 잰다(TK-265). 제품 코드는 바꾸지 않는다.

자료(저장소에 넣지 않는다. 옛 판결 전문에 실명이 남아 있을 수 있다)
- 판례: Hugging Face `joonhok-exo-ai/korean_law_open_data_precedents`의 parquet 조각 하나(법제처 판례 원자료)
- 생활법령 질문·답변: Hugging Face `jiwoochris/easylaw_kr`의 json

질문 세 종류
- issue: 판시사항으로 그 판결 전문을 찾는다.  - holding: 판결요지로 찾는다.  - plain: 일상어 질문으로 답변을 찾는다.
정답은 그 질문이 나온 문서 하나다. 같은 법리를 담은 다른 문서를 찾아도 오답으로 세므로 절대값은 실제보다 낮다.
같은 세트로 잰 전후 비교에만 쓴다. 가중치는 dev에서 정하고 test는 확정한 뒤 한 번만 본다.

사용: python scripts/measure_claim_search.py --precedents p0.parquet --easylaw easylaw.json --work /작업/폴더 --split dev
옛 코드는 그 커밋을 푼 폴더를 --repo로 넘겨 잰다. parquet를 읽으려면 pandas와 pyarrow가 필요하다.
"""
from __future__ import annotations

import argparse
import json
import os
import random
import re
import sys
import time
from multiprocessing import Pool
from pathlib import Path
from types import SimpleNamespace

SEED = 20270101
KINDS = ("issue", "holding", "plain")


def make_set(precedents: Path, easylaw: Path) -> dict:
    import pandas as pd

    rnd = random.Random(SEED)
    frame = pd.read_parquet(precedents)
    frame = frame[(frame["판시사항"].fillna("").str.len() > 20) & (frame["판결요지"].fillna("").str.len() > 40)
                  & frame["전문"].fillna("").str.len().between(1500, 20000)
                  & frame["선고일자"].between(19900101, 20111231)]
    frame = frame.drop_duplicates("판시사항").sample(2000, random_state=SEED)

    def one_item(text) -> str:
        parts = [p.strip() for p in re.split(r"\[\d+\]|\s*(?:^|\s)(?:가|나|다|라|마)\.\s", str(text)) if len(p.strip()) >= 15]
        return re.sub(r"\((?:한정\s*)?(?:적극|소극)[^)]*\)|<br\s*/?>", "", rnd.choice(parts or [str(text)])).strip()

    docs, queries = [], []
    for index, (_, row) in enumerate(frame.iterrows()):
        doc_id, split = f"P{index:04d}", "test" if index % 2 else "dev"
        docs.append({"id": doc_id, "text": re.sub(r"<[^>]+>", "\n", row["전문"])})
        queries.append({"kind": "issue", "split": split, "gold": doc_id, "q": one_item(row["판시사항"])[:600]})
        queries.append({"kind": "holding", "split": split, "gold": doc_id, "q": one_item(row["판결요지"])[:600]})
    seen = set()
    for index, item in enumerate(json.loads(easylaw.read_text(encoding="utf-8"))):
        if item["output"] in seen:
            continue
        seen.add(item["output"])
        doc_id = f"E{index:04d}"
        docs.append({"id": doc_id, "text": item["output"]})
        queries.append({"kind": "plain", "split": "test" if index % 2 else "dev", "gold": doc_id,
                        "q": item["instruction"][:600]})
    groups: dict[tuple, list] = {}
    for query in queries:
        groups.setdefault((query["kind"], query["split"]), []).append(query)
    chosen = []
    for group in groups.values():
        rnd.shuffle(group)
        chosen += group[:300]
    return {"docs": docs, "queries": chosen}


def open_library(root: Path):
    from packages.rag_engine.library import ReferenceLibrary

    return ReferenceLibrary(SimpleNamespace(rag_drive_folder_id="bench", storage_root=str(root),
                                            rag_hybrid_semantic=True, allow_network=False))


def build_index(root: Path, docs: list[dict]) -> None:
    from packages.rag_engine import relevance
    from packages.rag_engine.extract import chunk_page_text
    from packages.rag_engine.library import _extract_chunk_identifier_rows

    library, eligible = open_library(root), {}
    library.directory.mkdir(parents=True, exist_ok=True)
    with library.connect() as db, db:
        for doc in docs:
            chunks, rows = chunk_page_text(doc["text"], 1), []
            for chunk in chunks:
                cursor = db.execute("INSERT INTO chunks VALUES (?,?,?,?,?,?)", (
                    doc["id"], "r", chunk["page"], chunk["start"], chunk["text"], " ".join(relevance.tokens(chunk["text"]))))
                rows.append((cursor.lastrowid, chunk["page"], chunk["start"], chunk["text"]))
            db.executemany("INSERT INTO chunk_identifiers VALUES (?,?,?,?,?,?,?)",
                           _extract_chunk_identifier_rows(doc["id"], "r", rows))
            eligible[doc["id"]] = {
                "file_id": doc["id"], "title": f"자료 {doc['id']}", "folder_path": "", "format": "txt",
                "mime_type": "text/plain", "base_name": f"자료 {doc['id'].lower()}", "metadata_score": 0,
                "revision": "r", "chunk_count": len(chunks), "identifier_indexed": True, "modified_time": None}
    (root / "eligible.json").write_text(json.dumps(eligible, ensure_ascii=False), encoding="utf-8")


def _init(repo: str, root: str) -> None:
    global _library
    sys.path.insert(0, repo)
    _library = open_library(Path(root))
    _library.eligible = json.loads((Path(root) / "eligible.json").read_text(encoding="utf-8"))


def _ask(query: dict) -> dict:
    started = time.monotonic()
    found = [hit["file_id"] for hit in _library.search_claim(query["q"], limit=5)]
    return {"kind": query["kind"], "gold": query["gold"], "ms": (time.monotonic() - started) * 1000, "found": len(found),
            "rank": found.index(query["gold"]) + 1 if query["gold"] in found else 0}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--precedents", required=True, type=Path)
    parser.add_argument("--easylaw", required=True, type=Path)
    parser.add_argument("--work", required=True, type=Path)
    parser.add_argument("--split", choices=("dev", "test"), default="dev")
    parser.add_argument("--repo", default=str(Path(__file__).resolve().parents[1]))
    parser.add_argument("--workers", type=int, default=os.cpu_count() or 1)
    args = parser.parse_args()
    os.environ["LV_ALLOW_NETWORK"] = "0"
    sys.path.insert(0, args.repo)
    args.work.mkdir(parents=True, exist_ok=True)
    set_path, root = args.work / "set.json", args.work / "index"
    if not set_path.exists():
        set_path.write_text(json.dumps(make_set(args.precedents, args.easylaw), ensure_ascii=False), encoding="utf-8")
    bench = json.loads(set_path.read_text(encoding="utf-8"))
    if not (root / "eligible.json").exists():
        build_index(root, bench["docs"])
    queries = [q for q in bench["queries"] if q["split"] == args.split]
    with Pool(args.workers, _init, (args.repo, str(root))) as pool:
        rows = pool.map(_ask, queries, chunksize=8)
    for kind in KINDS:
        part = [row for row in rows if row["kind"] == kind]
        if not part:
            continue
        ranks, count = [row["rank"] for row in part], len(part)
        print(json.dumps({
            "split": args.split, "kind": kind, "queries": count,
            "recall_at_5": round(sum(r > 0 for r in ranks) / count, 3),
            "recall_at_1": round(sum(r == 1 for r in ranks) / count, 3),
            "mrr_at_5": round(sum(1 / r for r in ranks if r) / count, 3),
            "no_result": sum(row["found"] == 0 for row in part),
            "mean_ms": round(sum(row["ms"] for row in part) / count)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
