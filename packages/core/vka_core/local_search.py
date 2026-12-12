"""Bounded local candidate retrieval; never generate an answer or infer confidence."""

import math
import re
import threading
import unicodedata
from pathlib import Path
from uuid import UUID

from vka_core.embedding_eval import PROFILE
from vka_core.evidence_relations import entity_view_edges, extract_declarations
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
    fusion_candidates,
    query_terms,
)
from vka_core.local_encoding import EncodingError, encode_vectors
from vka_core.rerank import rerank
from vka_core.vector_store import TopicPurged, VectorError, _digest

QUERY_SECONDS = 30
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}\Z")
_UUID = re.compile(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}\Z")
_SNAPSHOT = ("generation_id", "profile_id", "index_revision", "data_revision")
_ENTITY_LEFT_BOUNDARIES = (
    "关于",
    "针对",
    "到",
    "以及",
    "和",
    "与",
    "跟",
    "及",
    "请问",
    "查找",
    "搜索",
    "介绍",
    "解释",
    "说明",
    "讨论",
    "提到",
    "提及",
    "查询",
    "讲讲",
    "谈谈",
)
_ENTITY_RIGHT_BOUNDARIES = (
    "有什么关系",
    "有哪些关系",
    "有什么",
    "有哪些",
    "如何",
    "怎么",
    "怎样",
    "是否",
    "属于",
    "连接",
    "关联",
    "关系",
    "和",
    "与",
    "跟",
    "及",
    "的",
    "在",
    "从",
    "到",
    "对",
    "是",
    "有",
    "无",
    "吗",
    "呢",
    "吧",
)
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


def _entity_mention_position(query, entity):
    """Locate a complete entity mention using Chinese query particles as boundaries."""
    entity = unicodedata.normalize("NFC", entity)
    start = 0
    while (position := query.find(entity, start)) >= 0:
        end = position + len(entity)
        left = query[:position]
        right = query[end:]
        left_char = left[-1:] if left else ""
        right_char = right[:1]
        left_ok = (
            not left_char
            or not (left_char.isalnum() or left_char == "_")
            or any(left.endswith(boundary) for boundary in _ENTITY_LEFT_BOUNDARIES)
        )
        right_ok = (
            not right_char
            or not (right_char.isalnum() or right_char == "_")
            or any(right.startswith(boundary) for boundary in _ENTITY_RIGHT_BOUNDARIES)
        )
        if left_ok and right_ok:
            return position
        start = position + 1
    return None


def _entity_mentioned(query, entity):
    return _entity_mention_position(query, entity) is not None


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
        self._relation_slot = threading.Lock()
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

    def _current_rows(self, owner, topic, lease, hits):
        ids = [hit["chunk_id"] for hit in hits]
        rows = self.repository.resolve_current_snapshot(
            owner, topic, lease["lease_token"], PROFILE, ids
        )
        if [row["chunk_id"] for row in rows] != ids:
            raise IndexSnapshotChanged("evidence changed")
        return rows

    def _deliver(self, owner, topic, lease, hits):
        rows = self._current_rows(owner, topic, lease, hits)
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
                        fused = fusion_candidates(hits, lexical)
                        if len(fused) > 1:
                            rows = self._current_rows(owner, topic, lease, fused)
                            fused = rerank(query, fused, hits, rows, _entity_mentioned)
                        hits = fused[:k]
                # Revalidate after CPU work, including when a candidate was removed.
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

    @staticmethod
    def _relation_chunk(row):
        """Validate a current graph fact against the complete chunk it cites."""
        try:
            fact_start, fact_end = row["start"], row["end"]
            chunk_start, chunk_end = row["evidence_start"], row["evidence_end"]
            quote, text = row["quote"], row["evidence_text"]
            chunk_id, source_id = row["chunk_id"], row["source_id"]
            version, chunker = row["version_sha256"], row["evidence_chunker"]
            ordinal = row["evidence_ordinal"]
            subject, predicate, target = row["subject"], row["predicate"], row["object"]
            if (
                any(
                    type(value) is not int
                    for value in (fact_start, fact_end, chunk_start, chunk_end, ordinal)
                )
                or not 0 <= chunk_start <= fact_start < fact_end <= chunk_end
                or fact_end - fact_start != len(quote)
                or chunk_end - chunk_start != len(text)
                or text[fact_start - chunk_start : fact_end - chunk_start] != quote
                or any(
                    type(value) is not str or not value
                    for value in (quote, text, source_id, chunker)
                )
                or any(
                    type(value) is not str or not value for value in (subject, predicate, target)
                )
            ):
                raise ValueError
            _digest(chunk_id)
            _digest(version)
            if ordinal < 0:
                raise ValueError
        except (KeyError, TypeError, ValueError, UnicodeError):
            raise VectorError("invalid_relation_evidence") from None
        return {
            "chunk_id": chunk_id,
            "source_id": source_id,
            "version_sha256": version,
            "chunker": chunker,
            "ordinal": ordinal,
            "start": chunk_start,
            "end": chunk_end,
            "text": text,
        }

    def _answer_relation_evidence(self, owner, topic, query, result):
        """Read only explicit graph paths anchored by a named entity in base evidence."""
        if self._stop.is_set() or not result["evidence"] or result["snapshot"] is None:
            return [], False
        anchors = []
        for rank, item in enumerate(result["evidence"]):
            for edge in extract_declarations([item]):
                for entity in (edge["subject"], edge["object"]):
                    position = _entity_mention_position(query, entity)
                    if position is not None:
                        anchors.append((position, -len(entity), rank, entity))
        if not anchors:
            return [], False
        anchor = min(anchors)[3]
        if not self._relation_slot.acquire(blocking=False):
            raise SearchError("search_busy")
        lease = None
        try:
            if self._stop.is_set():
                raise SearchError("retrieval_unavailable")
            lease = self.repository.acquire(owner, topic, PROFILE)
            snapshot = result["snapshot"]
            if any(
                lease.get(key) != snapshot.get(key)
                for key in ("generation_id", "profile_id", "index_revision", "data_revision")
            ):
                raise IndexSnapshotChanged("answer relation snapshot changed")
            groups_by_direction = []
            truncated = False
            for direction in ("outgoing", "incoming"):
                rows = self.repository.read_entity_relation_rows(
                    owner, topic, lease["lease_token"], PROFILE, anchor, direction
                )
                edges, paths, was_truncated = entity_view_edges(rows, anchor, direction)
                truncated |= was_truncated
                direct = [
                    (index,)
                    for index, edge in enumerate(edges)
                    if _entity_mentioned(query, edge["subject"])
                    and _entity_mentioned(query, edge["object"])
                ]
                paths_selected = []
                for first, second in paths:
                    if _entity_mentioned(query, edges[first]["subject"]) and _entity_mentioned(
                        query, edges[second]["object"]
                    ):
                        paths_selected.append((first, second))
                # Keep paths atomic. search_for_answer budgets each group before
                # appending ordinary evidence or lower-priority direct edges.
                groups_by_direction.append((edges, paths_selected, direct))

            groups = [
                (edges, group)
                for edges, paths_selected, _direct in groups_by_direction
                for group in paths_selected
            ]
            groups.extend(
                (edges, group)
                for edges, _paths_selected, direct in groups_by_direction
                for group in direct
            )
            evidence_by_index = {}
            output = []
            for edges, group in groups:
                items = []
                for index in group:
                    key = (id(edges), index)
                    if key not in evidence_by_index:
                        evidence_by_index[key] = self._relation_chunk(edges[index])
                    items.append(evidence_by_index[key])
                output.append(items)
            return output, truncated
        except RelationIndexNotReady:
            return [], False
        except IndexSnapshotChanged:
            raise SearchError("snapshot_changed") from None
        except TopicPurged:
            raise SearchError("topic_purged") from None
        except VectorError:
            raise SearchError("retrieval_unavailable") from None
        finally:
            try:
                if lease is not None:
                    self.repository.release(owner, topic, lease["lease_token"])
            except VectorError:
                raise SearchError("retrieval_unavailable") from None
            finally:
                self._relation_slot.release()

    def search_for_answer(self, owner, topic, query, k=5):
        """Search normally, then add only current, explicitly requested graph paths."""
        try:
            query = normalize_query(query)
        except ValueError:
            raise SearchError("invalid_request") from None
        result = self.search(owner, topic, query, k)
        relation_groups, truncated = self._answer_relation_evidence(owner, topic, query, result)
        if not relation_groups and not truncated:
            return result
        original = result["evidence"]
        original_by_id = {item["chunk_id"]: item for item in original}
        relation_ids = set()
        prioritized = []
        for group in relation_groups:
            group_ids = {item["chunk_id"] for item in group} - relation_ids
            if len(relation_ids) + len(group_ids) > 5:
                truncated = True
                continue
            relation_ids.update(group_ids)
            added = set()
            for item in group:
                chunk_id = item["chunk_id"]
                if chunk_id in group_ids and chunk_id not in added:
                    added.add(chunk_id)
                    prioritized.append(original_by_id.get(chunk_id, item))
        # Complete two-hop groups claim prompt slots before direct facts; any
        # group that does not fit is omitted whole and reported as limited.
        merged = prioritized + [item for item in original if item["chunk_id"] not in relation_ids]
        return {
            **result,
            "evidence": merged,
            "_relation_context_limited": truncated,
        }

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
            if not 1 <= len(entity) <= 64 or any(
                c in "【】｜" or unicodedata.category(c) in {"Cc", "Cf", "Cs", "Zl", "Zp"}
                for c in entity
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
