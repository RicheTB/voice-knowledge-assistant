"""Real frozen vectors through activation, pinned readers and a PG restart."""

import hashlib
import time
from datetime import datetime, timezone

import psycopg
from vector_smoke import ROOT, require, verified_corpus
from vka_core.index_lifecycle import IndexRepository
from vka_core.retrieval_eval import read_json
from vka_core.vector_store import VectorError

OWNER, SCOPE = "local-evaluation-owner", "dev006-synthetic-only"


def prepare(dsn, batch_path):
    corpus, raw = verified_corpus(batch_path)
    baseline, _ = read_json(ROOT / "evals/bge-m3-cpu-v1/result.json")
    require(corpus.dataset_sha256 == baseline["run"]["dataset_sha256"], "dataset changed")
    repo = IndexRepository(dsn)
    repo.migrate()
    profile = corpus.profile.profile_id
    a = repo.ingest(OWNER, SCOPE, corpus.profile, corpus.documents, "lifecycle-first")
    first = repo.activate(OWNER, SCOPE, a["generation_id"], profile, 0)
    old = repo.acquire(OWNER, SCOPE, profile, 60)
    mark = time.perf_counter()
    b = repo.ingest(OWNER, SCOPE, corpus.profile, corpus.documents, "lifecycle-second")
    second = repo.activate(OWNER, SCOPE, b["generation_id"], profile, 1)
    switch_seconds = time.perf_counter() - mark
    require(first["data_revision"] == second["data_revision"] == 3, "fact revision changed")
    require(second["index_revision"] == 2, "switch revision mismatch")
    new = repo.acquire(OWNER, SCOPE, profile, 60)
    require(old["generation_id"] != new["generation_id"], "reader did not pin generation")
    ranks, timings, error = {}, [], 0.0
    hits_for_restart = None
    for q in corpus.queries:
        mark = time.perf_counter()
        old_hits = repo.search_leased(OWNER, SCOPE, old["lease_token"], profile, q.vector, 10)
        hits = repo.search_leased(OWNER, SCOPE, new["lease_token"], profile, q.vector, 10)
        timings.append(time.perf_counter() - mark)
        ranks[q.id] = [h["key"] for h in hits]
        require(ranks[q.id] == baseline["run"]["rankings"][q.id], "real ranking mismatch")
        require([h["key"] for h in old_hits] == ranks[q.id], "retired reader ranking mismatch")
        for before, after in zip(old_hits, hits, strict=True):
            error = max(error, abs(before["score"] - after["score"]))
        if hits_for_restart is None:
            hits_for_restart = hits
    require(error < 1e-5, "switch changed cosine scores")
    # Roll back only the index, not facts; index_revision must remain monotonic.
    rollback = repo.activate(OWNER, SCOPE, a["generation_id"], profile, 2)
    restored = repo.activate(OWNER, SCOPE, b["generation_id"], profile, 3)
    require(rollback["index_revision"] == 3 and restored["index_revision"] == 4, "ABA revision")
    try:
        repo.activate(OWNER, SCOPE, a["generation_id"], profile, 0)
    except VectorError:
        pass
    else:
        raise RuntimeError("old activation CAS survived ABA")
    with psycopg.connect(dsn) as conn:
        size = conn.execute(
            "SELECT sum(pg_total_relation_size(c.oid)),count(*) FROM pg_class c "
            "JOIN pg_namespace n ON n.oid=c.relnamespace JOIN vka_vector.generations g "
            "ON g.physical_table=c.relname WHERE n.nspname='vka_vector' "
            "AND g.owner_id=%s AND g.scope_id=%s",
            (OWNER, SCOPE),
        ).fetchone()
        pg = conn.execute("SHOW server_version").fetchone()[0]
        ext = conn.execute("SELECT extversion FROM pg_extension WHERE extname='vector'").fetchone()[
            0
        ]
    # Renew immediately before the real restart; no tokens are exported in the report.
    repo.renew(OWNER, SCOPE, old["lease_token"], 60)
    repo.renew(OWNER, SCOPE, new["lease_token"], 60)
    return {
        "corpus": corpus,
        "old": old,
        "new": new,
        "generations": (a, b),
        "hits": hits_for_restart,
        "status": repo.status(OWNER, SCOPE),
        "report": {
            "artifact_version": "index-lifecycle-real-smoke-v1",
            "captured_at": datetime.now(timezone.utc).isoformat(),
            "purpose": "development_evaluation",
            "model_approval": False,
            "business_database_deployed": False,
            "batch_sha256": hashlib.sha256(raw).hexdigest(),
            "dataset_sha256": corpus.dataset_sha256,
            "model_profile": corpus.profile.model_dump(),
            "postgres_version": pg,
            "pgvector_version": ext,
            "real_evidence_vectors": sum(len(d.chunks) for d in corpus.documents),
            "real_query_vectors": len(corpus.queries),
            "rankings": ranks,
            "all_rankings_equal_frozen_baseline": True,
            "old_reader_survives_switch": True,
            "maximum_cosine_difference_between_generations": error,
            "rollback_index_revisions": [1, 2, 3, 4],
            "old_cas_rejected_after_aba": True,
            "build_and_switch_seconds": switch_seconds,
            "paired_query_seconds": timings,
            "two_generation_storage_bytes": int(size[0]),
            "retained_physical_tables": size[1],
            "physical_gc_implemented": False,
        },
    }


def after_restart(dsn, state):
    repo, corpus = IndexRepository(dsn), state["corpus"]
    profile = corpus.profile.profile_id
    require(repo.status(OWNER, SCOPE) == state["status"], "restart changed active registry")
    q = corpus.queries[0]
    old, new = state["old"], state["new"]
    hits = repo.search_leased(OWNER, SCOPE, new["lease_token"], profile, q.vector, 10)
    require(hits == state["hits"], "restart changed active results or lease")
    old_hits = repo.search_leased(OWNER, SCOPE, old["lease_token"], profile, q.vector, 10)
    require([h["key"] for h in old_hits] == [h["key"] for h in hits], "retired lease lost")
    source = corpus.documents[0].source_id
    require(any(h["source_id"] == source for h in hits), "deletion check lacks evidence")
    deleted = repo.delete_source(OWNER, SCOPE, source)
    require(deleted, "deletion failed")
    require(repo.status(OWNER, SCOPE)["data_revision"] == 4, "deletion did not bump revision")
    for lease in (old, new):
        visible = repo.search_leased(OWNER, SCOPE, lease["lease_token"], profile, q.vector, 10)
        resolved = repo.resolve_leased(
            OWNER, SCOPE, lease["lease_token"], profile, [h["chunk_id"] for h in hits]
        )
        require(
            all(h["source_id"] != source for h in visible + resolved), "deleted evidence returned"
        )
    try:
        repo.activate(OWNER, SCOPE, state["generations"][0]["generation_id"], profile, 4)
    except VectorError:
        pass
    else:
        raise RuntimeError("stale index rollback accepted")
    for lease in (old, new):
        released = repo.release(OWNER, SCOPE, lease["lease_token"])
        require(released, "reader release failed")
    require(repo.status(OWNER, SCOPE)["live_leases"] == 0, "reader release leaked capacity")
    state["report"].update(
        restart_retained_active_pointer_and_both_leases=True,
        delete_filters_active_and_retired_readers=True,
        resolve_rechecks_deleted_sources=True,
        stale_rollback_rejected=True,
        all_readers_released=True,
        final_status=repo.status(OWNER, SCOPE),
        cluster="disposable_private_socket_only",
    )
    return state["report"]
