"""Execute unchanged repository assertions; redirect only the author's fixture root."""
import hashlib
import json
from pathlib import Path

import pytest

REPO = Path('/Users/zyb/Desktop/mcp/voice-knowledge-assistant')
OUT = Path('/private/tmp/vka-dev015-backup-review/final-f3')
expected = {
    'scripts/verify_backup_restore.py': '10dbd7cf681e110bc0658fdd77a414bda15a1284af4ddbfc1cf61f48f4f30cc7',
    'scripts/pg_snapshot.py': '35522a14818833006f1019e18b1ff84adb988facd16bfa0c173199bcf7c68fc5',
    'tests/test_backup_restore_tool.py': 'ab5afda8bbf8df519a53fc95051a089753cdf415c674f416332fd47a2c1589d1',
    'tests/test_pg_snapshot.py': 'f14a2fb165638394156b63bfb2d747614fe6a8559369fb8fe27c9ed5d7da42b5',
}
for name, digest in expected.items():
    assert hashlib.sha256((REPO / name).read_bytes()).hexdigest() == digest

class OwnFixturePaths:
    def pytest_collection_modifyitems(self, items):
        modules = {item.module for item in items if item.module.__file__.endswith('/test_pg_snapshot.py')}
        assert len(modules) == 1
        for module in modules:
            original = module.Path
            def own_path(*args, **kwargs):
                if args == ('/private/tmp/vka-dev015-backup-f3',) and not kwargs:
                    return original(OUT / 'tf')
                return original(*args, **kwargs)
            module.Path = own_path
        (OUT / 'test-fixture-redirection.json').write_text(json.dumps({
            'from': '/private/tmp/vka-dev015-backup-f3',
            'to': str(OUT / 'tf'),
            'source_files_unchanged': expected,
            'method': 'replace test module Path factory for this exact one-argument literal after collection; assertions and tool/helper implementations unchanged',
        }, indent=2) + '\n')

raise SystemExit(pytest.main([
    '-p', 'no:cacheprovider', '--basetemp=' + str(OUT / 'pytest'),
    'tests/test_backup_restore_tool.py', 'tests/test_pg_snapshot.py', '-q',
], plugins=[OwnFixturePaths()]))
