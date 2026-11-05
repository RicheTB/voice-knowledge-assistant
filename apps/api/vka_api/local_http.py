"""Bounded single-user loopback transport, separate from domain transactions."""

import asyncio
import ipaddress
import re
import secrets

from starlette.responses import JSONResponse

MAX_BODY_BYTES = 131072
BODY_SECONDS = 5.0
MAX_IN_FLIGHT = 8
MAX_SOURCE_BYTES = 20 * 1024**2
SOURCE_BODY_SECONDS = 30.0
_SOURCE_UPLOAD = re.compile(
    r"/v1/topics/[A-Za-z0-9][A-Za-z0-9._-]{0,127}/source-uploads/"
    r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}/[A-Za-z0-9][A-Za-z0-9._-]{0,127}"
)
_SOURCE_MEDIA = {b"text/plain", b"text/markdown", b"text/html", b"application/pdf"}


def problem(status: int, code: str) -> JSONResponse:
    headers = {"Cache-Control": "no-store"}
    if status == 401:
        headers["WWW-Authenticate"] = "Bearer"
    return JSONResponse({"error": {"code": code}}, status_code=status, headers=headers)


class LocalHTTP:
    def __init__(self, app, *, config):
        self.app = app
        self.in_flight = 0
        self.source_uploads = 0
        host = f"[{config.api_host}]" if ":" in config.api_host else config.api_host
        self.hosts = {f"{host}:{config.api_port}".encode()}
        if config.api_port == 80:
            self.hosts.add(host.encode())
        self.origins = {b"http://" + value for value in self.hosts}
        self.token = ("Bearer " + config.api_token.get_secret_value()).encode("ascii")
        self.workspace = getattr(config, "api_workspace_enabled", False)
        self.sources = getattr(config, "api_sources_enabled", False)

    async def __call__(self, scope, receive, send):
        # Starlette's route regex can match before a trailing newline. Reject
        # decoded controls before choosing the protected/public route boundary.
        if scope["type"] == "http" and any(
            ord(char) < 32 or ord(char) == 127 for char in scope.get("path", "")
        ):
            await problem(400, "invalid_path")(scope, receive, send)
            return
        public_shell = self.workspace and (
            scope.get("path") == "/app" or scope.get("path", "").startswith("/app/")
        )
        if scope["type"] != "http" or not (
            scope["path"] == "/v1" or scope["path"].startswith("/v1/") or public_shell
        ):
            await self.app(scope, receive, send)
            return

        async def reject(status, code):
            await problem(status, code)(scope, receive, send)

        try:
            client = scope.get("client")
            if client is None or not ipaddress.ip_address(client[0]).is_loopback:
                await reject(403, "local_only")
                return
        except ValueError:
            await reject(403, "local_only")
            return
        headers = {}
        sensitive = {
            b"host",
            b"origin",
            b"authorization",
            b"content-length",
            b"content-type",
            b"content-encoding",
            b"transfer-encoding",
        }
        for name, value in scope["headers"]:
            name = name.lower()
            if name in sensitive and name in headers:
                await reject(400, "ambiguous_headers")
                return
            headers[name] = value
        if headers.get(b"host") not in self.hosts:
            await reject(403, "invalid_host")
            return
        if b"origin" in headers and headers[b"origin"] not in self.origins:
            await reject(403, "invalid_origin")
            return
        if not public_shell and not secrets.compare_digest(
            headers.get(b"authorization", b""), self.token
        ):
            await reject(401, "unauthorized")
            return
        if public_shell:
            if scope["method"] not in ("GET", "HEAD"):
                response = problem(405, "method_not_allowed")
                response.headers["Allow"] = "GET, HEAD"
                await response(scope, receive, send)
                return
            if scope.get("query_string"):
                await reject(400, "invalid_query")
                return
        if headers.get(b"content-encoding", b"identity").lower() != b"identity":
            await reject(415, "unsupported_encoding")
            return
        source_upload = bool(
            self.sources and scope["method"] == "POST" and _SOURCE_UPLOAD.fullmatch(scope["path"])
        )
        max_body = MAX_SOURCE_BYTES if source_upload else MAX_BODY_BYTES
        if source_upload:
            if scope.get("query_string"):
                await reject(400, "invalid_query")
                return
            media = headers.get(b"content-type", b"").split(b";", 1)[0].strip().lower()
            if media not in _SOURCE_MEDIA:
                await reject(415, "unsupported_media_type")
                return
        length = headers.get(b"content-length")
        if length is not None:
            if not length or len(length) > 10 or any(c < 48 or c > 57 for c in length):
                await reject(400, "invalid_content_length")
                return
            length = int(length)
            if b"transfer-encoding" in headers:
                await reject(400, "ambiguous_headers")
                return
            if length > max_body:
                await reject(413, "body_too_large")
                return
        if headers.get(b"transfer-encoding", b"chunked").lower() != b"chunked":
            await reject(400, "invalid_transfer_encoding")
            return
        if self.in_flight >= MAX_IN_FLIGHT or (source_upload and self.source_uploads >= 1):
            await reject(503, "server_busy")
            return
        # No await between the capacity check and increment: one event loop per app.
        self.in_flight += 1
        if source_upload:
            self.source_uploads += 1
        response_started = False
        detached = False
        handler_task = None

        async def private_send(message):
            nonlocal response_started
            if detached:
                return
            if message["type"] == "http.response.start":
                response_started = True
                message = dict(
                    message,
                    headers=[
                        (k, v)
                        for k, v in message.get("headers", [])
                        if k.lower() != b"cache-control"
                    ]
                    + [(b"cache-control", b"no-store"), (b"x-content-type-options", b"nosniff")],
                )
                if public_shell:
                    message["headers"] += [
                        (
                            b"content-security-policy",
                            b"default-src 'none'; script-src 'self'; style-src 'self'; "
                            b"img-src 'self' data:; connect-src 'self'; base-uri 'none'; "
                            b"object-src 'none'; frame-ancestors 'none'; form-action 'none'",
                        ),
                        (b"referrer-policy", b"no-referrer"),
                        (b"x-frame-options", b"DENY"),
                    ]
            await send(message)

        body_deadline = asyncio.timeout(SOURCE_BODY_SECONDS if source_upload else BODY_SECONDS)
        try:
            body = bytearray()
            async with body_deadline:
                while True:
                    message = await receive()
                    if message["type"] == "http.disconnect":
                        return
                    if message["type"] != "http.request":
                        await reject(400, "invalid_body")
                        return
                    chunk = message.get("body", b"")
                    if len(body) + len(chunk) > max_body:
                        await reject(413, "body_too_large")
                        return
                    body.extend(chunk)
                    if not message.get("more_body", False):
                        break
            if length is not None and length != len(body):
                await reject(400, "content_length_mismatch")
                return
            if public_shell and body:
                await reject(400, "unexpected_body")
                return
            if body and scope["method"] in {"POST", "PUT", "PATCH"} and not source_upload:
                media = headers.get(b"content-type", b"").split(b";", 1)[0].strip().lower()
                if media != b"application/json":
                    await reject(415, "unsupported_media_type")
                    return
            delivered = False

            async def replay():
                nonlocal delivered
                if not delivered:
                    delivered = True
                    return {"type": "http.request", "body": bytes(body), "more_body": False}
                return await receive()

            # Shield both the ASGI handler and its threadpool wait. Cancelling the
            # transport must not free a capacity slot while SQL is still running.
            handler_task = asyncio.create_task(self.app(scope, replay, private_send))
            await asyncio.shield(handler_task)
        except TimeoutError:
            if not response_started:
                if body_deadline.expired():
                    await reject(408, "body_timeout")
                else:
                    await reject(500, "operation_failed")
        except Exception:
            # Never serialize/log exception repr, which can hold input or credentials.
            if not response_started:
                await reject(500, "operation_failed")
        finally:
            if handler_task is not None and not handler_task.done():
                detached = True

                def finished(task):
                    self.in_flight -= 1
                    if source_upload:
                        self.source_uploads -= 1
                    if not task.cancelled():
                        task.exception()  # Retrieve without logging private exception data.

                handler_task.add_done_callback(finished)
            else:
                self.in_flight -= 1
                if source_upload:
                    self.source_uploads -= 1
