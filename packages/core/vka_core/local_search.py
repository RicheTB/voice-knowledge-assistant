"""Bounded local candidate retrieval; never generate an answer or infer confidence."""

import math
import re
import threading
import unicodedata
from pathlib import Path
from uuid import UUID

from vka_core.embedding_eval import PROFILE
from vka_core.evidence_relations import entity_view_edges
from vka_core.index_lifecycle import (
    IndexSnapshotChanged,
    LexicalIndexNotReady,
    RelationIndexNotReady,
    RelationScopeLimit,
)
from vka_core.lexical import (
    CANDIDATE_K,
    HYBRID_STRATEGY,
    LEXICAL_PROFILE,
    LexicalError,
    query_terms,
    reciprocal_rank_fusion,
)
from vka_core.local_encoding import EncodingError, encode_vectors
from vka_core.vector_store import TopicPurged, VectorError, _digest

QUERY_SECONDS = 30
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}\Z")
_UUID = re.compile(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}\Z")
_SNAPSHOT = ("generation_id", "profile_id", "index_revision", "data_revision")
_EVIDENCE = (
    "chunk_id",
    "source_id",
    "version_sha256",
    "chunker",
    "ordinal",
    "start",
    "end",
    "text",
)


class SearchError(RuntimeError):
    def __init__(self, code="operation_failed"):
        self.code = code
        super().__init__(code)


def normalize_query(value):
    if not isinstance(value, str):
        raise ValueError("invalid query")
    try:
        if len(value.encode("utf-8")) > 4096 or "\0" in value:
            raise ValueError("invalid query")
    except UnicodeError:
        raise ValueError("invalid query") from None
    value = unicodedata.normalize("NFC", value.replace("\r\n", "\n").replace("\r", "\n")).strip()
    if not 1 <= len(value) <= 256:
        raise ValueError("invalid query")
    return value


def _context(owner, topic):
    if any(not isinstance(v, str) or not _ID.fullmatch(v) for v in (owner, topic)):
        raise ValueError("invalid context")


def _expected_snapshot(value):
    if not isinstance(value, dict) or set(value) != set(_SNAPSHOT) - {"profile_id"}:
        raise ValueError("invalid snapshot")
    generation = value["generation_id"]
    if not isinstance(generation, str) or not _UUID.fullmatch(generation):
        raise ValueError("invalid snapshot")
    for key in ("index_revision", "data_revision"):
        if type(value[key]) is not int or not 0 <= value[key] <= 2**63 - 1:
            raise ValueError("invalid snapshot")
    return {**value, "generation_id": str(UUID(generation))}


def _snapshot(lease):
    return {key: lease[key] for key in _SNAPSHOT}


def _evidence(row):
    value = {key: row[key] for key in _EVIDENCE}
    value["pdf_page_map"] = row.get("pdf_page_map")
    return value


class SearchService:
    """One full search in flight per instance; instances belong to one local API process.

    All operations are synchronous and must be run outside the ASGI event loop.
    Encoding happens before acquiring a reader lease, so it holds no DB lock.
    """

    def __init__(
        self, repository, model_root: Path, assets: Path, *, encoder=None, mode="dense", cache=None
    ):
        if mode not in ("dense", "hybrid"):
            raise ValueError("invalid retrieval mode")
        self.repository = repository
        self.model_root = model_root
        self.assets = assets
        self.encoder = encoder if encoder is not None else encode_vectors
        self.mode = mode
        self.cache = cache
        self._slot = threading.Lock()
        self._stop = threading.Event()

    def close(self):
        self._stop.set()
        if self.cache is not None:
            try:
                self.cache.close()
            except Exception:
                pass

    def _ready(self, owner, topic, *, require_lexical=True):
        if self._stop.is_set():
            raise SearchError("retrieval_unavailable")
        lexical = require_lexical and self.mode == "hybrid"
        state = (
            self.repository.status(owner, topic, include_lexical=True)
            if lexical
            else self.repository.status(owner, topic)
        )
        if state["active_generation_id"] is None:
            raise SearchError("index_not_ready")
        if state["profile_id"] != PROFILE:
            raise SearchError("profile_mismatch")
        if lexical and state.get("lexical_profile_id") != LEXICAL_PROFILE:
            raise SearchError("lexical_index_not_ready")
        return state

    def _cache_key(self, owner, topic, query, k, snapshot):
        if self.cache is None:
            return None
        try:
            return self.cache.key(
                {
                    "schema": 1,
                    "owner": owner,
                    "topic": topic,
                    "snapshot": snapshot,
                    "policy": "local-bearer-v1",
                    "query_normalization": "nfc-lf-strip-v1",
                    "query": query,
                    "k": k,
                    "mode": self.mode,
                    "strategy": HYBRID_STRATEGY if self.mode == "hybrid" else "cosine-v1",
                    "lexical_profile": LEXICAL_PROFILE if self.mode == "hybrid" else None,
                }
            )
        except Exception:
            return None

    def _deliver(self, owner, topic, lease, hits):
        ids = [hit["chunk_id"] for hit in hits]
        rows = self.repository.resolve_current_snapshot(
            owner, topic, lease["lease_token"], PROFILE, ids
        )
        if [row["chunk_id"] for row in rows] != ids:
            raise IndexSnapshotChanged("evidence changed")
        evidence = []
        for hit, row in zip(hits, rows, strict=True):
            score = hit["score"]
            if type(score) not in (int, float) or not math.isfinite(score):
                raise VectorError("invalid search score")
            if not -1.000001 <= score <= 1.000001:
                raise VectorError("invalid search score")
            evidence.append({**_evidence(row), "score": max(-1.0, min(1.0, score))})
        return {
            "schema_version": 1,
            "result_kind": "evidence_candidates",
            "retrieval_mode": self.mode,
            "snapshot": _snapshot(lease),
            "evidence": evidence,
        }

    def search(self, owner, topic, query, k=5):
        try:
            _context(owner, topic)
            query = normalize_query(query)
            if type(k) is not int or not 1 <= k <= 10:
                raise ValueError("invalid k")
        except ValueError:
            raise SearchError("invalid_request") from None
        if not self._slot.acquire(blocking=False):
            raise SearchError("search_busy")
        try:
            state = self._ready(owner, topic)
            initial = {
                "generation_id": state["active_generation_id"],
                "profile_id": PROFILE,
                "index_revision": state.get("index_revision"),
                "data_revision": state.get("data_revision"),
            }
            key = self._cache_key(owner, topic, query, k, initial)
            cached = None
            if key is not None:
                try:
                    cached = self.cache.get(key)
                except Exception:
                    pass
            if cached is None:
                # Tokenization and model execution both precede the reader lease.
                expression = query_terms(query) if self.mode == "hybrid" else None
                vectors = self.encoder(
                    [query],
                    self.model_root,
                    self.assets,
                    heartbeat=lambda: not self._stop.is_set(),
                    stop=self._stop,
                    wall_seconds=QUERY_SECONDS,
                )
            if self._stop.is_set():
                raise SearchError("retrieval_unavailable")
            lease = self.repository.acquire(owner, topic, PROFILE)
            try:
                if cached is not None:
                    if _snapshot(lease) != initial:
                        raise IndexSnapshotChanged("cached snapshot changed")
                    hits = cached
                else:
                    hits = self.repository.search_leased(
                        owner,
                        topic,
                        lease["lease_token"],
                        PROFILE,
                        vectors[0],
                        CANDIDATE_K if self.mode == "hybrid" else k,
                    )
                    if self.mode == "hybrid":
                        lexical = self.repository.lexical_leased(
                            owner, topic, lease["lease_token"], PROFILE, expression, CANDIDATE_K
                        )
                        hits = reciprocal_rank_fusion(hits, lexical, k)
                result = self._deliver(owner, topic, lease, hits)
            finally:
                # Failure here must not return an apparent success. Unknown DB
                # outcomes are not retried; an unreleased reader expires by TTL.
                self.repository.release(owner, topic, lease["lease_token"])
            if cached is None:
                # Snapshot can change now; its old cache key will be unreachable
                # from a new PG preflight and every hit still revalidates in PG.
                key = self._cache_key(owner, topic, query, k, result["snapshot"])
                if key is not None:
                    try:
                        self.cache.put(
                            key,
                            [
                                {"chunk_id": row["chunk_id"], "score": row["score"]}
                                for row in result["evidence"]
                            ],
                        )
                    except Exception:
                        pass
            return result
        except IndexSnapshotChanged:
            raise SearchError("snapshot_changed") from None
        except LexicalIndexNotReady:
            raise SearchError("lexical_index_not_ready") from None
        except LexicalError:
            raise SearchError("lexical_unavailable") from None
        except TopicPurged:
            raise SearchError("topic_purged") from None
        except VectorError:
            raise SearchError("retrieval_unavailable") from None
        except EncodingError:
            raise SearchError("encoding_unavailable") from None
        finally:
            self._slot.release()

    def resolve(self, owner, topic, snapshot, chunk_ids):
        try:
            _context(owner, topic)
            expected = _expected_snapshot(snapshot)
            if not isinstance(chunk_ids, list) or not 1 <= len(chunk_ids) <= 10:
                raise ValueError("invalid chunk IDs")
            for key in chunk_ids:
                _digest(key)
            if len(set(chunk_ids)) != len(chunk_ids):
                raise ValueError("duplicate chunk IDs")
        except ValueError:
            raise SearchError("invalid_request") from None
        try:
            self._ready(owner, topic)
            lease = self.repository.acquire(owner, topic, PROFILE)
            try:
                if any(expected[key] != lease[key] for key in expected):
                    raise IndexSnapshotChanged("index snapshot changed")
                rows = self.repository.resolve_current_snapshot(
                    owner, topic, lease["lease_token"], PROFILE, chunk_ids
                )
                present = {row["chunk_id"] for row in rows}
                result = {
                    "schema_version": 1,
                    "snapshot": _snapshot(lease),
                    "evidence": [_evidence(row) for row in rows],
                    "missing_chunk_ids": [key for key in chunk_ids if key not in present],
                }
            finally:
                self.repository.release(owner, topic, lease["lease_token"])
            return result
        except IndexSnapshotChanged:
            raise SearchError("snapshot_changed") from None
        except TopicPurged:
            raise SearchError("topic_purged") from None
        except VectorError:
            raise SearchError("retrieval_unavailable") from None

    def read_topic_evidence(self, owner, topic):
        try:
            _context(owner, topic)
        except ValueError:
            raise SearchError("invalid_request") from None
        if not self._slot.acquire(blocking=False):
            raise SearchError("search_busy")
        try:
            self._ready(owner, topic, require_lexical=False)
            lease = self.repository.acquire(owner, topic, PROFILE)
            try:
                evidence = self.repository.read_topic_relation_rows(
                    owner, topic, lease["lease_token"], PROFILE
                )
                return {
                    "schema_version": 1,
                    "snapshot": _snapshot(lease),
                    "evidence": [_evidence(row) for row in evidence],
                }
            finally:
                self.repository.release(owner, topic, lease["lease_token"])
        except RelationScopeLimit:
            raise SearchError("relation_scope_limit") from None
        except IndexSnapshotChanged:
            raise SearchError("snapshot_changed") from None
        except TopicPurged:
            raise SearchError("topic_purged") from None
        except VectorError:
            raise SearchError("retrieval_unavailable") from None
        finally:
            self._slot.release()

    def explore_entity(self, owner, topic, entity, direction):
        try:
            _context(owner, topic)
            if direction not in {"outgoing", "incoming"}:
                raise ValueError("invalid relation direction")
            if not isinstance(entity, str):
                raise ValueError("invalid relation entity")
            entity = entity.strip()
            if (
                not 1 <= len(entity) <= 64
                or any(
                    c in "【】｜" or unicodedata.category(c) in {"Cc", "Cf", "Cs", "Zl", "Zp"}
                    for c in entity
                )
            ):
                raise ValueError("invalid relation entity")
        except ValueError:
            raise SearchError("invalid_request") from None
        if not self._slot.acquire(blocking=False):
            raise SearchError("search_busy")
        try:
            self._ready(owner, topic, require_lexical=False)
            lease = self.repository.acquire(owner, topic, PROFILE)
            try:
                candidates = self.repository.read_entity_relation_rows(
                    owner, topic, lease["lease_token"], PROFILE, entity, direction
                )
                edges, paths, truncated = entity_view_edges(candidates, entity, direction)
                public_edges = [
                    {
                        key: row[key]
                        for key in (
                            "subject",
                            "predicate",
                            "object",
                            "chunk_id",
                            "source_id",
                            "version_sha256",
                            "start",
                            "end",
                            "quote",
                        )
                    }
                    for row in edges
                ]
                citations = {}
                for row in edges:
                    citations.setdefault(
                        row["chunk_id"],
                        {
                            "chunk_id": row["chunk_id"],
                            "source_id": row["source_id"],
                            "version_sha256": row["version_sha256"],
                            "chunker": row["evidence_chunker"],
                            "ordinal": row["evidence_ordinal"],
                            "start": row["evidence_start"],
                            "end": row["evidence_end"],
                            "text": row["evidence_text"],
                        },
                    )
                return {
                    "schema_version": 1,
                    "topic_id": topic,
                    "snapshot": _snapshot(lease),
                    "entity": entity,
                    "direction": direction,
                    "edges": public_edges,
                    "paths": paths,
                    "truncated": truncated,
                    "evidence": list(citations.values()),
                }
            finally:
                self.repository.release(owner, topic, lease["lease_token"])
        except RelationIndexNotReady:
            raise SearchError("relation_index_not_ready") from None
        except IndexSnapshotChanged:
            raise SearchError("snapshot_changed") from None
        except TopicPurged:
            raise SearchError("topic_purged") from None
        except VectorError:
            raise SearchError("retrieval_unavailable") from None
        finally:
            self._slot.release()
