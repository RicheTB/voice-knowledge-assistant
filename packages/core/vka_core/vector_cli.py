"""Explicit vector storage commands for local development/evaluation namespaces."""

import argparse
import hashlib
import json
import os
import sys
import time
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, model_validator

from vka_core.config import load_settings
from vka_core.retrieval_eval import Identifier, StrictModel, load_dataset, read_json
from vka_core.vector_store import VectorDocument, VectorProfile, VectorRepository


class EncodedQuery(StrictModel):
    id: Identifier
    vector: Annotated[list[float], Field(min_length=1024, max_length=1024)]


class EncodedCorpus(StrictModel):
    artifact_version: Literal["encoded-eval-corpus-v1"]
    purpose: Literal["development_evaluation"]
    dataset_sha256: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
    profile: VectorProfile
    documents: Annotated[list[VectorDocument], Field(min_length=1, max_length=100)]
    queries: Annotated[list[EncodedQuery], Field(min_length=1, max_length=100)]

    @model_validator(mode="after")
    def unique_ids(self):
        for values in (
            [q.id for q in self.queries],
            [d.source_id for d in self.documents],
            [c.key for d in self.documents for c in d.chunks],
        ):
            if len(values) != len(set(values)):
                raise ValueError("duplicate corpus identifier")
        return self


def encode_corpus(dataset_path: Path, assets_path: Path, model_root: Path) -> EncodedCorpus:
    # Optional heavy dependencies stay inside the explicit model command.
    from vka_core.embedding_eval import (
        ASSETS_SHA256,
        PROFILE,
        REVISION,
        BgeM3Encoder,
        check_budget,
    )
    from vka_core.model_assets import AssetManifest, verify_assets
    from vka_core.vector_store import VectorChunk

    started = time.monotonic()
    dataset = load_dataset(dataset_path)
    if len(dataset.data.evidence) > 100 or len(dataset.data.queries) > 100:
        raise ValueError("evaluation corpus exceeds model budget")
    value, raw = read_json(assets_path)
    if hashlib.sha256(raw).hexdigest() != ASSETS_SHA256:
        raise ValueError("unrecognized model manifest")
    verify_assets(model_root, AssetManifest.model_validate(value))
    check_budget(started)
    encoder = BgeM3Encoder(model_root)
    documents = []
    for doc in dataset.data.documents:
        chunks = []
        evidence = [e for e in dataset.data.evidence if e.document_id == doc.id]
        for ordinal, item in enumerate(evidence):
            check_budget(started)
            vector, _ = encoder.encode(item.quote)
            chunks.append(
                VectorChunk(
                    key=item.id,
                    ordinal=ordinal,
                    start=item.start,
                    end=item.end,
                    text=item.quote,
                    vector=vector,
                )
            )
        documents.append(
            VectorDocument(
                source_id=doc.id,
                normalized_text=doc.text,
                version_sha256=hashlib.sha256(doc.text.encode()).hexdigest(),
                chunker_id="evaluation-evidence-spans-v1",
                chunks=chunks,
            )
        )
    queries = []
    for query in dataset.data.queries:
        check_budget(started)
        vector, _ = encoder.encode(query.text)
        queries.append(EncodedQuery(id=query.id, vector=vector))
    check_budget(started)
    return EncodedCorpus(
        artifact_version="encoded-eval-corpus-v1",
        purpose="development_evaluation",
        dataset_sha256=dataset.sha256,
        profile=VectorProfile(
            profile_id=PROFILE,
            model_revision=REVISION,
            assets_sha256=ASSETS_SHA256,
            dimension=1024,
            preprocessing="NFC_LF_v1_CLS_L2_512_no_truncation",
        ),
        documents=documents,
        queries=queries,
    )


def write_new(path: Path, value) -> None:
    payload = json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    identity = None
    try:
        with path.open("x", encoding="utf-8") as handle:
            st = os.fstat(handle.fileno())
            identity = (st.st_dev, st.st_ino)
            handle.write(payload)
    except BaseException:
        if identity is not None:
            try:
                st = path.lstat()
                if (st.st_dev, st.st_ino) == identity:
                    path.unlink()
            except OSError:
                pass
        raise


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(2, "vector command failed: invalid arguments\n")


def main(argv=None) -> int:
    parser = _Parser(description="Explicit local development/evaluation vector store")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("migrate")
    encode = sub.add_parser("encode-eval")
    for flag in ("dataset", "assets", "model-root"):
        encode.add_argument("--" + flag, required=True, type=Path)
    encode.add_argument("--output", required=True, type=Path)
    ingest = sub.add_parser("ingest")
    ingest.add_argument("--input", required=True, type=Path)
    ingest.add_argument("--key", required=True)
    search = sub.add_parser("search")
    search.add_argument("--vector-file", required=True, type=Path)
    search.add_argument("--k", type=int, default=5)
    resolve = sub.add_parser("resolve")
    resolve.add_argument("--chunk-ids", required=True, nargs="+")
    delete = sub.add_parser("delete-source")
    delete.add_argument("--source-id", required=True)
    for cmd in (ingest, search, resolve, delete):
        cmd.add_argument("--owner-id", required=True)
        cmd.add_argument("--scope-id", required=True)
        cmd.add_argument("--output", required=True, type=Path)
    for cmd in (search, resolve):
        cmd.add_argument("--generation-id", required=True)
        cmd.add_argument("--profile-id", required=True)
    args = parser.parse_args(argv)
    committed = False
    try:
        output = getattr(args, "output", None)
        if output is not None and (output.exists() or output.is_symlink()):
            raise ValueError("output already exists")
        if args.command == "encode-eval":
            result = encode_corpus(args.dataset, args.assets, args.model_root).model_dump()
        else:
            settings = load_settings()
            if settings.database_url is None:
                raise ValueError("explicit database connection required")
            repo = VectorRepository(settings.database_url.get_secret_value())
            if args.command == "migrate":
                repo.migrate()
                committed = True
                print("Vector schema ready; no business active index created.")
                return 0
            if args.command == "ingest":
                value, _ = read_json(args.input)
                corpus = EncodedCorpus.model_validate(value)
                result = repo.ingest(
                    args.owner_id, args.scope_id, corpus.profile, corpus.documents, args.key
                )
                committed = True
            elif args.command == "search":
                vector, _ = read_json(args.vector_file)
                result = repo.search(
                    args.owner_id,
                    args.scope_id,
                    args.generation_id,
                    args.profile_id,
                    vector,
                    args.k,
                )
            elif args.command == "resolve":
                result = repo.resolve_hits(
                    args.owner_id,
                    args.scope_id,
                    args.generation_id,
                    args.profile_id,
                    args.chunk_ids,
                )
            else:
                result = {
                    "deleted": repo.delete_source(args.owner_id, args.scope_id, args.source_id)
                }
                committed = True
        write_new(output, result)
    except Exception:
        if committed:
            print(
                "Vector write committed; receipt unavailable. Retry the same input/key "
                "with a new output path; do not assume rollback.",
                file=sys.stderr,
            )
            return 3
        print("Vector operation failed; check input, configuration and migration.", file=sys.stderr)
        return 2
    print("Vector operation recorded; production model approval unchanged.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
