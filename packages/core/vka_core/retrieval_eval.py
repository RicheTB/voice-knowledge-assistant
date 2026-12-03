"""Offline evidence retrieval evaluation. Never interprets instructions inside corpus text."""

import hashlib
import json
import math
import os
import stat
import unicodedata
from collections import Counter
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Identifier = Annotated[str, Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_.-]+$")]
Tags = Literal[
    "single_hop",
    "multi_evidence",
    "conflict",
    "unanswerable",
    "injection",
    "negation",
    "entity",
    "mixed_language",
]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)


class Document(StrictModel):
    id: Identifier
    text: Annotated[str, Field(min_length=1, max_length=250_000)]


class Evidence(StrictModel):
    id: Identifier
    document_id: Identifier
    start: Annotated[int, Field(ge=0)]
    end: Annotated[int, Field(gt=0)]
    quote: Annotated[str, Field(min_length=1, max_length=250_000)]


class Query(StrictModel):
    id: Identifier
    text: Annotated[str, Field(min_length=1, max_length=4000)]
    tags: Annotated[list[Tags], Field(min_length=1, max_length=8)]
    relevant_ids: Annotated[list[Identifier], Field(max_length=2048)]

    @model_validator(mode="after")
    def consistent_labels(self):
        if len(set(self.tags)) != len(self.tags) or len(set(self.relevant_ids)) != len(
            self.relevant_ids
        ):
            raise ValueError("duplicate query label")
        if ("unanswerable" in self.tags) != (not self.relevant_ids):
            raise ValueError("unanswerable label must match empty relevance")
        if "multi_evidence" in self.tags and len(self.relevant_ids) < 2:
            raise ValueError("multi_evidence needs at least two evidence IDs")
        return self


class Dataset(StrictModel):
    version: Identifier
    description: Annotated[str, Field(min_length=1, max_length=4000)]
    documents: Annotated[list[Document], Field(min_length=1, max_length=100)]
    evidence: Annotated[list[Evidence], Field(min_length=1, max_length=2048)]
    queries: Annotated[list[Query], Field(min_length=1, max_length=1000)]

    @model_validator(mode="after")
    def references_and_spans(self):
        for values in (self.documents, self.evidence, self.queries):
            if len({item.id for item in values}) != len(values):
                raise ValueError("duplicate IDs")
        documents = {d.id: d.text for d in self.documents}
        for text in documents.values():
            if not text.strip() or "\r" in text or text.startswith("\ufeff"):
                raise ValueError("document must be nonblank normalized LF text")
            if text != unicodedata.normalize("NFC", text):
                raise ValueError("document must be NFC")
            if any(0xD800 <= ord(char) <= 0xDFFF or char == "\x00" for char in text):
                raise ValueError("document contains invalid Unicode")
        seen_spans = set()
        for evidence in self.evidence:
            text = documents.get(evidence.document_id)
            span = (evidence.document_id, evidence.start, evidence.end)
            if text is None or not 0 <= evidence.start < evidence.end <= len(text):
                raise ValueError("invalid evidence span")
            if text[evidence.start : evidence.end] != evidence.quote or not evidence.quote.strip():
                raise ValueError("evidence quote mismatch")
            if span in seen_spans:
                raise ValueError("duplicate evidence span")
            seen_spans.add(span)
        evidence_ids = {e.id for e in self.evidence}
        for query in self.queries:
            if not query.text.strip() or not set(query.relevant_ids) <= evidence_ids:
                raise ValueError("invalid query text or reference")
        return self


@dataclass(frozen=True)
class LoadedDataset:
    data: Dataset
    sha256: str


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def read_json(path: Path):
    # Do not block on FIFO inputs or follow a substituted final symlink.
    descriptor = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    try:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            raise ValueError("evaluation input must be a regular file")
        with os.fdopen(descriptor, "rb") as handle:
            descriptor = -1
            raw = handle.read(10 * 1024 * 1024 + 1)
    finally:
        if descriptor != -1:
            os.close(descriptor)
    if len(raw) > 10 * 1024 * 1024:
        raise ValueError("evaluation input exceeds limit")
    return json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object), raw


def load_dataset(path: Path) -> LoadedDataset:
    value, raw = read_json(path)
    return LoadedDataset(Dataset.model_validate(value), hashlib.sha256(raw).hexdigest())


class RetrievalRun(StrictModel):
    dataset_sha256: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
    profile_id: Identifier
    stage: Literal["candidate", "reranked"]
    rankings: dict[Identifier, Annotated[list[Identifier], Field(max_length=2048)]]


def load_run(path: Path) -> RetrievalRun:
    value, _ = read_json(path)
    return RetrievalRun.model_validate(value)


def score(dataset: LoadedDataset, run: RetrievalRun, k: int = 5) -> dict:
    if type(k) is not int or not 1 <= k <= 100:
        raise ValueError("k must be an integer from 1 to 100")
    if run.dataset_sha256 != dataset.sha256:
        raise ValueError("run does not match dataset bytes")
    if set(run.rankings) != {q.id for q in dataset.data.queries}:
        raise ValueError("run must include every query exactly once")
    known = {e.id for e in dataset.data.evidence}
    per_query, recalls, reciprocal_ranks = [], [], []
    exact_recalls, exact_reciprocal_ranks = [], []
    answerable_empty, unanswerable_candidate_empty = [], []
    for query in dataset.data.queries:
        ranked = run.rankings[query.id]
        if len(set(ranked)) != len(ranked) or not set(ranked) <= known:
            raise ValueError("duplicate or unknown result ID")
        top = ranked[:k]
        gold = set(query.relevant_ids)
        if gold:
            recall_fraction = Fraction(len(gold.intersection(top)), len(gold))
            rank = next((rank for rank, item in enumerate(top, 1) if item in gold), None)
            rr_fraction = Fraction(1, rank) if rank is not None else Fraction(0, 1)
            recall = float(recall_fraction)
            rr = float(rr_fraction)
            recalls.append(recall)
            reciprocal_ranks.append(rr)
            exact_recalls.append(recall_fraction)
            exact_reciprocal_ranks.append(rr_fraction)
            answerable_empty.append(not ranked)
            per_query.append(
                {
                    "query_id": query.id,
                    "recall_at_k": recall,
                    "mrr_at_k": rr,
                    "candidate_result_empty": not ranked,
                }
            )
        else:
            candidate_empty = not ranked
            unanswerable_candidate_empty.append(candidate_empty)
            per_query.append(
                {
                    "query_id": query.id,
                    "candidate_result_empty": candidate_empty,
                    "empty_result": candidate_empty,
                    "answerability_abstention": "not_measured",
                }
            )
    answerable_empty_count = sum(answerable_empty)
    answerable_empty_rate = (
        answerable_empty_count / len(answerable_empty) if answerable_empty else None
    )
    unanswerable_empty_count = sum(unanswerable_candidate_empty)
    empty_rate = (
        unanswerable_empty_count / len(unanswerable_candidate_empty)
        if unanswerable_candidate_empty
        else None
    )
    exact_recall = (
        sum(exact_recalls, Fraction(0, 1)) / len(exact_recalls) if exact_recalls else None
    )
    exact_mrr = (
        sum(exact_reciprocal_ranks, Fraction(0, 1)) / len(exact_reciprocal_ranks)
        if exact_reciprocal_ranks
        else None
    )
    recall = float(exact_recall) if exact_recall is not None else None
    mrr = float(exact_mrr) if exact_mrr is not None else None
    retrieval_screen_passed = (
        exact_recall >= Fraction(9, 10) and exact_mrr >= Fraction(4, 5)
        if k == 5 and exact_recall is not None and exact_mrr is not None
        else None
    )
    return {
        "report_version": "retrieval-smoke-report-v3",
        "dataset_version": dataset.data.version,
        "dataset_sha256": dataset.sha256,
        "profile_id": run.profile_id,
        "stage": run.stage,
        "k": k,
        "answerable_count": len(recalls),
        "unanswerable_count": len(unanswerable_candidate_empty),
        "recall_at_k": recall,
        "mrr_at_k": mrr,
        "answerable_empty_count": answerable_empty_count,
        "answerable_empty_rate": answerable_empty_rate,
        "unanswerable_empty_count": unanswerable_empty_count,
        "unanswerable_empty_rate": empty_rate,
        "unanswerable_candidate_empty_count": unanswerable_empty_count,
        "unanswerable_candidate_empty_rate": empty_rate,
        "answerability_abstention": "not_measured",
        "screen": {
            "version": "retrieval-prescreen-v2",
            "scope": "synthetic_retrieval_ranking_only",
            "thresholds": {"k": 5, "recall": 0.90, "mrr": 0.80},
            "passed": retrieval_screen_passed,
            "unanswerable_candidate_empty_rate": empty_rate,
            "answerability_abstention": "not_measured",
            "model_approval": False,
        },
        "not_measured": [
            "answerability_abstention",
            "answer_faithfulness",
            "generated_citation_accuracy",
            "model_memory",
            "model_latency",
            "provider_cost",
            "embedding_quality",
        ],
        "per_query": per_query,
    }


def _bigrams(text: str) -> Counter:
    text = "".join(char for char in unicodedata.normalize("NFC", text).casefold() if char.isalnum())
    return (
        Counter(text[i : i + 2] for i in range(len(text) - 1)) if len(text) > 1 else Counter(text)
    )


def lexical_baseline(dataset: LoadedDataset, limit: int = 5) -> RetrievalRun:
    """Cosine over character bigrams. Not embeddings, BM25, reranking or prompt execution."""
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("invalid baseline limit")
    vectors = {e.id: _bigrams(e.quote) for e in dataset.data.evidence}
    norms = {key: math.sqrt(sum(n * n for n in vector.values())) for key, vector in vectors.items()}
    rankings = {}
    for query in dataset.data.queries:
        q = _bigrams(query.text)
        qnorm = math.sqrt(sum(n * n for n in q.values()))
        scored = []
        for key, vector in vectors.items():
            dot = sum(n * vector.get(term, 0) for term, n in q.items())
            similarity = dot / (qnorm * norms[key]) if qnorm and norms[key] else 0
            if similarity > 0:
                scored.append((key, similarity))
        rankings[query.id] = [key for key, _ in sorted(scored, key=lambda x: (-x[1], x[0]))[:limit]]
    return RetrievalRun(
        dataset_sha256=dataset.sha256,
        profile_id="char-bigram-cosine-v1",
        stage="candidate",
        rankings=rankings,
    )
