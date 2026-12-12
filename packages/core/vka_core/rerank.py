"""Local second pass. Only ordering changes; public scores remain per-chunk RRF."""

from dataclasses import dataclass

from vka_core.evidence_relations import extract_declarations
from vka_core.lexical import RRF_CONSTANT, tokens


@dataclass(frozen=True)
class RankingFeatures:
    fusion: float
    semantic: float
    coverage: float
    exact_entity: bool

    @property
    def priority(self):
        # Bounded signals. Never mix the raw PG ts_rank scale with cosine.
        return (
            0.45 * self.fusion
            + 0.25 * self.semantic
            + 0.2 * self.coverage
            + 0.1 * self.exact_entity
        )


def explain(query, terms, row, rrf, cosine, mentioned):
    """Count distinct query terms once and require complete declared entity names."""
    matched = terms.intersection(tokens(row["text"]))
    exact = any(
        mentioned(query, edge[field])
        for edge in extract_declarations([row])
        for field in ("subject", "object")
    )
    return RankingFeatures(
        fusion=rrf * (RRF_CONSTANT + 1) / 2,
        semantic=max(0.0, min(1.0, cosine)),
        coverage=len(matched) / len(terms) if terms else 0.0,
        exact_entity=exact,
    )


def rerank(query, fused, dense, rows, mentioned):
    """Stable ties retain RRF order. Missing dense hits get no semantic bonus."""
    terms = set(tokens(query))
    cosines = {hit["chunk_id"]: hit["score"] for hit in dense}
    by_id = {row["chunk_id"]: row for row in rows}

    def priority(hit):
        key = hit["chunk_id"]
        return explain(
            query, terms, by_id[key], hit["score"], cosines.get(key, 0.0), mentioned
        ).priority

    return sorted(fused, key=priority, reverse=True)
