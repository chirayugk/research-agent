"""FastAPI app: auth, research runs (with SSE progress), admin."""

from __future__ import annotations

import hmac
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse

from agent.llm import config_problems
from app.config import get_settings
from app.routers import admin, auth, billing, runs
from app.runs import fail_interrupted_runs, manager
from app.security import _secret

log = logging.getLogger("app")


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    for noisy in ("httpx", "httpcore", "yfinance", "primp", "ddgs"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    _secret()  # fail fast on a missing/weak JWT secret in prod
    for problem in config_problems():
        log.error(
            "LLM misconfigured: %s. Briefs will be generated without prose sections.", problem
        )
    n = fail_interrupted_runs()
    if n:
        log.warning("marked %d interrupted run(s) as failed", n)
    yield
    await manager.shutdown()


s = get_settings()
app = FastAPI(
    title="Company Research Agent API",
    version="0.2.0",
    lifespan=lifespan,
    # Interactive docs only outside production.
    docs_url=None if s.is_prod else "/docs",
    redoc_url=None,
    openapi_url=None if s.is_prod else "/openapi.json",
)


@app.middleware("http")
async def require_internal_key(request: Request, call_next):  # type: ignore[no-untyped-def]
    """When INTERNAL_API_KEY is set, only the web app (which sends it) may call the API."""
    key = get_settings().internal_api_key.get_secret_value()
    if key and request.url.path != "/health":
        sent = request.headers.get("x-internal-key", "")
        if not hmac.compare_digest(sent.encode(), key.encode()):
            return JSONResponse({"detail": "Not found"}, status_code=404)
    return await call_next(request)


@app.middleware("http")
async def security_headers(request: Request, call_next):  # type: ignore[no-untyped-def]
    response: Response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    response.headers.setdefault("Cache-Control", "no-store")
    return response


@app.exception_handler(Exception)
async def unhandled(_: Request, exc: Exception) -> JSONResponse:
    log.exception("unhandled error: %s", exc)
    return JSONResponse({"detail": "Internal server error"}, status_code=500)


app.include_router(auth.router)
app.include_router(runs.router)
app.include_router(admin.router)
app.include_router(billing.router)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
