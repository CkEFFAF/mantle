"""Collabora callbacks. Browser cookies, PATs and forwarded hostnames convey no authority."""

import asyncio
from typing import cast
from uuid import UUID

from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from starlette.requests import ClientDisconnect

from mantle.auth.sessions import SessionService
from mantle.files.office import Office
from mantle.files.office_access import InvalidAccess, verify
from mantle.files.office_discovery import InvalidDiscovery
from mantle.files.office_locks import Action, LockConflict
from mantle.files.office_metadata import MAX_FILE
from mantle.files.office_proof import BadProof, Editor
from mantle.files.service import Library
from mantle.substrate.admin import PostgresInstanceAdmin
from mantle.substrate.admin_protocol import requires_mfa
from mantle.substrate.auth import PostgresAuthStore, PostgresLoginStore
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.library import PostgresLibraryStore
from mantle.substrate.library_protocol import (
    Conflict,
    Invalid,
    LibraryError,
    Missing,
    QuotaExceeded,
)

from ..authentication import identity_database

_UPLOAD_SECONDS = 120
router = APIRouter(prefix="/wopi/files", include_in_schema=False)
_SAFE = {
    "Cache-Control": "private, no-store",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}


def _header(request: Request, name: str) -> str | None:
    values = request.headers.getlist("X-WOPI-" + name)
    if len(values) > 1:
        raise Invalid
    return values[0] if values else None


def _number(request: Request, name: str, default: int) -> int:
    value = _header(request, name)
    if value is None:
        return default
    if not value.isascii() or not value.isdecimal() or len(value) > 20:
        raise Invalid
    return int(value)


async def _callback(request: Request, file_id: UUID) -> Office:
    state = request.app.state
    editor: Editor | None = state.office_editor
    if not editor:
        raise Missing
    tokens = request.query_params.getlist("access_token")
    if len(tokens) != 1:
        raise InvalidAccess
    clock = editor.clock
    access = verify(
        state.secrets.token_hmac_key, clock, tokens[0], file_id, write=request.method == "POST"
    )
    discovery = await editor.discovery()
    url = (
        editor.public
        + request.scope["raw_path"].decode("ascii")
        + "?"
        + request.scope["query_string"].decode("ascii")
    )
    discovery.check(
        clock.now(),
        tokens[0],
        url,
        _header(request, "TimeStamp") or "",
        _header(request, "Proof") or "",
        _header(request, "ProofOld") or "",
    )
    database = await identity_database(request)
    store = PostgresLoginStore(database, PostgresEventLog(database, clock))
    sessions = await PostgresAuthStore(database).list_sessions(access.user, clock.now())
    session = next((s for s in sessions if s.id == access.session), None)
    if not session:
        raise InvalidAccess
    identity = await store.active_session(session.token_hash, clock.now())
    if (
        not identity
        or identity.session.user_id != access.user
        or identity.session.id != access.session
        or identity.session.mfa_pending
    ):
        raise InvalidAccess
    if not identity.mfa_enabled:
        policy = (await PostgresInstanceAdmin(database).registration_policy()).mfa_required
        if requires_mfa(policy, is_admin=identity.is_admin):
            raise InvalidAccess
    lib = Library(
        PostgresLibraryStore(database, clock),
        state.library_objects,
        state.library_staging,
        SessionService.principal(identity).tenant(),
        clock,
        state.library_ids,
        state.library_quota,
    )
    return Office(lib, access)


async def _contents(office: Office, request: Request) -> Response:
    limit = _number(request, "MaxExpectedSize", MAX_FILE)
    file = await office.read()
    size = file.blob.size
    if size > limit:
        return Response(status_code=412, headers=_SAFE)
    data = await office.contents(file)
    return StreamingResponse(
        data,
        media_type="application/octet-stream",
        headers={
            **_SAFE,
            "Content-Length": str(size),
            "Content-Disposition": "attachment",
            "Content-Security-Policy": "sandbox",
            "X-WOPI-ItemVersion": str(file.item.current_version_id),
        },
    )


async def _save(office: Office, request: Request) -> Response:
    if _header(request, "Override") != "PUT":
        return Response(status_code=501, headers=_SAFE)
    lock = _header(request, "Lock")
    file = await office.prepare(lock)
    async with request.app.state.office_slots:
        data = bytearray()
        try:
            async with asyncio.timeout(_UPLOAD_SECONDS):
                async for part in request.stream():
                    if len(data) + len(part) > MAX_FILE:
                        raise QuotaExceeded
                    data.extend(part)
        except (TimeoutError, ClientDisconnect):
            return Response(status_code=408, headers=_SAFE)
        digest = await office.stage(bytes(data))
    # A session or file lock could have been revoked during the upload.
    checked = await _callback(request, file.item.id)
    version = await checked.publish(file, lock, digest)
    return Response(headers={**_SAFE, "X-WOPI-ItemVersion": str(version)})


async def _lock(office: Office, request: Request) -> Response:
    action = _header(request, "Override")
    if action not in ("LOCK", "GET_LOCK", "REFRESH_LOCK", "UNLOCK"):
        return Response(status_code=501, headers=_SAFE)
    current = await office.lock(
        cast(Action, action),
        _header(request, "Lock"),
        _header(request, "OldLock"),
        _number(request, "LockExpirationTimeout", 1800),
    )
    headers = _SAFE.copy()
    if action == "GET_LOCK":
        headers["X-WOPI-Lock"] = current.value if current else ""
    return Response(headers=headers)


async def _dispatch(request: Request, file_id: UUID, *, contents: bool) -> Response:
    try:
        office = await _callback(request, file_id)
        if request.method == "GET":
            if contents:
                return await _contents(office, request)
            return JSONResponse((await office.read()).info(), headers=_SAFE)
        if contents:
            return await _save(office, request)
        return await _lock(office, request)
    except InvalidAccess:
        return Response(status_code=401, headers=_SAFE)
    except Missing:
        return Response(status_code=404, headers=_SAFE)
    except LockConflict as exc:
        return Response(status_code=409, headers={**_SAFE, "X-WOPI-Lock": exc.held})
    except Conflict:
        return Response(status_code=409, headers={**_SAFE, "X-WOPI-Lock": ""})
    except QuotaExceeded:
        return Response(status_code=413, headers=_SAFE)
    except (BadProof, InvalidDiscovery):
        return Response(status_code=500, headers=_SAFE)
    except (Invalid, ValueError):
        return Response(status_code=400, headers=_SAFE)
    except LibraryError:
        return Response(status_code=503, headers=_SAFE)


@router.api_route("/{file_id}", methods=["GET", "POST"])
async def file_info(request: Request, file_id: UUID) -> Response:
    return await _dispatch(request, file_id, contents=False)


@router.api_route("/{file_id}/contents", methods=["GET", "POST"])
async def file_contents(request: Request, file_id: UUID) -> Response:
    return await _dispatch(request, file_id, contents=True)
