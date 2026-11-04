"""Raw ASGI paths avoid HTTP client's dot-segment normalization masking issues."""

import asyncio
import os
from urllib.parse import unquote

import pytest
from test_workspace_independent import app as app
from test_workspace_independent import offline as offline
from test_workspace_independent import run


async def raw_request(application, raw_path):
    events = []
    delivered = False

    async def receive():
        nonlocal delivered
        if not delivered:
            delivered = True
            return {"type": "http.request", "body": b"", "more_body": False}
        await asyncio.Future()

    async def send(event):
        events.append(event)

    await application(
        {
            "type": "http",
            "asgi": {"version": "3.0", "spec_version": "2.4"},
            "http_version": "1.1",
            "method": "GET",
            "scheme": "http",
            "path": unquote(raw_path),
            "raw_path": raw_path.encode(),
            "query_string": b"",
            "root_path": "",
            "headers": [(b"host", b"127.0.0.1:8000")],
            "client": ("127.0.0.1", 123),
            "server": ("127.0.0.1", 8000),
        },
        receive,
        send,
    )
    return events[0]["status"], b"".join(e.get("body", b"") for e in events)


@pytest.mark.parametrize(
    "path,status",
    [
        ("/app/../v1/topics", 404),
        ("/app/%2e%2e/v1/topics", 404),
        ("/app/assets/../../v1/topics", 404),
        ("/app//v1/topics", 404),
        ("/app/%252e%252e/v1/topics", 404),
        ("/app/%2fv1/topics", 404),
        ("/app/assets/%2e%2e/index.html", 404),
        ("/app/assets/a.js/..", 404),
        ("/app/assets/.hidden.js", 404),
        ("/app/assets/a.js;fake.css", 404),
        ("/app/assets/a%5cb.js", 404),
        ("/app/assets/a.js%00", 400),
        ("/app/INDEX.HTML", 404),
        ("/%61pp/", 200),
        ("/app/%69ndex.html", 200),
        ("/app/assets/entry%2da.js", 200),
        ("/app%2fassets%2fentry-a.css", 200),
        ("/v1/topics", 401),
        ("/%761/topics", 401),
        ("/v1%2ftopics", 401),
        ("/application", 404),
        ("/app-other", 404),
    ],
)
def test_decoded_path_cannot_alias_public_shell_to_business_or_other_files(app, path, status):
    observed, body = asyncio.run(raw_request(app, path))
    assert observed == status
    assert b"PRIVATE_SENTINEL" not in body
    if status == 400:
        assert body == b'{"error":{"code":"invalid_path"}}'


def test_symlink_directory_loop_and_nonregular_asset_are_not_served(app, tmp_path):
    root = app.state.settings.web_dist
    os.mkfifo(root / "assets" / "pipe.js")
    (root / "assets" / "loop.js").symlink_to(root / "assets" / "loop.js")
    (root / "assets" / "directory.js").mkdir()

    async def check(c):
        for name in ("pipe.js", "loop.js", "directory.js"):
            r = await asyncio.wait_for(c.get("/app/assets/" + name), 1)
            assert r.status_code == 503
        # All names below are synthetic reviewer-created files.
        (root / "assets").rename(root / "build-assets")
        outside = tmp_path / "external-assets"
        outside.mkdir()
        (outside / "private.js").write_text("PRIVATE_SENTINEL")
        (root / "assets").symlink_to(outside, target_is_directory=True)
        r = await c.get("/app/assets/private.js")
        assert r.status_code == 503 and "PRIVATE_SENTINEL" not in r.text

    run(app, check)


@pytest.mark.parametrize("path", ["/app%0a", "/app%0A"])
def test_trailing_newline_shell_alias_keeps_loopback_host_and_origin_checks(app, path):
    async def check(c):
        r = await c.get(
            path,
            headers={"Host": "evil.invalid:8000", "Origin": "https://evil.invalid"},
        )
        assert r.status_code == 400 and r.json() == {"error": {"code": "invalid_path"}}

    run(app, check, client=("192.0.2.10", 123))


def test_trailing_newline_shell_alias_cannot_remove_csp_or_accept_query(app):
    async def check(c):
        r = await c.get("/app%0a?asset=assets/entry-a.js")
        assert r.status_code == 400 and r.json() == {"error": {"code": "invalid_path"}}

    run(app, check)
