"""One additional resource-resolution counterexample; no browser or network."""

import importlib.util
from pathlib import Path
from urllib.parse import urljoin


def test_base_href_cannot_move_checked_resource_outside_app(tmp_path):
    root = Path(__file__).resolve().parents[2]
    spec = importlib.util.spec_from_file_location("reviewer_base_trial", root / "scripts/try_mvp.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets/main.js").write_text("// synthetic")
    (tmp_path / "index.html").write_text(
        '<html><head><base href="/">'
        '<script src="assets/main.js"></script></head><body></body></html>'
    )
    document_url = "http://example.invalid/app/"
    effective_base = urljoin(document_url, "/")
    # URL arithmetic only: the existing API does not serve /assets/main.js.
    assert urljoin(effective_base, "assets/main.js") == "http://example.invalid/assets/main.js"
    assert module.web_ready(tmp_path) is False
