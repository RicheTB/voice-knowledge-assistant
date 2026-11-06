"""Project explicit relation annotations from already revalidated source evidence."""

import re
import unicodedata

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


def _bounded_edges(rows):
    seen = set()
    edges = []
    # Overlapping chunks may contain the same declaration. Pick its first stable citation.
    for row in sorted(rows, key=lambda r: (r["source_id"], r["start"], r["chunk_id"])):
        for edge in _declarations(row):
            position = (edge["source_id"], edge["version_sha256"], edge["start"], edge["end"])
            if position in seen:
                continue
            if len(edges) == MAX_EDGES:
                return edges, True
            seen.add(position)
            edges.append(edge)
    return edges, False


def relation_view(rows):
    edges, truncated = _bounded_edges(rows)
    paths = []
    for i, first in enumerate(edges):
        for j, second in enumerate(edges):
            if first["object"] == second["subject"] and first["subject"] != second["object"]:
                if len(paths) == MAX_PATHS:
                    return edges, paths, True
                paths.append([i, j])
    return edges, paths, truncated
