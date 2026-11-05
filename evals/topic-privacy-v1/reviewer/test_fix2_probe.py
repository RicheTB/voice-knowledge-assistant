"""Focused fix2 descriptor lifetime and output collision checks."""
import os
from types import SimpleNamespace

import pytest
from vka_core import privacy_cli as cli


@pytest.mark.parametrize('case', ['success', 'output_collision', 'database_failure', 'preflight_failure'])
def test_fix2_parent_fd_closed_and_outcome(tmp_path, monkeypatch, capsys, case):
    output = tmp_path.resolve() / 'receipt.json'
    if case == 'preflight_failure':
        output.write_text('existing')
    captured = []
    real_preflight = cli._new_output
    def preflight(fd, name):
        captured.append(fd)
        return real_preflight(fd, name)
    monkeypatch.setattr(cli, '_new_output', preflight)
    monkeypatch.setattr(cli, 'load_settings', lambda: SimpleNamespace(database_url=SimpleNamespace(get_secret_value=lambda: 'synthetic')))
    calls = []
    class Repository:
        def __init__(self, dsn): pass
        def migrate(self):
            calls.append('migrate')
            if case == 'output_collision':
                output.write_text('racing creator')
            if case == 'database_failure':
                raise RuntimeError('synthetic internal error')
    monkeypatch.setattr(cli, 'PrivacyRepository', Repository)
    status = cli.main(['migrate', '--output', str(output)])
    assert len(captured) == 1
    with pytest.raises(OSError):
        os.fstat(captured[0])
    error = capsys.readouterr().err
    if case == 'success':
        assert status == 0 and output.read_text().strip() == '{\n  "migrated": true\n}'
    elif case == 'output_collision':
        assert status == 3 and output.read_text() == 'racing creator'
        assert 'committed but output failed' in error
    elif case == 'database_failure':
        assert status == 2 and not output.exists() and 'outcome may be unknown' in error
        assert 'synthetic internal error' not in error
    else:
        assert status == 2 and calls == [] and output.read_text() == 'existing'
