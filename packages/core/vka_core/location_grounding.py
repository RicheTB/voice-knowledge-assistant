"""Require textual support for a bounded class of explicit Chinese location claims."""

import re
from collections import defaultdict

_LOCATION = re.compile(r"位于|坐落[于在]|地处")
_ENDINGS = frozenset("。！？!?")
_PAIRS = {
    "“": "”",
    "‘": "’",
    "「": "」",
    "『": "』",
    "（": "）",
    "(": ")",
    "【": "】",
    "[": "]",
    "《": "》",
    "〈": "〉",
    '"': '"',
    "'": "'",
}
_CLOSE = frozenset(_PAIRS.values())


def _sentences(text):
    """Yield spans and whether they end at unquoted sentence punctuation."""
    start = 0
    stack = []
    for i, char in enumerate(text):
        if stack and char == stack[-1]:
            stack.pop()
        elif char in _PAIRS:
            stack.append(_PAIRS[char])
        elif char in _CLOSE:
            break  # Attribution after an unmatched delimiter is ambiguous.
        elif char in _ENDINGS and not stack:
            yield start, i + 1, True
            start = i + 1
    if start < len(text):
        yield start, len(text), False


def _source_prefixes(evidence):
    """Join only the supplied contiguous prefix of each exact source version.

    A gap can hide an opening quote. Do not treat the first character after it
    as the start of an independent statement.
    """
    groups = defaultdict(list)
    for row in evidence:
        groups[row["source_id"], row["version_sha256"]].append(row)
    for key, rows in groups.items():
        prefix = ""
        for row in sorted(rows, key=lambda r: r["start"]):
            start, text = row["start"], row["text"]
            if start > len(prefix):
                break
            overlap = min(len(prefix) - start, len(text))
            if prefix[start : start + overlap] != text[:overlap]:
                prefix = ""
                break
            prefix += text[overlap:]
        yield key, prefix


def _cited_sentences(evidence, citations):
    intervals = defaultdict(list)
    for citation in citations:
        intervals[citation["source_id"], citation["version_sha256"]].append(
            (citation["start"], citation["end"])
        )
    supported = set()
    for key, text in _source_prefixes(evidence):
        if key not in intervals:
            continue
        for start, end, complete in _sentences(text):
            raw = text[start:end]
            if not complete or not _LOCATION.search(raw):
                continue
            sentence = raw.strip().removesuffix("。").rstrip()
            start += len(raw) - len(raw.lstrip())
            if any(
                left <= start and start + len(sentence) <= right for left, right in intervals[key]
            ):
                supported.add(sentence)
    return supported


def location_claims_supported(answer, evidence, citations):
    if not _LOCATION.search(answer):
        return True
    supported = _cited_sentences(evidence, citations)
    for start, end, _ in _sentences(answer):
        sentence = answer[start:end].strip().removesuffix("。").rstrip()
        if _LOCATION.search(sentence) and sentence not in supported:
            return False
    return True
