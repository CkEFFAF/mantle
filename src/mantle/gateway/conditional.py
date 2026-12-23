"""Private replies the browser may ask to skip when nothing changed."""

import json
from hashlib import sha256

from fastapi import Request, Response
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel


def tagged(request: Request, body: BaseModel, basis: object | None = None) -> Response:
    """Answer 304 when the client already holds this body; `basis` leaves volatile fields out."""
    content = jsonable_encoder(body)
    seen = content if basis is None else jsonable_encoder(basis)
    digest = sha256(json.dumps(seen, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    tag = f'W/"{digest[:32]}"'
    headers = {"Cache-Control": "private, no-store", "ETag": tag}
    offered = {part.strip() for part in request.headers.get("if-none-match", "").split(",")}
    if tag in offered:
        return Response(status_code=304, headers=headers)
    return Response(json.dumps(content), media_type="application/json", headers=headers)
