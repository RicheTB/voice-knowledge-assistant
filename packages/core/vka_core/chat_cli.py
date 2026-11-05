"""Explicit local conversation/memory administration. Never dispatch a model call."""

import argparse
import json
import os
import sys
from pathlib import Path
from uuid import UUID

from vka_core.config import load_settings
from vka_core.retrieval_eval import read_json
from vka_core.vector_store import _identifier


def write_new(path, value):
    """Chat receipts may contain private history: create exclusively with mode 0600."""
    encoded = (json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2) + "\n").encode()
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(encoded)


class _Parser(argparse.ArgumentParser):
    def __init__(self, *args, **kwargs):
        kwargs.setdefault("allow_abbrev", False)
        super().__init__(*args, **kwargs)

    def error(self, message):
        self.exit(2, "Chat command failed: invalid arguments.\n")


def main(argv=None):
    parser = _Parser(prog="vka-chat", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for name in (
        "migrate",
        "create",
        "list",
        "history",
        "delete-conversation",
        "response",
        "cancel",
        "recover",
        "memory-list",
        "memory-put",
        "memory-delete",
    ):
        p = sub.add_parser(name)
        p.add_argument("--output", required=True, type=Path)
        if name != "migrate":
            p.add_argument("--owner-id", required=True, type=_identifier)
        if name not in ("migrate", "recover"):
            p.add_argument("--topic-id", required=not name.startswith("memory-"), type=_identifier)
        if name in ("create", "history", "delete-conversation"):
            p.add_argument("--conversation-id", required=True, type=UUID)
        if name in ("response", "cancel"):
            p.add_argument("--response-id", required=True, type=UUID)
        if name in ("create", "memory-put", "memory-delete"):
            p.add_argument("--input", required=True, type=Path)
        if name == "history":
            p.add_argument("--after", type=int, default=0)
        if name == "list":
            p.add_argument("--after", type=UUID)
    args = parser.parse_args(argv)
    committed = False
    try:
        # Refuse existing output before touching the DB. Receipts are exclusive 0600 files.
        if args.output.exists() or args.output.is_symlink() or not args.output.parent.is_dir():
            raise ValueError("output unavailable")
        data = None
        if hasattr(args, "input"):
            data, _ = read_json(args.input)
            fields = {"title"} if args.command == "create" else {"key", "expected_version"}
            if args.command == "memory-put":
                fields.add("value")
            if not isinstance(data, dict) or set(data) != fields:
                raise ValueError("invalid input")
        settings = load_settings()
        if settings.database_url is None:
            raise ValueError("explicit database required")
        from vka_core.chat_store import ChatRepository

        repo = ChatRepository(settings.database_url.get_secret_value())
        name = args.command
        if name == "migrate":
            repo.migrate()
            result = {"migrated": True}
        elif name == "create":
            result = repo.create_conversation(
                args.owner_id, args.topic_id, str(args.conversation_id), data["title"]
            )
        elif name == "list":
            result = repo.list_conversations(
                args.owner_id, args.topic_id, str(args.after) if args.after else None
            )
        elif name == "history":
            result = repo.history(
                args.owner_id, args.topic_id, str(args.conversation_id), args.after
            )
        elif name == "delete-conversation":
            result = {
                "deleted": repo.delete_conversation(
                    args.owner_id, args.topic_id, str(args.conversation_id)
                )
            }
        elif name == "response":
            result = repo.get_response(args.owner_id, args.topic_id, str(args.response_id))
        elif name == "cancel":
            result = {"cancelled": repo.cancel(args.owner_id, args.topic_id, str(args.response_id))}
        elif name == "recover":
            result = {"recovered": repo.recover_expired(args.owner_id)}
        elif name == "memory-list":
            result = {"memories": repo.list_memories(args.owner_id, args.topic_id)}
        elif name == "memory-put":
            result = repo.put_memory(
                args.owner_id, args.topic_id, data["key"], data["value"], data["expected_version"]
            )
        else:
            result = {
                "deleted": repo.delete_memory(
                    args.owner_id, args.topic_id, data["key"], data["expected_version"]
                )
            }
        committed = name not in ("list", "history", "response", "memory-list")
        write_new(args.output, result)
    except Exception:
        if committed:
            print(
                "Chat write committed; receipt unavailable. "
                "Read current state before another write; use a new output path.",
                file=sys.stderr,
            )
            return 3
        print(
            "Chat operation failed. A database commit may be unknown; "
            "inspect existing state before retrying. No model was called.",
            file=sys.stderr,
        )
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
