import logging
import os
from contextlib import asynccontextmanager
from time import monotonic
from uuid import uuid4

import psycopg
from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import MutableHeaders
from starlette.types import Message, Receive, Scope, Send

from .database import create_pool, payment_database_ready
from .events import log_event, request_id
from .json_request import MAX_BODY_MIB
from .payments.router import BULK_PATH, router

MAX_BODY_BYTES = MAX_BODY_MIB * 1024 * 1024


def response_outcome(status: int, reason: str | None) -> str:
    if status == 422:
        return "business_rejected" if reason else "validation_error"
    if status >= 500:
        return "server_error"
    if status >= 400:
        return "client_error"
    if status >= 300:
        return "redirect"
    return "success"


class ObservedAPI(FastAPI):
    # Wrap FastAPI itself so early body-limit responses and unhandled errors are visible.
    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await super().__call__(scope, receive, send)
            return

        started = monotonic()
        identifier = uuid4().hex
        status: int

        async def send_and_measure(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                MutableHeaders(scope=message)["X-Request-ID"] = identifier
            await send(message)
            if message["type"] == "http.response.body" and not message.get("more_body", False):
                # Content-Length can trigger a 413 before route matching.
                route = getattr(scope.get("route"), "path", None)
                if scope["path"] == BULK_PATH:
                    route = BULK_PATH
                elif route is None:
                    route = self.state.docs_routes.get(scope.get("endpoint"), "unmatched")
                reason = scope.get("state", {}).get("payment_reason")
                log_event(
                    logging.INFO, "request_completed",
                    method=scope["method"], route=route, status=status,
                    outcome=response_outcome(status, reason), reason=reason,
                    duration_ms=round((monotonic() - started) * 1000, 3),
                )

        # FastAPI copies the context into the synchronous payment worker.
        token = request_id.set(identifier)
        try:
            await super().__call__(scope, receive, send_and_measure)
        finally:
            request_id.reset(token)


@asynccontextmanager
async def lifespan(app: FastAPI):
    with create_pool(os.environ["DATABASE_URL"]) as pool:
        await run_in_threadpool(pool.wait, timeout=10)
        app.state.pool = pool
        yield


def create_app() -> FastAPI:
    app = ObservedAPI(title="Firm payments", lifespan=lifespan, max_body_size=MAX_BODY_BYTES)
    # FastAPI's built-in pages set scope["endpoint"] but omit scope["route"].
    # Capture their registered paths before adding the application routes.
    app.state.docs_routes = {route.endpoint: route.path for route in app.routes}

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
