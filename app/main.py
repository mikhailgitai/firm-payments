import os
from contextlib import asynccontextmanager

import psycopg
from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from .database import create_pool, payment_database_ready
from .payments.router import router

MAX_BODY_BYTES = 4 * 1024 * 1024


@asynccontextmanager
async def lifespan(app: FastAPI):
    with create_pool(os.environ["DATABASE_URL"]) as pool:
        await run_in_threadpool(pool.wait, timeout=10)
        app.state.pool = pool
        yield


def create_app() -> FastAPI:
    app = FastAPI(title="Firm payments", lifespan=lifespan, max_body_size=MAX_BODY_BYTES)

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
