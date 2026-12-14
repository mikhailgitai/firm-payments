import logging
from typing import Annotated

import psycopg
from fastapi import APIRouter, Body, HTTPException, Request, Response
from psycopg.errors import DeadlockDetected, LockNotAvailable, QueryCanceled
from psycopg_pool import PoolTimeout, TooManyRequests

from ..events import log_event
from ..json_request import MAX_BODY_MIB, UniqueKeysRoute
from .batch import PaymentBatch
from .demo import DEMO_DESCRIPTION, SWAGGER_EXAMPLES
from .repository import UnexpectedRowCount
from .responses import BodyError, InvalidBatch, ServiceError
from .service import CommitOutcomeUnknown, PaymentRejected, process_batch

BULK_PATH = "/v1/payments/bulk"
router = APIRouter(route_class=UniqueKeysRoute)
BatchBody = Annotated[PaymentBatch, Body(openapi_examples=SWAGGER_EXAMPLES)]


def _database_failure(
    request: Request, status: int, code: str, *, level: int = logging.ERROR, **fields: object
) -> HTTPException:
    request.state.payment_reason = code
    log_event(level, code, **fields)
    return HTTPException(status, detail={"code": code})


@router.post(
    BULK_PATH,
    tags=["Payments"],
    summary="Process a bulk payment",
    description=(
        "The service records all payments and updates all balances in one transaction. "
        "It returns `201` after commit. If the payer cannot cover the full batch, "
        "it returns `422` with `insufficient_funds` and makes no changes.\n\n"
        + DEMO_DESCRIPTION
    ),
    status_code=201,
    response_description="All payments committed. The response body is empty.",
    response_class=Response,
    responses={
        400: {
            "model": BodyError,
            "description": "Unsupported query parameters, duplicate JSON key or unreadable body",
        },
        413: {
            "model": BodyError,
            "description": f"Request body exceeds {MAX_BODY_MIB} MiB",
            "content": {"text/plain": {"schema": {"type": "string"}}},
        },
        422: {"model": InvalidBatch, "description": "Validation errors or a rejected payment batch"},
        500: {
            "model": ServiceError,
            "description": "Database failure, unknown commit outcome or unhandled server error",
            "content": {
                "text/plain": {"schema": {"type": "string"}, "example": "Internal Server Error"}
            },
        },
        503: {
            "model": ServiceError,
            "description": "Database busy, database timeout or Uvicorn concurrency limit reached",
            "content": {
                "text/plain": {"schema": {"type": "string"}, "example": "Service Unavailable"}
            },
        },
    },
)
def create_payments(batch: BatchBody, request: Request) -> Response:
    if request.query_params:
        raise HTTPException(400, detail="This endpoint accepts no query parameters")
    try:
        process_batch(request.app.state.pool, batch)
    except PaymentRejected as error:
        request.state.payment_reason = error.code
        raise HTTPException(422, detail={"code": error.code, "message": str(error)}) from error
    except (PoolTimeout, TooManyRequests, LockNotAvailable, QueryCanceled, DeadlockDetected) as error:
        raise _database_failure(
            request, 503, "database_busy", level=logging.WARNING, reason=type(error).__name__
        ) from error
    except CommitOutcomeUnknown as error:
        raise _database_failure(
            request, 500, "commit_outcome_unknown", payments=len(batch.payments)
        ) from error
    except (psycopg.Error, UnexpectedRowCount) as error:
        if isinstance(error, UnexpectedRowCount):
            fields = {
                "reason": "unexpected_row_count", "operation": error.operation,
                "expected_rows": error.expected, "actual_rows": error.actual,
            }
        else:
            fields = {"sqlstate": error.sqlstate}
        raise _database_failure(request, 500, "database_error", **fields) from error
    return Response(status_code=201)
