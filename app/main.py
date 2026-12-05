"""FastAPI 应用装配：配置、数据库、可控时钟、路由、静态工作台页面。"""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from app.api.routes import router
from app.clock import Clock
from app.config import Settings
from app.db import build_session_factory, create_engine_from_url
from app.errors import ApiError

ROOT = Path(__file__).resolve().parents[1]
WEB_DIR = ROOT / "web" / "workbench"


def create_app(
    settings: Settings | None = None,
    *,
    session_factory=None,
    engine=None,
) -> FastAPI:
    settings = settings or Settings.from_env()
    app = FastAPI(
        title="会员空间平台 · 招商线索领取与回收",
        version="1.0.0",
        description="工单 2801：领取上限（30）与 7 天未跟进回收公海。",
    )
    app.state.settings = settings
    app.state.clock = Clock()

    if session_factory is None:
        engine = engine or create_engine_from_url(settings.database_url, echo=settings.sql_echo)
        session_factory = build_session_factory(engine)
    app.state.engine = engine or session_factory.kw["bind"]
    app.state.session_factory = session_factory

    app.include_router(router)

    @app.exception_handler(ApiError)
    async def _api_error_handler(_request: Request, exc: ApiError) -> JSONResponse:
        return JSONResponse(status_code=exc.status_code, content=exc.to_payload())

    @app.exception_handler(RequestValidationError)
    async def _validation_handler(_request: Request, exc: RequestValidationError) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content={
                "code": "VALIDATION_ERROR",
                "message": "请求参数不合法。",
                "errors": exc.errors(),
            },
        )

    @app.get("/healthz")
    def healthz() -> dict:
        return {"status": "ok", "env": settings.app_env}

    if WEB_DIR.is_dir():
        app.mount("/workbench", StaticFiles(directory=str(WEB_DIR), html=True), name="workbench")

        @app.get("/")
        def _root() -> RedirectResponse:
            return RedirectResponse(url="/workbench/")

    return app


app = create_app()
