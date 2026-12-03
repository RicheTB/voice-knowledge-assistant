"""Project explicit relation annotations from already revalidated source evidence."""

import re
import unicodedata
from heapq import heappop, heappush
from itertools import islice

MAX_EDGES = 16
MAX_PATHS = 12
_FIELD = r"[^【】｜\r\n]"
_DECLARATION = re.compile(rf"【关系：({_FIELD}{{1,64}})｜({_FIELD}{{1,32}})｜({_FIELD}{{1,64}})】")


def _declarations(row):
    for match in _DECLARATION.finditer(row["text"]):
        if any(unicodedata.category(c) in {"Cc", "Cf", "Cs", "Zl", "Zp"} for c in match[0]):
            continue
        subject, predicate, target = (field.strip() for field in match.groups())
        if not all((subject, predicate, target)) or subject == target:
            continue
        yield {
            "subject": subject,
            "predicate": predicate,
            "object": target,
            "chunk_id": row["chunk_id"],
            "source_id": row["source_id"],
            "version_sha256": row["version_sha256"],
            "start": row["start"] + match.start(),
            "end": row["start"] + match.end(),
            "quote": match[0],
        }


def _unique_declarations(rows):
    seen = set()
    # Overlapping chunks may contain the same declaration. Pick its first stable citation.
    for row in sorted(rows, key=lambda r: (r["source_id"], r["start"], r["chunk_id"])):
        for edge in _declarations(row):
            position = (edge["source_id"], edge["version_sha256"], edge["start"], edge["end"])
            if position in seen:
                continue
            seen.add(position)
            yield edge


def extract_declarations(rows):
    """Return stable, overlap-deduplicated facts ready for generation persistence."""
    return list(_unique_declarations(rows))


def iter_ordered_declarations(rows, *, max_pending=100_000):
    """Stream facts from rows ordered by source, chunk offset, and chunk id.

    Overlap duplicates can only reappear in a later chunk whose start is before
    the declaration's end. Keep those keys in a bounded rolling window instead
    of retaining every fact from the generation.
    """
    if type(max_pending) is not int or not 1 <= max_pending <= 1_000_000:
        raise ValueError("relation_overlap_limit")
    current_source = None
    previous_order = None
    seen = set()
    expiry = []

    for row in rows:
        try:
            source_id = row["source_id"]
            start = row["start"]
            chunk_id = row["chunk_id"]
            version_sha256 = row["version_sha256"]
            if (
                type(source_id) is not str
                or type(start) is not int
                or start < 0
                or type(chunk_id) is not str
                or type(version_sha256) is not str
                or type(row["text"]) is not str
            ):
                raise ValueError
            order = (source_id, start, chunk_id)
            source_id.encode("utf-8")
            chunk_id.encode("utf-8")
        except (KeyError, TypeError, UnicodeError, ValueError):
            raise ValueError("relation_rows_invalid") from None

        if current_source != source_id:
            current_source = source_id
            seen.clear()
            expiry.clear()
        if previous_order is not None and order < previous_order:
            raise ValueError("relation_rows_not_ordered")
        previous_order = order

        while expiry and expiry[0][0] <= start:
            _end, key = heappop(expiry)
            seen.discard(key)

        for fact in _declarations(row):
            key = (
                source_id,
                fact["version_sha256"],
                fact["start"],
                fact["end"],
            )
            if key in seen:
                continue
            if len(seen) >= max_pending:
                raise ValueError("relation_overlap_limit")
            seen.add(key)
            heappush(expiry, (fact["end"], key))
            yield fact


def relation_view(rows):
    bounded = list(islice(_unique_declarations(rows), MAX_EDGES + 1))
    edges, truncated = bounded[:MAX_EDGES], len(bounded) > MAX_EDGES
    paths = []
    for i, first in enumerate(edges):
        for j, second in enumerate(edges):
            if first["object"] == second["subject"] and first["subject"] != second["object"]:
                if len(paths) == MAX_PATHS:
                    return edges, paths, True
                paths.append([i, j])
    return edges, paths, truncated


def entity_view(rows, entity, direction):
    """Traverse declared edges from an exact entity. Give direct edges first claim on the limit."""
    return entity_view_edges(_unique_declarations(rows), entity, direction)


def entity_view_edges(rows, entity, direction):
    """Project already parsed, overlap-deduplicated edges from bounded indexed candidates."""
    if direction not in {"outgoing", "incoming"}:
        raise ValueError("invalid relation direction")
    outward = direction == "outgoing"
    near, far = ("subject", "object") if outward else ("object", "subject")
    candidates = list(rows)
    edges = [edge for edge in candidates if edge[near] == entity][: MAX_EDGES + 1]
    if len(edges) > MAX_EDGES:
        return edges[:MAX_EDGES], [], True
    if not edges:
        return [], [], False

    # Index only the first hop. Unrelated topic declarations never consume an output slot.
    neighbors = {}
    for index, edge in enumerate(edges):
        neighbors.setdefault(edge[far], []).append(index)
    paths = []
    for extension in candidates:
        if extension[near] == entity:
            continue
        parents = neighbors.get(extension[near])
        if not parents or extension[far] == entity:
            continue
        if len(edges) == MAX_EDGES or len(paths) == MAX_PATHS:
            return edges, paths, True
        extension_index = len(edges)
        edges.append(extension)
        for parent in parents:
            if len(paths) == MAX_PATHS:
                return edges, paths, True
            paths.append([parent, extension_index] if outward else [extension_index, parent])
    return edges, paths, False
