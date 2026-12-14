import json
import logging
from pathlib import Path
from typing import Annotated

import psycopg
from fastapi import APIRouter, Body, HTTPException, Request, Response
from psycopg.errors import DeadlockDetected, LockNotAvailable, QueryCanceled
from psycopg_pool import PoolTimeout, TooManyRequests

from ..events import log_event
from ..json_request import UniqueKeysRoute
from .batch import PaymentBatch
from .repository import UnexpectedRowCount
from .responses import BodyError, InvalidBatch, ServiceError
from .service import CommitOutcomeUnknown, PaymentRejected, process_batch

BULK_PATH = "/v1/payments/bulk"
router = APIRouter(route_class=UniqueKeysRoute)
EXAMPLES = Path(__file__).resolve().parents[2] / "examples"
BatchBody = Annotated[PaymentBatch, Body(openapi_examples={
    "valid": {
        "summary": "Pay three invoices (201)",
        "value": json.loads((EXAMPLES / "request.json").read_text(encoding="utf-8")),
    },
    "insufficient_funds": {
        "summary": "Exceed the starting balance by one cent (422)",
        "value": json.loads((EXAMPLES / "insufficient-funds.json").read_text(encoding="utf-8")),
    },
})]


@router.post(
    BULK_PATH,
    status_code=201,
    response_class=Response,
    responses={
        400: {
            "model": BodyError,
            "description": "Unsupported query parameters, duplicate JSON key or unreadable body",
        },
        413: {
            "model": BodyError,
            "description": "Request body exceeds 4 MiB",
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
        request.state.payment_reason = "database_busy"
        log_event(logging.WARNING, "database_busy", reason=type(error).__name__)
        raise HTTPException(503, detail={"code": "database_busy"}) from error
    except CommitOutcomeUnknown as error:
        request.state.payment_reason = "commit_outcome_unknown"
        log_event(logging.ERROR, "commit_outcome_unknown", payments=len(batch.payments))
        raise HTTPException(500, detail={"code": "commit_outcome_unknown"}) from error
    except (psycopg.Error, UnexpectedRowCount) as error:
        request.state.payment_reason = "database_error"
        if isinstance(error, UnexpectedRowCount):
            log_event(
                logging.ERROR, "database_error", reason="unexpected_row_count",
                operation=error.operation, expected_rows=error.expected, actual_rows=error.actual,
            )
        else:
            log_event(logging.ERROR, "database_error", sqlstate=error.sqlstate)
        raise HTTPException(500, detail={"code": "database_error"}) from error
    return Response(status_code=201)
