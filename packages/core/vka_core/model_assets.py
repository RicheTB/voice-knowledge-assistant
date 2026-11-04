"""Bounded verification of explicitly supplied local model assets; no downloads."""

import hashlib
import os
import re
import stat
from contextlib import ExitStack
from pathlib import Path
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from vka_core.retrieval_eval import read_json

MAX_ASSET_BYTES = 3 * 1024**3
HASH_CHUNK_BYTES = 1024**2


class _StrictModel(BaseModel):
    model_config = ConfigDict(
        strict=True, extra="forbid", hide_input_in_errors=True, revalidate_instances="always"
    )


class AssetFile(_StrictModel):
    path: str
    size: Annotated[int, Field(ge=1, le=MAX_ASSET_BYTES)]
    sha256: Annotated[str, Field(pattern=r"^[a-fA-F0-9]{64}$")]

    @field_validator("path")
    @classmethod
    def relative_posix_path(cls, value: str) -> str:
        parts = value.split("/")
        if any(
            part in ("", ".", "..") or re.fullmatch(r"[A-Za-z0-9_.-]+", part) is None
            for part in parts
        ):
            raise ValueError("invalid asset path")
        return value


class AssetManifest(_StrictModel):
    repo_id: Annotated[str, Field(min_length=1, max_length=128)]
    revision: Annotated[str, Field(pattern=r"^[a-f0-9]{40}$")]
    files: Annotated[list[AssetFile], Field(min_length=1, max_length=16)]

    @field_validator("repo_id")
    @classmethod
    def nonblank_repo_id(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("invalid asset repository")
        return value

    @model_validator(mode="after")
    def bounded_unique_files(self):
        if len({item.path for item in self.files}) != len(self.files):
            raise ValueError("duplicate asset path")
        if sum(item.size for item in self.files) > MAX_ASSET_BYTES:
            raise ValueError("asset total exceeds limit")
        return self


def load_manifest(path: Path) -> AssetManifest:
    """Read bounded JSON with duplicate-key checks and sanitized errors."""
    try:
        value, _ = read_json(path)
        return AssetManifest.model_validate(value)
    except (OSError, ValueError):
        raise ValueError("invalid asset manifest") from None


def _open_directory(stack: ExitStack, name: str, parent: int | None = None) -> int:
    before = os.stat(name, dir_fd=parent, follow_symlinks=False)
    if not stat.S_ISDIR(before.st_mode):
        raise ValueError("asset directory must be a real directory")
    descriptor = os.open(
        name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent
    )
    stack.callback(os.close, descriptor)
    after = os.fstat(descriptor)
    if not stat.S_ISDIR(after.st_mode) or (before.st_dev, before.st_ino) != (
        after.st_dev,
        after.st_ino,
    ):
        raise ValueError("asset directory changed during verification")
    return descriptor


def _verify_file(parent: int, item: AssetFile, remaining: int) -> int:
    name = item.path.split("/")[-1]
    before = os.stat(name, dir_fd=parent, follow_symlinks=False)
    if not stat.S_ISREG(before.st_mode):
        raise ValueError("asset must be a regular file")
    descriptor = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
    try:
        opened = os.fstat(descriptor)
        if not stat.S_ISREG(opened.st_mode) or (before.st_dev, before.st_ino) != (
            opened.st_dev,
            opened.st_ino,
        ):
            raise ValueError("asset must be an unchanged regular file")
        if opened.st_size != item.size or item.size > remaining:
            raise ValueError("asset size mismatch or limit exceeded")
        digest = hashlib.sha256()
        count = 0
        while count < item.size:
            chunk = os.read(descriptor, min(HASH_CHUNK_BYTES, item.size - count, remaining))
            if not chunk:
                raise ValueError("asset size mismatch")
            count += len(chunk)
            remaining -= len(chunk)
            digest.update(chunk)
        finished = os.fstat(descriptor)
        if (finished.st_size, finished.st_mtime_ns, finished.st_ctime_ns) != (
            opened.st_size,
            opened.st_mtime_ns,
            opened.st_ctime_ns,
        ):
            raise ValueError("asset changed during verification")
        if digest.hexdigest() != item.sha256.lower():
            raise ValueError("asset checksum mismatch")
        return count
    finally:
        os.close(descriptor)


def verify_assets(root: Path, manifest: AssetManifest) -> dict:
    """Verify all listed files via pinned directory descriptors and bounded reads.

    Root and its ancestors must be real directories: symlink aliases are rejected.
    This checks local bytes at verification time, not subsequent model loading.
    """
    try:
        manifest = AssetManifest.model_validate(manifest)
        root = root.absolute()  # Do not resolve away symlinks before checking them.
        if ".." in root.parts:
            raise ValueError("invalid asset root")
        with ExitStack() as stack:
            root_fd = _open_directory(stack, root.anchor)
            for part in root.parts[1:]:
                root_fd = _open_directory(stack, part, root_fd)
            total = 0
            for item in manifest.files:
                with ExitStack() as parents:
                    parent = root_fd
                    for part in item.path.split("/")[:-1]:
                        parent = _open_directory(parents, part, parent)
                    total += _verify_file(parent, item, MAX_ASSET_BYTES - total)
        return {"file_count": len(manifest.files), "total_bytes": total}
    except (OSError, ValueError):
        raise ValueError("asset verification failed") from None
