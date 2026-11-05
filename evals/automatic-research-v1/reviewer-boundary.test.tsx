import { test, expect, vi } from '../../apps/client/node_modules/vitest/dist/index.js';
import { render, screen } from '../../apps/client/node_modules/@testing-library/react/dist/index.js';
import { Api } from '../../apps/client/src/api';
import { ResearchOutcome } from '../../apps/client/src/ResearchPanel';
import { isResearchRun } from '../../apps/client/src/research-contracts';
import { job } from '../../apps/client/src/test-utils';

const responseId = '22222222-2222-4222-8222-222222222222';
const sourceId = `web-${'a'.repeat(64)}`;
const base = { run_id: '11111111-1111-4111-8111-111111111111', response_id: responseId, policy_revision: 1, decision: 'queued', reason: null, created_at: '2026-11-06T00:00:00Z' };
const collection = { task_id: '33333333-3333-4333-8333-333333333333', state: 'succeeded', phase: 'complete', request_count: 1, error_code: null, source_ids: [sourceId], supplement: { question: '合成问题', gap_kind: 'missing_evidence', request_limit: 3, run_seconds: 120 }, index: { ...job, task_id: '44444444-4444-4444-8444-444444444444', scope_id: 'other-topic', state: 'succeeded', result_generation_id: '55555555-5555-4555-8555-555555555555', result_index_revision: 1, result_current: true, inputs: [{ ...job.inputs[0], source_id: sourceId }] } };
test('synthetic cross-topic index is displayed as complete on original topic', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify({run: {...base, collection}}), {status: 200, headers: {'Content-Type':'application/json'}})));
  render(<ResearchOutcome api={new Api('synthetic', vi.fn())} topicId="topic-a" responseId={responseId} responseState="succeeded" />);
  expect(await screen.findByText('索引可用')).toBeTruthy();
  expect(screen.getByText(/资料索引已可用/)).toBeTruthy();
});
test('synthetic queued non-supplement collection passes research run validator', () => {
  const nonSupplement = {...collection, state:'queued', phase:'queued', index:null, supplement:null};
  expect(isResearchRun({...base, collection: nonSupplement})).toBe(true);
});
