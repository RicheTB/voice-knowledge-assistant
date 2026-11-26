import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { useState } from 'react';
import { expect, test, vi } from 'vitest';
import { Api } from './api';
import { Workspace } from './Workspace';
import { deferred, installFetch, job, response, searchResult, topicA } from './test-utils';

vi.mock('./SourcePanel', () => ({ SourcePanel: ({ onFactsChanged }: { onFactsChanged: () => void }) => <button onClick={onFactsChanged}>合成索引完成通知</button> }));
const props = () => ({ api: new Api('synthetic', () => {}), topic: topicA, recoveryKey: '', rememberKey: vi.fn(), onFactsChanged: vi.fn() });

test('complete-snapshot import is opt-in, remains mounted, and pending recovery opens it', async () => {
  installFetch(); const p = props(); const view = render(<Workspace {...p} />);
  await screen.findByText('暂无来源，可以开始第一批导入。');
  const details = screen.getByText('高级操作：完整 TXT 快照导入').closest('details')!;
  expect(details.open).toBe(false);
  expect(screen.getByLabelText(/选择 TXT 完整批次/)).toBeTruthy();
  view.rerender(<Workspace {...p} recoveryKey="import-unknown" />);
  await waitFor(() => expect(details.open).toBe(true));
  expect((screen.getByLabelText('原提交 key') as HTMLInputElement).value).toBe('import-unknown');
  expect((screen.getByRole('button', { name: '提交完整批次' }) as HTMLButtonElement).disabled).toBe(true);
});

test.each(['visible', 'late'] as const)('completed source publication clears %s old evidence and refreshes jobs', async kind => {
  const late = deferred<Response>();
  const fetcher = installFetch(path => String(path).endsWith('/search') ? (kind === 'late' ? late.promise : response(searchResult)) : undefined);
  const p = props(); render(<Workspace {...p} />);
  await screen.findByText('暂无来源，可以开始第一批导入。');
  fireEvent.change(screen.getByLabelText('检索内容'), { target: { value: '合成问题' } });
  fireEvent.click(screen.getByRole('button', { name: /检索候选/ }));
  if (kind === 'visible') await screen.findByText('合成原文');
  const jobsBefore = fetcher.mock.calls.filter(([path]) => String(path).endsWith('/jobs')).length;
  fireEvent.click(screen.getByRole('button', { name: '合成索引完成通知' }));
  if (kind === 'late') await act(async () => late.resolve(response(searchResult)));
  expect(screen.queryByText('合成原文')).toBeNull();
  expect(p.onFactsChanged).toHaveBeenCalledOnce();
  await waitFor(() => expect(fetcher.mock.calls.filter(([path]) => String(path).endsWith('/jobs')).length).toBeGreaterThan(jobsBefore));
  expect(fetcher.mock.calls.filter(([path]) => String(path).endsWith('/search'))).toHaveLength(1);
});

test('a newly published import prevents a pending entity read from redisplaying the old snapshot', async () => {
  const jobs = deferred<Response>(), graph = deferred<Response>();
  const fetcher = installFetch(path => path.endsWith('/jobs') ? jobs.promise
    : path.endsWith('/relations/explore') ? graph.promise : undefined);
  render(<Workspace {...props()} />);
  await screen.findByText('暂无来源，可以开始第一批导入。');
  fireEvent.change(screen.getByLabelText('实体名称'), { target: { value: '根' } });
  fireEvent.click(screen.getByRole('button', { name: '查询实体关系' }));
  const read = fetcher.mock.calls.find(([path]) => String(path).endsWith('/relations/explore'))!;
  await act(async () => jobs.resolve(response({ jobs: [{ ...job, state: 'succeeded', result_current: true,
    result_generation_id: searchResult.snapshot.generation_id, result_index_revision: 4 }], has_more: false })));
  await screen.findByText('结果仍是当前有效索引');
  expect(read[1].signal?.aborted).toBe(true);
  await act(async () => graph.resolve(response({ schema_version: 1, topic_id: topicA.topic_id, entity: '根',
    direction: 'outgoing', snapshot: searchResult.snapshot, edges: [], paths: [], evidence: [], truncated: false })));
  expect(screen.queryByText(/查询快照 ·/)).toBeNull();
  expect(fetcher.mock.calls.filter(([path]) => String(path).endsWith('/relations/explore'))).toHaveLength(1);
});

test('parent-owned collection-policy recovery reads cancel on hide and wait for explicit refresh', async () => {
  Object.defineProperty(document, 'hidden', { configurable: true, value: false });
  const replay = deferred<Response>(); let collectionReads = 0; let replaySignal!: AbortSignal;
  const fetcher = installFetch((path, init) => {
    if (path.endsWith('/research-policy')) return response({ enabled: false, live: false, revision: 0, urls: [], max_runs: 0, per_run_request_limit: 0, total_request_limit: 0, run_seconds: 0, expires_at: null, started_runs: 0, allocated_requests: 0, trigger: 'no_candidates', discovery: 'registered_urls', max_rounds: 1, model_calls: 0 });
    if (path.endsWith('/collection-policy')) {
      collectionReads++;
      if (collectionReads === 2) { replaySignal = init.signal!; return replay.promise; }
      return response({ policy: { mode: 'local_only', allowed_hosts: [], revision: 1, expires_at: null, network_authorized: false, max_sources: 5, max_requests: 20, run_seconds: 600, search_provider: 'not_configured' } });
    }
    if (path.endsWith('/research-runs')) return response({ runs: [], has_more: false });
    return undefined;
  });
  const p = props();
  function Harness() {
    const [policyRefreshVersion, setPolicyRefreshVersion] = useState(0);
    return <Workspace {...p} policyRefreshVersion={policyRefreshVersion} onRefreshPolicy={() => setPolicyRefreshVersion(value => value + 1)} />;
  }
  render(<Harness />);
  fireEvent.click(screen.getByRole('button', { name: '自动补采' }));
  await screen.findByText(/当前授权版本 0/); await screen.findByText('暂无已绑定的自动补采决定。');
  fireEvent.click(screen.getByRole('button', { name: '只读刷新补采策略' }));
  await waitFor(() => expect(collectionReads).toBe(2));
  Object.defineProperty(document, 'hidden', { configurable: true, value: true });
  act(() => document.dispatchEvent(new Event('visibilitychange')));
  expect(replaySignal.aborted).toBe(true);
  await act(async () => replay.resolve(response({ policy: { mode: 'progressive', allowed_hosts: ['late.example'], revision: 2, expires_at: '2030-11-06T12:00:00Z', network_authorized: true, max_sources: 5, max_requests: 20, run_seconds: 600, search_provider: 'not_configured' } })));
  expect(screen.queryByText(/精确主机：late\.example/)).toBeNull();
  Object.defineProperty(document, 'hidden', { configurable: true, value: false });
  act(() => document.dispatchEvent(new Event('visibilitychange')));
  await act(async () => {});
  expect(collectionReads).toBe(2);
  fireEvent.click(screen.getByRole('button', { name: '只读刷新补采策略' }));
  await screen.findByText(/当前授权版本 0/);
  fireEvent.click(screen.getByRole('button', { name: '刷新最近补采决定' }));
  await screen.findByText('暂无已绑定的自动补采决定。');
  expect(collectionReads).toBe(3);
  expect(fetcher.mock.calls.filter(([, init]) => init.method !== 'GET')).toHaveLength(0);
});
