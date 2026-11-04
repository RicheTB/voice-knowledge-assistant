"""Offline validation only: a database connection is forbidden in this module."""

from hashlib import sha256
from uuid import UUID, uuid4

import psycopg
import pytest
from pydantic import ValidationError
from vka_core import vector_store as vs

DSN = "host=/private/tmp/not-a-server dbname=offline user=offline"


@pytest.fixture(autouse=True)
def no_database(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("offline vector tests must not connect")

    monkeypatch.setattr(psycopg, "connect", forbidden)


def profile(**updates):
    return dict(
        profile_id="p",
        model_revision="revision-1",
        assets_sha256="a" * 64,
        preprocessing="NFC_LF_v1",
        **updates,
    )


def chunk(**updates):
    result = dict(key="key", ordinal=0, start=0, end=2, text="正文", vector=[1.0] + [0.0] * 1023)
    result.update(updates)
    return result


def document(text="正文", source="source", **updates):
    result = dict(
        source_id=source,
        normalized_text=text,
        version_sha256=sha256(text.encode("utf-8")).hexdigest(),
        chunker_id="chunker-v1",
        chunks=[chunk(end=min(len(text), 8000), text=text[:8000])],
    )
    result.update(updates)
    return result


def test_public_models_and_receipt_inputs():
    p = vs.VectorProfile(**profile())
    d = vs.VectorDocument(**document())
    assert p.dimension == 1024
    assert d.expected_current_sha256 is None
    assert isinstance(d.chunks[0], vs.VectorChunk)
    checked, docs, count, digest = vs._batch(p, [d])
    assert checked == p and docs == [d] and count == 1
    assert len(digest) == 64
    assert issubclass(ValidationError, ValueError)
    assert issubclass(vs.VectorError, RuntimeError)


@pytest.mark.parametrize(
    "field,value",
    [
        ("dimension", 1023),
        ("dimension", True),
        ("dimension", "1024"),
        ("assets_sha256", "A" * 64),
        ("assets_sha256", "a" * 63),
        ("profile_id", ""),
        ("model_revision", "\0secret"),
        ("preprocessing", {}),
        ("preprocessing", " "),
        ("unknown", 1),
    ],
)
def test_profile_rejects_bad_metadata(field, value):
    data = profile()
    data[field] = value
    with pytest.raises(ValueError):
        vs.VectorProfile(**data)


@pytest.mark.parametrize(
    "kind",
    [
        "short",
        "long",
        "zero",
        "scaled",
        "nan",
        "inf",
        "bool",
        "string",
        "huge",
        "tuple",
    ],
)
def test_bad_vectors(kind):
    value = [1.0] + [0.0] * 1023
    if kind == "short":
        value.pop()
    elif kind == "long":
        value.append(0.0)
    elif kind == "zero":
        value[0] = 0
    elif kind == "scaled":
        value[0] = 1.01
    elif kind in ("nan", "inf"):
        value[0] = float(kind)
    elif kind == "bool":
        value[0] = True
    elif kind == "string":
        value[0] = "1"
    elif kind == "huge":
        value[0] = 10**1000
    else:
        value = tuple(value)
    with pytest.raises(ValueError):
        vs.VectorChunk(**chunk(vector=value))
    with pytest.raises(ValueError):
        vs.VectorRepository(DSN).search("o", "s", str(uuid4()), "p", value)


@pytest.mark.parametrize(
    "field,value",
    [
        ("ordinal", -1),
        ("ordinal", True),
        ("start", -1),
        ("start", 1),
        ("end", 0),
        ("end", 3),
        ("text", ""),
        ("text", "x" * 8001),
        ("key", " "),
        ("unknown", "secret"),
    ],
)
def test_chunk_rejects_bad_metadata(field, value):
    data = chunk()
    data[field] = value
    with pytest.raises(ValueError):
        vs.VectorChunk(**data)


@pytest.mark.parametrize("text", [" ", "a\rb", "a\r\nb", "e\u0301", "\0", "\ufeffx"])
def test_document_requires_normalized_body(text):
    with pytest.raises(ValueError):
        vs.VectorDocument(**document(text))


@pytest.mark.parametrize(
    "change",
    [
        "hash",
        "quote",
        "outside",
        "keys",
        "ordinals",
        "empty",
        "unknown",
        "surrogate",
    ],
)
def test_document_rejects_bad_facts(change):
    data = document()
    if change == "hash":
        data["version_sha256"] = "b" * 64
    elif change == "quote":
        data["chunks"] = [chunk(text="错误")]
    elif change == "outside":
        data["chunks"] = [chunk(start=2, end=4)]
    elif change == "keys":
        data["chunks"] = [chunk(), chunk(ordinal=1)]
    elif change == "ordinals":
        data["chunks"] = [chunk(), chunk(key="other")]
    elif change == "empty":
        data["chunks"] = []
    elif change == "unknown":
        data["unknown"] = True
    else:
        data["normalized_text"] = "\ud800"
    with pytest.raises(ValueError):
        vs.VectorDocument(**data)


def test_character_and_chunk_boundaries():
    assert vs.VectorDocument(**document("x" * 250_000))
    with pytest.raises(ValueError):
        vs.VectorDocument(**document("x" * 250_001))
    chunks = [chunk(key=str(i), ordinal=i) for i in range(1000)]
    assert vs._batch(profile(), [document(chunks=chunks)])[2] == 1000
    with pytest.raises(ValueError):
        vs._batch(profile(), [document(chunks=chunks), document(source="other")])
    with pytest.raises(ValueError):
        vs.VectorDocument(**document(chunks=chunks + [chunk(key="last", ordinal=1000)]))


def test_total_utf8_body_limit_is_inclusive():
    sizes = [250_000] * 4 + [48_576]
    documents = [document("x" * size, str(i)) for i, size in enumerate(sizes)]
    assert sum(sizes) == vs.MAX_BODY_BYTES
    assert vs._batch(profile(), documents)[2] == 5
    documents[-1] = document("x" * 48_577, "4")
    with pytest.raises(ValueError, match="byte limit"):
        vs._batch(profile(), documents)
    # A character count must not stand in for a UTF-8 byte budget.
    with pytest.raises(ValueError, match="byte limit"):
        vs._batch(profile(), [document("中" * 180_000, str(i)) for i in range(2)])


@pytest.mark.parametrize("documents", [[], None, {}, [document(), document()]])
def test_empty_or_duplicate_source_batch(documents):
    with pytest.raises(ValueError):
        vs.VectorRepository(DSN).ingest("o", "s", profile(), documents, "retry")


def test_models_are_revalidated_at_repository_boundary():
    p = vs.VectorProfile(**profile()).model_copy(update={"dimension": 3})
    with pytest.raises(ValueError):
        vs.VectorRepository(DSN).ingest("o", "s", p, [document()], "key")
    doc = vs.VectorDocument(**document())
    doc.chunks[0].vector[0] = 0
    with pytest.raises(ValueError):
        vs.VectorRepository(DSN).ingest("o", "s", profile(), [doc], "key")


@pytest.mark.parametrize("value", ["", "A" * 64, "a" * 63, "secret", True, 1, {}])
def test_expected_current_hash_requires_sha256_or_none(value):
    with pytest.raises(ValueError):
        vs.VectorDocument(**document(expected_current_sha256=value))


@pytest.mark.parametrize(
    "current,expected,allowed",
    [
        (None, None, True),
        (None, "a" * 64, False),
        ("a" * 64, "a" * 64, True),
        ("a" * 64, None, False),
        ("a" * 64, "b" * 64, False),
        ("incoming", None, True),
        ("incoming", "a" * 64, True),
    ],
)
def test_expected_version_comparison(current, expected, allowed):
    doc = vs.VectorDocument(**document(expected_current_sha256=expected))
    current = doc.version_sha256 if current == "incoming" else current
    if allowed:
        vs._check_expected(doc, current)
    else:
        with pytest.raises(vs.VectorError):
            vs._check_expected(doc, current)


@pytest.mark.parametrize("case", ["first", "same", "vector-only", "added", "removed", "changed"])
def test_complete_chunk_set_is_immutable(case):
    facts = [
        {"key": "first", "ordinal": 0, "start_offset": 0, "end_offset": 1, "text": "正"},
        {"key": "second", "ordinal": 1, "start_offset": 1, "end_offset": 2, "text": "文"},
    ]
    chunks = [
        chunk(key="first", end=1, text="正"),
        chunk(key="second", ordinal=1, start=1, end=2, text="文"),
    ]
    if case == "first":
        facts = []
    elif case == "same":
        chunks.reverse()
    elif case == "vector-only":
        chunks[0]["vector"] = [-1.0] + [0.0] * 1023
    elif case == "added":
        chunks.append(chunk(key="third", ordinal=2))
    elif case == "removed":
        chunks.pop()
    else:
        chunks[1]["key"] = "replaced"
    doc = vs.VectorDocument(**document(chunks=chunks))
    if case in ("first", "same", "vector-only"):
        vs._check_chunk_set(doc, facts)
    else:
        with pytest.raises(vs.VectorError, match="chunk definition set"):
            vs._check_chunk_set(doc, facts)


def test_payload_fingerprint_covers_vectors_and_metadata():
    first = vs._batch(profile(), [document()])[3]
    assert first == vs._batch(vs.VectorProfile(**profile()), [vs.VectorDocument(**document())])[3]
    assert first != vs._batch(profile(), [document(source="other")])[3]
    data = profile()
    data["model_revision"] = "revision-2"
    assert first != vs._batch(data, [document()])[3]
    assert (
        first != vs._batch(profile(), [document(chunks=[chunk(vector=[-1.0] + [0.0] * 1023)])])[3]
    )
    assert first == vs._batch(profile(), [document(expected_current_sha256=None)])[3]
    assert first != vs._batch(profile(), [document(expected_current_sha256="b" * 64)])[3]


@pytest.mark.parametrize(
    "dsn",
    [
        "",
        " ",
        None,
        "dbname=postgres",
        "host=/tmp dbname=x",
        "host=/tmp user=x",
        "host=, dbname=x user=x",
        "host=/tmp, dbname=x user=x",
    ],
)
def test_dsn_requires_explicit_host_user_database(dsn):
    with pytest.raises(ValueError):
        vs.VectorRepository(dsn)


def test_dsn_parse_error_is_sanitized():
    with pytest.raises(vs.VectorError) as error:
        vs.VectorRepository("secret-invalid-dsn")
    assert "secret" not in str(error.value)
    assert error.value.__suppress_context__


def test_connection_failure_is_bounded_and_sanitized(monkeypatch):
    options = {}

    def failure(*args, **kwargs):
        options.update(kwargs)
        raise psycopg.OperationalError("password=secret host=private")

    monkeypatch.setattr(psycopg, "connect", failure)
    with pytest.raises(vs.VectorError, match="vector database operation failed") as error:
        with vs.VectorRepository(DSN)._transaction():
            pytest.fail("must fail before yielding")
    assert "secret" not in str(error.value)
    assert error.value.__suppress_context__
    assert options["connect_timeout"] == 3
    assert "statement_timeout=5000" in options["options"]
    assert "lock_timeout=2000" in options["options"]


@pytest.mark.parametrize("value", [0, 51, True, 1.0, "5", None])
def test_invalid_search_k_is_offline(value):
    with pytest.raises(ValueError):
        vs.VectorRepository(DSN).search("o", "s", uuid4(), "p", chunk()["vector"], k=value)


@pytest.mark.parametrize("value", [None, [], "not-uuid", "g_" + "a" * 32])
def test_invalid_generation_id_is_offline(value):
    with pytest.raises(ValueError):
        vs.VectorRepository(DSN).search("o", "s", value, "p", chunk()["vector"])


@pytest.mark.parametrize("value", [None, {}, ["bad"], ["a" * 64] * 1001])
def test_invalid_resolve_batch_is_offline(value):
    with pytest.raises(ValueError):
        vs.VectorRepository(DSN).resolve_hits("o", "s", uuid4(), "p", value)


@pytest.mark.parametrize("value", ["", "\0", " ", "中" * 171, "\ud800", None])
def test_invalid_context_identifier_is_offline(value):
    with pytest.raises(ValueError):
        vs.VectorRepository(DSN).delete_source(value, "s", "source")


def test_generation_table_name_is_only_system_uuid():
    generation = UUID("abcdef00-1234-5678-9012-abcdef123456")
    name = "g_abcdef00123456789012abcdef123456"
    assert vs._physical_table(generation) == name
    assert vs._physical_table(generation, name) == name
    for wrong in ("public.secret", "g_" + "0" * 32, name + "; DROP TABLE x"):
        with pytest.raises(vs.VectorError, match="physical table"):
            vs._physical_table(generation, wrong)


def test_source_identity_is_not_content_deduplication():
    content_hash = sha256("正文".encode()).hexdigest()
    assert vs._identity("version-v1", "o", "s", "first", content_hash) != vs._identity(
        "version-v1", "o", "s", "second", content_hash
    )
    assert vs._identity("x", "a/b", "c") != vs._identity("x", "a", "b/c")
