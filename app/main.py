import os
from contextlib import asynccontextmanager

from fastapi import FastAPI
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
    app.include_router(router)
    return app
