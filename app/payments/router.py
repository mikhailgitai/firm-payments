import logging

import psycopg
from fastapi import APIRouter, HTTPException, Request, Response
from psycopg.errors import DeadlockDetected, LockNotAvailable, QueryCanceled
from psycopg_pool import PoolTimeout, TooManyRequests

from ..json_request import UniqueKeysRoute
from .batch import PaymentBatch
from .responses import BodyError, InvalidBatch, ServiceError
from .service import CommitOutcomeUnknown, PaymentRejected, process_batch

BULK_PATH = "/v1/payments/bulk"
router = APIRouter(route_class=UniqueKeysRoute)
logger = logging.getLogger("uvicorn.error")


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
        500: {"model": ServiceError, "description": "Database failure or unknown commit outcome"},
        503: {
            "model": ServiceError,
            "description": "Database busy, database timeout or Uvicorn concurrency limit reached",
            "content": {
                "text/plain": {"schema": {"type": "string"}, "example": "Service Unavailable"}
            },
        },
    },
)
def create_payments(batch: PaymentBatch, request: Request) -> Response:
    if request.query_params:
        raise HTTPException(400, detail="This endpoint accepts no query parameters")
    try:
        process_batch(request.app.state.pool, batch)
    except PaymentRejected as error:
        request.state.payment_reason = error.code
        raise HTTPException(422, detail={"code": error.code, "message": str(error)}) from error
    except (PoolTimeout, TooManyRequests, LockNotAvailable, QueryCanceled, DeadlockDetected) as error:
        request.state.payment_reason = "database_busy"
        logger.warning("event=database_busy reason=%s", type(error).__name__)
        raise HTTPException(503, detail={"code": "database_busy"}) from error
    except CommitOutcomeUnknown as error:
        request.state.payment_reason = "commit_outcome_unknown"
        logger.error("event=commit_outcome_unknown payments=%d", len(batch.payments))
        raise HTTPException(500, detail={"code": "commit_outcome_unknown"}) from error
    except psycopg.Error as error:
        request.state.payment_reason = "database_error"
        logger.error("event=database_error sqlstate=%s", error.sqlstate)
        raise HTTPException(500, detail={"code": "database_error"}) from error
    return Response(status_code=201)
