"""Selected Obsidian notes flow through HTTP, the real worker and isolated PG."""

import base64
import hashlib
import json
import logging
import re
import unicodedata
from pathlib import Path
from threading import Event
from types import SimpleNamespace

from fastapi.testclient import TestClient
from vka_api.main import create_app
from vka_core import local_encoding
from vka_core.config import Settings
from vka_core.import_jobs import ImportRepository
from vka_core.index_lifecycle import IndexRepository
from vka_core.local_search import SearchService
from vka_worker import main as worker_main

TOKEN = "synthetic-local-http-token_1234567890"
TOPIC = "obsidian-subset"
IMPORT_PATH = f"/v1/topics/{TOPIC}/imports"
MAX_BATCH_FILES = 16
FIXED_VECTOR = [1.0] + [0.0] * 1023


def _vault_source_id(relative_path):
    """Match files.ts vaultSourceId: SHA-256 of NFC, slash-normalized path."""
    normalized = unicodedata.normalize("NFC", relative_path.replace("\\", "/"))
    return "vault-" + hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _write_note(vault, relative_path, text):
    path = vault / relative_path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_selected_obsidian_subset_reaches_current_pg_search(pg_dsn, tmp_path, monkeypatch):
    vault = tmp_path / "synthetic-vault"
    selected = {
        "Notes/Shared.md": "选中证据 Alpha：知识助理的索引发布到 PostgreSQL。",
        "Archive/Shared.md": "选中证据 Beta：同名笔记按 vault 相对路径区分。",
    }
    for relative_path, text in selected.items():
        _write_note(vault, relative_path, text)
    selected_files = {relative_path: vault / relative_path for relative_path in selected}
    selected_from_disk = {
        relative_path: path.read_text(encoding="utf-8")
        for relative_path, path in selected_files.items()
    }

    unselected_texts = {
        f"Unselected/note-{index}.md": (f"UNSELECTED_BODY_SENTINEL_{index}：这篇笔记没有被选择。")
        for index in range(MAX_BATCH_FILES + 1)
    }
    for relative_path, text in unselected_texts.items():
        _write_note(vault, relative_path, text)

    excluded_texts = {
        ".obsidian/settings.md": "EXCLUDED_OBSIDIAN_SENTINEL：插件私有设置。",
        ".trash/deleted.md": "EXCLUDED_TRASH_SENTINEL：已删除笔记。",
    }
    for relative_path, text in excluded_texts.items():
        _write_note(vault, relative_path, text)

    markdown_files = list(vault.rglob("*.md"))
    assert len(markdown_files) > MAX_BATCH_FILES
    assert all((vault / path).is_file() for path in selected)

    source_ids = {relative_path: _vault_source_id(relative_path) for relative_path in selected}
    assert source_ids["Notes/Shared.md"] != source_ids["Archive/Shared.md"]
    assert all(re.fullmatch(r"vault-[0-9a-f]{64}", value) for value in source_ids.values())

    request_body = {
        "key": "selected-obsidian-notes",
        "documents": [
            {
                "source_id": source_ids[relative_path],
                "filename": Path(relative_path).name,
                "content_base64": base64.b64encode(text.encode("utf-8")).decode("ascii"),
            }
            for relative_path, text in selected_from_disk.items()
        ],
    }
    vault_root = str(vault.resolve())
    intended_texts = list(selected_from_disk.values())
    forbidden_texts = [*unselected_texts.values(), *excluded_texts.values()]
    request_json = json.dumps(request_body, ensure_ascii=False)
    assert vault_root not in request_json
    assert all(marker not in request_json for marker in forbidden_texts)

    imports = ImportRepository(pg_dsn)
    imports.migrate()
    app = create_app(
        Settings(
            api_imports_enabled=True,
            api_token=TOKEN,
            api_owner_id="owner",
            database_url=pg_dsn,
        )
    )
    with TestClient(
        app,
        base_url="http://127.0.0.1:8000",
        client=("127.0.0.1", 1000),
        headers={"Authorization": "Bearer " + TOKEN},
    ) as client:
        response = client.post(IMPORT_PATH, json=request_body)
        assert response.status_code == 202, response.text
        queued_receipt = response.json()["job"]
        assert queued_receipt["state"] == "queued"
        assert len(queued_receipt["inputs"]) == len(selected)
        assert {item["source_id"] for item in queued_receipt["inputs"]} == set(source_ids.values())

        wire_body = response.request.content.decode("utf-8")
        assert vault_root not in wire_body
        posted = json.loads(wire_body)
        posted_texts = [
            base64.b64decode(item["content_base64"], validate=True).decode("utf-8")
            for item in posted["documents"]
        ]
        assert posted_texts == intended_texts
        assert len(posted["documents"]) == 2
        assert all(item["filename"] == "Shared.md" for item in posted["documents"])
        assert all(marker not in "\n".join(posted_texts) for marker in forbidden_texts)
        assert vault_root not in json.dumps(queued_receipt, ensure_ascii=False)

        encoded_texts = []

        def fixed_encoder(texts, *_args, **_kwargs):
            encoded_texts.extend(texts)
            return [FIXED_VECTOR.copy() for _ in texts]

        monkeypatch.setattr(local_encoding, "encode_vectors", fixed_encoder)
        worker_args = SimpleNamespace(
            model_root=tmp_path / "unused-model",
            assets=tmp_path / "unused-assets.json",
        )
        assert (
            worker_main._poll_imports(
                imports,
                worker_args,
                "dev103-synthetic-worker",
                Event(),
                logging.getLogger("test.dev103"),
            )
            == 0
        )
        assert encoded_texts == intended_texts
        assert all(marker not in "\n".join(encoded_texts) for marker in forbidden_texts)

        final_response = client.get(IMPORT_PATH + "/" + queued_receipt["task_id"])
        assert final_response.status_code == 200, final_response.text
        final_receipt = final_response.json()["job"]
        assert final_receipt["state"] == "succeeded"
        assert final_receipt["result_current"] is True
        assert vault_root not in json.dumps(final_receipt, ensure_ascii=False)

    stored_receipt = imports.get_import("owner", TOPIC, queued_receipt["task_id"])
    assert stored_receipt["state"] == "succeeded"
    assert stored_receipt["result_current"] is True
    assert vault_root not in json.dumps(stored_receipt, ensure_ascii=False)

    index = IndexRepository(pg_dsn)
    service = SearchService(
        index,
        Path("/unused/model"),
        Path("/unused/assets.json"),
        encoder=fixed_encoder,
    )
    try:
        result = service.search("owner", TOPIC, "核验选中的 Obsidian 原文", k=10)
    finally:
        service.close()

    evidence = result["evidence"]
    assert {item["source_id"] for item in evidence} == set(source_ids.values())
    assert {item["text"] for item in evidence} == set(intended_texts)
    visible_text = "\n".join(item["text"] for item in evidence)
    assert all(marker not in visible_text for marker in forbidden_texts)
    assert vault_root not in visible_text
    assert (
        index.status("owner", TOPIC)["active_generation_id"] == result["snapshot"]["generation_id"]
    )
