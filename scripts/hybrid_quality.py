"""Frozen synthetic DEV004/005 real-vector comparison, never a tuning loop."""

import math
import time

from vector_smoke import ROOT, verified_corpus
from vka_core.index_lifecycle import IndexRepository
from vka_core.lexical import HYBRID_STRATEGY, LEXICAL_PROFILE, query_terms, reciprocal_rank_fusion
from vka_core.retrieval_eval import RetrievalRun, load_dataset, score


def _ranked_diagnostics(hits, key_by_chunk_id):
    """Return identifiers and raw stage scores; none of these is answer confidence."""
    rows = []
    for rank, hit in enumerate(hits[:10], 1):
        chunk_id = hit.get("chunk_id")
        score_value = hit.get("score")
        evidence_id = key_by_chunk_id.get(chunk_id)
        if (
            not isinstance(evidence_id, str)
            or type(score_value) not in (int, float)
            or not math.isfinite(score_value)
        ):
            raise ValueError("invalid ranked candidate diagnostic")
        rows.append({"evidence_id": evidence_id, "rank": rank, "score": float(score_value)})
    return rows


def evaluate(dsn, batch_path):
    corpus, _ = verified_corpus(batch_path)
    dataset = load_dataset(ROOT / "evals/chinese-smoke-v3/dataset.json")
    assert corpus.dataset_sha256 == dataset.sha256
    vectors = {q.id: q.vector for q in corpus.queries}
    owner, topic = "hybrid-eval-owner", "dev010-frozen-synthetic"
    repo = IndexRepository(dsn)
    repo.migrate()
    generation = repo.ingest(owner, topic, corpus.profile, corpus.documents, "frozen-v1")
    repo.activate(owner, topic, generation["generation_id"], corpus.profile.profile_id, 0)
    rankings = {mode: {} for mode in ("dense", "fts", "hybrid")}
    diagnostics = []
    seconds = []
    for query in dataset.data.queries:
        mark = time.perf_counter()
        lease = repo.acquire(owner, topic, corpus.profile.profile_id)
        try:
            args = (owner, topic, lease["lease_token"], corpus.profile.profile_id)
            dense = repo.search_leased(*args, vectors[query.id], 50)
            lexical = repo.lexical_leased(*args, query_terms(query.text), 50)
            mapping = {h["chunk_id"]: h["key"] for h in dense}
            assert all(h["chunk_id"] in mapping for h in lexical)
            fusion = reciprocal_rank_fusion(dense, lexical, 10)
            for mode, hits in (("dense", dense[:10]), ("fts", lexical[:10]), ("hybrid", fusion)):
                rankings[mode][query.id] = [mapping[h["chunk_id"]] for h in hits]
        finally:
            repo.release(owner, topic, lease["lease_token"])
        seconds.append(time.perf_counter() - mark)
        diagnostics.append(
            {
                "query_id": query.id,
                "dense": _ranked_diagnostics(dense, mapping),
                "fts": _ranked_diagnostics(lexical, mapping),
                "hybrid": _ranked_diagnostics(fusion, mapping),
            }
        )
    reports = {}
    for mode, ranks in rankings.items():
        run = RetrievalRun(
            dataset_sha256=dataset.sha256,
            profile_id=corpus.profile.profile_id,
            stage="candidate",
            rankings=ranks,
        )
        reports[mode] = dict(
            run=run.model_dump(), metrics={str(k): score(dataset, run, k) for k in (5, 10)}
        )
    return dict(
        schema_version=1,
        status="measured",
        model_approval=False,
        dataset_sha256=dataset.sha256,
        lexical_profile=LEXICAL_PROFILE,
        strategy=HYBRID_STRATEGY,
        frozen_before_measurement=True,
        query_count=len(vectors),
        evidence_count=sum(len(d.chunks) for d in corpus.documents),
        reports=reports,
        score_diagnostics={
            "score_semantics": {
                "dense": "cosine similarity; not answerability confidence",
                "fts": "PostgreSQL ts_rank; not comparable to cosine",
                "hybrid": "reciprocal-rank-fusion sum; not a probability or confidence",
            },
            "per_query": diagnostics,
        },
        query_seconds=seconds,
        limitations=(
            "Synthetic candidate comparison; raw scores are diagnostic only. "
            "No answerability threshold, reranker, or model approval."
        ),
    )
