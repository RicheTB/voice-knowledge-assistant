"""Bounded local candidate retrieval; never generate an answer or infer confidence."""

import math
import re
import threading
import unicodedata
from pathlib import Path
from uuid import UUID

from vka_core.embedding_eval import PROFILE
from vka_core.index_lifecycle import IndexSnapshotChanged
from vka_core.local_encoding import EncodingError, encode_vectors
from vka_core.vector_store import VectorError, _digest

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
    return {key: row[key] for key in _EVIDENCE}


class SearchService:
    """One full search in flight per instance; instances belong to one local API process.

    All operations are synchronous and must be run outside the ASGI event loop.
    Encoding happens before acquiring a reader lease, so it holds no DB lock.
    """

    def __init__(self, repository, model_root: Path, assets: Path, *, encoder=None):
        self.repository = repository
        self.model_root = model_root
        self.assets = assets
        self.encoder = encoder if encoder is not None else encode_vectors
        self._slot = threading.Lock()
        self._stop = threading.Event()

    def close(self):
        self._stop.set()

    def _ready(self, owner, topic):
        if self._stop.is_set():
            raise SearchError("retrieval_unavailable")
        state = self.repository.status(owner, topic)
        if state["active_generation_id"] is None:
            raise SearchError("index_not_ready")
        if state["profile_id"] != PROFILE:
            raise SearchError("profile_mismatch")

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
            self._ready(owner, topic)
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
                hits = self.repository.search_leased(
                    owner, topic, lease["lease_token"], PROFILE, vectors[0], k
                )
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
                    # pgvector float32 cosine may differ from [-1,1] by rounding.
                    if not -1.000001 <= score <= 1.000001:
                        raise VectorError("invalid search score")
                    evidence.append({**_evidence(row), "score": max(-1.0, min(1.0, score))})
                result = {
                    "schema_version": 1,
                    "result_kind": "evidence_candidates",
                    "retrieval_mode": "dense",
                    "snapshot": _snapshot(lease),
                    "evidence": evidence,
                }
            finally:
                # Failure here must not return an apparent success. Unknown DB
                # outcomes are not retried; an unreleased reader expires by TTL.
                self.repository.release(owner, topic, lease["lease_token"])
            return result
        except IndexSnapshotChanged:
            raise SearchError("snapshot_changed") from None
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
        except VectorError:
            raise SearchError("retrieval_unavailable") from None
