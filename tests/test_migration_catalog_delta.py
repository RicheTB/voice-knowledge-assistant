import pytest
from vka_core import migration_catalog_delta as delta
from vka_core.migration_catalog import _SECTIONS
from vka_core.schema_upgrade import source_profile_sha256


def catalog(**section_rows):
    return {
        "format": 1,
        "postgres_major": 17,
        "owner_acl_included": False,
        "sections": {name: section_rows.get(name, []) for name in _SECTIONS},
    }


def make_fixture(before, after):
    return delta.build_catalog_delta_fixture(
        before,
        after,
        source_profile_sha256_value=source_profile_sha256(),
        migration_sha256=delta.SQL_006_SHA256,
    )


def test_builder_and_comparator_match_exact_multiset_delta_without_exposing_rows(monkeypatch):
    before = catalog(relations=[["vka_vector", "generations"]])
    after = catalog(
        relations=[
            ["vka_vector", "generations"],
            ["vka_vector", "relation_facts"],
            ["vka_vector", "relation_facts"],
        ],
        columns=[["vka_vector", "generations", "relations_ready", "boolean"]],
    )
    fixture = make_fixture(before, after)
    monkeypatch.setattr(delta, "load_catalog_delta_fixture", lambda: (fixture, "a" * 64))
    monkeypatch.setattr(delta, "read_applied_sql006_checksum", lambda _conn: delta.SQL_006_SHA256)
    monkeypatch.setattr(delta, "migration_catalog_objects", lambda _conn: after)

    report = delta.compare_catalog_delta(before, after, target_conn=object())

    assert report["status"] == "match"
    assert report["fixture_sha256"] == "a" * 64
    assert report["sections"]["relations"]["added_count"] == 2
    assert report["sections"]["columns"]["added_count"] == 1
    assert "relation_facts" not in repr(report)


def test_comparator_rejects_extra_missing_or_replaced_catalog_rows(monkeypatch):
    before = catalog(relations=[["vka_vector", "generations"]])
    allowed = catalog(relations=[["vka_vector", "generations"], ["vka_vector", "relation_facts"]])
    fixture = make_fixture(before, allowed)
    monkeypatch.setattr(delta, "load_catalog_delta_fixture", lambda: (fixture, "b" * 64))
    monkeypatch.setattr(delta, "read_applied_sql006_checksum", lambda _conn: delta.SQL_006_SHA256)
    live = [allowed]
    monkeypatch.setattr(delta, "migration_catalog_objects", lambda _conn: live[0])

    extra = catalog(
        relations=[
            ["vka_vector", "generations"],
            ["vka_vector", "relation_facts"],
            ["vka_vector", "unexpected"],
        ]
    )
    missing = catalog(relations=[["vka_vector", "generations"]])
    replaced = catalog(
        relations=[["vka_vector", "generations"], ["vka_vector", "altered_fact_table"]]
    )

    for after in (extra, missing, replaced):
        live[0] = after
        report = delta.compare_catalog_delta(before, after, target_conn=object())
        assert report["status"] == "mismatch"


def test_comparator_rejects_unverified_or_different_sql006_digest(monkeypatch):
    before = catalog()
    fixture = make_fixture(before, before)
    monkeypatch.setattr(delta, "load_catalog_delta_fixture", lambda: (fixture, "c" * 64))
    monkeypatch.setattr(delta, "read_applied_sql006_checksum", lambda _conn: "0" * 64)

    with pytest.raises(ValueError, match="migration_catalog_delta_migration_mismatch"):
        delta.compare_catalog_delta(before, before, target_conn=object())


def test_comparator_rejects_catalog_snapshot_that_does_not_match_live_target(monkeypatch):
    before = catalog()
    after = catalog(relations=[["vka_vector", "relation_facts"]])
    fixture = make_fixture(before, after)
    monkeypatch.setattr(delta, "load_catalog_delta_fixture", lambda: (fixture, "d" * 64))
    monkeypatch.setattr(delta, "read_applied_sql006_checksum", lambda _conn: delta.SQL_006_SHA256)
    monkeypatch.setattr(delta, "migration_catalog_objects", lambda _conn: before)

    with pytest.raises(ValueError, match="migration_catalog_delta_target_snapshot_mismatch"):
        delta.compare_catalog_delta(before, after, target_conn=object())


def test_catalog_digest_is_stable_for_equivalent_row_order():
    first = catalog(relations=[["vka_vector", "a"], ["vka_vector", "b"]])
    shuffled = catalog(relations=[["vka_vector", "b"], ["vka_vector", "a"]])

    assert delta._catalog_digest(first) == delta._catalog_digest(shuffled)


def test_check_and_reparse_is_not_reported_as_sql006_catalog_delta(monkeypatch):
    source_constraint = [
        "vka_chat", "stream", "stream_bound", "c", True, False, False,
        True, True, 0, None, None, None, None, None,
        "CHECK (((a = 0) AND (a <= 512)) AND ((b = 0) AND (b <= a)))",
        "(((a = 0) AND (a <= 512)) AND ((b = 0) AND (b <= a)))",
    ]
    restored_constraint = [
        *source_constraint[:15],
        "CHECK ((a = 0) AND (a <= 512) AND (b = 0) AND (b <= a))",
        "((a = 0) AND (a <= 512) AND (b = 0) AND (b <= a))",
    ]
    before = catalog(constraints=[source_constraint])
    after = catalog(constraints=[restored_constraint])
    fixture = make_fixture(before, after)
    assert fixture["sections"]["constraints"] == {"added": [], "removed": []}
    added_fixture = make_fixture(catalog(), after)
    assert added_fixture["sections"]["constraints"]["added"] == [restored_constraint]
    monkeypatch.setattr(delta, "load_catalog_delta_fixture", lambda: (fixture, "e" * 64))
    monkeypatch.setattr(delta, "read_applied_sql006_checksum", lambda _conn: delta.SQL_006_SHA256)
    monkeypatch.setattr(delta, "migration_catalog_objects", lambda _conn: after)

    report = delta.compare_catalog_delta(before, after, target_conn=object())

    assert report["status"] == "match"
    assert report["sections"]["constraints"]["added_count"] == 0
    assert report["sections"]["constraints"]["removed_count"] == 0


@pytest.mark.parametrize(
    "bad",
    [
        {**catalog(), "postgres_major": 16},
        {**catalog(), "owner_acl_included": True},
        {
            "format": 1,
            "postgres_major": 17,
            "owner_acl_included": False,
            "sections": {"unknown": []},
        },
        catalog(relations=[["vka_vector", 1.5]]),
    ],
)
def test_catalog_projection_validation_fails_closed(bad):
    with pytest.raises(ValueError, match="migration_catalog_delta_invalid"):
        delta._validate_catalog(bad)


def test_fixture_validation_requires_pinned_profile_and_migration():
    fixture = make_fixture(catalog(), catalog())
    fixture["migration_sha256"] = "0" * 64

    with pytest.raises(ValueError, match="migration_catalog_delta_fixture_invalid"):
        delta._validate_fixture(fixture)
