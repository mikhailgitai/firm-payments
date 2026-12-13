import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from .database import create_pool
from .payments.router import router


@asynccontextmanager
async def lifespan(app: FastAPI):
    with create_pool(os.environ["DATABASE_URL"]) as pool:
        await run_in_threadpool(pool.wait, timeout=10)
        app.state.pool = pool
        yield


def create_app() -> FastAPI:
    app = FastAPI(title="Firm payments", lifespan=lifespan)

    @app.exception_handler(RequestValidationError)
    async def validation_error(_request: Request, error: RequestValidationError) -> JSONResponse:
        detail = [
            {"type": item["type"], "loc": item["loc"], "msg": item["msg"]}
            for item in error.errors()
        ]
        return JSONResponse(status_code=422, content={"detail": detail})

    app.include_router(router)
    return app
