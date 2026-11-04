"""Bounded, offline UTF-8 text import; offsets refer to normalized Unicode text."""

import argparse
import hashlib
import json
import os
import stat
import sys
import unicodedata
from pathlib import Path

MAX_BYTES = 1024 * 1024
MAX_CHARS = 250_000
MAX_CHUNKS = 2048
CHUNKER_VERSION = "unicode-window-v1"


def _identity(kind: str, *parts: object) -> str:
    # Structured framing prevents ambiguity between source names and other fields.
    payload = json.dumps([kind, *parts], ensure_ascii=True, separators=(",", ":"))
    return f"{kind}_{hashlib.sha256(payload.encode('ascii')).hexdigest()}"


def _read_regular(path: Path) -> bytes:
    if not stat.S_ISREG(path.lstat().st_mode):
        raise ValueError("input must be a regular file")
    # O_NONBLOCK also protects against a regular-file -> FIFO replacement race.
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    try:
        metadata = os.fstat(fd)
        if not stat.S_ISREG(metadata.st_mode):
            raise ValueError("input must be a regular file")
        if metadata.st_size > MAX_BYTES:
            raise ValueError("input exceeds byte limit")
        with os.fdopen(fd, "rb") as stream:
            fd = -1
            raw = stream.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise ValueError("input exceeds byte limit")
        return raw
    finally:
        if fd != -1:
            os.close(fd)


def import_text(path: Path, source_id: str, chunk_size=500, overlap=50) -> dict:
    """Import a regular file without executing text or contacting any service.

    Both decoded and normalized text are bounded by MAX_CHARS. Windows advance
    by size-overlap, stop at the document end, and use half-open Python spans.
    IDs are SHA-256 over versioned, structurally framed identity fields.
    """
    if not isinstance(source_id, str) or not source_id.strip() or "\0" in source_id:
        raise ValueError("source_id must be a nonblank string without NUL")
    if (
        type(chunk_size) is not int
        or type(overlap) is not int
        or chunk_size <= 0
        or overlap < 0
        or overlap >= chunk_size
    ):
        raise ValueError("invalid chunk configuration")
    raw = _read_regular(Path(path))
    decoded = raw.decode("utf-8-sig", errors="strict")
    if len(decoded) > MAX_CHARS:
        raise ValueError("input exceeds character limit")
    normalized = unicodedata.normalize("NFC", decoded.replace("\r\n", "\n").replace("\r", "\n"))
    if len(normalized) > MAX_CHARS:
        raise ValueError("normalized input exceeds character limit")
    if "\0" in normalized or not normalized.strip():
        raise ValueError("input contains NUL or is blank")
    step = chunk_size - overlap
    count = 1 + max(0, (len(normalized) - chunk_size + step - 1) // step)
    if count > MAX_CHUNKS:
        raise ValueError("input exceeds chunk limit")
    raw_hash = hashlib.sha256(raw).hexdigest()
    document_id = _identity("document-v1", source_id, raw_hash)
    chunker = {"version": CHUNKER_VERSION, "size": chunk_size, "overlap": overlap}
    chunks = []
    for ordinal in range(count):
        start = ordinal * step
        end = min(start + chunk_size, len(normalized))
        chunks.append(
            {
                "id": _identity("chunk-v1", document_id, chunker, ordinal),
                "ordinal": ordinal,
                "start": start,
                "end": end,
                "text": normalized[start:end],
            }
        )
    return {
        "source_id": source_id,
        "raw_sha256": raw_hash,
        "normalized_sha256": hashlib.sha256(normalized.encode("utf-8")).hexdigest(),
        "document_id": document_id,
        "normalized_text": normalized,
        "chunker": chunker,
        "chunks": chunks,
    }


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        # argparse normally echoes arbitrary argument values on failure.
        self.exit(2, "text import failed: invalid arguments\n")


def main(argv=None) -> int:
    parser = _Parser(description="Import bounded UTF-8 text into an offline JSON document")
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--source-id", required=True)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args(argv)
    created_identity = None
    try:
        result = import_text(args.input, args.source_id)
        # Complete serialization before creating any output file.
        serialized = json.dumps(result, ensure_ascii=True, indent=2) + "\n"
        with args.output.open("x", encoding="utf-8", newline="\n") as stream:
            info = os.fstat(stream.fileno())
            created_identity = (info.st_dev, info.st_ino)
            stream.write(serialized)
    except (OSError, ValueError, TypeError):
        if created_identity is not None:
            try:
                info = args.output.lstat()
                if (info.st_dev, info.st_ino) == created_identity:
                    args.output.unlink()
            except OSError:
                pass
        print("text import failed", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
