import pytest
from vka_core.evidence_relations import (
    MAX_EDGES,
    MAX_PATHS,
    entity_view_edges,
    extract_declarations,
    iter_ordered_declarations,
)


def fact(subject, object_, start):
    return {
        "subject": subject,
        "predicate": "到达",
        "object": object_,
        "chunk_id": f"{start:064x}",
        "source_id": "source",
        "version_sha256": "a" * 64,
        "start": start,
        "end": start + 10,
        "quote": "【关系：合成占位】",
    }


def test_extract_persists_only_complete_valid_overlap_deduplicated_declarations():
    declaration = "【关系：甲｜位于｜乙】"
    rows = [
        {
            "chunk_id": "b" * 64,
            "source_id": "source",
            "version_sha256": "a" * 64,
            "start": 1,
            "text": declaration,
        },
        {
            "chunk_id": "a" * 64,
            "source_id": "source",
            "version_sha256": "a" * 64,
            "start": 0,
            "text": "x" + declaration,
        },
        {
            "chunk_id": "c" * 64,
            "source_id": "source",
            "version_sha256": "a" * 64,
            "start": 0,
            "text": "关系：甲｜位于｜乙】【关系：甲｜位于｜甲】【关系：甲\u200b｜位于｜乙",
        },
    ]
    edges = extract_declarations(rows)
    assert len(edges) == 1
    assert edges[0]["chunk_id"] == "a" * 64
    assert edges[0]["subject"] == "甲" and edges[0]["predicate"] == "位于"
    assert edges[0]["object"] == "乙" and edges[0]["quote"] == declaration
    assert (edges[0]["start"], edges[0]["end"]) == (1, 1 + len(declaration))


def test_streaming_extractor_matches_sorted_reference_and_drops_expired_overlap_keys():
    first = "【关系：甲｜位于｜乙】"
    later = "【关系：乙｜连接｜丙】"
    rows = [
        {
            "chunk_id": "z" * 64,
            "source_id": "source-a",
            "version_sha256": "a" * 64,
            "start": 0,
            "text": "x" + first,
        },
        {
            "chunk_id": "a" * 64,
            "source_id": "source-a",
            "version_sha256": "a" * 64,
            "start": 1,
            "text": first,
        },
        {
            "chunk_id": "b" * 64,
            "source_id": "source-a",
            "version_sha256": "a" * 64,
            "start": 200,
            "text": later,
        },
        {
            "chunk_id": "c" * 64,
            "source_id": "source-b",
            "version_sha256": "b" * 64,
            "start": 0,
            "text": first,
        },
    ]

    assert list(iter_ordered_declarations(iter(rows))) == extract_declarations(rows)


def test_streaming_extractor_rejects_unordered_rows_and_excess_overlap_state():
    def row(start, text, chunk="a", source="source"):
        return {
            "chunk_id": chunk * 64,
            "source_id": source,
            "version_sha256": "a" * 64,
            "start": start,
            "text": text,
        }

    with pytest.raises(ValueError, match="relation_rows_not_ordered"):
        list(iter_ordered_declarations([row(10, ""), row(9, "")]))
    with pytest.raises(ValueError, match="relation_rows_not_ordered"):
        list(iter_ordered_declarations([row(0, "", source="b"), row(0, "", source="a")]))

    text = "【关系：甲｜位于｜乙】 【关系：乙｜位于｜丙】"
    with pytest.raises(ValueError, match="relation_overlap_limit"):
        list(iter_ordered_declarations([row(0, text)], max_pending=1))


def test_indexed_candidates_project_outgoing_incoming_and_empty_results():
    rows = [fact("甲", "乙", 0), fact("乙", "丙", 20), fact("外部", "无关", 40)]
    outgoing = entity_view_edges([rows[0], rows[1]], "甲", "outgoing")
    incoming = entity_view_edges([rows[1], rows[0]], "丙", "incoming")
    assert [(edge["subject"], edge["object"]) for edge in outgoing[0]] == [
        ("甲", "乙"),
        ("乙", "丙"),
    ]
    assert outgoing[1] == [[0, 1]] and incoming[1] == [[1, 0]]
    assert not outgoing[2] and not incoming[2]
    assert entity_view_edges([], "缺失", "outgoing") == ([], [], False)


def test_indexed_projection_keeps_output_limits_and_directional_order():
    direct = [fact("起点", f"N{i}", i * 20) for i in range(MAX_EDGES + 1)]
    edges, paths, truncated = entity_view_edges(direct, "起点", "outgoing")
    assert len(edges) == MAX_EDGES and not paths and truncated

    rows = [fact("起点", "N0", 0)] + [fact("N0", f"M{i}", 20 + i * 20) for i in range(15)]
    edges, paths, truncated = entity_view_edges(rows, "起点", "outgoing")
    assert len(edges) == 13 and len(paths) == MAX_PATHS and truncated

    incoming = [fact("近端", "目标", 0), fact("远端", "近端", 20)]
    edges, paths, truncated = entity_view_edges(incoming, "目标", "incoming")
    assert [(edge["subject"], edge["object"]) for edge in edges] == [
        ("近端", "目标"),
        ("远端", "近端"),
    ]
    assert not truncated
    assert paths == [[1, 0]]
