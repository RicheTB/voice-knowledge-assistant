"""Source HTTP contracts exercised on ASGI wire, with synthetic repository results."""

import asyncio
import copy
import json
import threading
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import Mock
from urllib.parse import quote, unquote

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr
from vka_api.local_http import LocalHTTP
from vka_api.source_routes import router
from vka_core import source_jobs
from vka_core.queue import QueueError

OWNER = "server-owner"
TOKEN = "synthetic-source-route-token-00000000"
SECRET = "PRIVATE-raw-text-SQL-lease-credentials"
TASK = "11111111-1111-4111-8111-111111111111"
DIGEST = "ab" * 32
BASE = "/v1/topics/topic-one"
UPLOAD = "/source-uploads/source-one/key-one"
POLICY = "/collection-policy"
COLLECTIONS = "/collections"
BY_KEY = COLLECTIONS + "/by-key/key-one"
BY_ID = COLLECTIONS + "/" + TASK
PROVENANCE = "/sources/source-one/provenance?version_sha256=" + DIGEST
AUTH = [(b"host", b"127.0.0.1:8000"), (b"authorization", ("Bearer " + TOKEN).encode())]
JSON = {"content-type": "application/json"}
LIMIT = 20 * 1024**2


def policy(progressive=False):
    return dict(
        mode="progressive" if progressive else "local_only",
        allowed_hosts=["example.com"] if progressive else [],
        revision=1,
        expires_at="2026-11-05T12:00:00+00:00" if progressive else None,
        network_authorized=progressive,
        max_sources=5,
        max_requests=20,
        run_seconds=600,
        search_provider="not_configured",
    )


def policy_body(progressive=False):
    return dict(
        mode="progressive" if progressive else "local_only",
        allowed_hosts=["example.com"] if progressive else [],
        ttl_seconds=60 if progressive else 0,
    )


def submission():
    return {
        "key": "key-one",
        "sources": [{"source_id": "source-one", "url": "https://example.com/article?q=explicit"}],
    }


def index_receipt():
    return dict(
        task_id=TASK,
        state="queued",
        attempts=0,
        owner_id=OWNER,
        scope_id="topic-one",
        profile_id="synthetic-profile",
        base_data_revision=0,
        base_index_revision=0,
        result_generation_id=None,
        result_index_revision=None,
        result_current=False,
        error_code=None,
        inputs=[dict(source_id="source-one", raw_sha256=DIGEST, raw_size=5, version_sha256=DIGEST)],
    )


def receipt(index=None):
    return dict(
        task_id=TASK,
        state="queued",
        phase="queued",
        request_count=0,
        error_code=None,
        source_ids=["source-one"],
        index=index,
    )


def provenance_row():
    return dict(
        raw_sha256=DIGEST,
        raw_size=5,
        media_type="text/plain",
        original_uri="upload:source-one",
        resolved_uri="upload:source-one",
        fetched_at=datetime(2026, 11, 5, tzinfo=UTC),
        title="合成标题",
        page_count=None,
        parser_version="vka-source-v1",
        version_sha256=DIGEST,
    )


def repository():
    repo = Mock(spec=source_jobs.SourceRepository)
    for name in ("get_policy", "set_policy"):
        getattr(repo, name).return_value = policy()
    for name in ("submit_urls", "submit_upload", "get_source", "get_source_by_key"):
        getattr(repo, name).return_value = receipt()
    repo.cancel_source.return_value = True
    repo.provenance.return_value = provenance_row()
    return repo


def build_app(repo, *, middleware=True):
    app = FastAPI()
    config = SimpleNamespace(
        api_owner_id=OWNER,
        api_host="127.0.0.1",
        api_port=8000,
        api_token=SecretStr(TOKEN),
        api_imports_enabled=True,
        api_sources_enabled=True,
        api_workspace_enabled=False,
    )
    app.state.settings = config
    app.state.source_repository = repo
    app.include_router(router)

    @app.get("/health")
    async def health():
        return {"thread": threading.get_ident()}

    return app, LocalHTTP(app, config=config) if middleware else app


@pytest.fixture
def routes():
    repo = repository()
    app, transport = build_app(repo)
    with TestClient(
        transport,
        base_url="http://127.0.0.1:8000",
        client=("127.0.0.1", 1),
        headers={"Authorization": "Bearer " + TOKEN},
    ) as client:
        yield app, client, repo, transport


def assert_error(response, status, code):
    assert response.status_code == status, response.text
    assert response.json() == {"error": {"code": code}}
    assert response.headers["cache-control"] == "no-store"
    assert SECRET not in response.text


async def wire(app, method="POST", target=BASE + UPLOAD, *, headers=(), events=None, auth=True):
    """Raw ASGI, including duplicate headers and assertions on receive invocation."""
    path, _, query = target.partition("?")
    pending = list(events if events is not None else [{"type": "http.request", "body": b""}])
    sent, reads = [], []

    async def receive():
        reads.append(True)
        assert pending, "body must not be read for this request"
        return pending.pop(0)

    async def send(message):
        sent.append(message)

    await app(
        dict(
            type="http",
            asgi={"version": "3.0"},
            http_version="1.1",
            scheme="http",
            root_path="",
            path=unquote(path),
            raw_path=path.encode("ascii"),
            query_string=query.encode("ascii"),
            method=method,
            headers=[*(AUTH if auth else AUTH[:1]), *headers],
            server=("127.0.0.1", 8000),
            client=("127.0.0.1", 1),
        ),
        receive,
        send,
    )
    start = next(item for item in sent if item["type"] == "http.response.start")
    content = b"".join(
        item.get("body", b"") for item in sent if item["type"] == "http.response.body"
    )
    return start["status"], json.loads(content), dict(start["headers"]), len(reads)


OPERATIONS = [
    ("GET", POLICY, "get_policy", {}),
    ("POST", POLICY, "set_policy", {"json": policy_body()}),
    ("POST", COLLECTIONS, "submit_urls", {"json": submission()}),
    (
        "POST",
        UPLOAD,
        "submit_upload",
        {"content": b"\x00\xffbinary", "headers": {"content-type": "application/pdf"}},
    ),
    ("GET", BY_KEY, "get_source_by_key", {}),
    ("GET", BY_ID, "get_source", {}),
    ("POST", BY_ID + "/cancel", "cancel_source", {}),
    ("GET", PROVENANCE, "provenance", {}),
]


@pytest.mark.parametrize("method,suffix,name,kwargs", OPERATIONS)
def test_routes_return_public_envelopes_and_server_owner(routes, method, suffix, name, kwargs):
    _, client, repo, _ = routes
    response = client.request(method, BASE + suffix, **kwargs)
    assert response.status_code == (202 if name.startswith("submit") else 200), response.text
    assert response.headers["cache-control"] == "no-store"
    assert set(response.json()) == {
        "policy"
        if name.endswith("policy")
        else "provenance"
        if name == "provenance"
        else "cancelled"
        if name == "cancel_source"
        else "job"
    }
    call = getattr(repo, name).call_args
    assert call.args[:2] == (OWNER, "topic-one")
    assert len(repo.mock_calls) == 1
    if name == "set_policy":
        assert call.args == (OWNER, "topic-one")
        assert call.kwargs == policy_body()
    elif name == "submit_urls":
        assert call.args[2:] == (submission()["sources"], "key-one")
    elif name == "submit_upload":
        assert call.args[2:] == ("source-one", b"\x00\xffbinary", "application/pdf", "key-one")
    elif name == "provenance":
        assert call.args[2:] == ("source-one", DIGEST)
        assert response.json()["provenance"]["fetched_at"] == "2026-11-05T00:00:00Z"
    elif name in ("get_source", "cancel_source"):
        assert call.args[2:] == (TASK,)
    elif name == "get_source_by_key":
        assert call.args[2:] == ("key-one",)


@pytest.mark.parametrize("suffix", [POLICY, COLLECTIONS])
@pytest.mark.parametrize(
    "raw",
    [
        b"",
        b"{",
        b"[]",
        b"null",
        b'{"key":"a","key":"b"}',
        b'{"key":"a","\\u006bey":"b"}',
        b'{"sources":[{"source_id":"a","source_id":"b"}]}',
        b'{"unknown":{"a":1,"\\u0061":2}}',
        b'{"bad":NaN}',
        b'{"bad":Infinity}',
        b'{"bad":-Infinity}',
        b'{"bad":1e9999}',
        b'{"bad":"\\ud800"}',
        b'{"\\udfff":1}',
        b'{"bad":["\\udfff"]}',
        b'{"bad":"\xff"}',
        b"\xef\xbb\xbf{}",
        "{}".encode("utf-16"),
        b"[" * 1100 + b"]" * 1100,
    ],
)
def test_strict_json_and_shapes_never_reach_repository(routes, suffix, raw):
    _, client, repo, _ = routes
    code = "invalid_body" if raw in (b"[]", b"null") else "invalid_json"
    assert_error(
        client.post(BASE + suffix, content=raw, headers=JSON),
        422 if code == "invalid_body" else 400,
        code,
    )
    assert not repo.mock_calls


@pytest.mark.parametrize("suffix,factory", [(POLICY, policy_body), (COLLECTIONS, submission)])
@pytest.mark.parametrize(
    "field", ["owner", "owner_id", "raw", "text", "path", "content_base64", "x"]
)
def test_unknown_fields_including_client_owner_are_rejected(routes, suffix, factory, field):
    _, client, repo, _ = routes
    body = factory()
    body[field] = SECRET
    assert_error(client.post(BASE + suffix, json=body), 422, "invalid_body")
    if suffix == COLLECTIONS:
        body = factory()
        body["sources"][0][field] = SECRET
        assert_error(client.post(BASE + suffix, json=body), 422, "invalid_body")
    assert not repo.mock_calls


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"mode": "local_only", "allowed_hosts": []},
        {"mode": "progressive", "allowed_hosts": ["example.com"]},
        *[
            dict(mode="progressive", allowed_hosts=["example.com"], ttl_seconds=value)
            for value in (None, True, 1.0, "60", 0, -1, 86401)
        ],
        *[
            dict(mode="progressive", allowed_hosts=hosts, ttl_seconds=60)
            for hosts in (
                [],
                "example.com",
                ["example.com"] * 2,
                ["Example.com", "example.com"],
                ["*.example.com"],
                ["https://example.com"],
                ["example.com:443"],
                ["127.0.0.1"],
                ["localhost"],
                ["example.com\n"],
                ["example.com."],
                [1],
                [f"host{i}.example.com" for i in range(21)],
            )
        ],
        dict(mode="local_only", allowed_hosts=["example.com"], ttl_seconds=0),
        dict(mode="local_only", allowed_hosts=[], ttl_seconds=1),
        dict(mode="local_only", allowed_hosts=[], ttl_seconds=False),
        dict(mode="unknown", allowed_hosts=[], ttl_seconds=0),
    ],
)
def test_policy_requires_explicit_bounded_exact_authorization(routes, body):
    _, client, repo, _ = routes
    assert_error(client.post(BASE + POLICY, json=body), 422, "invalid_body")
    assert not repo.mock_calls


@pytest.mark.parametrize(
    "ttl,hosts",
    [
        (1, ["example.com"]),
        (86400, [f"host{i}.example.com" for i in range(20)]),
        (60, ["例子.测试"]),
    ],
)
def test_progressive_policy_boundaries_and_persistent_response(routes, ttl, hosts):
    _, client, repo, _ = routes
    repo.set_policy.return_value = policy(True)
    body = dict(mode="progressive", allowed_hosts=hosts, ttl_seconds=ttl)
    assert client.post(BASE + POLICY, json=body).json() == {"policy": policy(True)}
    assert repo.set_policy.call_args.kwargs == body


@pytest.mark.parametrize("field", ["key", "source_id"])
@pytest.mark.parametrize(
    "value", [None, True, 1, "", "_x", "-x", "a/b", "a\\b", "é", "a\n", "a" * 129]
)
def test_body_identifiers_use_fullmatch(routes, field, value):
    _, client, repo, _ = routes
    body = submission()
    (body if field == "key" else body["sources"][0])[field] = value
    assert_error(client.post(BASE + COLLECTIONS, json=body), 422, "invalid_body")
    assert not repo.mock_calls


@pytest.mark.parametrize(
    "sources",
    [
        None,
        {},
        [],
        [submission()["sources"][0]] * 2,
        [{"source_id": f"s{i}", "url": "https://example.com"} for i in range(6)],
        [{"source_id": "s", "url": None}],
        [{"source_id": "s", "url": 1}],
        [{"source_id": "s", "url": "x" * 2049}],
    ],
)
def test_url_batch_shape_count_and_duplicates(routes, sources):
    _, client, repo, _ = routes
    assert_error(
        client.post(BASE + COLLECTIONS, json={"key": "one", "sources": sources}),
        422,
        "invalid_body",
    )
    assert not repo.mock_calls


def test_maximum_url_batch_and_identifiers(routes):
    _, client, repo, _ = routes
    sources = [{"source_id": f"s{i}", "url": "https://example.com/"} for i in range(5)]
    sources[0]["source_id"] = "a" * 128
    assert (
        client.post(BASE + COLLECTIONS, json={"key": "k" * 128, "sources": sources}).status_code
        == 202
    )
    assert repo.submit_urls.call_args.args[2:] == (sources, "k" * 128)


@pytest.mark.parametrize("method,suffix,name,kwargs", OPERATIONS)
@pytest.mark.parametrize("query", ["owner=other", "unknown=", "&&", "%", "key=x&key=y"])
def test_queries_are_exact_and_client_cannot_override_owner(
    routes, method, suffix, name, kwargs, query
):
    _, client, repo, _ = routes
    target = BASE + suffix + ("&" if "?" in suffix else "?") + query
    assert_error(client.request(method, target, **kwargs), 400, "invalid_query")
    assert not repo.mock_calls


@pytest.mark.parametrize("suffix", [POLICY, BY_KEY, BY_ID, BY_ID + "/cancel", PROVENANCE])
@pytest.mark.parametrize("body", [b" ", b"{}", b"null"])
def test_get_and_cancel_allow_no_body(routes, suffix, body):
    _, client, repo, _ = routes
    method = "POST" if suffix.endswith("/cancel") else "GET"
    assert_error(
        client.request(method, BASE + suffix, content=body, headers=JSON), 400, "body_not_allowed"
    )
    assert not repo.mock_calls


@pytest.mark.parametrize("value", ["_bad", "-bad", "é", "a\n", "a" * 129])
def test_all_topic_paths_reject_invalid_identifiers(routes, value):
    _, client, repo, _ = routes
    for method, suffix, _, kwargs in OPERATIONS:
        target = "/v1/topics/" + quote(value, safe="") + suffix
        expected = (400, "invalid_path") if value.endswith("\n") else (422, "invalid_identifier")
        if suffix == UPLOAD:
            # Invalid paths never receive the upload MIME/size exception. An
            # empty request reaches route identifier validation without MIME IO.
            kwargs = {}
        assert_error(client.request(method, target, **kwargs), *expected)
    assert not repo.mock_calls


@pytest.mark.parametrize("value", ["_bad", "é", "a\n", "a" * 129])
def test_source_and_key_paths_use_fullmatch(routes, value):
    _, client, repo, _ = routes
    encoded = quote(value, safe="")
    for method, suffix in [
        ("POST", f"/source-uploads/{encoded}/key-one"),
        ("POST", f"/source-uploads/source-one/{encoded}"),
        ("GET", COLLECTIONS + "/by-key/" + encoded),
        ("GET", f"/sources/{encoded}/provenance?version_sha256={DIGEST}"),
    ]:
        expected = (400, "invalid_path") if value.endswith("\n") else (422, "invalid_identifier")
        # Invalid upload paths do not qualify for binary MIME relaxation.
        assert_error(client.request(method, BASE + suffix), *expected)
    assert not repo.mock_calls


@pytest.mark.parametrize(
    "value", ["bad", "1", TASK.replace("-", ""), "{" + TASK + "}", TASK + "\n"]
)
def test_task_ids_are_strict_uuid_paths(routes, value):
    _, client, repo, _ = routes
    for method, end in [("GET", ""), ("POST", "/cancel")]:
        response = client.request(method, BASE + COLLECTIONS + "/" + quote(value, safe="") + end)
        assert_error(
            response,
            *((400, "invalid_path") if value.endswith("\n") else (422, "invalid_identifier")),
        )
    assert not repo.mock_calls


@pytest.mark.parametrize(
    "query,status,code",
    [
        ("", 400, "invalid_query"),
        ("version_sha256", 400, "invalid_query"),
        ("version_sha256=" + DIGEST + "&", 400, "invalid_query"),
        ("version_sha256=" + DIGEST + "&version_sha256=" + DIGEST, 400, "invalid_query"),
        ("version_sha256=%FF", 400, "invalid_query"),
        ("version_sha256=%GG", 400, "invalid_query"),
        ("version_sha256=%", 400, "invalid_query"),
        ("version_sha256=%C3%28", 400, "invalid_query"),
        *[
            ("version_sha256=" + value, 422, "invalid_identifier")
            for value in ("", "ab", "g" * 64, DIGEST + "0", DIGEST + "%0A")
        ],
    ],
)
def test_provenance_requires_one_exact_digest_pair(routes, query, status, code):
    _, client, repo, _ = routes
    assert_error(client.get(BASE + "/sources/source-one/provenance?" + query), status, code)
    assert not repo.mock_calls


def test_uppercase_digest_and_uuid_are_canonicalized(routes):
    _, client, repo, _ = routes
    assert client.get(BASE + PROVENANCE.replace(DIGEST, DIGEST.upper())).status_code == 200
    assert repo.provenance.call_args.args[-1] == DIGEST
    task = "abcdefab-abcd-4bcd-8bcd-abcdefabcdef"
    assert client.get(BASE + COLLECTIONS + "/" + task.upper()).status_code == 200
    assert repo.get_source.call_args.args[-1] == task


ERRORS = [
    (source_jobs.SourceJobError(code), status, code)
    for code, status in {
        "not_found": 404,
        "idempotency_conflict": 409,
        "snapshot_stale": 409,
        "authorization_required": 403,
        "host_denied": 403,
        "pending_limit": 429,
        "content_limit": 413,
        "invalid_source": 422,
        "invalid_url": 422,
        "unsupported_media": 422,
    }.items()
] + [
    (QueueError(SECRET), 503, "storage"),
    (source_jobs.SourceJobError(SECRET), 500, "operation_failed"),
    (RuntimeError(SECRET), 500, "operation_failed"),
    (ValueError(SECRET), 500, "operation_failed"),
]


@pytest.mark.parametrize("method,suffix,name,kwargs", OPERATIONS)
@pytest.mark.parametrize("error,status,code", ERRORS)
def test_all_repository_error_codes_are_static_and_not_retried(
    routes, method, suffix, name, kwargs, error, status, code
):
    _, client, repo, _ = routes
    getattr(repo, name).side_effect = error
    if code == "storage":
        code = "storage_outcome_unknown" if method == "POST" else "storage_unavailable"
    assert_error(client.request(method, BASE + suffix, **kwargs), status, code)
    assert len(repo.mock_calls) == 1


@pytest.mark.parametrize(
    "suffix,name",
    [(BY_ID, "get_source"), (BY_KEY, "get_source_by_key"), (PROVENANCE, "provenance")],
)
def test_unknown_or_noncurrent_source_and_cross_topic_are_404(routes, suffix, name):
    _, client, repo, _ = routes
    getattr(repo, name).return_value = None
    assert_error(client.get(BASE + suffix), 404, "not_found")
    assert_error(client.get(BASE.replace("topic-one", "other") + suffix), 404, "not_found")
    assert getattr(repo, name).call_args.args[:2] == (OWNER, "other")


@pytest.mark.parametrize("method,suffix,name,kwargs", OPERATIONS)
def test_missing_repository_is_static_unavailable(routes, method, suffix, name, kwargs):
    app, client, repo, _ = routes
    app.state.source_repository = None
    assert_error(client.request(method, BASE + suffix, **kwargs), 503, "storage_unavailable")
    assert not repo.mock_calls


@pytest.mark.parametrize("value", [False, True])
def test_cancel_boolean_and_repeat_semantics(routes, value):
    _, client, repo, _ = routes
    repo.cancel_source.return_value = value
    for _ in range(2):
        assert client.post(BASE + BY_ID + "/cancel").json() == {"cancelled": value}


@pytest.mark.parametrize("value", [None, 1, "true", {"private": SECRET}])
def test_cancel_rejects_corrupt_results(routes, value):
    _, client, repo, _ = routes
    repo.cancel_source.return_value = value
    assert_error(client.post(BASE + BY_ID + "/cancel"), 500, "operation_failed")


@pytest.mark.parametrize(
    "method,suffix,name,kwargs", [item for item in OPERATIONS if item[2] != "cancel_source"]
)
def test_public_outputs_are_recursive_whitelists(routes, method, suffix, name, kwargs):
    _, client, repo, _ = routes
    clean = copy.deepcopy(getattr(repo, name).return_value)
    if name in ("submit_upload", "submit_urls", "get_source", "get_source_by_key"):
        clean["index"] = index_receipt()
    dirty = copy.deepcopy(clean)
    private = dict(
        raw=SECRET,
        text=SECRET,
        normalized_text=SECRET,
        sql=SECRET,
        lease_token=SECRET,
        payload=SECRET,
        unknown=SECRET,
    )
    dirty.update(private)
    if "index" in dirty:
        dirty["index"].update(private)
        dirty["index"]["inputs"][0].update(private)
    getattr(repo, name).return_value = dirty
    response = client.request(method, BASE + suffix, **kwargs)
    assert response.status_code in (200, 202), response.text
    if name == "provenance":
        clean["fetched_at"] = "2026-11-05T00:00:00Z"
    assert next(iter(response.json().values())) == clean
    assert SECRET not in response.text


@pytest.mark.parametrize(
    "field,value",
    [
        ("state", SECRET),
        ("phase", SECRET),
        ("error_code", SECRET),
        ("task_id", "not-uuid"),
        ("source_ids", ["a\n"]),
        ("request_count", True),
        ("request_count", 21),
        ("index", {"raw": SECRET}),
    ],
)
def test_corrupt_source_receipts_fail_closed(routes, field, value):
    _, client, repo, _ = routes
    job = receipt()
    job[field] = value
    repo.get_source.return_value = job
    assert_error(client.get(BASE + BY_ID), 500, "operation_failed")


@pytest.mark.parametrize("code", sorted(source_jobs.FAILURES))
def test_all_persisted_collection_failures_are_readable(routes, code):
    _, client, repo, _ = routes
    job = receipt()
    job.update(state="failed", phase="failed", error_code=code)
    repo.get_source.return_value = job
    assert client.get(BASE + BY_ID).json() == {"job": job}


@pytest.mark.parametrize(
    "state,phase",
    [(s, s) for s in ("queued", "running", "succeeded", "failed", "cancelled")]
    + [
        ("succeeded", s)
        for s in (
            "index_queued",
            "index_running",
            "index_failed",
            "index_cancelled",
            "index_stale",
            "complete",
        )
    ],
)
def test_collection_and_index_phases_remain_distinct(routes, state, phase):
    _, client, repo, _ = routes
    job = receipt(index_receipt() if phase.startswith("index_") or phase == "complete" else None)
    job.update(state=state, phase=phase)
    repo.get_source.return_value = job
    assert client.get(BASE + BY_ID).json() == {"job": job}


@pytest.mark.parametrize(
    "name,field,value",
    [
        ("get_policy", "mode", SECRET),
        ("get_policy", "allowed_hosts", ["*.example.com"]),
        ("get_policy", "search_provider", SECRET),
        ("get_policy", "expires_at", SECRET),
        ("provenance", "media_type", SECRET),
        ("provenance", "fetched_at", SECRET),
        ("provenance", "fetched_at", datetime(2026, 11, 5)),
        ("provenance", "raw_sha256", SECRET),
        ("provenance", "title", "\ud800"),
    ],
)
def test_corrupt_policy_or_provenance_fail_closed(routes, name, field, value):
    _, client, repo, _ = routes
    getattr(repo, name).return_value[field] = value
    assert_error(
        client.get(BASE + (POLICY if name == "get_policy" else PROVENANCE)), 500, "operation_failed"
    )


@pytest.mark.parametrize(
    "media",
    [
        "text/plain",
        "text/markdown; charset=utf-8",
        'text/html; charset="utf-8"',
        'application/pdf; name="a; b.pdf"',
        'text/plain; x="a\\"b"',
        "text/plain; charset=UTF-8; x=ok \t",
    ],
)
def test_200kb_raw_binary_upload_crosses_real_middleware(routes, media):
    _, client, repo, middleware = routes
    raw = bytes(range(256)) * 800
    response = client.post(BASE + UPLOAD, content=raw, headers={"content-type": media})
    assert response.status_code == 202, response.text
    assert repo.submit_upload.call_args.args == (
        OWNER,
        "topic-one",
        "source-one",
        raw,
        media.split(";")[0],
        "key-one",
    )
    assert middleware.in_flight == middleware.source_uploads == 0


@pytest.mark.parametrize(
    "media",
    [
        "text/plain;",
        "text/plain; charset",
        "text/plain; charset=",
        'text/plain; charset="unterminated',
        "text/plain; x=1; X=2",
        "text/plain; x=ok garbage",
        'text/plain; x="ok"garbage',
        'text/plain; x="a\nb"',
        "text/plain; x=é",
    ],
)
def test_malformed_mime_parameters_are_not_accepted_as_prefixes(routes, media):
    _, _, repo, middleware = routes
    status, body, _, _ = asyncio.run(
        wire(
            middleware,
            headers=[(b"content-type", media.encode("latin-1"))],
            events=[{"type": "http.request", "body": b"raw"}],
        )
    )
    assert (status, body) == (422, {"error": {"code": "unsupported_media"}})
    assert not repo.mock_calls


@pytest.mark.parametrize(
    "headers,auth,status,code",
    [
        (
            [(b"content-type", b"application/pdf"), (b"content-length", b"20971521")],
            True,
            413,
            "body_too_large",
        ),
        (
            [(b"content-type", b"application/pdf"), (b"content-length", b"20971521")],
            False,
            401,
            "unauthorized",
        ),
        ([(b"content-type", b"application/json")], True, 415, "unsupported_media_type"),
        ([(b"content-type", b"application/octet-stream")], True, 415, "unsupported_media_type"),
        ([], True, 415, "unsupported_media_type"),
        (
            [(b"content-type", b"text/plain"), (b"content-type", b"text/html")],
            True,
            400,
            "ambiguous_headers",
        ),
        (
            [(b"content-type", b"text/plain"), (b"content-encoding", b"gzip")],
            True,
            415,
            "unsupported_encoding",
        ),
    ],
)
def test_static_wire_rejections_happen_before_body(routes, headers, auth, status, code):
    _, _, repo, middleware = routes
    actual, body, response_headers, reads = asyncio.run(
        wire(middleware, headers=headers, auth=auth, events=[])
    )
    assert (actual, body, reads) == (status, {"error": {"code": code}}, 0)
    assert response_headers[b"cache-control"] == b"no-store"
    assert middleware.in_flight == middleware.source_uploads == 0
    assert not repo.mock_calls


def test_upload_query_is_rejected_before_body(routes):
    _, _, repo, middleware = routes
    result = asyncio.run(
        wire(
            middleware,
            target=BASE + UPLOAD + "?owner=other",
            headers=[(b"content-type", b"text/plain")],
            events=[],
        )
    )
    assert result[:2] == (400, {"error": {"code": "invalid_query"}})
    assert result[3] == 0 and not repo.mock_calls


def test_empty_upload_and_streamed_size_limit(routes):
    _, client, repo, middleware = routes
    assert_error(
        client.post(BASE + UPLOAD, content=b"", headers={"content-type": "text/plain"}),
        422,
        "invalid_source",
    )
    events = [{"type": "http.request", "body": b"x" * (LIMIT // 2), "more_body": True}] * 2
    events.append({"type": "http.request", "body": b"x"})
    result = asyncio.run(
        wire(middleware, headers=[(b"content-type", b"application/pdf")], events=events)
    )
    assert result[:2] == (413, {"error": {"code": "body_too_large"}})
    assert result[3] == 3 and not repo.mock_calls


@pytest.mark.parametrize(
    "method,suffix",
    [
        ("PUT", UPLOAD),
        ("POST", UPLOAD + "/extra"),
        ("POST", UPLOAD + "/"),
        ("POST", COLLECTIONS),
        ("POST", "/source-uploads/_bad/key-one"),
    ],
)
def test_large_upload_exception_is_exact_post_path_only(routes, method, suffix):
    _, _, repo, middleware = routes
    status, body, _, reads = asyncio.run(
        wire(
            middleware,
            method=method,
            target=BASE + suffix,
            headers=[(b"content-length", b"204800"), (b"content-type", b"application/pdf")],
            events=[],
        )
    )
    assert (status, body, reads) == (413, {"error": {"code": "body_too_large"}}, 0)
    assert not repo.mock_calls


def test_upload_size_limit_remains_bounded_without_middleware():
    repo = repository()
    _, app = build_app(repo, middleware=False)
    with TestClient(app) as client:
        assert_error(
            client.post(
                BASE + UPLOAD, content=b"x" * (LIMIT + 1), headers={"content-type": "text/plain"}
            ),
            413,
            "content_limit",
        )
    assert not repo.mock_calls


def test_raw_upload_does_not_interpret_json_base64_or_paths(routes):
    _, client, repo, _ = routes
    for raw in (b'{"path":"/private/file.pdf"}', b"aGVsbG8=", b"/private/file.pdf"):
        assert (
            client.post(
                BASE + UPLOAD, content=raw, headers={"content-type": "text/plain"}
            ).status_code
            == 202
        )
        assert repo.submit_upload.call_args.args[3] == raw


@pytest.mark.parametrize("method,suffix,name,kwargs", OPERATIONS)
def test_every_repository_call_runs_outside_event_loop(routes, method, suffix, name, kwargs):
    _, client, repo, _ = routes
    loop = client.get("/health").json()["thread"]
    result = getattr(repo, name).return_value
    threads = []

    def record(*args, **kwargs):
        threads.append(threading.get_ident())
        return result

    getattr(repo, name).side_effect = record
    assert client.request(method, BASE + suffix, **kwargs).status_code in (200, 202)
    assert len(threads) == 1 and threads[0] != loop


def test_cancelled_transport_retains_single_upload_slot_until_database_finishes():
    repo = repository()
    _, middleware = build_app(repo)
    entered, release = threading.Event(), threading.Event()

    def blocked(*_args):
        entered.set()
        assert release.wait(5)
        return receipt()

    repo.submit_upload.side_effect = blocked

    async def exercise():
        task = asyncio.create_task(
            wire(
                middleware,
                headers=[(b"content-type", b"application/pdf")],
                events=[{"type": "http.request", "body": b"x" * 204800}],
            )
        )
        try:
            assert await asyncio.to_thread(entered.wait, 2)
            assert middleware.source_uploads == 1
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            assert middleware.source_uploads == middleware.in_flight == 1
            result = await wire(middleware, headers=[(b"content-type", b"text/plain")], events=[])
            assert result[:2] == (503, {"error": {"code": "server_busy"}})
            assert result[3] == 0
            result = await wire(middleware, method="GET", target=BASE + POLICY)
            assert result[0] == 200
        finally:
            release.set()
            for _ in range(200):
                if middleware.in_flight == 0:
                    break
                await asyncio.sleep(0.005)
        assert middleware.source_uploads == middleware.in_flight == 0
        assert repo.submit_upload.call_count == 1

    asyncio.run(exercise())


def test_invalid_url_uses_real_repository_validation_without_database_or_network():
    repo = source_jobs.SourceRepository("host=/private/tmp/unused dbname=test user=test")
    _, app = build_app(repo)
    with TestClient(
        app,
        base_url="http://127.0.0.1:8000",
        client=("127.0.0.1", 1),
        headers={"Authorization": "Bearer " + TOKEN},
    ) as client:
        for url in (
            "http://example.com",
            "https://127.0.0.1",
            "https://example.com:443",
            "https://example.com/#fragment",
            "https://user:password@example.com",
        ):
            body = submission()
            body["sources"][0]["url"] = url
            assert_error(client.post(BASE + COLLECTIONS, json=body), 422, "invalid_url")


def test_openapi_requests_responses_and_exact_parameters(routes):
    app, _, _, _ = routes
    schema = app.openapi()
    paths = schema["paths"]
    body = paths["/v1/topics/{topic_id}/collections"]["post"]["requestBody"]["content"][
        "application/json"
    ]["schema"]
    assert set(body["required"]) == {"key", "sources"}
    assert body["additionalProperties"] is False
    assert body["properties"]["sources"]["minItems"] == 1
    assert body["properties"]["sources"]["maxItems"] == 5
    item = body["properties"]["sources"]["items"]
    assert set(item["required"]) == {"source_id", "url"} and item["additionalProperties"] is False
    assert "$ref" not in json.dumps(body)
    policy_schema = paths["/v1/topics/{topic_id}/collection-policy"]["post"]["requestBody"][
        "content"
    ]["application/json"]["schema"]
    assert set(policy_schema["required"]) == {"mode", "allowed_hosts", "ttl_seconds"}
    assert len(policy_schema["oneOf"]) == 2 and policy_schema["additionalProperties"] is False
    binary = paths["/v1/topics/{topic_id}/source-uploads/{source_id}/{key}"]["post"]["requestBody"][
        "content"
    ]
    assert set(binary) == {"text/plain", "text/markdown", "text/html", "application/pdf"}
    assert all(value["schema"]["format"] == "binary" for value in binary.values())
    for path, operations in paths.items():
        if not path.startswith("/v1"):
            continue
        for method, operation in operations.items():
            assert operation["security"] == [{"LocalBearer": []}]
            assert "SourceErrorResponse" in json.dumps(operation["responses"]["422"])
            query = [p for p in operation.get("parameters", []) if p["in"] == "query"]
            if path.endswith("/provenance"):
                assert (
                    len(query) == 1
                    and query[0]["name"] == "version_sha256"
                    and query[0]["required"]
                )
            else:
                assert query == []
            if method == "get" or path.endswith("/cancel"):
                assert "requestBody" not in operation
            assert all("pattern" in p["schema"] for p in operation.get("parameters", []))
    models = schema["components"]["schemas"]
    assert set(models["SourceReceipt"]["required"]) == set(receipt())
    assert set(models["CollectionPolicy"]["required"]) == set(policy())
    assert set(models["Provenance"]["required"]) == set(provenance_row())
    assert models["Provenance"]["properties"]["fetched_at"]["format"] == "date-time"
    assert SECRET not in json.dumps(schema) and TOKEN not in json.dumps(schema)


def test_real_create_app_source_router_and_openapi_wiring():
    from vka_api.main import create_app
    from vka_core.config import Settings

    assert Settings().api_sources_enabled is False
    config = Settings(
        api_imports_enabled=True,
        api_sources_enabled=True,
        api_owner_id=OWNER,
        api_token=TOKEN,
        database_url="host=/private/tmp/unused dbname=test user=test",
    )
    app = create_app(config)
    assert isinstance(app.state.source_repository, source_jobs.SourceRepository)
    repo = repository()
    app.state.source_repository = repo
    with TestClient(
        app,
        base_url="http://127.0.0.1:8000",
        client=("127.0.0.1", 1),
        headers={"Authorization": "Bearer " + TOKEN},
    ) as client:
        response = client.post(
            BASE + UPLOAD, content=b"\x00\xff" * 102400, headers={"content-type": "application/pdf"}
        )
        assert response.status_code == 202, response.text
        assert client.get(BASE + POLICY).json() == {"policy": policy()}
        schema = client.get("/openapi.json").json()
        assert "LocalBearer" in schema["components"]["securitySchemes"]
        assert "/v1/topics/{topic_id}/imports" in schema["paths"]
        assert "/v1/topics/{topic_id}/collections" in schema["paths"]
        assert TOKEN not in json.dumps(schema)
