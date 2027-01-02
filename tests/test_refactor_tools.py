"""구조 개편 0단계 도구의 시험 — 결과 동등 비교, 규칙별 성적표, 구조 지표, 시험 결합 목록.

근거: docs/architecture/REFACTORING_PLAN.md 4.1·4.2·8절, 5절 0단계.
"""
from __future__ import annotations

import json
import textwrap

from scripts import golden_diff, rule_scorecard, structure_metrics, test_coupling


# ------------------------------------------------------------ 결과 동등 비교

def _finding(fid, title="제목", rule="R.ONE", **extra):
    return {"finding_id": fid, "type": "T", "status": "SUSPICIOUS", "evidence_grade": "B", "advisory_only": False,
            "engine": "e", "title": title, "detail": "설명", "confidence_features": {"rule_id": rule}, **extra}


def _snap(findings, group="dev", **top):
    return {"groups": {group: {"documents": [{"filename": "a.pdf", "findings": findings}], **top}}}


def test_normalize_renumbers_random_ids_and_keeps_references():
    raw = {"engine_data": {"edges": [{"source_id": "AUTH_CIT_9a0d06254882", "target": "F_16c15686637a"}]},
           "citations": [{"citation_id": "CIT_9a0d06254882"}],
           "findings": [{"finding_id": "F_16c15686637a", "created_at": "2027-01-02T06:29:29.988215",
                         "evidence": [{"evidence_id": "EV_ffaaf2774960"}], "note": "2027-01-02T06:29:29Z 에 만듦"}]}
    out = golden_diff.normalize(raw)
    assert out["citations"][0]["citation_id"] == "CIT#1"
    # 앞말이 붙은 식별자도 같은 번호를 가리킨다. 번호는 engine_data보다 다른 칸에서 먼저 정해진다.
    assert out["engine_data"]["edges"][0] == {"source_id": "AUTH_CIT#1", "target": "F#1"}
    assert "created_at" not in out["findings"][0]
    assert out["findings"][0]["note"] == "<시각> 에 만듦"


def test_normalize_is_stable_across_different_random_ids():
    one = {"findings": [{"finding_id": "F_aaaaaaaaaaaa", "ref": "F_aaaaaaaaaaaa"}, {"finding_id": "F_bbbbbbbbbbbb"}]}
    two = {"findings": [{"finding_id": "F_cccccccccccc", "ref": "F_cccccccccccc"}, {"finding_id": "F_000000000000"}]}
    assert golden_diff.normalize(one) == golden_diff.normalize(two)


def test_graph_component_numbers_are_dropped_but_membership_is_kept():
    def analysis(order):
        clusters = [{"component_id": index, "node_ids": nodes, "finding_ids": ids}
                    for index, (nodes, ids) in enumerate(order)]
        return {"engine_data": {"evidence_graph_analysis": {
            "dedup_clusters": clusters, "finding_to_component": {"F#1": 0, "F#2": 1}}}}
    first = golden_diff._canonical_graph(analysis([(["n1", "n2"], ["F#1", "F#3"]), (["n3"], ["F#2", "F#4"])]))
    second = golden_diff._canonical_graph(analysis([(["n3"], ["F#4", "F#2"]), (["n2", "n1"], ["F#3", "F#1"])]))
    assert first == second
    moved = golden_diff._canonical_graph(analysis([(["n1", "n2"], ["F#1", "F#2"]), (["n3"], ["F#3", "F#4"])]))
    assert moved != first


def test_compare_reports_nothing_for_equal_results_and_ignores_code_fingerprint():
    base = _snap([_finding("F#1")], verification_key="a", run_manifest={"implementation": {"git_commit": "1"}})
    target = _snap([_finding("F#1")], verification_key="b", run_manifest={"implementation": {"git_commit": "2"}})
    assert golden_diff.compare(base, target) == []


def test_compare_reports_a_lost_finding_with_its_rule():
    lines = golden_diff.compare(_snap([_finding("F#1"), _finding("F#2", title="둘째", rule="R.TWO")]),
                                _snap([_finding("F#1")]))
    assert any("지적 2 → 1건" in line for line in lines)
    assert any("사라짐" in line and "R.TWO" in line and "둘째" in line for line in lines)


def test_compare_never_prints_sentences_of_sealed_sets():
    group = "retired_sealed/sealed_x"
    lines = golden_diff.compare(_snap([_finding("F#1", title="비밀 문장")], group=group),
                                _snap([_finding("F#1", title="다른 문장")], group=group))
    assert lines and all("문장" not in line for line in lines)
    lines = golden_diff.compare(_snap([], group="holdout", note="앞"), _snap([], group="holdout", note="뒤"))
    assert lines == ["[holdout] /note: 값이 다름"]


def test_compare_tells_order_only_changes_apart():
    base = _snap([_finding("F#1", title="가"), _finding("F#1", title="나")])
    target = _snap([_finding("F#1", title="나"), _finding("F#1", title="가")])
    assert golden_diff.compare(base, target) == ["[dev] /documents[0]/findings: 지적 2건의 순서만 다름"]


def test_rename_map_makes_a_pure_rename_equal_and_nothing_else():
    base, target = _snap([_finding("F#1", rule="engine:T")]), _snap([_finding("F#1", rule="NEW.NAME")])
    assert golden_diff.compare(base, target)
    assert golden_diff.compare(base, target, rename={"engine:T": "NEW.NAME"}) == []
    other = _snap([_finding("F#1", rule="NEW.NAME", title="바뀐 제목")])
    assert golden_diff.compare(base, other, rename={"engine:T": "NEW.NAME"})


def test_default_groups_cover_every_scored_set_and_run_each_loose_document_alone():
    groups = dict(golden_diff.default_groups())
    assert "legal_verifier_testset" in groups and "holdout" in groups
    assert sum(1 for name in groups if name.startswith("retired_sealed/")) >= 6
    assert all(len(files) == 1 for name, files in groups.items() if name.startswith("probes/"))
    assert all(path.is_file() for files in groups.values() for path in files)


# ------------------------------------------------------------ 규칙별 성적표

def _card(**rules):
    return {"dev": {"overall": 90.0, "false_positives": 0, "rules": rules}}


def _row(**values):
    return {**{column: 0 for column in rule_scorecard.COLUMNS}, "빼면": 0.0, **values}


def test_scorecard_compare_fails_on_lost_credit_new_false_positive_or_lower_total():
    before = _card(**{"R.A": _row(지적=3, 득점=2), "R.B": _row(지적=1)})
    assert rule_scorecard.compare(before, before) == []
    assert rule_scorecard.compare(before, _card(**{"R.A": _row(지적=3, 득점=1), "R.B": _row(지적=1)})) == [
        "R.A [dev]: 득점 2 → 1"]
    worse = _card(**{"R.A": _row(지적=3, 득점=2), "R.B": _row(지적=2, **{"확인 오탐": 1})})
    assert rule_scorecard.compare(before, worse) == ["R.B [dev]: 확인 오탐 0 → 1"]
    lower = {"dev": dict(before["dev"], overall=89.0)}
    assert rule_scorecard.compare(before, lower) == ["dev: 종합 90.0 → 89.0"]


def test_scorecard_changes_lists_every_moved_column():
    before, after = _card(**{"R.A": _row(지적=3, 득점=2)}), _card(**{"R.A": _row(지적=4, 득점=3)})
    assert rule_scorecard.changes(before, after) == ["R.A [dev]: 지적 3→4, 득점 2→3"]
    assert rule_scorecard.compare(before, after) == []


def test_auto_named_rules_are_told_apart_from_named_ones():
    assert rule_scorecard._auto_named("forensic_engine.mm2:AUTHORSHIP_METADATA_LEAK")
    assert rule_scorecard._auto_named("(없음):X")
    assert not rule_scorecard._auto_named("EVI.EVIDENCE_NUMBER_DUPLICATE")
    assert not rule_scorecard._auto_named("CLAIM.ASSERTION.UNCERTAINTY")


def test_rule_of_prefers_the_top_level_rule_id():
    assert rule_scorecard.rule_of({"rule_id": "A", "confidence_features": {"rule_id": "B"}}) == "A"
    assert rule_scorecard.rule_of({"confidence_features": {"rule_id": "B"}}) == "B"
    assert rule_scorecard.rule_of({"type": "T"}) == "(없음):T"


def test_scorecard_classification_adds_up_to_the_scorer_on_the_dev_set():
    from scripts import eval_testset

    testset = rule_scorecard.testsets()["dev"]
    card = rule_scorecard.card_for(eval_testset.run_pipeline(testset), testset)   # 합계가 다르면 예외
    assert card["rules"] and all(set(rule_scorecard.COLUMNS) <= set(row) for row in card["rules"].values())
    assert sum(row["확인 오탐"] for row in card["rules"].values()) == card["false_positives"]


# ------------------------------------------------------------ 구조 지표

def test_structure_metrics_count_long_functions_cycles_and_upward_imports(tmp_path):
    (tmp_path / "packages" / "a").mkdir(parents=True)
    (tmp_path / "packages" / "b").mkdir(parents=True)
    (tmp_path / "apps").mkdir()
    body = "\n".join(f"    x{i} = {i}" for i in range(120))
    (tmp_path / "packages" / "a" / "m.py").write_text(
        f"import re\nfrom packages.b import n\n\ndef long():\n{body}\n    return re.compile('x')\n", encoding="utf-8")
    (tmp_path / "packages" / "b" / "n.py").write_text(
        "def f():\n    from packages.a import m\n    from apps.api import db\n    return m, db\n", encoding="utf-8")
    (tmp_path / "apps" / "main.py").write_text("from packages.a import m\n", encoding="utf-8")
    metrics = structure_metrics.measure(tmp_path)["metrics"]
    assert metrics["functions_over_100_lines"] == 1 and metrics["functions_over_300_lines"] == 0
    assert metrics["package_cycles"] == 1          # a ↔ b (함수 안의 늦은 import도 센다)
    assert metrics["engine_files_importing_apps"] == 1
    assert metrics["regex_calls"] == 1


def test_structure_check_fails_only_when_a_metric_grows():
    assert structure_metrics.check({"a": 3, "b": 1}, {"a": 3, "b": 2}) == []
    assert structure_metrics.check({"a": 4}, {"a": 3}) == ["a: 기준선 3 → 지금 4 (늘었다)"]


def test_product_code_stays_within_the_structure_baseline():
    """구조 부채가 늘면 실패한다. 줄였으면 `python scripts/structure_metrics.py --update`로 기준선을 내린다."""
    baseline = json.loads(structure_metrics.BASELINE.read_text(encoding="utf-8"))["metrics"]
    assert structure_metrics.check(structure_metrics.measure()["metrics"], baseline) == []


# ------------------------------------------------------------ 시험 결합 목록

def test_coupling_scan_finds_private_names_patches_and_source_reads(tmp_path):
    (tmp_path / "packages" / "a").mkdir(parents=True)
    (tmp_path / "packages" / "a" / "__init__.py").write_text("", encoding="utf-8")
    (tmp_path / "packages" / "a" / "m.py").write_text("def _hidden():\n    return 1\n", encoding="utf-8")
    test = tmp_path / "tests" / "test_x.py"
    test.parent.mkdir()
    test.write_text(textwrap.dedent('''
        import inspect
        from packages.a import m
        from packages.a.m import _hidden

        def test_one(monkeypatch):
            monkeypatch.setattr(m, "helper", lambda: 1)
            monkeypatch.setattr("packages.a.m.Klass.method", lambda self: 1)
            monkeypatch.setattr(m.Klass, "other", lambda self: 1)
            assert m._secret and inspect.getsource(m.run)
            open("packages/a/m.py").read()
    '''), encoding="utf-8")
    rows = test_coupling.scan(test, tmp_path)
    module = "packages/a/m.py"
    assert ("private", module, "_hidden") in rows and ("private", module, "_secret") in rows
    assert {("patch", module, "helper"), ("patch", module, "Klass.method"), ("patch", module, "Klass.other")} <= set(rows)
    assert ("source", module, "m.run") in rows and ("source", module, "(파일 읽기)") in rows
    totals = test_coupling.totals({"tests/test_x.py": rows})
    assert totals["private_names"] == 2 and totals["patched_names"] == 3 and totals["source_test_files"] == 1


def test_coupling_scan_follows_names_passed_through_parametrize(tmp_path):
    """이름을 parametrize로 돌려 가며 바꿔치기하는 시험도 묶인 이름으로 잡는다(글자 값이 아니면 변수라고 적는다)."""
    (tmp_path / "packages" / "a").mkdir(parents=True)
    (tmp_path / "packages" / "a" / "__init__.py").write_text("", encoding="utf-8")
    (tmp_path / "packages" / "a" / "m.py").write_text("", encoding="utf-8")
    test = tmp_path / "tests" / "test_y.py"
    test.parent.mkdir()
    test.write_text(textwrap.dedent('''
        import pytest
        from packages.a import m

        @pytest.mark.parametrize("name,label", [("first", "가"), ("second", "나")])
        def test_broken(monkeypatch, name, label):
            monkeypatch.setattr(m, name, lambda: 1)

        def test_unknown(monkeypatch, which):
            monkeypatch.setattr(m, which, lambda: 1)
    '''), encoding="utf-8")
    rows = set(test_coupling.scan(test, tmp_path))
    module = "packages/a/m.py"
    assert {("patch", module, "first"), ("patch", module, "second"), ("patch", module, "(변수 which)")} <= rows


def test_phrase_check_skips_lines_moved_between_files_but_not_new_ones():
    """파일을 옮기거나 나눈 줄은 새 문구가 아니다. 지운 횟수보다 많이 넣은 줄과 글이 달라진 줄은 새 줄이다."""
    from scripts import check_train_phrase_overlap as phrase_check
    diff = textwrap.dedent('''\
        diff --git a/packages/a/old.py b/packages/a/old.py
        --- a/packages/a/old.py
        +++ b/packages/a/old.py
        @@ -1,2 +0,0 @@
        -MOVED = "옮긴 문구 하나"
        -    INDENTED = "들여쓴 문구"
        diff --git a/packages/b/new.py b/packages/b/new.py
        --- /dev/null
        +++ b/packages/b/new.py
        @@ -0,0 +1,4 @@
        +MOVED = "옮긴 문구 하나"
        +MOVED = "옮긴 문구 하나"
        +INDENTED = "들여쓴 문구"
        +FRESH = "새로 쓴 문구"
    ''')
    assert phrase_check.new_lines(diff) == [
        ("packages/b/new.py", 'MOVED = "옮긴 문구 하나"'), ("packages/b/new.py", 'FRESH = "새로 쓴 문구"')]


def test_rule_catalog_follows_a_helper_imported_from_another_module(tmp_path):
    """도우미를 다른 모듈로 옮겨도, 그것을 들여와 부르는 자리는 지적을 만드는 자리로 센다."""
    from scripts import rule_catalog
    package = tmp_path / "packages" / "a"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "shared.py").write_text(textwrap.dedent('''
        def _finding(title, *, rule_id):
            return Finding.create(title=title, rule_id=rule_id)
    '''), encoding="utf-8")
    (package / "user.py").write_text(textwrap.dedent('''
        from .shared import _finding
        from packages.a.shared import _finding as make

        def named():
            return _finding("가", rule_id="AREA.NAMED")

        def unnamed():
            return make("나")
    '''), encoding="utf-8")
    sites = rule_catalog.collect(tmp_path)
    assert "AREA.NAMED" in rule_catalog.catalog(sites)
    assert [entry.split(" ")[0] for entry in rule_catalog.missing(sites)] == ["packages/a/user.py:9"]
