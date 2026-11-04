"""Module CLI round trips against the existing explicitly isolated pg_dsn fixture.

These tests never provision services, load models, or use a default database.
"""

import hashlib
import json
import os
import subprocess
import sys
from types import SimpleNamespace

import pytest
from vka_core.vector_store import VectorDocument, VectorProfile


@pytest.fixture
def index_cli(pg_dsn, tmp_path):
    from vka_core.index_lifecycle import IndexRepository

    repo = IndexRepository(pg_dsn)
    repo.migrate()
    vector = [1.0] + [0.0] * 1023
    body = "本地租约测试资料。"
    profile = VectorProfile(
        profile_id="index-cli-profile",
        model_revision="b" * 40,
        assets_sha256="c" * 64,
        dimension=1024,
        preprocessing="test-only",
    )
    document = VectorDocument.model_validate(
        {
            "source_id": "source",
            "normalized_text": body,
            "version_sha256": hashlib.sha256(body.encode()).hexdigest(),
            "chunker_id": "test-span-v1",
            "chunks": [
                {
                    "key": "chunk",
                    "ordinal": 0,
                    "start": 0,
                    "end": len(body),
                    "text": body,
                    "vector": vector,
                }
            ],
        }
    )
    generation = repo.ingest("owner", "scope", profile, [document], "first")["generation_id"]
    query = tmp_path / "query.json"
    query.write_text(json.dumps(vector))
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith("VKA_")}
    env["VKA_DATABASE_URL"] = pg_dsn

    def command(name, *args, output, status=0):
        run = subprocess.run(
            [
                sys.executable,
                "-m",
                "vka_core.index_cli",
                name,
                "--owner-id",
                "owner",
                "--scope-id",
                "scope",
                "--output",
                str(output),
                *map(str, args),
            ],
            cwd=tmp_path,
            env=env,
            capture_output=True,
            text=True,
            timeout=15,
        )
        assert run.returncode == status, run.stderr
        assert pg_dsn not in run.stdout + run.stderr
        assert "Traceback" not in run.stdout + run.stderr
        return run

    return SimpleNamespace(
        repo=repo,
        command=command,
        profile=profile,
        document=document,
        generation=generation,
        body=body,
        query=query,
    )


def read(path):
    return json.loads(path.read_text())


def test_index_module_cli_switch_leased_reads_and_tombstones(index_cli, tmp_path):
    fixture = index_cli
    command = fixture.command
    profile = ["--profile-id", fixture.profile.profile_id]
    initial = tmp_path / "initial.json"
    command("status", output=initial)
    assert read(initial)["active_generation_id"] is None
    assert read(initial)["index_revision"] == 0
    assert read(initial)["generation_count"] == 1
    assert read(initial)["live_leases"] == 0

    active = tmp_path / "active.json"
    command(
        "activate",
        *profile,
        "--generation-id",
        fixture.generation,
        "--expected-index-revision",
        0,
        output=active,
    )
    assert read(active)["generation_id"] == fixture.generation
    assert read(active)["index_revision"] == 1

    leased = tmp_path / "leased.json"
    command("acquire", *profile, "--ttl-seconds", 60, output=leased)
    lease = read(leased)
    assert lease["generation_id"] == fixture.generation
    assert lease["profile_id"] == fixture.profile.profile_id
    token = ["--lease-token", lease["lease_token"]]

    # Reusing an output must stop before release and leave the lease usable.
    command("release", *token, output=leased, status=2)
    assert read(leased) == lease
    renewed = tmp_path / "renewed.json"
    command("renew", *token, "--ttl-seconds", 60, output=renewed)
    assert read(renewed)["lease_token"] == lease["lease_token"]
    assert read(renewed)["hard_expires_at"] == lease["hard_expires_at"]

    second = fixture.repo.ingest("owner", "scope", fixture.profile, [fixture.document], "second")[
        "generation_id"
    ]
    command(
        "activate",
        *profile,
        "--generation-id",
        second,
        "--expected-index-revision",
        1,
        output=tmp_path / "switched.json",
    )
    hits = tmp_path / "hits.json"
    command("search", *token, *profile, "--vector-file", fixture.query, "--k", 1, output=hits)
    values = read(hits)
    assert len(values) == 1 and values[0]["text"] == fixture.body
    assert values[0]["score"] == 1.0
    chunk = ["--chunk-ids", values[0]["chunk_id"]]
    resolved = tmp_path / "resolved.json"
    command("resolve", *token, *profile, *chunk, output=resolved)
    assert read(resolved)[0]["text"] == fixture.body

    wrong_profile = tmp_path / "wrong-profile.json"
    command(
        "search",
        *token,
        "--profile-id",
        "wrong-profile",
        "--vector-file",
        fixture.query,
        output=wrong_profile,
        status=2,
    )
    assert not wrong_profile.exists()

    fixture.repo.delete_source("owner", "scope", "source")
    filtered = tmp_path / "filtered.json"
    command("resolve", *token, *profile, *chunk, output=filtered)
    assert read(filtered) == []
    command("release", *token, output=tmp_path / "release.json")
    assert read(tmp_path / "release.json") == {"released": True}
    command("release", *token, output=tmp_path / "release-again.json")
    assert read(tmp_path / "release-again.json") == {"released": False}
    after_release = tmp_path / "after-release.json"
    command("resolve", *token, *profile, *chunk, output=after_release, status=2)
    assert not after_release.exists()
    final = tmp_path / "final.json"
    command("status", output=final)
    assert read(final)["active_generation_id"] == second
    assert read(final)["index_revision"] == 2
    assert read(final)["live_leases"] == 0


def test_index_cli_committed_receipt_recovery_and_non_idempotent_acquire(index_cli, tmp_path):
    fixture = index_cli
    command = fixture.command
    profile = ["--profile-id", fixture.profile.profile_id]
    target = [
        *profile,
        "--generation-id",
        fixture.generation,
        "--expected-index-revision",
        0,
    ]
    unavailable = tmp_path / "missing-parent" / "receipt.json"
    failed = command("activate", *target, output=unavailable, status=3)
    assert "same expected revision, generation and profile" in failed.stderr
    recovered = tmp_path / "activate-recovered.json"
    command("activate", *target, output=recovered)
    assert read(recovered)["index_revision"] == 1

    failed = command("acquire", *profile, "--ttl-seconds", 60, output=unavailable, status=3)
    assert "not idempotent" in failed.stderr and "expire" in failed.stderr
    state = tmp_path / "after-lost-acquire.json"
    command("status", output=state)
    assert read(state)["live_leases"] == 1

    # This intentionally creates a second lease to prove retry is not recovery.
    # The per-test scratch DB owns both; no lost token is exposed as a CLI recovery path.
    acquired = tmp_path / "acquired.json"
    command("acquire", *profile, "--ttl-seconds", 60, output=acquired)
    lease = read(acquired)
    token = ["--lease-token", lease["lease_token"]]
    command("status", output=tmp_path / "after-second-acquire.json")
    assert read(tmp_path / "after-second-acquire.json")["live_leases"] == 2

    command("renew", *token, "--ttl-seconds", 60, output=unavailable, status=3)
    renewed = tmp_path / "renew-recovered.json"
    command("renew", *token, "--ttl-seconds", 60, output=renewed)
    assert read(renewed)["lease_token"] == lease["lease_token"]
    assert read(renewed)["hard_expires_at"] == lease["hard_expires_at"]
    command("release", *token, output=unavailable, status=3)
    command("release", *token, output=tmp_path / "release-recovered.json")
    assert read(tmp_path / "release-recovered.json") == {"released": False}
    command("status", output=tmp_path / "remaining.json")
    assert read(tmp_path / "remaining.json")["live_leases"] == 1
    assert not unavailable.exists()
