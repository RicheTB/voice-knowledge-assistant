"""Reuse only the isolated-database fixture; do not access any existing service."""
import importlib.util
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "tests"))
spec = importlib.util.spec_from_file_location("review_pg_fixture", ROOT / "tests/integration/conftest.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
pg_dsn = module.pg_dsn
