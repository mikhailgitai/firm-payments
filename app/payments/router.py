from fastapi import APIRouter, HTTPException, Request, Response

from .batch import PaymentBatch
from .service import PaymentRejected, process_batch

router = APIRouter()


@router.post(
    "/v1/payments/bulk",
    status_code=201,
    response_class=Response,
    responses={422: {"description": "Invalid request or rejected payment batch"}},
)
def create_payments(batch: PaymentBatch, request: Request) -> Response:
    try:
        process_batch(request.app.state.pool, batch)
    except PaymentRejected as error:
        raise HTTPException(422, detail={"code": error.code, "message": str(error)}) from error
    return Response(status_code=201)
