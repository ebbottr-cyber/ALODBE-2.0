"""Single-operator bearer authentication. No unauthenticated development bypass."""

from __future__ import annotations

import hmac
import re

from fastapi import FastAPI
from starlette.responses import JSONResponse, Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

_TOKEN_PATTERN = re.compile(r"[A-Za-z0-9_-]{32,128}")


def validate_auth_settings(
    host: str, token: str | None, office_token: str | None = None
) -> None:
    if host not in ("127.0.0.1", "::1"):
        raise RuntimeError("ALODBE_HOST must be loopback; use an authenticated TLS proxy")
    if token is None or not _TOKEN_PATTERN.fullmatch(token):
        raise RuntimeError("ALODBE_ACCESS_TOKEN must be a 32-128 character URL-safe secret")
    if office_token is not None and (
        not _TOKEN_PATTERN.fullmatch(office_token) or hmac.compare_digest(token, office_token)
    ):
        raise RuntimeError("ALODBE_OFFICE_READ_TOKEN must be a distinct URL-safe secret")


class ApiAuthMiddleware:
    def __init__(self, app: ASGIApp, token: str, office_token: str | None = None) -> None:
        self.app = app
        self.expected = ("Bearer " + token).encode("ascii")
        self.office_expected = ("Bearer " + office_token).encode("ascii") if office_token else None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path = scope["path"]
        root = scope.get("root_path", "")
        if root and path.startswith(root + "/"):
            path = path[len(root) :]
        if path != "/api" and not path.startswith("/api/"):
            await self.app(scope, receive, send)
            return

        public_health = path == "/api/health" and scope["method"] in ("GET", "HEAD")
        headers = [v for k, v in scope["headers"] if k.lower() == b"authorization"]
        operator = len(headers) == 1 and hmac.compare_digest(headers[0], self.expected)
        office_reader = (
            len(headers) == 1
            and self.office_expected is not None
            and scope["method"] == "GET"
            and path == "/api/office/snapshot"
            and hmac.compare_digest(headers[0], self.office_expected)
        )
        if not public_health and not operator and not office_reader:
            response = JSONResponse(
                {"detail": "authentication_required"},
                status_code=401,
                headers={"WWW-Authenticate": "Bearer", "Cache-Control": "no-store"},
            )
            await response(scope, receive, send)
            return

        async def no_store(message: Message) -> None:
            if message["type"] == "http.response.start":
                message["headers"] = [
                    (k, v) for k, v in message.get("headers", []) if k.lower() != b"cache-control"
                ] + [(b"cache-control", b"no-store")]
            await send(message)

        await self.app(scope, receive, no_store)


def install_auth(app: FastAPI, token: str, office_token: str | None = None) -> None:
    app.add_middleware(ApiAuthMiddleware, token=token, office_token=office_token)

    @app.get("/api/auth/verify", include_in_schema=False)
    def verify() -> Response:
        return Response(status_code=204)
