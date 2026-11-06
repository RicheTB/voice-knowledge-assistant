import asyncio
import copy
import json
import threading
from types import SimpleNamespace
from unittest.mock import Mock
from urllib.parse import quote

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr
from vka_api.local_http import LocalHTTP
from vka_api.main import create_app
from vka_api.search_routes import router
from vka_core.config import Settings
from vka_core.local_search import SearchError

OWNER = "server-owner"
TOKEN = "synthetic-search-token_" * 2
SECRET = "private-path-owner-token-must-not-leak"
GENERATION = "12345678-abcd-1234-abcd-123456789abc"
CHUNK = "a" * 64
OTHER_CHUNK = "b" * 64
BASE = "/v1/topics/topic-one"
MAX_REVISION = 9_223_372_036_854_775_807
OPERATIONS = [("/search", "search"), ("/evidence/resolve", "resolve")]


def snapshot():
    return {"generation_id": GENERATION, "index_revision": 2, "data_revision": 3}


def request_body(method):
    if method == "search":
        return {"query": "中文检索"}
    return {"snapshot": snapshot(), "chunk_ids": [CHUNK]}


def result(method):
    evidence = {
        "chunk_id": CHUNK,
        "source_id": "source-one",
        "version_sha256": "c" * 64,
        "chunker": "unicode-window-v1-256-32",
        "ordinal": 0,
        "start": 4,
        "end": 8,
        "text": "中文资料",
    }
    public = {
        "schema_version": 1,
        "snapshot": snapshot() | {"profile_id": "bge-m3-test"},
        "evidence": [evidence],
    }
    if method == "search":
        public.update(result_kind="evidence_candidates", retrieval_mode="dense")
        evidence["score"] = 0.75
    else:
        public["missing_chunk_ids"] = []
    return public


@pytest.fixture
def routes():
    service = Mock()
    service.search.return_value = result("search")
    service.resolve.return_value = result("resolve")
    app = FastAPI()
    app.state.settings = SimpleNamespace(
        api_host="127.0.0.1", api_port=8000, api_token=SecretStr(TOKEN), api_owner_id=OWNER
    )
    app.state.search_service = service
    app.include_router(router)
    app.add_middleware(LocalHTTP, config=app.state.settings)

    @app.get("/health")
    async def health():
        return {"thread": threading.get_ident()}

    with TestClient(
        app,
        base_url="http://127.0.0.1:8000",
        client=("127.0.0.1", 123),
        headers={"Authorization": "Bearer " + TOKEN},
    ) as client:
        yield app, client, service


def assert_error(response, status, code):
    assert response.status_code == status, response.text
    assert response.json() == {"error": {"code": code}}
    assert response.headers["cache-control"] == "no-store"
    assert SECRET not in response.text


def test_search_normalizes_query_and_uses_only_server_owner(routes):
    _, client, service = routes
    response = client.post(BASE + "/search", json={"query": "  e\u0301\r\n中文\r尾  "})
    assert response.status_code == 200
    assert response.json() == result("search")
    assert response.headers["cache-control"] == "no-store"
    service.search.assert_called_once_with(OWNER, "topic-one", "é\n中文\n尾", 5)
    service.resolve.assert_not_called()


def test_resolve_canonicalizes_generation_and_preserves_id_order(routes):
    _, client, service = routes
    body = {
        "snapshot": snapshot() | {"generation_id": GENERATION.upper()},
        "chunk_ids": [OTHER_CHUNK, CHUNK],
    }
    response = client.post(BASE + "/evidence/resolve", json=body)
    assert response.status_code == 200
    assert response.json() == result("resolve")
    service.resolve.assert_called_once_with(OWNER, "topic-one", snapshot(), [OTHER_CHUNK, CHUNK])
    service.search.assert_not_called()


@pytest.mark.parametrize("suffix,method", OPERATIONS)
@pytest.mark.parametrize(
    "raw",
    [
        b"",
        b"{",
        b'{"query":"a","query":"b"}',
        b'{"query":"a","\\u0071uery":"b"}',
        b'{"snapshot":{"index_revision":1,"index_revision":2}}',
        b'{"x":{"a":1,"\\u0061":2}}',
        b'{"x":NaN}',
        b'{"x":Infinity}',
        b'{"x":-Infinity}',
        b'{"x":1e9999}',
        b'{"x":"\\ud800"}',
        b'{"\\udfff":1}',
        b'{"x":["\\udfff"]}',
        b'{"query":"\xff"}',
        b"\xef\xbb\xbf{}",
        "{}".encode("utf-16"),
        b"[" * 1100 + b"]" * 1100,
    ],
)
def test_strict_json_rejected_before_service(routes, suffix, method, raw):
    _, client, service = routes
    assert_error(
        client.post(BASE + suffix, content=raw, headers={"Content-Type": "application/json"}),
        400,
        "invalid_json",
    )
    assert not service.mock_calls


@pytest.mark.parametrize("suffix,method", OPERATIONS)
@pytest.mark.parametrize("value", [None, [], "text", 1, True, {}])
def test_wrong_shape_is_private(routes, suffix, method, value):
    _, client, service = routes
    assert_error(
        client.post(
            BASE + suffix, content=json.dumps(value), headers={"Content-Type": "application/json"}
        ),
        422,
        "invalid_body",
    )
    assert not service.mock_calls


@pytest.mark.parametrize(
    "value", [None, False, 1, [], {}, "", " \r\n\t", "x\0y", "x" * 257, " " * 4096 + "x"]
)
def test_invalid_query_rejected_before_service(routes, value):
    _, client, service = routes
    assert_error(client.post(BASE + "/search", json={"query": value}), 422, "invalid_body")
    assert not service.mock_calls


@pytest.mark.parametrize(
    "query,normalized",
    [
        ("x" * 256, "x" * 256),
        ("e\u0301" * 256, "é" * 256),
        (" " * 4095 + "x", "x"),
        ("中" * 256, "中" * 256),
    ],
)
def test_query_limits_apply_after_normalization_but_raw_bytes_before_it(routes, query, normalized):
    _, client, service = routes
    assert client.post(BASE + "/search", json={"query": query}).status_code == 200
    service.search.assert_called_once_with(OWNER, "topic-one", normalized, 5)


def test_query_raw_bound_is_utf8_bytes(routes):
    _, client, service = routes
    assert_error(
        client.post(BASE + "/search", json={"query": "\u3000" * 1366 + "x"}), 422, "invalid_body"
    )
    assert not service.mock_calls


@pytest.mark.parametrize("k", [None, True, False, "5", 5.0, 0, -1, 11, [], {}])
def test_k_is_strict_bounded_integer(routes, k):
    _, client, service = routes
    assert_error(client.post(BASE + "/search", json={"query": "text", "k": k}), 422, "invalid_body")
    assert not service.mock_calls


@pytest.mark.parametrize("k", [1, 10])
def test_k_boundaries(routes, k):
    _, client, service = routes
    assert client.post(BASE + "/search", json={"query": "text", "k": k}).status_code == 200
    service.search.assert_called_once_with(OWNER, "topic-one", "text", k)


@pytest.mark.parametrize("suffix,method", OPERATIONS)
@pytest.mark.parametrize(
    "field", ["owner", "owner_id", "profile_id", "model", "path", "vector", "unknown"]
)
def test_unknown_fields_forbidden(routes, suffix, method, field):
    _, client, service = routes
    body = request_body(method) | {field: SECRET}
    assert_error(client.post(BASE + suffix, json=body), 422, "invalid_body")
    assert not service.mock_calls


@pytest.mark.parametrize("field", ["profile_id", "owner_id", "lease_token", "unknown"])
def test_snapshot_extra_fields_forbidden(routes, field):
    _, client, service = routes
    body = request_body("resolve")
    body["snapshot"][field] = SECRET
    assert_error(client.post(BASE + "/evidence/resolve", json=body), 422, "invalid_body")
    assert not service.mock_calls


@pytest.mark.parametrize("field", ["index_revision", "data_revision"])
@pytest.mark.parametrize("value", [None, True, False, "1", 1.0, -1, MAX_REVISION + 1])
def test_revision_is_strict_signed_bigint(routes, field, value):
    _, client, service = routes
    body = request_body("resolve")
    body["snapshot"][field] = value
    assert_error(client.post(BASE + "/evidence/resolve", json=body), 422, "invalid_body")
    assert not service.mock_calls


@pytest.mark.parametrize("revision", [0, MAX_REVISION])
def test_revision_boundaries(routes, revision):
    _, client, service = routes
    body = request_body("resolve")
    body["snapshot"].update(index_revision=revision, data_revision=revision)
    assert client.post(BASE + "/evidence/resolve", json=body).status_code == 200
    assert service.resolve.call_args.args[2] == body["snapshot"]


@pytest.mark.parametrize(
    "generation",
    [None, True, 1, "bad", GENERATION.replace("-", ""), "{" + GENERATION + "}", GENERATION + "\n"],
)
def test_generation_requires_hyphenated_uuid(routes, generation):
    _, client, service = routes
    body = request_body("resolve")
    body["snapshot"]["generation_id"] = generation
    assert_error(client.post(BASE + "/evidence/resolve", json=body), 422, "invalid_body")
    assert not service.mock_calls


@pytest.mark.parametrize(
    "ids",
    [
        None,
        {},
        CHUNK,
        [],
        [CHUNK] * 2,
        [f"{i:064x}" for i in range(11)],
        [True],
        [1],
        [None],
        ["a" * 63],
        ["a" * 65],
        ["A" * 64],
        ["g" * 64],
        [CHUNK + "\n"],
    ],
)
def test_chunk_ids_are_unique_bounded_lower_hex(routes, ids):
    _, client, service = routes
    body = request_body("resolve") | {"chunk_ids": ids}
    assert_error(client.post(BASE + "/evidence/resolve", json=body), 422, "invalid_body")
    assert not service.mock_calls


def test_ten_unique_chunk_ids_accepted(routes):
    _, client, service = routes
    ids = [f"{i:064x}" for i in range(10)]
    assert (
        client.post(
            BASE + "/evidence/resolve", json=request_body("resolve") | {"chunk_ids": ids}
        ).status_code
        == 200
    )
    assert service.resolve.call_args.args[3] == ids


@pytest.mark.parametrize("suffix,method", OPERATIONS)
@pytest.mark.parametrize("query", ["?owner=x", "?k=5", "?owner=", "?&&", "?%", "?query=x&query=y"])
def test_every_query_parameter_rejected(routes, suffix, method, query):
    _, client, service = routes
    assert_error(
        client.post(BASE + suffix + query, json=request_body(method)), 400, "invalid_query"
    )
    assert not service.mock_calls


@pytest.mark.parametrize("suffix,method", OPERATIONS)
@pytest.mark.parametrize(
    "topic,status,code",
    [
        ("_bad", 422, "invalid_identifier"),
        ("-bad", 422, "invalid_identifier"),
        ("a\n", 400, "invalid_path"),
        ("é", 422, "invalid_identifier"),
        ("a" * 129, 422, "invalid_identifier"),
    ],
)
def test_invalid_topic_rejected_before_service(routes, suffix, method, topic, status, code):
    _, client, service = routes
    url = "/v1/topics/" + quote(topic, safe="") + suffix
    assert_error(client.post(url, json=request_body(method)), status, code)
    assert not service.mock_calls


@pytest.mark.parametrize("suffix,method", OPERATIONS)
@pytest.mark.parametrize("topic", ["a", "a" * 128, "A0._-z"])
def test_ascii_topic_boundaries_and_isolation(routes, suffix, method, topic):
    _, client, service = routes
    assert client.post("/v1/topics/" + topic + suffix, json=request_body(method)).status_code == 200
    assert getattr(service, method).call_args.args[:2] == (OWNER, topic)


@pytest.mark.parametrize("suffix,method", OPERATIONS)
@pytest.mark.parametrize(
    "code,status",
    [
        ("invalid_request", 422),
        ("index_not_ready", 409),
        ("snapshot_changed", 409),
        ("profile_mismatch", 409),
        ("search_busy", 429),
        ("retrieval_unavailable", 503),
        ("encoding_unavailable", 503),
        ("topic_purged", 410),
        (SECRET, 500),
    ],
)
def test_service_error_code_mapping_is_static_and_no_retry(routes, suffix, method, code, status):
    _, client, service = routes
    error = SearchError(code)
    error.args = (SECRET,)
    getattr(service, method).side_effect = error
    assert_error(
        client.post(BASE + suffix, json=request_body(method)),
        status,
        code if status != 500 else "operation_failed",
    )
    assert len(service.mock_calls) == 1


@pytest.mark.parametrize("suffix,method", OPERATIONS)
@pytest.mark.parametrize(
    "error", [RuntimeError(SECRET), ValueError(SECRET), OSError(SECRET), TypeError(SECRET)]
)
def test_unknown_errors_never_leak_or_retry(routes, suffix, method, error):
    _, client, service = routes
    getattr(service, method).side_effect = error
    assert_error(client.post(BASE + suffix, json=request_body(method)), 500, "operation_failed")
    assert len(service.mock_calls) == 1


@pytest.mark.parametrize("suffix,method", OPERATIONS)
def test_absent_service_has_static_unavailable_error(routes, suffix, method):
    app, client, service = routes
    app.state.search_service = None
    assert_error(
        client.post(BASE + suffix, json=request_body(method)), 503, "retrieval_unavailable"
    )
    assert not service.mock_calls


@pytest.mark.parametrize("suffix,method", OPERATIONS)
def test_response_allowlist_at_every_level(routes, suffix, method):
    _, client, service = routes
    public = result(method)
    internal = copy.deepcopy(public)
    for item in [internal, internal["snapshot"], internal["evidence"][0]]:
        item.update(owner_id=SECRET, lease_token=SECRET, path=SECRET, query=SECRET)
    internal["evidence"][0]["key"] = SECRET
    if method == "resolve":
        internal["evidence"][0]["score"] = SECRET
    getattr(service, method).return_value = internal
    response = client.post(BASE + suffix, json=request_body(method))
    assert response.status_code == 200
    assert response.json() == public
    assert SECRET not in response.text


@pytest.mark.parametrize("suffix,method", OPERATIONS)
@pytest.mark.parametrize(
    "field,value",
    [
        ("schema_version", True),
        ("schema_version", 1.0),
        ("schema_version", 2),
        ("snapshot", None),
        ("snapshot", []),
        ("evidence", None),
        ("evidence", {}),
        ("evidence", [SECRET]),
        ("evidence", [result("resolve")["evidence"][0]] * 11),
    ],
)
def test_corrupt_response_envelope_fails_closed(routes, suffix, method, field, value):
    _, client, service = routes
    public = result(method)
    public[field] = value
    getattr(service, method).return_value = public
    assert_error(client.post(BASE + suffix, json=request_body(method)), 500, "operation_failed")


@pytest.mark.parametrize("suffix,method", OPERATIONS)
@pytest.mark.parametrize(
    "field,value",
    [
        ("generation_id", "bad"),
        ("generation_id", GENERATION + "\n"),
        ("index_revision", True),
        ("data_revision", -1),
        ("index_revision", MAX_REVISION + 1),
        ("profile_id", ""),
        ("profile_id", "x\0y"),
        ("profile_id", "\ud800"),
        ("profile_id", "中" * 171),
        ("profile_id", SECRET * 20),
    ],
)
def test_corrupt_response_snapshot_fails_closed(routes, suffix, method, field, value):
    _, client, service = routes
    public = result(method)
    public["snapshot"][field] = value
    getattr(service, method).return_value = public
    assert_error(client.post(BASE + suffix, json=request_body(method)), 500, "operation_failed")


@pytest.mark.parametrize("suffix,method", OPERATIONS)
@pytest.mark.parametrize(
    "field,value",
    [
        ("chunk_id", "A" * 64),
        ("chunk_id", CHUNK + "\n"),
        ("version_sha256", "bad"),
        ("source_id", "a\n"),
        ("source_id", "中文"),
        ("source_id", "a" * 129),
        ("chunker", ""),
        ("chunker", "x\0y"),
        ("ordinal", True),
        ("ordinal", -1),
        ("start", -1),
        ("start", True),
        ("end", 3),
        ("end", 9),
        ("end", "8"),
        ("text", ""),
        ("text", "\ud800"),
        ("text", "xx\0x"),
        ("text", {"private": SECRET}),
    ],
)
def test_corrupt_response_evidence_fails_closed(routes, suffix, method, field, value):
    _, client, service = routes
    public = result(method)
    public["evidence"][0][field] = value
    getattr(service, method).return_value = public
    assert_error(client.post(BASE + suffix, json=request_body(method)), 500, "operation_failed")


@pytest.mark.parametrize(
    "score", [True, "0.5", None, float("nan"), float("inf"), -float("inf"), 1.00000001, -1.00000001]
)
def test_search_score_is_finite_bounded_numeric(routes, score):
    _, client, service = routes
    public = result("search")
    public["evidence"][0]["score"] = score
    service.search.return_value = public
    assert_error(
        client.post(BASE + "/search", json=request_body("search")), 500, "operation_failed"
    )


@pytest.mark.parametrize("score", [-1.0, 0.0, 1.0])
def test_score_boundaries(routes, score):
    _, client, service = routes
    service.search.return_value["evidence"][0]["score"] = score
    assert (
        client.post(BASE + "/search", json=request_body("search")).json()["evidence"][0]["score"]
        == score
    )


@pytest.mark.parametrize("suffix,method", OPERATIONS)
@pytest.mark.parametrize("level", ["root", "snapshot", "evidence"])
def test_missing_response_fields_fail_closed(routes, suffix, method, level):
    _, client, service = routes
    public = result(method)
    target = {"root": public, "snapshot": public["snapshot"], "evidence": public["evidence"][0]}[
        level
    ]
    del target[next(iter(target))]
    getattr(service, method).return_value = public
    assert_error(client.post(BASE + suffix, json=request_body(method)), 500, "operation_failed")


@pytest.mark.parametrize("suffix,method", OPERATIONS)
def test_empty_evidence_and_missing_ids_are_valid(routes, suffix, method):
    _, client, service = routes
    public = result(method)
    public["evidence"] = []
    if method == "resolve":
        public["missing_chunk_ids"] = [CHUNK]
    getattr(service, method).return_value = public
    response = client.post(BASE + suffix, json=request_body(method))
    assert response.status_code == 200
    assert response.json() == public


@pytest.mark.parametrize("ids", [["A" * 64], [CHUNK + "\n"], [None], CHUNK, [CHUNK] * 11])
def test_invalid_missing_ids_fail_closed(routes, ids):
    _, client, service = routes
    service.resolve.return_value["missing_chunk_ids"] = ids
    assert_error(
        client.post(BASE + "/evidence/resolve", json=request_body("resolve")),
        500,
        "operation_failed",
    )


@pytest.mark.parametrize("suffix,method", OPERATIONS)
@pytest.mark.parametrize("token", [None, "Bearer wrong", "Basic " + TOKEN])
def test_authentication_rejects_before_service_or_body_parsing(routes, suffix, method, token):
    _, client, service = routes
    client.headers.pop("Authorization")
    headers = {} if token is None else {"Authorization": token}
    assert_error(client.post(BASE + suffix, content=b"{", headers=headers), 401, "unauthorized")
    assert not service.mock_calls


@pytest.mark.parametrize("suffix,method", OPERATIONS)
def test_service_runs_in_threadpool(routes, suffix, method):
    _, client, service = routes
    loop_thread = client.get("/health").json()["thread"]
    threads = []

    def record_thread(*_args):
        threads.append(threading.get_ident())
        return result(method)

    getattr(service, method).side_effect = record_thread
    assert client.post(BASE + suffix, json=request_body(method)).status_code == 200
    assert len(threads) == 1 and threads[0] != loop_thread


@pytest.mark.parametrize("suffix,method", OPERATIONS)
def test_blocking_service_does_not_starve_event_loop(routes, suffix, method):
    app, _, service = routes
    entered, release = threading.Event(), threading.Event()

    def blocked(*_args):
        entered.set()
        assert release.wait(5)
        return result(method)

    getattr(service, method).side_effect = blocked

    async def exercise():
        transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 123))
        async with httpx.AsyncClient(
            transport=transport,
            base_url="http://127.0.0.1:8000",
            headers={"Authorization": "Bearer " + TOKEN},
        ) as client:
            pending = asyncio.create_task(client.post(BASE + suffix, json=request_body(method)))
            try:
                assert await asyncio.to_thread(entered.wait, 2)
                health = await asyncio.wait_for(client.get("/health"), timeout=1)
                assert health.status_code == 200
                assert not pending.done()
            finally:
                release.set()
                assert (await pending).status_code == 200

    asyncio.run(exercise())


def test_openapi_documents_strict_requests_responses_errors_and_auth(routes):
    app, _, _ = routes
    schema = app.openapi()
    paths = schema["paths"]
    search = paths["/v1/topics/{topic_id}/search"]["post"]
    resolve = paths["/v1/topics/{topic_id}/evidence/resolve"]["post"]
    for operation in [search, resolve]:
        assert operation["security"] == [{"LocalBearer": []}]
        body = operation["requestBody"]["content"]["application/json"]["schema"]
        assert body["additionalProperties"] is False
        assert "$ref" not in json.dumps(body)
        assert all(parameter["in"] == "path" for parameter in operation["parameters"])
        assert "pattern" in operation["parameters"][0]["schema"]
        for status in [400, 401, 403, 408, 409, 413, 415, 422, 429, 500, 503]:
            assert "SearchErrorResponse" in json.dumps(operation["responses"][str(status)])
        assert "HTTPValidationError" not in json.dumps(operation)
    search_body = search["requestBody"]["content"]["application/json"]["schema"]
    assert search_body["required"] == ["query"]
    assert search_body["properties"]["k"] == {
        "default": 5,
        "maximum": 10,
        "minimum": 1,
        "title": "K",
        "type": "integer",
    }
    assert search_body["properties"]["query"]["maxLength"] == 256
    resolve_body = resolve["requestBody"]["content"]["application/json"]["schema"]
    assert set(resolve_body["required"]) == {"snapshot", "chunk_ids"}
    assert resolve_body["properties"]["snapshot"]["additionalProperties"] is False
    assert set(resolve_body["properties"]["snapshot"]["required"]) == set(snapshot())
    revision = resolve_body["properties"]["snapshot"]["properties"]["data_revision"]
    assert revision["minimum"] == 0 and revision["maximum"] == MAX_REVISION
    assert resolve_body["properties"]["chunk_ids"]["minItems"] == 1
    assert resolve_body["properties"]["chunk_ids"]["maxItems"] == 10
    assert resolve_body["properties"]["chunk_ids"]["uniqueItems"] is True
    models = schema["components"]["schemas"]
    for model in [
        "SearchResponse",
        "ResolveEvidenceResponse",
        "SearchSnapshot",
        "Evidence",
        "ScoredEvidence",
    ]:
        assert models[model]["additionalProperties"] is False
        assert set(models[model]["required"]) == set(models[model]["properties"])
    assert set(models["Evidence"]["properties"]) == set(result("resolve")["evidence"][0])
    assert set(models["ScoredEvidence"]["properties"]) == set(result("search")["evidence"][0])
    assert models["ScoredEvidence"]["properties"]["score"]["minimum"] == -1
    assert models["ScoredEvidence"]["properties"]["score"]["maximum"] == 1
    assert TOKEN not in json.dumps(schema) and SECRET not in json.dumps(schema)


@pytest.mark.parametrize("imports_enabled", [False, True])
def test_create_app_wires_search_auth_openapi_and_closes_service(monkeypatch, imports_enabled):
    service = Mock()
    service.search.return_value = result("search")
    service.resolve.return_value = result("resolve")
    factory = Mock(return_value=service)
    monkeypatch.setattr("vka_core.local_search.SearchService", factory)
    config = Settings(
        api_imports_enabled=imports_enabled,
        api_search_enabled=True,
        api_token=TOKEN,
        api_owner_id=OWNER,
        database_url="host=/private/tmp/unused user=test dbname=test",
        search_model_root="/private/tmp/synthetic-model-not-loaded",
        search_assets="/private/tmp/synthetic-assets-not-read.json",
    )
    app = create_app(config)
    factory.assert_called_once()
    assert not service.mock_calls
    with TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 123)) as client:
        for suffix, method in OPERATIONS:
            assert_error(client.post(BASE + suffix, json=request_body(method)), 401, "unauthorized")
        assert not service.mock_calls
        for suffix, method in OPERATIONS:
            response = client.post(
                BASE + suffix,
                json=request_body(method),
                headers={"Authorization": "Bearer " + TOKEN},
            )
            assert response.status_code == 200
            assert response.json() == result(method)
        schema = app.openapi()
        assert schema["components"]["securitySchemes"]["LocalBearer"]["scheme"] == "bearer"
        for suffix, _method in OPERATIONS:
            operation = schema["paths"]["/v1/topics/{topic_id}" + suffix]["post"]
            assert operation["security"] == [{"LocalBearer": []}]
        assert ("/v1/topics/{topic_id}/imports" in schema["paths"]) is imports_enabled
        service.close.assert_not_called()
    service.search.assert_called_once_with(OWNER, "topic-one", "中文检索", 5)
    service.resolve.assert_called_once_with(OWNER, "topic-one", snapshot(), [CHUNK])
    service.close.assert_called_once_with()


def test_disabled_create_app_does_not_construct_search_or_expose_routes(monkeypatch):
    factory = Mock(side_effect=AssertionError("disabled search must not construct a service"))
    monkeypatch.setattr("vka_core.local_search.SearchService", factory)
    app = create_app(Settings())
    assert not hasattr(app.state, "search_service")
    assert not any(path.startswith("/v1/") for path in app.openapi()["paths"])
    factory.assert_not_called()


@pytest.mark.parametrize("suffix,method", OPERATIONS)
@pytest.mark.parametrize("value", [None, [], SECRET])
def test_non_object_service_results_fail_closed(routes, suffix, method, value):
    _, client, service = routes
    getattr(service, method).return_value = value
    assert_error(client.post(BASE + suffix, json=request_body(method)), 500, "operation_failed")


@pytest.mark.parametrize("field,value", [("result_kind", SECRET), ("retrieval_mode", SECRET)])
def test_search_response_discriminators_are_validated(routes, field, value):
    _, client, service = routes
    service.search.return_value[field] = value
    assert_error(
        client.post(BASE + "/search", json=request_body("search")), 500, "operation_failed"
    )


@pytest.mark.parametrize("suffix,method", OPERATIONS)
def test_response_generation_is_canonical(routes, suffix, method):
    _, client, service = routes
    getattr(service, method).return_value["snapshot"]["generation_id"] = GENERATION.upper()
    response = client.post(BASE + suffix, json=request_body(method))
    assert response.status_code == 200
    assert response.json()["snapshot"]["generation_id"] == GENERATION


def relation_row(key, source, start, text):
    return result("resolve")["evidence"][0] | {
        "chunk_id": key,
        "source_id": source,
        "start": start,
        "end": start + len(text),
        "text": text,
    }


def test_relation_view_rechecks_candidates_and_cites_both_hops(routes):
    _, client, service = routes
    first = "【关系：青岚资料室｜位于｜书林路】"
    second = "【关系：书林路｜位于｜合成城市】"
    rows = [
        relation_row(CHUNK, "a", 10, "🌿" + first),
        relation_row(OTHER_CHUNK, "b", 0, second),
        relation_row("d" * 64, "a", 11, first),  # overlap at the same source position
    ]
    ids = [item["chunk_id"] for item in rows]
    service.resolve.return_value = result("resolve") | {"evidence": list(reversed(rows))}
    reply = client.post(
        BASE + "/evidence/relations", json={"snapshot": snapshot(), "chunk_ids": ids}
    )
    assert reply.status_code == 200
    service.resolve.assert_called_once_with(OWNER, "topic-one", snapshot(), ids)
    body = reply.json()
    assert body["topic_id"] == "topic-one" and not body["truncated"]
    assert body["paths"] == [[0, 1]] and len(body["edges"]) == 2
    for row, edge, declaration in zip(rows[:2], body["edges"], [first, second], strict=True):
        assert (
            edge["source_id"] == row["source_id"]
            and edge["version_sha256"] == row["version_sha256"]
        )
        assert (
            edge["quote"]
            == declaration
            == row["text"][edge["start"] - row["start"] : edge["end"] - row["start"]]
        )
    assert body["edges"][0]["start"] == 11
    assert reply.headers["cache-control"] == "no-store"


@pytest.mark.parametrize("change", ["missing", "wrong_snapshot", "unrequested", "duplicate"])
def test_relation_view_never_serves_a_partial_or_mixed_graph(routes, change):
    _, client, service = routes
    value = result("resolve")
    if change == "missing":
        value["missing_chunk_ids"] = [CHUNK]
    elif change == "wrong_snapshot":
        value["snapshot"]["index_revision"] += 1
    elif change == "unrequested":
        value["evidence"][0]["chunk_id"] = OTHER_CHUNK
    else:
        value["evidence"].append(value["evidence"][0])
    service.resolve.return_value = value
    reply = client.post(BASE + "/evidence/relations", json=request_body("resolve"))
    assert_error(reply, 409, "snapshot_changed")


def test_relations_require_complete_markers_and_bound_output(routes):
    _, client, service = routes

    def inspect(text):
        service.resolve.return_value = result("resolve") | {
            "evidence": [relation_row(CHUNK, "a", 0, text)]
        }
        res = client.post(BASE + "/evidence/relations", json=request_body("resolve"))
        assert res.status_code == 200
        return res.json()

    empty = inspect("A接近B。关系：A｜在｜B】【关系：X｜同于｜X】【关系：A\u200b｜在｜B】")
    assert empty["edges"] == empty["paths"] == [] and not empty["truncated"]
    many = inspect("".join(f"【关系：A｜属于｜N{i}】" for i in range(17)))
    assert len(many["edges"]) == 16 and many["truncated"]
    chains = inspect("".join(f"【关系：N{i}｜到｜B】【关系：B｜到｜N{i}】" for i in range(5)))
    assert len(chains["edges"]) == 10 and len(chains["paths"]) == 12 and chains["truncated"]
    for i, j in chains["paths"]:
        assert chains["edges"][i]["subject"] != chains["edges"][j]["object"]


def topic_rows(service, rows):
    service.read_topic_evidence.return_value = result("resolve") | {"evidence": rows}


@pytest.mark.parametrize("direction,entity", [("outgoing", "甲"), ("incoming", "丙")])
def test_topic_relation_query_finds_chain_across_sources_after_unrelated_results(
    routes, direction, entity
):
    _, client, service = routes
    filler = "".join(f"【关系：其他{i}｜到｜无关】" for i in range(24))
    topic_rows(
        service,
        [
            relation_row("e" * 64, "a-irrelevant", 0, filler),
            relation_row(CHUNK, "b-first", 2, "🌿【关系：甲｜引用｜乙】"),
            relation_row(OTHER_CHUNK, "c-second", 0, "【关系：乙｜属于｜丙】"),
        ],
    )
    r = client.post(
        BASE + "/relations/explore", json={"entity": " " + entity + " ", "direction": direction}
    )
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    data = r.json()
    assert data["entity"] == entity and data["direction"] == direction
    assert data["topic_id"] == "topic-one" and not data["truncated"]
    assert {row["chunk_id"] for row in data["evidence"]} == {CHUNK, OTHER_CHUNK}
    a, b = data["paths"][0]
    assert len(data["edges"]) == 2 and len(data["paths"]) == 1
    assert data["edges"][a]["subject"] == "甲" and data["edges"][b]["object"] == "丙"
    assert data["edges"][a]["start"] == 3
    service.read_topic_evidence.assert_called_once_with(OWNER, "topic-one")
    service.search.assert_not_called()


@pytest.mark.parametrize(
    "direction,entity,expected",
    [
        ("outgoing", "乙", [("乙", "丙")]),
        ("incoming", "乙", [("甲", "乙")]),
        ("incoming", "找不到", []),
    ],
)
def test_topic_relation_direction_and_empty_are_explicit(routes, direction, entity, expected):
    _, client, service = routes
    topic_rows(service, [relation_row(CHUNK, "one", 0, "【关系：甲｜到｜乙】【关系：乙｜到｜丙】")])
    body = client.post(
        BASE + "/relations/explore", json={"entity": entity, "direction": direction}
    ).json()
    assert [(e["subject"], e["object"]) for e in body["edges"]] == expected
    assert not body["paths"] and not body["truncated"]
    if not expected:
        assert not body["evidence"]


def test_topic_relation_limits_prefer_direct_edges_and_report_only_real_truncation(routes):
    _, client, service = routes

    def view(text):
        topic_rows(service, [relation_row(CHUNK, "one", 0, text)])
        return client.post(
            BASE + "/relations/explore", json={"entity": "起点", "direction": "outgoing"}
        ).json()

    def marker(i):
        return f"【关系：起点｜到｜N{i}】"

    full = "".join(map(marker, range(16)))
    exact = view(full + "【关系：N0｜回｜起点】")
    assert len(exact["edges"]) == 16 and not exact["truncated"] and not exact["paths"]
    for cut in [view(full + marker(16)), view(full + "【关系：N0｜到｜深处】")]:
        assert len(cut["edges"]) == 16 and cut["truncated"]
    two = view(marker(0) + "".join(f"【关系：N0｜到｜M{i}】" for i in range(15)))
    assert len(two["paths"]) == 12 and len(two["edges"]) == 13 and two["truncated"]


@pytest.mark.parametrize(
    "bad",
    [
        {"entity": "过\n期", "direction": "outgoing"},
        {"entity": "空\u200b", "direction": "outgoing"},
        {"entity": "【边】", "direction": "incoming"},
        {"entity": "a" * 65, "direction": "incoming"},
        {"entity": " ", "direction": "outgoing"},
        {"entity": "甲", "direction": "both"},
        {"entity": "甲", "direction": "outgoing", "owner": "other"},
    ],
)
def test_topic_relation_invalid_input_never_reads_storage(routes, bad):
    _, client, service = routes
    assert_error(client.post(BASE + "/relations/explore", json=bad), 422, "invalid_body")
    service.read_topic_evidence.assert_not_called()


@pytest.mark.parametrize(
    "code,status",
    [
        ("relation_scope_limit", 422),
        ("topic_purged", 410),
        ("snapshot_changed", 409),
        ("index_not_ready", 409),
    ],
)
def test_topic_explorer_preserves_errors_without_partial_data(routes, code, status):
    _, client, service = routes
    service.read_topic_evidence.side_effect = SearchError(code)
    assert_error(
        client.post(BASE + "/relations/explore", json={"entity": "乙", "direction": "incoming"}),
        status,
        code,
    )
