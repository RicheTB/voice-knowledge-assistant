"""Topic creation authorizes only the collection scope explicitly requested."""

from pathlib import Path
from unittest.mock import Mock

import pytest
import test_workspace
from fastapi.testclient import TestClient
from vka_api.main import create_app


@pytest.fixture
def client(request):
    app = create_app(test_workspace.config(Path("/unused/dist"), api_sources_enabled=request.param))
    repo = app.state.workspace_repository = Mock()
    with TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 45000)) as c:
        yield c, repo


_IDENTITY = {"topic_id": "topic", "name": "合成主题"}
_PROGRESSIVE = {
    "collection_mode": "progressive",
    "allowed_hosts": ["B.example", "a.example"],
    "ttl_seconds": 600,
    "consent": True,
}


def post(c, policy):
    return c.post(
        "/v1/topics",
        json=_IDENTITY | policy,
        headers={"Authorization": "Bearer " + test_workspace.TOKEN},
    )


@pytest.mark.parametrize("client", [False, True], indirect=True)
@pytest.mark.parametrize("policy", [{}, {"collection_mode": "local_only"}])
def test_create_topic_local_defaults(client, policy):
    c, repo = client
    result = {"topic": _IDENTITY | {"source_count": 0, "indexed": False}}
    repo.create_topic.return_value = result
    response = post(c, policy)
    assert response.status_code == 200 and response.json() == result
    repo.create_topic.assert_called_once_with("local", "topic", "合成主题")


@pytest.mark.parametrize("client", [False], indirect=True)
def test_create_topic_progressive_rejected_when_sources_disabled(client):
    c, repo = client
    response = post(c, _PROGRESSIVE)
    policy = c.get(
        "/v1/topics/topic/collection-policy",
        headers={"Authorization": "Bearer " + test_workspace.TOKEN},
    )
    assert response.status_code == policy.status_code == 404
    assert response.json() == policy.json() == {"error": {"code": "not_found"}}
    repo.create_topic.assert_not_called()


@pytest.mark.parametrize("client", [True], indirect=True)
@pytest.mark.parametrize("ttl", [1, 86400])
def test_create_topic_progressive_exact_hosts(client, ttl):
    c, repo = client
    result = {"topic": _IDENTITY | {"source_count": 0, "indexed": False}}
    repo.create_topic.return_value = result
    response = post(c, _PROGRESSIVE | {"ttl_seconds": ttl})
    assert response.status_code == 200 and response.json() == result
    repo.create_topic.assert_called_once_with(
        "local",
        "topic",
        "合成主题",
        collection_mode="progressive",
        allowed_hosts=["a.example", "b.example"],
        ttl_seconds=ttl,
        consent=True,
    )


@pytest.mark.parametrize("client", [True], indirect=True)
@pytest.mark.parametrize(
    "policy",
    [
        {"allowed_hosts": []},
        {"collection_mode": "local_only", "ttl_seconds": 0},
        {"collection_mode": "local_only", "allowed_hosts": None},
        {"collection_mode": "local_only", "consent": True},
        {"collection_mode": "unknown"},
        *[
            {k: v for k, v in _PROGRESSIVE.items() if k != missing}
            for missing in ("allowed_hosts", "ttl_seconds", "consent", "collection_mode")
        ],
        *[_PROGRESSIVE | {"consent": value} for value in (False, 1, "true", None)],
        *[_PROGRESSIVE | {"ttl_seconds": value} for value in (0, 86401, True, "60")],
        *[
            _PROGRESSIVE | {"allowed_hosts": hosts}
            for hosts in (
                [],
                ["*.example"],
                ["a.example:443"],
                ["a.example/path"],
                ["localhost"],
                ["a.example", "A.EXAMPLE"],
                [f"h{i}.example" for i in range(21)],
            )
        ],
    ],
)
def test_create_topic_invalid_policy_never_reaches_repository(client, policy):
    c, repo = client
    response = post(c, policy)
    assert response.status_code == 422 and response.json() == {"error": {"code": "invalid_body"}}
    repo.create_topic.assert_not_called()
