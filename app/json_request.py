import json

from fastapi import HTTPException, Request, Response
from fastapi.routing import APIRoute

MAX_BODY_MIB = 4


def unique_fields(pairs: list[tuple[str, object]]) -> dict[str, object]:
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise HTTPException(400, detail="Duplicate JSON key")
    return fields


class UniqueKeysRequest(Request):
    async def json(self) -> object:
        # Inspect each object before the JSON decoder discards repeated keys.
        return json.loads(await self.body(), object_pairs_hook=unique_fields)


class UniqueKeysRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def handle(request: Request) -> Response:
            return await handler(UniqueKeysRequest(request.scope, request.receive))

        return handle
