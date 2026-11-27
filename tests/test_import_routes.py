"""Standalone route contracts: synthetic bytes and repository stubs, no middleware/PG."""

import asyncio
import base64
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
from vka_api.import_routes import router
from vka_core.import_jobs import ImportJobError, documents_from_bytes, import_profile
from vka_core.queue import QueueError

TASK = "11111111-1111-4111-8111-111111111111"
BASE = "/v1/topics/topic-one/imports"
OWNER = "server-owner"
SECRET = "private-body-path-token-dsn"


def upload(raw=b"hello", *, source="source-one", filename="notes.TXT"):
    return {
        "source_id": source,
        "filename": filename,
        "content_base64": base64.b64encode(raw).decode("ascii"),
    }


def submission(raw=b"hello"):
    return {"key": "one", "documents": [upload(raw)]}


def receipt(documents=None, *, scope="topic-one"):
    documents = documents or documents_from_bytes([{"source_id": "source-one", "raw": b"hello"}])
    return {
        "task_id": TASK,
        "state": "queued",
        "attempts": 0,
        "owner_id": OWNER,
        "scope_id": scope,
        "profile_id": import_profile().profile_id,
        "base_data_revision": 0,
        "base_index_revision": 0,
        "result_generation_id": None,
        "result_index_revision": None,
        "result_current": False,
        "error_code": None,
        "inputs": [
            {k: d[k] for k in ("source_id", "raw_sha256", "raw_size", "version_sha256")}
            for d in documents
        ],
    }


@pytest.fixture
def routes():
    repo = Mock(spec=["submit", "get_import", "get_import_by_key", "cancel_import"])
    repo.submit.return_value = receipt()
    repo.get_import.return_value = receipt()
    repo.get_import_by_key.return_value = receipt()
    repo.cancel_import.return_value = True
    app = FastAPI()
    app.state.settings = SimpleNamespace(api_owner_id=OWNER)
    app.state.import_repository = repo
    app.include_router(router)

    @app.get("/health")
    async def health():
        return {"thread": threading.get_ident()}

    with TestClient(app) as client:
        yield app, client, repo


def assert_error(response, status, code):
    assert response.status_code == status, response.text
    assert response.json() == {"error": {"code": code}}
    assert response.headers["cache-control"] == "no-store"
    assert SECRET not in response.text


def test_submit_normalizes_in_memory_and_uses_server_owner(routes):
    _, client, repo = routes
    raw = "\ufeffe\u0301\r\n中文".encode()
    body = submission(raw)
    response = client.post(BASE, json=body)
    assert response.status_code == 202
    assert response.json() == {"job": receipt()}
    documents = documents_from_bytes([{"source_id": "source-one", "raw": raw}])
    repo.submit.assert_called_once_with(OWNER, "topic-one", documents, "one")
    assert documents[0]["normalized_text"] == "é\n中文"
    assert "filename" not in str(repo.mock_calls)
    assert "path" not in documents[0]


@pytest.mark.parametrize(
    "raw",
    [
        b"",
        b"{",
        b'{"key":"one","key":"two"}',
        b'{"key":"one","\\u006bey":"two"}',
        b'{"documents":[{"source_id":"a","source_id":"b"}]}',
        b'{"unknown":{"a":1,"\\u0061":2}}',
        b'{"unknown":[NaN]}',
        b'{"unknown":Infinity}',
        b'{"unknown":-Infinity}',
        b'{"unknown":{"value":1e9999}}',
        b'{"unknown":"\\ud800"}',
        b'{"\\udfff":1}',
        b'{"unknown":["\\udfff"]}',
        b'{"unknown":"\xff"}',
        b"\xef\xbb\xbf{}",
        "{}".encode("utf-16"),
        b"[" * 1100 + b"]" * 1100,
    ],
)
def test_strict_json_rejected_without_database_access(routes, raw):
    _, client, repo = routes
    assert_error(client.post(BASE, content=raw), 400, "invalid_json")
    assert not repo.mock_calls


@pytest.mark.parametrize("value", [None, [], "text", 1, True, {}, {"key": "one"}])
def test_wrong_json_shape_rejected_without_pydantic_echo(routes, value):
    _, client, repo = routes
    assert_error(client.post(BASE, content=json.dumps(value)), 422, "invalid_body")
    assert not repo.mock_calls


@pytest.mark.parametrize("field", ["owner", "owner_id", "path", "dsn", "model_path", "unknown"])
@pytest.mark.parametrize("nested", [False, True])
def test_unknown_or_private_fields_are_forbidden(routes, field, nested):
    _, client, repo = routes
    body = submission()
    (body["documents"][0] if nested else body)[field] = SECRET
    assert_error(client.post(BASE, json=body), 422, "invalid_body")
    assert not repo.mock_calls


@pytest.mark.parametrize(
    "value", [None, False, 1, "", "_one", "-one", "a/b", "a\\b", "é", "a\n", "a" * 129]
)
@pytest.mark.parametrize("field", ["key", "source_id"])
def test_identifiers_are_strict_before_database_access(routes, value, field):
    _, client, repo = routes
    body = submission()
    (body if field == "key" else body["documents"][0])[field] = value
    assert_error(client.post(BASE, json=body), 422, "invalid_body")
    assert not repo.mock_calls


@pytest.mark.parametrize(
    "filename",
    [
        None,
        1,
        "",
        "a.pdf",
        "/tmp/a.txt",
        "../a.txt",
        "C:\\a.txt",
        "a\0.txt",
        "a.txt\n",
        "a" * 252 + ".txt",
        "note\n.md",
        "note\u009f.md",
        "note\u0085.md",
    ],
)
def test_filename_is_only_a_bounded_text_hint(routes, filename):
    _, client, repo = routes
    body = submission()
    body["documents"][0]["filename"] = filename
    assert_error(client.post(BASE, json=body), 422, "invalid_body")
    assert not repo.mock_calls


@pytest.mark.parametrize("filename", ["note.md", "中文.markdown", "folder.txt"])
def test_markdown_and_txt_basenames_are_accepted_without_paths(routes, filename):
    _, client, repo = routes
    body = submission()
    body["documents"][0]["filename"] = filename
    response = client.post(BASE, json=body)
    assert response.status_code == 202
    assert repo.submit.call_args.args[2][0]["normalized_text"] == "hello"


@pytest.mark.parametrize("filename", ["../note.md", "folder/note.md", "note.html", "note.pdf"])
def test_markdown_filename_still_rejects_paths_and_non_text_extensions(routes, filename):
    _, client, repo = routes
    body = submission()
    body["documents"][0]["filename"] = filename
    assert_error(client.post(BASE, json=body), 422, "invalid_body")
    assert not repo.mock_calls


@pytest.mark.parametrize(
    "encoded", [None, 1, "", "YQ", "YQ===", "YR==", "YQ==\n", "Y Q==", "!!!!", "-_==", "é==="]
)
def test_base64_is_strict_and_canonical(routes, encoded):
    _, client, repo = routes
    body = submission()
    body["documents"][0]["content_base64"] = encoded
    assert_error(client.post(BASE, json=body), 422, "invalid_body")
    assert not repo.mock_calls


@pytest.mark.parametrize(
    "raw",
    [
        b"",
        b" \r\n",
        b"\xff",
        b"x\0y",
        b"\xef\xbb\xbf",
        b"a" * 65537,
        b"a" * 14369,
        b"a" + b" " * 256,
    ],
)
def test_core_text_and_chunk_bounds_checked_before_submit(routes, raw):
    _, client, repo = routes
    assert_error(client.post(BASE, json=submission(raw)), 422, "invalid_body")
    assert not repo.mock_calls


@pytest.mark.parametrize(
    "documents",
    [
        None,
        {},
        [],
        [upload()] * 2,
        [upload(source=f"s{i}") for i in range(17)],
        [upload(b"x" * 14000, source=f"s{i}") for i in range(5)],
    ],
)
def test_batch_count_duplicates_and_combined_bounds(routes, documents):
    _, client, repo = routes
    assert_error(
        client.post(BASE, json={"key": "one", "documents": documents}), 422, "invalid_body"
    )
    assert not repo.mock_calls


def test_valid_boundary_identifiers_unicode_filename_and_source_order(routes):
    _, client, repo = routes
    body = {
        "key": "a" * 128,
        "documents": [upload(source="z" * 128), upload(source="a", filename="😀资料.txt")],
    }
    assert client.post(BASE, json=body).status_code == 202
    args = repo.submit.call_args.args
    assert args[3] == "a" * 128
    assert [doc["source_id"] for doc in args[2]] == ["a", "z" * 128]


@pytest.mark.parametrize(
    "query",
    [
        "",
        "?owner=x",
        "?key=one&owner=",
        "?key=one&key=",
        "?key=one&key=two",
        "?key=one&unknown=x",
        "?key=one&",
        "?key",
        "?key=%",
        "?key=%GG",
        "?key=%C3%28",
        "?key=%FF",
        "?k%ey=one",
    ],
)
def test_key_query_requires_exactly_one_strict_pair(routes, query):
    _, client, repo = routes
    assert_error(client.get(BASE + query), 400, "invalid_query")
    assert not repo.mock_calls


@pytest.mark.parametrize("key", ["", "_one", "one/two", "é", "one\n", "a" * 129])
def test_query_key_validated_as_identifier(routes, key):
    _, client, repo = routes
    assert_error(client.get(BASE + "?key=" + quote(key, safe="")), 422, "invalid_identifier")
    assert not repo.mock_calls


def test_key_and_id_reads_route_with_server_owner(routes):
    _, client, repo = routes
    assert client.get(BASE + "?k%65y=%6Fne").json() == {"job": receipt()}
    repo.get_import_by_key.assert_called_once_with(OWNER, "topic-one", "one")
    assert client.get(BASE + "/" + TASK.upper()).json() == {"job": receipt()}
    repo.get_import.assert_called_once_with(OWNER, "topic-one", TASK)
    repo.submit.assert_not_called()


@pytest.mark.parametrize(
    "method,suffix", [("POST", ""), ("GET", "/" + TASK), ("POST", "/" + TASK + "/cancel")]
)
@pytest.mark.parametrize("query", ["?key=one", "?owner=", "?&&", "?%"])
def test_other_resources_reject_every_query(routes, method, suffix, query):
    _, client, repo = routes
    assert_error(
        client.request(method, BASE + suffix + query, json=submission()), 400, "invalid_query"
    )
    assert not repo.mock_calls


@pytest.mark.parametrize(
    "method,suffix", [("GET", "?key=one"), ("GET", "/" + TASK), ("POST", "/" + TASK + "/cancel")]
)
@pytest.mark.parametrize("body", [b" ", b"{}", b"null"])
def test_get_and_cancel_require_empty_body(routes, method, suffix, body):
    _, client, repo = routes
    assert_error(client.request(method, BASE + suffix, content=body), 400, "body_not_allowed")
    assert not repo.mock_calls


@pytest.mark.parametrize("topic", ["_bad", "-bad", "a\n", "é", "a" * 129])
def test_invalid_topic_rejected_by_each_resource(routes, topic):
    _, client, repo = routes
    base = "/v1/topics/" + quote(topic, safe="") + "/imports"
    for method, suffix in [
        ("POST", ""),
        ("GET", "?key=one"),
        ("GET", "/" + TASK),
        ("POST", "/" + TASK + "/cancel"),
    ]:
        response = client.request(
            method, base + suffix, json=submission() if method == "POST" and not suffix else None
        )
        assert_error(response, 422, "invalid_identifier")
    assert not repo.mock_calls


@pytest.mark.parametrize(
    "task", ["not-a-uuid", "1", TASK.replace("-", ""), "{" + TASK + "}", TASK + "a"]
)
def test_uuid_is_validated_manually_without_default_error_details(routes, task):
    _, client, repo = routes
    for method, suffix in [("GET", ""), ("POST", "/cancel")]:
        assert_error(client.request(method, BASE + "/" + task + suffix), 422, "invalid_identifier")
    assert not repo.mock_calls


@pytest.mark.parametrize(
    "method,suffix,repository_method",
    [
        ("POST", "", "submit"),
        ("GET", "?key=one", "get_import_by_key"),
        ("GET", "/" + TASK, "get_import"),
        ("POST", "/" + TASK + "/cancel", "cancel_import"),
    ],
)
@pytest.mark.parametrize(
    "error,status,code",
    [
        (QueueError(SECRET), 503, "storage"),
        (ImportJobError("snapshot_stale"), 409, "snapshot_stale"),
        (ImportJobError("pending_limit"), 429, "pending_limit"),
        (ImportJobError(SECRET), 500, "operation_failed"),
        (RuntimeError(SECRET), 500, "operation_failed"),
        (OSError(SECRET), 500, "operation_failed"),
        (ValueError(SECRET), 500, "operation_failed"),
    ],
)
def test_repository_errors_are_sanitized_and_never_retried(
    routes, method, suffix, repository_method, error, status, code
):
    _, client, repo = routes
    getattr(repo, repository_method).side_effect = error
    if code == "storage":
        code = "storage_outcome_unknown" if method == "POST" else "storage_unavailable"
    if type(error) is ValueError and repository_method == "submit":
        status, code = 409, "idempotency_conflict"
    kwargs = {"json": submission()} if repository_method == "submit" else {}
    assert_error(client.request(method, BASE + suffix, **kwargs), status, code)
    assert len(repo.mock_calls) == 1


def test_unknown_and_cross_topic_reads_are_not_found(routes):
    _, client, repo = routes
    repo.get_import.return_value = None
    repo.get_import_by_key.return_value = None
    assert_error(client.get(BASE + "/" + TASK), 404, "not_found")
    assert_error(client.get(BASE.replace("topic-one", "different") + "/" + TASK), 404, "not_found")
    assert_error(client.get(BASE + "?key=missing"), 404, "not_found")
    assert repo.get_import.call_args.args == (OWNER, "different", TASK)


@pytest.mark.parametrize(
    "state,code",
    [
        ("queued", None),
        ("running", None),
        ("succeeded", None),
        ("cancelled", "cancelled"),
        ("failed", "retry_exhausted"),
        *[
            ("failed", code)
            for code in (
                "encoding_failed",
                "resource_limit",
                "monitor_failed",
                "snapshot_stale",
                "input_invalid",
                "index_failed",
            )
        ],
    ],
)
@pytest.mark.parametrize("suffix", ["?key=one", "/" + TASK])
def test_all_repository_states_and_terminal_error_codes_remain_readable(
    routes, state, code, suffix
):
    _, client, repo = routes
    job = receipt()
    job.update(state=state, error_code=code, attempts=1)
    if state == "succeeded":
        job.update(result_generation_id=TASK, result_index_revision=1, result_current=True)
    repo.get_import.return_value = job
    repo.get_import_by_key.return_value = job
    response = client.get(BASE + suffix)
    assert response.status_code == 200, response.text
    assert response.json() == {"job": job}


@pytest.mark.parametrize(
    "method,suffix,repository_method,status",
    [
        ("POST", "", "submit", 202),
        ("GET", "?key=one", "get_import_by_key", 200),
        ("GET", "/" + TASK, "get_import", 200),
    ],
)
def test_public_receipts_allowlist_fields_at_every_level(
    routes, method, suffix, repository_method, status
):
    _, client, repo = routes
    public = receipt()
    internal = copy.deepcopy(public)
    internal.update(payload=SECRET, lease_token=SECRET, path=SECRET)
    internal["inputs"][0].update(normalized_text=SECRET, filename=SECRET)
    getattr(repo, repository_method).return_value = internal
    response = client.request(
        method, BASE + suffix, **({"json": submission()} if method == "POST" else {})
    )
    assert response.status_code == status
    assert response.json() == {"job": public}
    assert SECRET not in response.text


@pytest.mark.parametrize(
    "field,value",
    [
        ("state", SECRET),
        ("error_code", SECRET),
        ("attempts", True),
        ("inputs", [{"path": SECRET}]),
        ("task_id", "bad"),
    ],
)
def test_corrupt_repository_results_fail_sanitized(routes, field, value):
    _, client, repo = routes
    job = receipt()
    job[field] = value
    repo.get_import.return_value = job
    assert_error(client.get(BASE + "/" + TASK), 500, "operation_failed")


def test_retry_same_key_and_normalized_content_preserves_repository_identity(routes):
    _, client, repo = routes
    first = client.post(BASE, json=submission(b"\xef\xbb\xbfhello\r\nworld"))
    second = client.post(BASE, json=submission(b"hello\nworld"))
    assert first.status_code == second.status_code == 202
    assert first.json() == second.json()
    old, new = [call.args for call in repo.submit.call_args_list]
    assert old[:2] == new[:2] == (OWNER, "topic-one")
    assert old[3] == new[3] == "one"
    assert old[2][0]["chunks"] == new[2][0]["chunks"]
    assert old[2][0]["version_sha256"] == new[2][0]["version_sha256"]
    assert old[2][0]["raw_sha256"] != new[2][0]["raw_sha256"]
    assert client.get(BASE + "?key=one").status_code == 200
    assert repo.get_import_by_key.call_args.args == (OWNER, "topic-one", "one")


def test_cancel_receipts_preserve_unknown_complete_and_repeated_semantics(routes):
    _, client, repo = routes
    repo.cancel_import.side_effect = [False, False, True, True]
    for expected in [False, False, True, True]:
        assert client.post(BASE + "/" + TASK + "/cancel").json() == {"cancelled": expected}
    assert all(
        call.args == (OWNER, "topic-one", TASK) for call in repo.cancel_import.call_args_list
    )


def test_cancel_then_recover_commit_unknown_by_id_or_key(routes):
    _, client, repo = routes
    # Regression for main's first real-PG run: 121 passed, cancelled GET returned 500.
    job = receipt()
    job.update(state="cancelled", error_code="cancelled")
    repo.cancel_import.side_effect = QueueError(SECRET)
    repo.get_import.return_value = job
    repo.get_import_by_key.return_value = job
    assert_error(client.post(BASE + "/" + TASK + "/cancel"), 503, "storage_outcome_unknown")
    assert client.get(BASE + "/" + TASK).json() == {"job": job}
    assert client.get(BASE + "?key=one").json() == {"job": job}


@pytest.mark.parametrize("value", [None, 1, "true", {"secret": SECRET}])
def test_cancel_result_must_be_boolean(routes, value):
    _, client, repo = routes
    repo.cancel_import.return_value = value
    assert_error(client.post(BASE + "/" + TASK + "/cancel"), 500, "operation_failed")


@pytest.mark.parametrize(
    "method,suffix,repository_method",
    [
        ("POST", "", "submit"),
        ("GET", "?key=one", "get_import_by_key"),
        ("GET", "/" + TASK, "get_import"),
        ("POST", "/" + TASK + "/cancel", "cancel_import"),
    ],
)
def test_all_repository_methods_run_off_event_loop(routes, method, suffix, repository_method):
    _, client, repo = routes
    loop_thread = client.get("/health").json()["thread"]
    return_value = getattr(repo, repository_method).return_value
    threads = []

    def record_thread(*_args):
        threads.append(threading.get_ident())
        return return_value

    getattr(repo, repository_method).side_effect = record_thread
    response = client.request(
        method, BASE + suffix, **({"json": submission()} if repository_method == "submit" else {})
    )
    assert response.status_code in (200, 202)
    assert len(threads) == 1 and threads[0] != loop_thread


def test_blocked_database_does_not_starve_health(routes):
    app, _, repo = routes
    entered, release = threading.Event(), threading.Event()

    def blocked(*_args):
        entered.set()
        assert release.wait(5)
        return receipt()

    repo.submit.side_effect = blocked

    async def exercise():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            pending = asyncio.create_task(client.post(BASE, json=submission()))
            try:
                assert await asyncio.to_thread(entered.wait, 2)
                response = await asyncio.wait_for(client.get("/health"), timeout=1)
                assert response.status_code == 200
                assert not pending.done()
            finally:
                release.set()
                assert (await pending).status_code == 202

    asyncio.run(exercise())


def test_openapi_has_complete_typed_request_receipts_errors_and_auth_expectation(routes):
    app, _, _ = routes
    schema = app.openapi()
    path = "/v1/topics/{topic_id}/imports"
    post = schema["paths"][path]["post"]
    body = post["requestBody"]["content"]["application/json"]["schema"]
    assert set(body["required"]) == {"key", "documents"}
    assert body["additionalProperties"] is False
    document = body["properties"]["documents"]["items"]
    assert document["additionalProperties"] is False
    assert set(document["required"]) == {"source_id", "filename", "content_base64"}
    assert "$ref" not in json.dumps(body)
    for operations in schema["paths"].values():
        for operation in operations.values():
            if "tags" not in operation or "imports" not in operation["tags"]:
                continue
            assert operation["security"] == [{"LocalBearer": []}]
            assert "ImportErrorResponse" in json.dumps(operation["responses"]["422"])
            for parameter in operation.get("parameters", []):
                assert "pattern" in parameter["schema"]
    models = schema["components"]["schemas"]
    assert set(models["ImportJobResponse"]["required"]) == {"job"}
    assert set(models["CancelImportResponse"]["required"]) == {"cancelled"}
    assert {"cancelled", "retry_exhausted"} <= set(
        models["ImportJobReceipt"]["properties"]["error_code"]["anyOf"][0]["enum"]
    )
    assert "default" not in json.dumps(body)
    assert SECRET not in json.dumps(schema)
