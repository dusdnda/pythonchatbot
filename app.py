"""Vercel과 로컬 uvicorn이 함께 사용하는 FastAPI 진입점."""

from pathlib import Path

from fastapi import FastAPI, Request
from starlette.exceptions import HTTPException
from starlette.responses import FileResponse, Response

from lib.proxy import ChatProxy, fail


PUBLIC = Path(__file__).resolve().parent / "public"
STATIC_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/styles.css": ("styles.css", "text/css; charset=utf-8"),
}
METHODS = ["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"]


def create_app(proxy: ChatProxy | None = None) -> FastAPI:
    application = FastAPI(
        version="2.1.0", docs_url=None, redoc_url=None, openapi_url=None, redirect_slashes=False,
    )
    chat_proxy = proxy if proxy is not None else ChatProxy()
    application.state.chat_proxy = chat_proxy

    @application.api_route("/api/chat", methods=METHODS)
    async def chat(request: Request) -> Response:
        return await chat_proxy.handle(request)

    async def static_file(request: Request) -> Response:
        if request.method not in ("GET", "HEAD"):
            return fail(404, "찾을 수 없습니다.")
        filename, media_type = STATIC_FILES[request.url.path]
        path = PUBLIC / filename
        if not path.is_file():
            return fail(404, "찾을 수 없습니다.")
        return FileResponse(path, media_type=media_type, headers={
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' data:; base-uri 'none'; frame-ancestors 'none'",
        })

    for route in STATIC_FILES:
        application.add_api_route(route, static_file, methods=METHODS, include_in_schema=False)

    @application.exception_handler(HTTPException)
    async def http_error(request: Request, error: HTTPException) -> Response:
        return fail(error.status_code, "찾을 수 없습니다." if error.status_code == 404 else "지원하지 않는 요청입니다.")

    @application.exception_handler(Exception)
    async def unexpected_error(request: Request, error: Exception) -> Response:
        return fail(500, "서버에서 요청을 처리하지 못했습니다.")

    return application


app = create_app()
