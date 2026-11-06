"""Check finish() history/result bindings and the race before the write, offline."""
from contextlib import nullcontext
from pathlib import Path
from runpy import run_path
from unittest.mock import Mock

from vka_core.chat_store import ChatRepository

fixture = run_path(str(Path(__file__).with_name("reviewer-probes.py")))
result = fixture["canonical"]()
rid, snapshot, expected = (fixture[k] for k in ("RID", "SNAP", "EXPECTED"))
repo = ChatRepository.__new__(ChatRepository)
conn = Mock()
conn.execute.return_value.fetchone.return_value = {"next_seq": 2}
scope = dict(active_generation_id=rid, index_revision=2, data_revision=9)
repo._transaction = lambda: nullcontext(conn)
repo._owner = lambda *_: 3
repo._scope = lambda *_: scope
repo._response = lambda *_: dict(state="running", token=rid, conversation_id=rid, context_revision=3)


def finish():
    return repo.finish("owner", "demo", str(rid), str(rid), result, snapshot, 3)


assert finish()
calls = [call.args for call in conn.execute.call_args_list]
[(payload, snap, response)] = [params for sql, params in calls if "state='succeeded'" in sql]
assert payload.obj == result and snap.obj == snapshot and response == rid
[message] = [params for sql, params in calls if "INSERT INTO vka_chat.messages" in sql]
assert message == ("owner", "demo", rid, 2, "assistant", expected, rid)
print("current_finish_bound_result_and_history PASS")

conn.reset_mock()
scope["data_revision"] += 1
assert finish() is False
[(_, params)] = [call.args for call in conn.execute.call_args_list if call.args[0].startswith("UPDATE")]
assert params == ("failed", "snapshot_changed", rid)
assert not any("INSERT" in call.args[0] for call in conn.execute.call_args_list)
print("changed_before_finish_no_history PASS")
