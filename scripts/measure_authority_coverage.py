"""서면이 드는 공적 근거를 제품이 공식 DB에서 찾아 확인하는지 종류별로 잰다. 제품 코드는 고치지 않는다.

- 공식 목록에서 받은 실재 자료를 흔한 표기로 적은 문장(실재)과 번호만 바꾼 문장(가공)을 제품 검증기에 넣는다.
- 제품이 조회하지 않는 자료(위원회 결정·특별행정심판·부처 해석)는 공식 API 접근과 추출 여부만 본다.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

CORE = {  # 이름: (target, 검색어, 번호 칸, 날짜 칸, 문장 틀)
    "판례(대법원)": ("prec", {"query": "해고", "curt": "대법원"}, "사건번호", "선고일자", "대법원 {d} 선고 {n} 판결"),
    "판례(하급심)": ("prec", {"query": "해고", "org": "400202"}, "사건번호", "선고일자", "{c} {d} 선고 {n} 판결"),
    "헌재 결정": ("detc", {"query": "재산권"}, "사건번호", "종국일자", "헌법재판소 {d} 선고 {n} 결정"),
    "행정심판 재결": ("decc", {"query": "영업정지"}, "사건번호", "의결일자", "{a} {d} {n} 재결"),
    "법제처 해석례": ("expc", {"query": "건축"}, "안건번호", "회신일자", "법제처 {d} 회신 {n} 해석례"),
    "행정규칙": ("admrul", {"query": "징계"}, "발령번호", "발령일자", "「{t}」 제2조"),
}
WIDER = {  # TK-260 참고 구현에서 새로 조회하는 자료
    "조세심판원 재결": ("ttSpecialDecc", {}, "청구번호", "의결일자", "조세심판원 {d} {n} 결정"),
    "국가인권위 결정": ("nhrck", {}, "사건번호", "의결일자", "국가인권위원회 {d} {n} 결정"),
    "고용노동부 해석": ("moelCgmExpc", {}, "안건번호", "해석일자", "고용노동부 {d} {n} 회신"),
    "국세청 해석": ("ntsCgmExpc", {}, "안건번호", "해석일자", "국세청 {d} {n} 해석"),
    "행정안전부 해석": ("moisCgmExpc", {}, "안건번호", "해석일자", "행정안전부 {d} {n} 회신"),
    "국방부 해석": ("mndCgmExpc", {}, "안건번호", "해석일자", "국방부 {d} {n} 회신"),
    "국토교통부 해석": ("molitCgmExpc", {}, "안건번호", "해석일자", "국토교통부 {d} {n} 회신"),
}
# 실재 법률: 이름에 날짜 숫자가 들어 추출 때 잘리기 쉬운 것
NUMBERED_LAWS = ("5·18민주화운동 등에 관한 특별법", "4·16세월호참사 진상규명 및 안전사회 건설 등을 위한 특별법",
                 "제주4·3사건 진상규명 및 희생자 명예회복에 관한 특별법", "6·25 전사자유해의 발굴 등에 관한 법률")
OTHERS = {
    "조세심판원": "ttSpecialDecc", "해양안전심판원": "kmstSpecialDecc", "권익위 특별행정심판": "acrSpecialDecc", "인사혁신처 소청심사위": "adapSpecialDecc",
    "공정거래위원회": "ftc", "국가인권위원회": "nhrck", "노동위원회": "nlrc", "국민권익위원회": "acr", "개인정보보호위원회": "ppc",
    "금융위원회": "fsc", "증권선물위원회": "sfc", "중앙토지수용위원회": "oclt", "고용보험심사위원회": "eiac",
    "고용노동부 해석": "moelCgmExpc", "국토교통부 해석": "molitCgmExpc", "행정안전부 해석": "moisCgmExpc", "국방부 해석": "mndCgmExpc",
    "국세청 해석": "ntsCgmExpc", "법무부 해석": "mojCgmExpc", "인사혁신처 해석": "mpmCgmExpc", "보건복지부 해석": "mohwCgmExpc",
}
PROBE_WAYS = (("query,search=1", {"search": 1}, "query"), ("query,search=2", {"search": 2}, "query"), ("itmno", {}, "itmno"), ("nb", {}, "nb"))
NUMBER_KEYS = ("의결번호", "사건번호", "안건번호", "청구번호", "의안번호", "결정번호", "문서번호", "재결번호")


def rows_of(node):
    if isinstance(node, list):
        return [r for item in node for r in rows_of(item)]
    if not isinstance(node, dict):
        return []
    inner = [r for v in node.values() if isinstance(v, (dict, list)) for r in rows_of(v)]
    return inner or ([node] if any(k.endswith("일련번호") for k in node) else [])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--code", type=Path, default=Path("."))
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--each", type=int, default=3)
    parser.add_argument("--only", default="", help="쉼표로 나눈 이름만 잰다")
    parser.add_argument("--laws", action="store_true", help="--only를 써도 숫자가 든 법령명을 함께 잰다")
    parser.add_argument("--no-others", action="store_true")
    parser.add_argument("--wider", action="store_true", help="새 조회 대상과 숫자가 든 법령명도 실재·가공으로 잰다")
    parser.add_argument("--probe", action="store_true", help="번호로 바로 찾을 수 있는지와 재결례 본문 꼴만 잰다")
    args = parser.parse_args()
    sys.path.insert(0, str(args.code.resolve()))
    from packages.document_engine.registry import parse_document
    from packages.legal_engine.citation_extractor import extract_citations
    from packages.legal_engine.verifier import LegalVerifier
    from packages.source_adapters.law_go_kr import LawGoKrAdapter, mask_oc
    from packages.source_adapters.registry import SourceRegistry
    from packages.source_adapters.transport import source_lookup_session

    def ask(target, **params):
        with source_lookup_session(90, max_attempts=3, request_timeout=25):
            return LawGoKrAdapter()._legal_json("probe", target=target, display=30, page=1, **params)

    def extract(sentence):
        path = Path(tempfile.mkdtemp()) / "a.txt"
        path.write_text(sentence + "에 따르면 이 사건 처분은 위법하다.", encoding="utf-8")
        return extract_citations(parse_document(str(path), document_id="m", filename="a.txt", mime_type="text/plain", sha256="x"))

    def judge(sentence):
        started = time.monotonic()
        citations = extract(sentence)
        with source_lookup_session(90, max_attempts=3, request_timeout=25):
            result = LegalVerifier(SourceRegistry()).verify_citations(citations)
        return {"문장": sentence, "추출": [str(c.type) for c in citations],
                "판정": [v["status"] for v in result.data["verdicts"]],
                "메모": [(v.get("notes") or [""])[-1][:120] for v in result.data["verdicts"]],
                "지적": [f"{f.severity}/{f.status}/{f.title[:60]}" for f in result.findings],
                "지적 내용": [f.detail[:160] for f in result.findings],
                "공식 번호": [(v.get("official_record") or {}).get("case_number") for v in result.data["verdicts"]],
                "초": round(time.monotonic() - started, 1)}

    def day(value):
        m = re.findall(r"\d+", str(value or ""))
        m = [m[0][:4], m[0][4:6], m[0][6:8]] if m and len(m[0]) == 8 else m
        return f"{int(m[0])}. {int(m[1])}. {int(m[2])}." if len(m) >= 3 else ""

    def fake(number):
        """마지막 숫자 묶음만 실재하기 어려운 큰 값으로 바꾼다."""
        return re.sub(r"(\d+)(\D*)$", lambda m: "9" * max(4, len(m[1])) + m[2], number)

    def core(item):
        name, (target, params, number_key, date_key, form) = item
        response, payload = ask(target, **params)
        rows = [r for r in rows_of(payload) if str(r.get(number_key) or "").strip() and day(r.get(date_key))]
        out = {"목록": str(response.status), "최상위 키": list(payload) if isinstance(payload, dict) else None, "실재": [], "가공": []}
        rows = [r for r in rows if re.search(r"\d$", re.split(r"[,(·ㆍ]", str(r[number_key]))[0].strip())] if target.endswith(("Decc", "Expc", "nhrck")) else rows
        for row in rows[:args.each]:
            fill = {"n": re.split(r"[,(·ㆍ]", str(row[number_key]))[0].strip(), "d": day(row[date_key]),
                    "c": row.get("법원명") or "", "a": row.get("재결청") or "", "t": row.get("행정규칙명") or ""}
            out["실재"].append({**judge(form.format(**fill)), "목록 번호 칸": str(row[number_key])[:80]})
            out["가공"].append(judge(form.format(**{**fill, "n": fake(fill["n"]), "t": "없는업무 " + fill["t"]})))
        return name, out

    def other(item):
        name, target = item
        response, payload = ask(target)
        rows = rows_of(payload)
        row = rows[0] if rows else {}
        key = next((k for k in NUMBER_KEYS if row.get(k)), None)
        agency = name.split(" ")[0]
        sentence = f"{agency} {row.get(key)} {'해석' if '해석' in name else '결정'}" if key else None
        total = next((v.get("totalCnt") for v in (payload or {}).values() if isinstance(v, dict)), None) if isinstance(payload, dict) else None
        return name, {"target": target, "상태": str(response.status), "총건수": total, "칸": sorted(row)[:20], "번호 칸": key,
                      "표본 문장": sentence, "추출": [str(c.type) for c in extract(sentence)] if sentence else None}

    def shape(node, depth=0):
        if isinstance(node, dict):
            return {k: shape(v, depth + 1) if depth < 2 else type(v).__name__ for k, v in list(node.items())[:30]}
        return [len(node)] if isinstance(node, list) else str(node)[:40]

    def total_of(payload):
        return next((v.get("totalCnt") for v in (payload or {}).values() if isinstance(v, dict)), None) if isinstance(payload, dict) else None

    def by_number(item):
        """목록에서 받은 번호를 검색 방법별로 되물어 그 행이 나오는지 본다."""
        name, target = item
        _, payload = ask(target)
        rows = rows_of(payload)
        picked = next(((r, k) for r in rows for k in NUMBER_KEYS if re.search(r"\d", str(r.get(k) or ""))), None)
        out = {"번호 있는 행": sum(any(re.search(r"\d", str(r.get(k) or "")) for k in NUMBER_KEYS) for r in rows), "행": len(rows)}
        if picked:
            row, key = picked
            number, ident = str(row[key]), next(v for k, v in row.items() if k.endswith("일련번호"))
            out.update(칸=key, 번호=number, 방법={})
            for label, extra, field in PROBE_WAYS:
                core_number = re.sub(r"^(?:조심|국심)\s*", "", number)
                value = re.sub(r"\D", "", number) if field == "itmno" else core_number
                _, found = ask(target, **extra, **{field: value})
                got = rows_of(found)
                out["방법"][label] = [total_of(found), any(ident in r.values() for r in got)]
        return name, out

    if args.probe:
        from packages.source_adapters.transport import source_lookup_session as budget
        report = {"번호 조회": {}, "본문 꼴": {}, "하급심": []}
        with ThreadPoolExecutor(4) as pool:
            report["번호 조회"] = dict(pool.map(by_number, {**OTHERS, "행정심판": "decc", "법제처 해석례": "expc"}.items()))
        for target in ("decc", "ttSpecialDecc", "nhrck", "moelCgmExpc"):
            _, payload = ask(target)
            ident = next((v for r in rows_of(payload) for k, v in r.items() if k.endswith("일련번호")), None)
            with budget(90, max_attempts=3, request_timeout=25):
                response, body = LawGoKrAdapter()._legal_json("probe", detail=True, target=target, ID=str(ident))
            report["본문 꼴"][target] = {"상태": str(response.status), "꼴": shape(body)}
        for sentence in ("서울행정법원 2026. 1. 15. 선고 2025구합53785 판결", "서울중앙지방법원 2025. 5. 1. 선고 2023가합96954 판결"):
            citations = extract(sentence)
            with budget(90, max_attempts=3, request_timeout=25):
                result = LegalVerifier(SourceRegistry()).verify_citations(citations)
            verdict = result.data["verdicts"][0]
            official = verdict.get("official_record") or {}
            report["하급심"].append({"문장": sentence, "판정": verdict["status"], "공식": {k: official.get(k) for k in ("case_number", "court", "decision_date", "case_kind")},
                                  "지적": [[f.title[:80], f.detail[:200]] for f in result.findings]})
        text = json.dumps(mask_oc(report), ensure_ascii=False, indent=1)
        args.out.write_text(text, encoding="utf-8")
        print(text[:1500])
        return

    with ThreadPoolExecutor(3) as pool:
        report = {"공식 확인 경로": dict(pool.map(core, [x for x in {**CORE, **(WIDER if args.wider else {})}.items() if not args.only or x[0] in args.only.split(",")])),
                  "숫자가 든 법령명": list(pool.map(judge, [f"「{n}」 제2조" for n in NUMBERED_LAWS if args.laws or not args.only])),
                  "조회하지 않는 자료": {} if args.no_others else dict(pool.map(other, OTHERS.items()))}
    report = mask_oc(report)
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    for name, r in report["공식 확인 경로"].items():
        for kind in ("실재", "가공"):
            print(name, kind, [(x["판정"], len(x["지적"])) for x in r[kind]])
    for x in report["숫자가 든 법령명"]:
        print(x["문장"], x["판정"], x["지적"])
    for name, r in report["조회하지 않는 자료"].items():
        print(name, r["상태"], r["총건수"], r["번호 칸"], r["추출"])


if __name__ == "__main__":
    main()
