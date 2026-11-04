from unittest.mock import Mock
from uuid import uuid4

import pytest
from vka_core.index_lifecycle import IndexRepository


@pytest.mark.parametrize("value", [True, -1, 2**63, 1.0, "1", None])
def test_invalid_revision_never_opens_connection(value):
    repo = IndexRepository("host=unused user=unused dbname=unused")
    transaction = Mock(side_effect=AssertionError("unexpected database access"))
    repo._transaction = transaction
    with pytest.raises(ValueError):
        repo.activate("o", "s", str(uuid4()), "p", value)
    transaction.assert_not_called()


@pytest.mark.parametrize("method", ["acquire", "renew"])
@pytest.mark.parametrize("ttl", [0, 61, True, 1.5, "30"])
def test_invalid_lease_budget_never_opens_connection(method, ttl):
    repo = IndexRepository("host=unused user=unused dbname=unused")
    transaction = Mock(side_effect=AssertionError("unexpected database access"))
    repo._transaction = transaction
    with pytest.raises(ValueError):
        getattr(repo, method)("o", "s", "p" if method == "acquire" else str(uuid4()), ttl)
    transaction.assert_not_called()
