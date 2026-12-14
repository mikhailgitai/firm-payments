import json
import logging
from contextvars import ContextVar

logger = logging.getLogger("uvicorn.error")
request_id: ContextVar[str | None] = ContextVar("request_id", default=None)


def log_event(level: int, event: str, **fields: object) -> None:
    logger.log(level, json.dumps({"event": event, "request_id": request_id.get(), **fields}))
