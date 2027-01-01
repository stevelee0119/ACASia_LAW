"""TK-284: 접근 제어가 요청의 라우트를 FastAPI 내부 구조에 기대지 않고 찾는다.

FastAPI 0.168.5부터 포함 라우터의 내부 후보 객체가 바뀌어, 내부 구조를 따라가던 `_route`가 모든 요청에서 실패했다.
이 시험은 설치된 FastAPI 판과 무관하게 같은 결과를 요구한다(구판·신판 두 환경에서 돌린다).
"""
from fastapi import APIRouter, FastAPI
from starlette.requests import Request
from starlette.staticfiles import StaticFiles

from apps.api import access


def _app(tmp_path):
    app = FastAPI()
    inner = APIRouter()

    @inner.get("/projects/{project_id}")
    def project(project_id: str):
        return {}

    @inner.post("/projects")
    @access.project_scoped
    def create():
        return {}

    deep = APIRouter()

    @deep.delete("/members/{member_id}")
    def remove(member_id: str):
        return {}

    inner.include_router(deep, prefix="/projects/{project_id}")
    app.include_router(inner, prefix="/api")

    @app.get("/health")
    def health():
        return {}

    (tmp_path / "a.txt").write_text("x", encoding="utf-8")
    app.mount("/static", StaticFiles(directory=str(tmp_path)), name="static")
    return app


def _resolve(app, method, path):
    scope = {"type": "http", "method": method, "path": path, "raw_path": path.encode(), "root_path": "",
             "query_string": b"", "headers": [], "app": app, "router": app.router}
    route, params = access._route(Request(scope))
    return route, params


def test_included_route_resolves_to_its_full_template_and_params(tmp_path):
    route, params = _resolve(_app(tmp_path), "GET", "/api/projects/p-1")
    assert route is not None
    assert route.path == "/api/projects/{project_id}"
    assert params == {"project_id": "p-1"}


def test_nested_include_keeps_both_prefixes(tmp_path):
    route, params = _resolve(_app(tmp_path), "DELETE", "/api/projects/p-1/members/m-9")
    assert route.path == "/api/projects/{project_id}/members/{member_id}"
    assert params == {"project_id": "p-1", "member_id": "m-9"}


def test_resolved_route_exposes_the_handler_marker(tmp_path):
    route, _ = _resolve(_app(tmp_path), "POST", "/api/projects")
    assert getattr(route.endpoint, "__project_scoped__", False) is True


def test_top_level_route_resolves(tmp_path):
    route, params = _resolve(_app(tmp_path), "GET", "/health")
    assert route.path == "/health"
    assert params == {}


def test_wrong_method_and_unknown_path_do_not_resolve(tmp_path):
    app = _app(tmp_path)
    assert _resolve(app, "PUT", "/api/projects/p-1")[0] is None
    assert _resolve(app, "GET", "/api/nothing")[0] is None
    assert _resolve(app, "GET", "/projects/p-1")[0] is None      # 포함 접두 없이 부르면 맞지 않는다


def test_resolution_does_not_change_the_request_scope(tmp_path):
    app = _app(tmp_path)
    scope = {"type": "http", "method": "GET", "path": "/api/projects/p-1", "raw_path": b"/api/projects/p-1",
             "root_path": "", "query_string": b"", "headers": [], "app": app, "router": app.router}
    before = dict(scope)
    access._route(Request(scope))
    assert scope == before
