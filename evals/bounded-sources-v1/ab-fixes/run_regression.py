"""Run frozen author tests read-only; inject -B into their Python children."""
import os
import pathlib
import subprocess
import sys

ROOT = pathlib.Path('/private/tmp/vka-dev014-ab-fixes')
REPO = pathlib.Path('/Users/zyb/Desktop/mcp/voice-knowledge-assistant')
os.environ['TMPDIR'] = str(ROOT)
os.environ['PYTEST_DISABLE_PLUGIN_AUTOLOAD'] = '1'
os.environ['PYTHONDONTWRITEBYTECODE'] = '1'
original_popen = subprocess.Popen

class NoBytecodePopen(original_popen):
    def __init__(self, args, *a, **kw):
        if isinstance(args, (list, tuple)) and str(args[0]) == sys.executable:
            args = [args[0], '-B', *args[1:]]
        super().__init__(args, *a, **kw)

subprocess.Popen = NoBytecodePopen

def guard(event, args):
    paths = []
    if event == 'open':
        path, mode, flags = args
        if flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND):
            paths = [path]
    elif event in ('os.mkdir', 'os.remove', 'os.rmdir', 'os.chmod'):
        paths = [args[0]]
    elif event in ('os.rename', 'os.link', 'os.symlink'):
        paths = args[:2]
    for path in paths:
        if isinstance(path, (str, bytes, os.PathLike)):
            real = pathlib.Path(os.fsdecode(path)).resolve()
            if real != ROOT and ROOT not in real.parents:
                raise RuntimeError('Review attempted write outside its directory: ' + str(real))

sys.addaudithook(guard)
import pytest
raise SystemExit(pytest.main([
    '-p', 'no:cacheprovider', '--basetemp=' + str(ROOT / ('existing-tmp-' + str(os.getpid()))),
    '--log-file=' + str(ROOT / ('pytest-existing-' + str(os.getpid()) + '.log')), '-q',
    str(REPO / 'tests/test_source_extract.py'),
    str(REPO / 'tests/test_source_parser.py'),
    str(REPO / 'tests/test_source_fetch.py'),
]))
