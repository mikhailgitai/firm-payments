import json
import logging
import os
from contextlib import asynccontextmanager
from time import monotonic

import psycopg
from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool
from starlette.types import Message, Receive, Scope, Send

from .database import create_pool, payment_database_ready
from .payments.router import BULK_PATH, router

MAX_BODY_BYTES = 4 * 1024 * 1024
logger = logging.getLogger("uvicorn.error")


class ObservedAPI(FastAPI):
    # Wrap FastAPI itself so early body-limit responses and unhandled errors are visible.
    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await super().__call__(scope, receive, send)
            return

        started = monotonic()
        status: int

        async def send_and_measure(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)
            if message["type"] == "http.response.body" and not message.get("more_body", False):
                # Content-Length can trigger a 413 before route matching.
                route = getattr(scope.get("route"), "path", "unmatched")
                if scope["path"] == BULK_PATH:
                    route = BULK_PATH
                logger.info(json.dumps({
                    "event": "request_completed",
                    "method": scope["method"],
                    "route": route,
                    "status": status,
                    "duration_ms": round((monotonic() - started) * 1000, 3),
                }))

        await super().__call__(scope, receive, send_and_measure)


@asynccontextmanager
async def lifespan(app: FastAPI):
    with create_pool(os.environ["DATABASE_URL"]) as pool:
        await run_in_threadpool(pool.wait, timeout=10)
        app.state.pool = pool
        yield


def create_app() -> FastAPI:
    app = ObservedAPI(title="Firm payments", lifespan=lifespan, max_body_size=MAX_BODY_BYTES)

    @app.get("/ready", include_in_schema=False)
    def readiness(request: Request) -> Response:
        try:
            ready = payment_database_ready(request.app.state.pool)
        except psycopg.Error:
            ready = False
        return Response(status_code=204 if ready else 503)

    @app.exception_handler(RequestValidationError)
    async def validation_error(_request: Request, error: RequestValidationError) -> JSONResponse:
        detail = [
            {"type": item["type"], "loc": item["loc"], "msg": item["msg"]}
            for item in error.errors()
        ]
        return JSONResponse(status_code=422, content={"detail": detail})

    app.include_router(router)
    return app
