"""Explicit local grant/audit administration. These commands never call a model."""

import json
import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID

from vka_core.billing import AccountResumeCommit, BillingError
from vka_core.chat_cli import _Parser, write_new
from vka_core.config import load_settings
from vka_core.provider_profiles import verify_policy_profile
from vka_core.retrieval_eval import read_json
from vka_core.vector_store import _identifier


def _write_resume_receipt(path, value):
    encoded = (json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2) + "\n").encode()
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix=".vka-billing-resume-")
    try:
        with os.fdopen(fd, "wb") as stream:
            os.fchmod(stream.fileno(), 0o600)
            if stream.write(encoded) != len(encoded):
                raise OSError("Incomplete billing receipt write")
            stream.flush()
            os.fsync(stream.fileno())
        # A same-directory hard link publishes the full file and fails if path already exists.
        os.link(temporary, path, follow_symlinks=False)
    finally:
        Path(temporary).unlink(missing_ok=True)


def main(argv=None):
    parser = _Parser(prog="vka-billing", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for name in (
        "migrate",
        "policy",
        "policy-put",
        "revoke",
        "operations",
        "recover",
        "reconcile",
        "account-resume",
    ):
        p = sub.add_parser(name)
        p.add_argument("--output", required=True, type=Path)
        if name != "migrate":
            p.add_argument("--owner-id", required=True, type=_identifier)
        if name in ("policy", "policy-put", "revoke", "operations"):
            p.add_argument("--topic-id", required=True, type=_identifier)
        if name in ("policy-put", "revoke", "reconcile", "account-resume"):
            p.add_argument("--input", required=True, type=Path)
        if name == "reconcile":
            p.add_argument("--operation-id", required=True, type=UUID)
        if name == "operations":
            p.add_argument("--after", type=UUID)
    args = parser.parse_args(argv)
    committed = False
    resume_commit = AccountResumeCommit()
    try:
        if args.output.exists() or args.output.is_symlink() or not args.output.parent.is_dir():
            raise ValueError
        data = None
        if hasattr(args, "input"):
            data, _ = read_json(args.input)
            required = {
                "policy-put": {"spec", "expected_owner_version", "expected_grant_version"},
                "revoke": {"expected_grant_version"},
                "account-resume": {
                    "expected_owner_version",
                    "monthly_limit_microusd",
                    "confirmation",
                },
                "reconcile": {
                    "receipt_key",
                    "action",
                    "input_tokens",
                    "output_tokens",
                    "reason",
                    "actor",
                },
            }[args.command]
            if type(data) is not dict or set(data) != required:
                raise ValueError
        settings = load_settings()
        if settings.database_url is None:
            raise ValueError
        if args.command == "policy-put":
            verify_policy_profile(
                data["spec"],
                SimpleNamespace(
                    model_id=settings.text_model_id,
                    max_output_tokens=settings.text_max_output_tokens,
                ),
            )
        from vka_core.billing import BillingRepository

        repo = BillingRepository(settings.database_url.get_secret_value())
        name = args.command
        if name == "migrate":
            repo.migrate()
            value = {"migrated": True}
        elif name == "policy":
            value = repo.summary(args.owner_id, args.topic_id)
        elif name == "policy-put":
            value = repo.put_policy(
                args.owner_id,
                args.topic_id,
                data["spec"],
                data["expected_owner_version"],
                data["expected_grant_version"],
            )
        elif name == "revoke":
            value = repo.revoke(args.owner_id, args.topic_id, data["expected_grant_version"])
        elif name == "account-resume":
            value = repo.resume_account(args.owner_id, commit_outcome=resume_commit, **data)
        elif name == "operations":
            value = repo.operations(
                args.owner_id, args.topic_id, str(args.after) if args.after else None
            )
        elif name == "recover":
            value = {"recovered": repo.recover(args.owner_id)}
        else:
            value = repo.reconcile(
                args.owner_id,
                str(args.operation_id),
                data["receipt_key"],
                data["action"],
                data["input_tokens"],
                data["output_tokens"],
                data["reason"],
                data["actor"],
            )
        committed = name not in ("policy", "operations")
        if name == "account-resume":
            _write_resume_receipt(args.output, value)
        else:
            write_new(args.output, value)
    except (Exception, KeyboardInterrupt) as exc:
        if args.command == "account-resume":
            if committed or resume_commit.status == "committed":
                status = "Billing account resume committed; receipt unavailable."
                code = 3
            elif resume_commit.status == "unknown" or (
                isinstance(exc, BillingError) and exc.code == "commit_unknown"
            ):
                status = "Billing account resume failed; commit may be unknown."
                code = 4
            else:
                print("Billing account resume failed; no change was committed.", file=sys.stderr)
                return 2
            print(
                f"{status} Read billing state before any further write. Do not retry this request.",
                file=sys.stderr,
            )
            return code
        if isinstance(exc, KeyboardInterrupt):
            raise
        if committed:
            print(
                "Billing write committed; receipt unavailable. Read state before another write.",
                file=sys.stderr,
            )
            return 3
        print(
            "Billing operation failed; commit may be unknown. Read original operation/policy "
            "before retrying. No model was called.",
            file=sys.stderr,
        )
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
