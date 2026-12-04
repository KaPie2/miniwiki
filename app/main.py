from contextlib import asynccontextmanager, closing
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exception_handlers import http_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException

from app import api, web
from app.auth import bootstrap_admin
from app.config import Settings
from app.db import Database, connect, init_database

CSP = (
    "default-src 'self'; img-src 'self' https: http:; object-src 'none'; "
    "base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
)


def create_app(settings: Settings | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(application: FastAPI):
        config = settings or Settings.from_env()
        init_database(config.db_dsn, config.legacy_path)
        with closing(connect(config.db_dsn)) as db:
            bootstrap_admin(db, config)
        application.state.settings = config
        yield

    application = FastAPI(
        title="MiniWiki",
        version="1.0.0",
        lifespan=lifespan,
        description="REST API учебной базы знаний. Защищённые методы используют Bearer-токен.",
        swagger_ui_parameters={"persistAuthorization": False},
    )
    application.mount(
        "/static", StaticFiles(directory=Path(__file__).parent / "static"), name="static"
    )
    application.include_router(api.router)
    application.include_router(web.router)

    @application.get("/health", tags=["Состояние"], summary="Проверить приложение и PostgreSQL")
    def health(db: Database) -> dict[str, str]:
        db.execute("SELECT 1").fetchone()
        return {"status": "ok"}

    @application.middleware("http")
    async def response_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Frame-Options"] = "DENY"
        if not request.url.path.startswith("/static/"):
            response.headers["Cache-Control"] = "no-store"
        if request.url.path not in {"/docs", "/docs/oauth2-redirect", "/redoc"}:
            response.headers["Content-Security-Policy"] = CSP
        return response

    @application.exception_handler(web.LoginRequired)
    async def login_required(request: Request, exc: web.LoginRequired):
        return web.redirect("/login")

    @application.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError):
        if request.url.path.startswith("/api/") or request.url.path == "/preview":
            errors = [{key: error[key] for key in ("loc", "msg", "type")} for error in exc.errors()]
            return JSONResponse({"detail": errors}, status_code=422)
        return web.render(request, "error.html", status=422, detail="Проверьте данные формы.")

    @application.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException):
        if request.url.path.startswith(("/api/", "/static/")) or request.url.path == "/preview":
            return await http_exception_handler(request, exc)
        detail = "Страница не найдена" if exc.status_code == 404 else exc.detail
        return web.render(request, "error.html", status=exc.status_code, detail=detail)

    return application


app = create_app()
