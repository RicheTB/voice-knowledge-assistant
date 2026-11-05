import { act, fireEvent, render, screen } from '@testing-library/react';
import { expect, test, vi } from 'vitest';
import { Api } from './api';
import { SourcePanel } from './SourcePanel';
import type { CollectionJob } from './source-contracts';
import { deferred, installFetch, job, response } from './test-utils';

const id = '11111111-1111-1111-1111-111111111111';
const queued: CollectionJob = { task_id: id, state: 'queued', phase: 'queued', request_count: 0, error_code: null, source_ids: ['source-one'], index: null };
const complete: CollectionJob = { ...queued, state: 'succeeded', phase: 'complete', index: { ...job, state: 'succeeded', result_generation_id: id, result_index_revision: 1, result_current: true } };
const policy = { mode: 'local_only', allowed_hosts: [], revision: 1, expires_at: null, network_authorized: false, max_sources: 5, max_requests: 20, run_seconds: 600, search_provider: 'not_configured' };
const tick = async (ms: number) => { await act(async () => { await vi.advanceTimersByTimeAsync(ms); }); };
function visibility(hidden: boolean) {
  Object.defineProperty(document, 'hidden', { configurable: true, value: hidden });
  act(() => document.dispatchEvent(new Event('visibilitychange')));
}
async function setup(reply: (init: RequestInit) => Response | Promise<Response>, hidden = false) {
  vi.useFakeTimers();
  Object.defineProperty(document, 'hidden', { configurable: true, value: hidden });
  const fetcher = installFetch((path, init) => {
    if (path.endsWith('/collection-policy')) return response({ policy });
    if (path.includes('/by-key/')) return response({ job: queued });
    if (path.endsWith(`/collections/${id}`)) return reply(init);
    if (path.endsWith('/cancel')) return Promise.reject(new TypeError('lost'));
  });
  const api = new Api('synthetic', vi.fn()); const changed = vi.fn();
  api.collectionKeys.set('topic-a', 'original-key');
  const view = render(<SourcePanel api={api} topicId="topic-a" onFactsChanged={changed} />);
  await act(async () => {});
  fireEvent.click(screen.getByRole('button', { name: '仅查询原采集任务' }));
  await act(async () => {});
  const polls = () => fetcher.mock.calls.filter(([path]) => String(path).endsWith(`/collections/${id}`));
  return { api, changed, fetcher, polls, ...view };
}

test('hidden start pauses, visible resumes and terminal notifies only once', async () => {
  const s = await setup(() => response({ job: complete }), true);
  await tick(5000); expect(s.polls()).toHaveLength(0);
  visibility(false); await tick(0);
  expect(s.polls()).toHaveLength(1); expect(s.changed).toHaveBeenCalledTimes(1);
  expect(s.api.collectionKeys.has('topic-a')).toBe(false);
  visibility(true); visibility(false); await tick(5000);
  expect(s.polls()).toHaveLength(1); expect(s.changed).toHaveBeenCalledTimes(1);
  expect(s.fetcher.mock.calls.every(([, init]) => init.method === 'GET')).toBe(true);
});

test('first GET at 500ms and subsequent healthy GET at 2s', async () => {
  const s = await setup(() => response({ job: queued }));
  await tick(499); expect(s.polls()).toHaveLength(0);
  await tick(1); expect(s.polls()).toHaveLength(1);
  await tick(1999); expect(s.polls()).toHaveLength(1);
  await tick(1); expect(s.polls()).toHaveLength(2);
});

test('hidden aborts in-flight GET, waits for settlement and ignores late terminal', async () => {
  const late = deferred<Response>(); let signal!: AbortSignal; let calls = 0;
  const s = await setup(init => { calls++; signal = init.signal!; return calls === 1 ? late.promise : response({ job: queued }); });
  await tick(500); expect(calls).toBe(1);
  visibility(true); expect(signal.aborted).toBe(true);
  visibility(false); await tick(10000); expect(calls).toBe(1);
  await act(async () => late.resolve(response({ job: complete })));
  await tick(0); expect(calls).toBe(2);
  expect(s.changed).not.toHaveBeenCalled(); expect(s.api.collectionKeys.get('topic-a')).toBe('original-key');
});

test('visibility cannot erase failure backoff or restart after five failures', async () => {
  const s = await setup(() => Promise.reject(new TypeError('offline')));
  await tick(500); expect(s.polls()).toHaveLength(1);
  for (const delay of [4000, 8000, 16000, 30000]) {
    visibility(true); await tick(100); visibility(false);
    await tick(delay - 101); const n = s.polls().length;
    await tick(1); expect(s.polls()).toHaveLength(n + 1);
  }
  expect(s.polls()).toHaveLength(5);
  expect(screen.getByRole('alert').textContent).toContain('自动查询已停止');
  visibility(true); visibility(false); await tick(100000);
  expect(s.polls()).toHaveLength(5); expect(s.api.collectionKeys.get('topic-a')).toBe('original-key');
});

test('300 completed polls remain the limit across visibility changes', async () => {
  const s = await setup(() => response({ job: queued }));
  await tick(500);
  for (let i = 1; i < 300; i++) {
    if (i % 40 === 0) { visibility(true); visibility(false); }
    await tick(2000);
  }
  expect(s.polls()).toHaveLength(300);
  expect(screen.getByText(/自动查询已达上限/)).toBeTruthy();
  visibility(true); visibility(false); await tick(10000);
  expect(s.polls()).toHaveLength(300); expect(s.api.collectionKeys.get('topic-a')).toBe('original-key');
});

test('unknown cancellation remains stopped across visibility changes', async () => {
  const s = await setup(() => response({ job: queued }));
  fireEvent.click(screen.getByRole('button', { name: '取消采集及未完成索引' }));
  await act(async () => {});
  visibility(true); visibility(false); await tick(10000);
  expect(s.polls()).toHaveLength(0);
  expect(s.api.collectionKeys.get('topic-a')).toBe('original-key');
  expect(s.fetcher.mock.calls.filter(([path]) => String(path).endsWith('/cancel'))).toHaveLength(1);
});

test.each(['missing', 'wrong task'] as const)('%s stops permanently through visibility changes and preserves the original lock', async reason => {
  const s = await setup(() => reason === 'missing'
    ? response({ error: { code: 'not_found' } }, 404)
    : response({ job: { ...complete, task_id: '22222222-2222-2222-2222-222222222222' } }));
  await tick(500);
  expect(screen.getByRole('alert').textContent).toContain('自动查询已停止');
  visibility(true); visibility(false); await tick(100000);
  expect(s.polls()).toHaveLength(1);
  expect(s.api.collectionKeys.get('topic-a')).toBe('original-key');
  expect(s.api.collectionTask('topic-a', 'original-key')?.id).toBe(id);
  expect(s.changed).not.toHaveBeenCalled();
});
