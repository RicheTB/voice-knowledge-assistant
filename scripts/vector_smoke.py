"""Real-vector PG checks inside the caller's disposable PostgreSQL cluster."""

import hashlib
import json
import time
from pathlib import Path

import psycopg
from vka_core.embedding_eval import ranked_run
from vka_core.retrieval_eval import RetrievalRun, load_dataset, read_json, score
from vka_core.vector_cli import EncodedCorpus
from vka_core.vector_store import VectorRepository

ROOT = Path(__file__).resolve().parents[1]
OWNER, SCOPE = "local-evaluation-owner", "dev005-synthetic-only"
FROZEN_BATCH_SHA256 = "6e3547ccd5e4b73195367591cf3a7c702316caec4d2d0131beee0e43534bb2b1"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def verified_corpus(batch_path: Path):
    """Accept only the reviewed, frozen real-encoding artifact, including copies.

    This is a regression harness, not an attestation service for arbitrary inputs.
    A newly encoded batch needs its own provenance review and baseline update.
    """
    from vka_core.embedding_eval import ASSETS_SHA256, PROFILE, REVISION

    value, raw = read_json(batch_path)
    require(hashlib.sha256(raw).hexdigest() == FROZEN_BATCH_SHA256, "unreviewed vector batch")
    corpus = EncodedCorpus.model_validate(value)
    require(
        corpus.profile.model_dump()
        == {
            "profile_id": PROFILE,
            "model_revision": REVISION,
            "assets_sha256": ASSETS_SHA256,
            "dimension": 1024,
            "preprocessing": "NFC_LF_v1_CLS_L2_512_no_truncation",
        },
        "frozen model profile mismatch",
    )
    evidence = ROOT / "evals/pgvector-smoke-v1"
    watch, watch_raw = read_json(evidence / "encoding-watch.json")
    provenance, _ = read_json(evidence / "provenance.json")
    require(
        watch["reason"] == "completed"
        and watch["exit_code"] == 0
        and watch["observation_errors"] == []
        and watch["result_sha256"] == FROZEN_BATCH_SHA256
        and watch["wall_seconds"] <= 600
        and watch["sampled_peak_rss_bytes"] <= 4 * 1024**3,
        "encoding evidence failed",
    )
    hashes = provenance["source_sha256"]
    require(
        hashes["evals/pgvector-smoke-v1/encoded-corpus.json"] == FROZEN_BATCH_SHA256
        and hashes["evals/pgvector-smoke-v1/encoding-watch.json"]
        == hashlib.sha256(watch_raw).hexdigest()
        and hashes["evals/bge-m3-cpu-v1/assets.json"] == ASSETS_SHA256
        and hashes["evals/chinese-smoke-v3/dataset.json"] == corpus.dataset_sha256,
        "encoding provenance mismatch",
    )
    return corpus, raw


def prepare(dsn: str, batch_path: Path) -> dict:
    corpus, raw = verified_corpus(batch_path)
    dataset = load_dataset(ROOT / "evals/chinese-smoke-v3/dataset.json")
    if corpus.dataset_sha256 != dataset.sha256:
        raise ValueError("vector corpus dataset mismatch")
    by_key = {c.key: c for d in corpus.documents for c in d.chunks}
    queries = {q.id: q.vector for q in corpus.queries}
    if set(by_key) != {e.id for e in dataset.data.evidence}:
        raise ValueError("vector corpus evidence mismatch")
    if set(queries) != {q.id for q in dataset.data.queries}:
        raise ValueError("vector corpus query mismatch")
    for doc in dataset.data.documents:
        stored = next(d for d in corpus.documents if d.source_id == doc.id)
        if stored.normalized_text != doc.text:
            raise ValueError("vector corpus document mismatch")
    for e in dataset.data.evidence:
        c = by_key[e.id]
        parent = next(d.source_id for d in corpus.documents if c in d.chunks)
        require(parent == e.document_id, "vector corpus source mismatch")
        if (c.start, c.end, c.text) != (e.start, e.end, e.quote):
            raise ValueError("vector corpus span mismatch")
    memory_run, similarities = ranked_run(
        dataset,
        [by_key[e.id].vector for e in dataset.data.evidence],
        [queries[q.id] for q in dataset.data.queries],
    )
    baseline = json.loads((ROOT / "evals/bge-m3-cpu-v1/result.json").read_text())
    if memory_run.rankings != baseline["run"]["rankings"]:
        raise ValueError("re-encoded rankings differ from measured baseline")
    repo = VectorRepository(dsn)
    repo.migrate()
    mark = time.perf_counter()
    generation = repo.ingest(OWNER, SCOPE, corpus.profile, corpus.documents, "real-vector-v1")
    ingest_seconds = time.perf_counter() - mark
    repeated = repo.ingest(OWNER, SCOPE, corpus.profile, corpus.documents, "real-vector-v1")
    require(repeated == generation, "idempotent receipt mismatch")
    ranks, timings, max_error = {}, [], 0.0
    saved_hits = None
    for query in dataset.data.queries:
        mark = time.perf_counter()
        hits = repo.search(
            OWNER,
            SCOPE,
            generation["generation_id"],
            corpus.profile.profile_id,
            queries[query.id],
            10,
        )
        timings.append(time.perf_counter() - mark)
        ranks[query.id] = [h["key"] for h in hits]
        expected = {x["evidence_id"]: x["cosine"] for x in similarities[query.id]}
        require(ranks[query.id] == memory_run.rankings[query.id], "PG ranking mismatch")
        for hit in hits:
            max_error = max(max_error, abs(hit["score"] - expected[hit["key"]]))
        if saved_hits is None:
            saved_hits = hits
    require(max_error < 1e-5, "PG cosine error exceeds tolerance")
    run = RetrievalRun(
        dataset_sha256=dataset.sha256,
        profile_id=corpus.profile.profile_id,
        stage="candidate",
        rankings=ranks,
    )
    with psycopg.connect(dsn) as conn:
        pg_version = conn.execute("SHOW server_version").fetchone()[0]
        ext_version = conn.execute(
            "SELECT extversion FROM pg_extension WHERE extname='vector'"
        ).fetchone()[0]
        storage = conn.execute(
            "SELECT pg_table_size(c.oid), pg_indexes_size(c.oid), "
            "pg_total_relation_size(c.oid) FROM pg_class c "
            "JOIN pg_namespace n ON n.oid=c.relnamespace "
            "JOIN vka_vector.generations g ON g.physical_table=c.relname "
            "WHERE n.nspname='vka_vector' AND g.generation_id=%s",
            (generation["generation_id"],),
        ).fetchone()
    return {
        "corpus": corpus,
        "generation": generation,
        "saved_hits": saved_hits,
        "report": {
            "artifact_version": "pgvector-real-smoke-v1",
            "purpose": "development_evaluation",
            "batch_sha256": hashlib.sha256(raw).hexdigest(),
            "dataset_sha256": dataset.sha256,
            "model_profile": corpus.profile.model_dump(),
            "generation": generation,
            "postgres_version": pg_version,
            "pgvector_version": ext_version,
            "first_generation_storage_bytes": {
                "table_including_toast": storage[0],
                "indexes": storage[1],
                "total": storage[2],
                "ann_indexes": 0,
            },
            "real_evidence_vectors": len(by_key),
            "real_query_vectors": len(queries),
            "ingest_seconds": ingest_seconds,
            "query_seconds": timings,
            "max_cosine_error_vs_python": max_error,
            "all_rankings_equal_memory": True,
            "idempotent_retry": True,
            "run": run.model_dump(),
            "reports": {str(k): score(dataset, run, k) for k in (5, 10)},
            "model_approval": False,
            "business_active_index_created": False,
        },
    }


def after_restart(dsn: str, state: dict) -> dict:
    corpus, generation = state["corpus"], state["generation"]
    repo = VectorRepository(dsn)
    first_query = corpus.queries[0]
    hits = repo.search(
        OWNER, SCOPE, generation["generation_id"], corpus.profile.profile_id, first_query.vector, 10
    )
    require(hits == state["saved_hits"], "restart changed visible results")
    report = state["report"]
    report["restart_retained_vectors_and_results"] = True
    second = repo.ingest(
        OWNER, SCOPE, corpus.profile, corpus.documents, "real-vector-second-generation"
    )
    require(second["generation_id"] != generation["generation_id"], "generation reused")
    source = corpus.documents[0].source_id
    require(any(h["source_id"] == source for h in hits), "deletion check lacks source")
    deleted = repo.delete_source(OWNER, SCOPE, source)
    deleted_again = repo.delete_source(OWNER, SCOPE, source)
    require(deleted and deleted_again, "source deletion failed")
    for g in (generation, second):
        visible = repo.search(
            OWNER, SCOPE, g["generation_id"], corpus.profile.profile_id, first_query.vector, 10
        )
        require(all(h["source_id"] != source for h in visible), "deleted source remains visible")
    resolved = repo.resolve_hits(
        OWNER,
        SCOPE,
        generation["generation_id"],
        corpus.profile.profile_id,
        [h["chunk_id"] for h in hits],
    )
    require(all(h["source_id"] != source for h in resolved), "resolve returned deleted source")
    from vka_core.vector_store import VectorError

    try:
        repo.ingest(OWNER, SCOPE, corpus.profile, corpus.documents, "late-real-vector-ingest")
    except (ValueError, VectorError):
        report["late_ingest_rejected"] = True
    else:
        raise AssertionError("deleted source was revived")
    report.update(
        delete_filters_all_generations=True,
        resolve_rechecks_visibility=True,
        second_generation_distinct=True,
        cluster="disposable_private_socket_only",
    )
    return report
