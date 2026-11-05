"""Independent ASGI identity binding test; all repository data is synthetic."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'tests'))
from test_research_routes import BASE, routes, run

RESPONSE = 'abcdefab-cdef-4abc-8def-abcdefabcdef'
RUN = 'fedcbafe-dcba-4fed-8cba-fedcbafedcba'
OTHER = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa'

def test_mixed_case_uuid_response_and_cancel_bind_canonically(routes):
    _, client, repo, _ = routes
    value = run() | {'response_id': RESPONSE, 'run_id': RUN}
    repo.response_run.return_value = {'run': value}
    repo.cancel_run.return_value = {'run': value}
    found = client.get(BASE + f'/responses/{RESPONSE.upper()}/research')
    cancelled = client.post(BASE + f'/research-runs/{RUN.upper()}/cancel', json={})
    assert found.status_code == 200 and found.json()['run']['response_id'] == RESPONSE
    assert cancelled.status_code == 200 and cancelled.json()['run']['run_id'] == RUN
    repo.response_run.return_value = {'run': value | {'response_id': OTHER}}
    repo.cancel_run.return_value = {'run': value | {'run_id': OTHER}}
    assert client.get(BASE + f'/responses/{RESPONSE.upper()}/research').status_code == 500
    assert client.post(BASE + f'/research-runs/{RUN.upper()}/cancel', json={}).status_code == 500
