"""Pinned jieba search tokens for PG FTS; positions are not source offsets."""

import io
import math
import threading
import unicodedata
from hashlib import sha256
from importlib import metadata
from pathlib import Path

DICT_SHA256 = "7197c3211ddd98962b036cdf40324d1ea2bfaa12bd028e68faa70111a88e12a8"
LEXICAL_PROFILE = "jieba0421-search-hmm0-7197c321-simple-hex-v1"
HYBRID_STRATEGY = "dense50-fts50-rrf60-v1:normalization32:local-rerank50-v1"
CANDIDATE_K = 50
RRF_CONSTANT = 60
_TOKENIZER = None
_LOCK = threading.Lock()


class LexicalError(RuntimeError):
    """Static local lexical asset or output failure."""


def _tokenizer():
    global _TOKENIZER
    with _LOCK:
        if _TOKENIZER is None:
            try:
                import jieba

                if metadata.version("jieba") != "0.42.1":
                    raise ValueError("version")
                path = Path(jieba.__file__).parent / "dict.txt"
                with path.open("rb") as stream:
                    data = stream.read(5_071_853)
                if len(data) != 5_071_852 or sha256(data).hexdigest() != DICT_SHA256:
                    raise ValueError("dictionary")
                tokenizer = jieba.Tokenizer()
                # Pinned-version adapter: build only from verified bytes. Do not
                # deserialize or create jieba's global /tmp dictionary cache.
                tokenizer.FREQ, tokenizer.total = tokenizer.gen_pfdict(io.BytesIO(data))
                tokenizer.initialized = True
                _TOKENIZER = tokenizer
            except Exception:
                raise LexicalError("lexical_unavailable") from None
        return _TOKENIZER


def tokens(text):
    if not isinstance(text, str) or len(text) > 8000 or "\0" in text:
        raise LexicalError("lexical_unavailable")
    try:
        text.encode("utf-8")
        normalized = unicodedata.normalize(
            "NFC", text.replace("\r\n", "\n").replace("\r", "\n")
        ).casefold()
        return [
            term
            for term in _tokenizer().cut_for_search(normalized, HMM=False)
            if any(char.isalnum() for char in term)
        ]
    except Exception:
        raise LexicalError("lexical_unavailable") from None


def _term(value):
    raw = value.encode("utf-8")
    # Simple FTS sees exactly one safe ASCII lexeme for each jieba term.
    # Long individual terms use a separate digest prefix (no silent truncation).
    return "x" + raw.hex() if len(raw) <= 120 else "h" + sha256(raw).hexdigest()


def document_terms(text):
    value = " ".join(map(_term, tokens(text)))
    if len(value) > 512 * 1024:
        raise LexicalError("lexical_unavailable")
    return value


def query_terms(text):
    if not isinstance(text, str) or not 1 <= len(text) <= 256:
        raise LexicalError("lexical_unavailable")
    return " | ".join(dict.fromkeys(map(_term, tokens(text))))


def reciprocal_rank_fusion(dense, lexical, k):
    """Ranks only: cosine and ts_rank scales must never be added together."""
    if type(k) is not int or not 1 <= k <= 10:
        raise ValueError("invalid k")
    return fusion_candidates(dense, lexical)[:k]


def fusion_candidates(dense, lexical):
    """Bound the local second pass independently of the public result limit."""
    scores = {}
    for hits in (dense, lexical):
        if not isinstance(hits, list) or len(hits) > CANDIDATE_K:
            raise ValueError("invalid candidate list")
        seen = set()
        for rank, hit in enumerate(hits, 1):
            chunk_id = hit["chunk_id"]
            if (
                not isinstance(chunk_id, str)
                or len(chunk_id) != 64
                or any(c not in "0123456789abcdef" for c in chunk_id)
                or chunk_id in seen
            ):
                raise ValueError("invalid candidate ID")
            score = hit["score"]
            if type(score) not in (int, float) or not math.isfinite(score):
                raise ValueError("invalid candidate score")
            seen.add(chunk_id)
            scores[chunk_id] = scores.get(chunk_id, 0.0) + 1 / (RRF_CONSTANT + rank)
    ordered = sorted(scores, key=lambda key: (-scores[key], key))[:CANDIDATE_K]
    return [{"chunk_id": key, "score": scores[key]} for key in ordered]
