"""Independent offline DEV025 review probes; no PG, sockets, or signals."""
import ast
import logging
import os
import threading
from pathlib import Path
from unittest.mock import patch

from scripts import trial_support as trial
from vka_api.main import create_app
from vka_core.import_jobs import ImportJobError

# Semantically equivalent pre-fix worker excerpt reconstructed from the review;
# the shared writer has since changed the live source (formatting condensed).
OLD_WORKER = '''def work():
    try:
        while not worker_stop.is_set():
            source_worker.poll_sources(SourceRepository(dsn), "trial-source", worker_stop, logging.getLogger("trial"))
            if worker_stop.is_set():
                break
            claim = workspace.claim_import("trial-index")
            if claim:
                payload = workspace.payload(claim["id"], claim["lease_token"])
                vectors = [[1.0] + [0.0] * 1023 for document in payload["documents"] for _ in document["chunks"]]
                workspace.publish(claim["id"], claim["lease_token"], vectors, stop=worker_stop)
            worker_stop.wait(0.25)
    except Exception:
        control_state["worker_failed"] = True
        worker_stop.set()
        print('{"trial_worker":"stopped_after_error_no_automatic_retry"}', flush=True)
'''

class Stop:
    def __init__(self): self.flag = False; self.waits = 0
    def is_set(self): return self.flag
    def set(self): self.flag = True
    def wait(self, seconds):
        self.waits += 1
        if self.waits == 2: self.flag = True

class Workspace:
    def __init__(self, error_at, error):
        self.error_at = error_at; self.error = error; self.calls = []; self.next = 0
    def claim_import(self, worker):
        self.next += 1
        self.calls.append(('claim', self.next))
        return {'id': self.next, 'lease_token': 'token'}
    def payload(self, job, token):
        self.calls.append(('payload', job))
        if job == 1 and self.error_at == 'payload': raise self.error
        return {'documents': [{'chunks': [1, 2]}]}
    def publish(self, job, token, vectors, *, stop):
        self.calls.append(('publish', job))
        assert len(vectors) == 2 and all(len(v) == 1024 for v in vectors)
        if job == 1 and self.error_at == 'publish': raise self.error

class SourceWorker:
    def __init__(self): self.polls = 0
    def poll_sources(self, *args): self.polls += 1

def run_worker(source, error_at, error):
    node = next(n for n in ast.walk(ast.parse(source)) if isinstance(n, ast.FunctionDef) and n.name == 'work')
    ctx = {'worker_stop': Stop(), 'workspace': Workspace(error_at, error), 'source_worker': SourceWorker(),
           'SourceRepository': lambda _: None, 'dsn': 'synthetic', 'logging': logging,
           'control_state': {'worker_failed': False}, 'trial': trial}
    exec(compile(ast.fix_missing_locations(ast.Module(body=[node], type_ignores=[])), '<review-probe>', 'exec'), ctx)
    ctx['work']()
    return ctx

old = run_worker(OLD_WORKER, 'payload', ImportJobError('lease_lost'))
assert old['control_state']['worker_failed'] and old['workspace'].calls == [('claim', 1), ('payload', 1)]
print('PASS original worker reproduced: lease loss stops subsequent work')

current = Path('scripts/chat_fixture.py').read_text()
for location in ('payload', 'publish'):
    c = run_worker(current, location, ImportJobError('lease_lost'))
    calls = c['workspace'].calls
    assert not c['control_state']['worker_failed'] and c['source_worker'].polls == 2
    assert calls.count(('claim', 1)) == 1 and calls.count(('payload', 1)) == 1
    assert calls.count(('claim', 2)) == 1 and calls.count(('publish', 2)) == 1
    assert calls.count(('publish', 1)) == (location == 'publish')
    print(f'PASS {location} lease loss: next unrelated job publishes, no old-job resubmission')
for error in (RuntimeError('synthetic uncertain database failure'), ImportJobError('stopped')):
    c = run_worker(current, 'payload', error)
    assert c['control_state']['worker_failed'] and c['workspace'].calls == [('claim', 1), ('payload', 1)]
    print(f'PASS {type(error).__name__}: unexpected error stops worker without retry')

env = {'VKA_TEXT_API_KEY': 'synthetic-key', 'VKA_SEARCH_CACHE_ENABLED': 'true',
       'VKA_SEARCH_CACHE_SOCKET': '/private/tmp/synthetic.sock', 'VKA_SEARCH_RETRIEVAL_MODE': 'hybrid',
       'VKA_TEXT_BASE_URL': 'https://invalid.example'}
with patch.dict(os.environ, env, clear=True):
    s = trial.TrialSettings(_env_file=None, database_url='host=/private/tmp user=vka_test dbname=postgres connect_timeout=3',
        api_imports_enabled=True, api_search_enabled=True, api_workspace_enabled=True, api_chat_enabled=True,
        api_sources_enabled=True, api_owner_id='fixture', api_token='a'*32, api_port=9000,
        web_dist=Path('/private/tmp/web'), search_model_root=Path('/private/tmp'),
        search_assets=Path('/private/tmp/no-model'), text_model_id='deepseek-flash')
    assert s.text_api_key is None and not s.search_cache_enabled and s.search_retrieval_mode == 'dense'
    assert s.text_base_url == 'https://api.deepseek.com'
    with patch('vka_core.agent_runtime.AgentRuntime') as runtime:
        app = create_app(s)
        assert runtime.call_count == 0 and app.state.search_service.cache is None
print('PASS synthetic inherited environment cannot construct provider runtime or cache')

attempts = []
for url in [*trial.PAGES, 'https://example.org/hours?x=1', 'https://elsewhere.example/hours']:
    try:
        result = trial.fetch(url, allowed_hosts=['example.org'], on_attempt=lambda u: attempts.append(u) or True,
                             heartbeat=lambda: True, stop=threading.Event(), wall_seconds=10)
        assert result['raw'].decode() == trial.PAGES[url]
    except trial.FetchProcessError:
        assert url not in trial.PAGES
assert attempts == list(trial.PAGES)
text = '  用户资料中的句子。  '
assert trial.answer({'evidence': [{'chunk_id': 'sample', 'text': text}]})['citations'][0]['quote'] in text
print('PASS exact synthetic fetch whitelist and excerpt provenance')
