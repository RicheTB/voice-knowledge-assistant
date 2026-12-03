import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { useState } from 'react';
import { expect, test, vi } from 'vitest';
import { Api } from './api';
import { Workspace } from './Workspace';
import { deferred, installFetch, job, response, searchResult, syntheticFile, topicA } from './test-utils';

vi.mock('./SourcePanel', () => ({ SourcePanel: ({ onFactsChanged }: { onFactsChanged: () => void }) => <button onClick={onFactsChanged}>合成索引完成通知</button> }));
vi.mock('./ChatPanel', () => ({ ChatPanel: ({ onOpenMaterials }: { onOpenMaterials?: () => void }) => <button onClick={onOpenMaterials}>合成聊天返回资料</button> }));
const props = () => ({ api: new Api('synthetic', () => {}), topic: topicA, recoveryKey: '', rememberKey: vi.fn(), onFactsChanged: vi.fn() });
const sourceFixture = (sourceId: string) => ({ source_id: sourceId, version_sha256: 'a'.repeat(64), char_count: 12 });
function setVisibility(hidden: boolean) {
  Object.defineProperty(document, 'hidden', { configurable: true, value: hidden });
  act(() => document.dispatchEvent(new Event('visibilitychange')));
}

test('complete-snapshot import is opt-in, remains mounted, and pending recovery opens it', async () => {
  installFetch(); const p = props(); const view = render(<Workspace {...p} />);
  await screen.findByText('暂无来源，可以开始第一批导入。');
  const emptySummary = await screen.findByText('当前主题暂无来源。添加本机资料或经授权的网址，等待索引完成后即可检索。');
  expect(emptySummary.getAttribute('role')).toBe('status');
  expect(emptySummary.closest('details')).toBe(null);
  const details = screen.getByText('高级操作：完整 TXT / Markdown 快照导入').closest('details')!;
  expect(details.open).toBe(false);
  expect(screen.getByLabelText(/选择 TXT \/ Markdown 文件批次/)).toBeTruthy();
  view.rerender(<Workspace {...p} recoveryKey="import-unknown" />);
  await waitFor(() => expect(details.open).toBe(true));
  expect((screen.getByLabelText('原提交 key') as HTMLInputElement).value).toBe('import-unknown');
  expect((screen.getByRole('button', { name: '提交完整批次' }) as HTMLButtonElement).disabled).toBe(true);
});

test('current-source summary counts only a verified snapshot and clears while refreshing', async () => {
  Object.defineProperty(document, 'hidden', { configurable: true, value: false });
  const sourcesPath = `/v1/topics/${topicA.topic_id}/sources`;
  const delayedRefresh = deferred<Response>();
  let sourceReads = 0;
  const fetcher = installFetch(path => {
    if (String(path) !== sourcesPath) return undefined;
    sourceReads++;
    if (sourceReads === 1) return response({ sources: [sourceFixture('one'), sourceFixture('two')], has_more: true });
    if (sourceReads === 2) return delayedRefresh.promise;
    return response({ sources: [], has_more: false });
  });
  render(<Workspace {...props()} />);
  const summary = '当前已核对 2 个来源；主题还有更多来源未显示。';
  const count = await screen.findByText(summary);
  expect(count.getAttribute('role')).toBe('status');
  expect(count.closest('details')).toBe(null);

  fireEvent.click(screen.getByRole('button', { name: '刷新来源' }));
  await waitFor(() => expect(fetcher.mock.calls.filter(([path]) => String(path) === sourcesPath)).toHaveLength(2));
  expect(screen.queryByText(summary)).toBe(null);
  expect(screen.getByText('正在读取当前来源…完整导入和来源移除暂不可用。')).toBeTruthy();

  await act(async () => delayedRefresh.resolve(response({ error: { code: 'service_unavailable' } }, 503)));
  expect(await screen.findByRole('alert')).toBeTruthy();
  expect(screen.queryByText(summary)).toBe(null);
  expect(screen.queryByText('当前主题暂无来源。添加本机资料或经授权的网址，等待索引完成后即可检索。')).toBe(null);

  fireEvent.click(screen.getByRole('button', { name: '刷新来源' }));
  expect(await screen.findByText('当前主题暂无来源。添加本机资料或经授权的网址，等待索引完成后即可检索。')).toBeTruthy();
});

test('zero visible rows with more results is not described as an empty topic', async () => {
  installFetch(path => String(path).endsWith('/sources') ? response({ sources: [], has_more: true }) : undefined);
  render(<Workspace {...props()} />);
  const incomplete = await screen.findByText('来源列表不完整，无法确认主题是否为空；请刷新来源后重新核对。');
  expect(incomplete.getAttribute('role')).toBe('alert');
  expect(screen.queryByText('当前主题暂无来源。添加本机资料或经授权的网址，等待索引完成后即可检索。')).toBe(null);
});

test('opening materials from chat after privacy clears the snapshot triggers a fresh read', async () => {
  Object.defineProperty(document, 'hidden', { configurable: true, value: false });
  const sourcesPath = `/v1/topics/${topicA.topic_id}/sources`;
  const delayedRefresh = deferred<Response>();
  let sourceReads = 0;
  installFetch(path => {
    if (String(path) !== sourcesPath) return undefined;
    sourceReads++;
    return sourceReads === 1
      ? response({ sources: [sourceFixture('source-before')], has_more: false })
      : delayedRefresh.promise;
  });
  render(<Workspace {...props()} />);
  expect(await screen.findByText('当前已核对 1 个来源。')).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: '主题隐私清除' }));
  fireEvent.click(screen.getByRole('button', { name: '会话与聊天' }));
  fireEvent.click(screen.getByRole('button', { name: '合成聊天返回资料' }));
  await waitFor(() => expect(sourceReads).toBe(2));
  expect(screen.queryByText('当前主题暂无来源。添加本机资料或经授权的网址，等待索引完成后即可检索。')).toBe(null);
  expect(screen.queryByText('当前已核对 1 个来源。')).toBe(null);
  expect(screen.getByText('正在读取当前来源…完整导入和来源移除暂不可用。')).toBeTruthy();
  await act(async () => delayedRefresh.resolve(response({ sources: [sourceFixture('source-after')], has_more: false })));
  expect(await screen.findByText('当前已核对 1 个来源。')).toBeTruthy();
});

test('source-list read failure is visible outside collapsed tools and recovers after explicit refresh', async () => {
  Object.defineProperty(document, 'hidden', { configurable: true, value: false });
  const sourcesPath = `/v1/topics/${topicA.topic_id}/sources`;
  let sourceReads = 0;
  const fetcher = installFetch(path => {
    if (String(path) !== sourcesPath) return undefined;
    sourceReads++;
    return sourceReads === 1
      ? response({ error: { code: 'service_unavailable' } }, 503)
      : response({ sources: [sourceFixture('source-recovered')], has_more: false });
  });
  render(<Workspace {...props()} />);
  const details = screen.getByText('高级操作：完整 TXT / Markdown 快照导入').closest('details')!;
  const alert = await screen.findByRole('alert');
  expect(details.open).toBe(false);
  expect(details.contains(alert)).toBe(false);
  expect(alert.textContent).toContain('存储或本机检索暂不可用');
  expect(alert.textContent).toContain('刷新来源');
  expect(alert.textContent).toContain('保持锁定');
  expect(screen.queryByText(/当前主题暂无来源|当前已核对/)).toBe(null);
  expect(sourceReads).toBe(1);

  fireEvent.click(screen.getByText('高级操作：完整 TXT / Markdown 快照导入'));
  fireEvent.change(screen.getByLabelText(/选择 TXT \/ Markdown 文件批次/), { target: { files: [syntheticFile('existing.txt'), syntheticFile('next.txt')] } });
  const sourceIds = await screen.findAllByLabelText(/来源 ID ·/);
  fireEvent.change(sourceIds[0], { target: { value: 'source-recovered' } });
  fireEvent.change(sourceIds[1], { target: { value: 'source-next' } });
  const submit = screen.getByRole('button', { name: '提交完整批次' }) as HTMLButtonElement;
  expect(submit.disabled).toBe(true);
  expect(screen.getByText('正在核对来源或来源读取失败，请刷新来源后再确认移除。')).toBeTruthy();

  fireEvent.click(screen.getByRole('button', { name: '刷新来源' }));
  const remove = await screen.findByRole('button', { name: '移除来源 source-recovered' }) as HTMLButtonElement;
  await waitFor(() => expect(remove.disabled).toBe(false));
  expect(submit.disabled).toBe(false);
  expect(screen.queryByRole('alert')).toBeNull();
  expect(screen.queryByText(/来源列表需要重新核对/)).toBeNull();
  expect(sourceReads).toBe(2);
  const sourceRequests = fetcher.mock.calls.filter(([path]) => String(path).endsWith('/sources'));
  expect(sourceRequests.map(([path, init]) => [String(path), init.method ?? 'GET'])).toEqual([[sourcesPath, 'GET'], [sourcesPath, 'GET']]);
  expect(fetcher.mock.calls.filter(([, init]) => (init.method ?? 'GET').toUpperCase() !== 'GET')).toHaveLength(0);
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

test('hidden Workspace does not read the source list until an explicit refresh', async () => {
  Object.defineProperty(document, 'hidden', { configurable: true, value: true });
  const fetcher = installFetch(path => path.endsWith('/sources') ? response({ sources: [sourceFixture('source-visible')], has_more: false }) : undefined);
  const view = render(<Workspace {...props()} />);
  await screen.findByText(/来源列表需要重新核对/);
  expect(fetcher.mock.calls.filter(([path]) => String(path).endsWith('/sources'))).toHaveLength(0);
  fireEvent.click(screen.getByText('高级操作：完整 TXT / Markdown 快照导入'));
  fireEvent.change(screen.getByLabelText(/选择 TXT \/ Markdown 文件批次/), { target: { files: [syntheticFile('source-visible.txt')] } });
  const sourceId = await screen.findByLabelText('来源 ID · 1');
  fireEvent.change(sourceId, { target: { value: 'source-visible' } });
  expect((screen.getByRole('button', { name: '提交完整批次' }) as HTMLButtonElement).disabled).toBe(true);
  setVisibility(false);
  expect(fetcher.mock.calls.filter(([path]) => String(path).endsWith('/sources'))).toHaveLength(0);
  fireEvent.click(screen.getByRole('button', { name: '刷新来源' }));
  const remove = await screen.findByRole('button', { name: '移除来源 source-visible' }) as HTMLButtonElement;
  await waitFor(() => expect(remove.disabled).toBe(false));
  expect((screen.getByRole('button', { name: '提交完整批次' }) as HTMLButtonElement).disabled).toBe(false);
  expect(fetcher.mock.calls.filter(([path]) => String(path).endsWith('/sources'))).toHaveLength(1);
  view.unmount(); setVisibility(false);
});

test('source-list reads cancel on hide, discard late data, and recover only after explicit refresh', async () => {
  Object.defineProperty(document, 'hidden', { configurable: true, value: false });
  const late = deferred<Response>(); let reads = 0;
  const fetcher = installFetch(path => {
    if (!String(path).endsWith('/sources')) return undefined;
    reads++;
    if (reads === 1) return response({ sources: [sourceFixture('source-current')], has_more: false });
    if (reads === 2) return late.promise;
    return response({ sources: [sourceFixture('source-refreshed')], has_more: false });
  });
  const view = render(<Workspace {...props()} />);
  await screen.findByRole('button', { name: '移除来源 source-current' });
  fireEvent.click(screen.getByRole('button', { name: '刷新来源' }));
  await waitFor(() => expect(reads).toBe(2));
  const readSignal = fetcher.mock.calls.filter(([path]) => String(path).endsWith('/sources'))[1][1].signal as AbortSignal;
  setVisibility(true);
  expect(readSignal.aborted).toBe(true);
  expect(screen.queryByRole('button', { name: '移除来源 source-current' })).toBeNull();
  await act(async () => late.resolve(response({ sources: [sourceFixture('source-late')], has_more: false })));
  expect(screen.queryByRole('button', { name: '移除来源 source-late' })).toBeNull();
  setVisibility(false);
  expect(reads).toBe(2);
  fireEvent.click(screen.getByRole('button', { name: '刷新来源' }));
  await screen.findByRole('button', { name: '移除来源 source-refreshed' });
  expect(reads).toBe(3);
  view.unmount(); setVisibility(false);
});

test('a source change during explicit recovery forces a follow-up read before unlocking', async () => {
  Object.defineProperty(document, 'hidden', { configurable: true, value: false });
  const recovery = deferred<Response>(), followUp = deferred<Response>(); let reads = 0;
  installFetch(path => {
    if (!String(path).endsWith('/sources')) return undefined;
    reads++;
    if (reads === 1) return response({ sources: [sourceFixture('source-current')], has_more: false });
    if (reads === 2) return recovery.promise;
    return followUp.promise;
  });
  const view = render(<Workspace {...props()} />);
  await screen.findByRole('button', { name: '移除来源 source-current' });
  fireEvent.click(screen.getByText('高级操作：完整 TXT / Markdown 快照导入'));
  fireEvent.change(screen.getByLabelText(/选择 TXT \/ Markdown 文件批次/), { target: { files: [syntheticFile('source-stale.txt')] } });
  const sourceId = await screen.findByLabelText('来源 ID · 1');
  fireEvent.change(sourceId, { target: { value: 'source-stale' } });
  setVisibility(true); setVisibility(false);
  fireEvent.click(screen.getByRole('button', { name: '刷新来源' }));
  await waitFor(() => expect(reads).toBe(2));
  fireEvent.click(screen.getByRole('button', { name: '合成索引完成通知' }));
  await act(async () => recovery.resolve(response({ sources: [sourceFixture('source-stale')], has_more: false })));
  await waitFor(() => expect(reads).toBe(3));
  expect((screen.getByRole('button', { name: '移除来源 source-stale' }) as HTMLButtonElement).disabled).toBe(true);
  expect((screen.getByRole('button', { name: '提交完整批次' }) as HTMLButtonElement).disabled).toBe(true);
  expect((screen.getByRole('button', { name: '刷新来源' }) as HTMLButtonElement).disabled).toBe(true);
  await act(async () => followUp.resolve(response({ sources: [sourceFixture('source-fresh')], has_more: false })));
  const remove = await screen.findByRole('button', { name: '移除来源 source-fresh' }) as HTMLButtonElement;
  await waitFor(() => expect(remove.disabled).toBe(false));
  expect(screen.queryByRole('button', { name: '移除来源 source-stale' })).toBeNull();
  view.unmount(); setVisibility(false);
});

test('returning from privacy settings refreshes the cleared source snapshot', async () => {
  Object.defineProperty(document, 'hidden', { configurable: true, value: false });
  let reads = 0;
  const fetcher = installFetch(path => {
    if (!String(path).endsWith('/sources')) return undefined;
    reads++;
    return response({ sources: [sourceFixture(`source-${reads}`)], has_more: false });
  });
  render(<Workspace {...props()} />);
  await screen.findByRole('button', { name: '移除来源 source-1' });
  fireEvent.click(screen.getByRole('button', { name: '主题隐私清除' }));
  fireEvent.click(screen.getByRole('button', { name: '资料与检索' }));
  await screen.findByRole('button', { name: '移除来源 source-2' });
  expect(reads).toBe(2);
  expect(fetcher.mock.calls.filter(([path]) => String(path).endsWith('/sources'))).toHaveLength(2);
});

test('privacy navigation preserves manual refresh required after a hidden-page recovery', async () => {
  Object.defineProperty(document, 'hidden', { configurable: true, value: true });
  const fetcher = installFetch(path => path.endsWith('/sources') ? response({ sources: [sourceFixture('source-recovered')], has_more: false }) : undefined);
  render(<Workspace {...props()} />);
  await screen.findByText(/来源列表需要重新核对/);
  setVisibility(false);
  fireEvent.click(screen.getByRole('button', { name: '主题隐私清除' }));
  fireEvent.click(screen.getByRole('button', { name: '资料与检索' }));
  expect(fetcher.mock.calls.filter(([path]) => String(path).endsWith('/sources'))).toHaveLength(0);
  expect(screen.getByText(/来源列表需要重新核对/)).toBeTruthy();
  expect(screen.queryByText(/当前主题暂无来源|当前已核对/)).toBe(null);
  fireEvent.click(screen.getByRole('button', { name: '刷新来源' }));
  await screen.findByRole('button', { name: '移除来源 source-recovered' });
  expect(fetcher.mock.calls.filter(([path]) => String(path).endsWith('/sources'))).toHaveLength(1);
});

test('hiding the page cancels source reads without cancelling a removal write', async () => {
  Object.defineProperty(document, 'hidden', { configurable: true, value: false });
  const removal = deferred<Response>(), sourceRefresh = deferred<Response>(); let removalSignal!: AbortSignal; let sourceReads = 0;
  const fetcher = installFetch((path, init) => {
    if (path.endsWith('/sources')) {
      sourceReads++;
      return sourceReads === 1 ? response({ sources: [sourceFixture('source-write')], has_more: false }) : sourceRefresh.promise;
    }
    if (path.endsWith('/remove')) { removalSignal = init.signal!; return removal.promise; }
    return undefined;
  });
  const view = render(<Workspace {...props()} />);
  const remove = await screen.findByRole('button', { name: '移除来源 source-write' }) as HTMLButtonElement;
  await waitFor(() => expect(remove.disabled).toBe(false));
  fireEvent.click(remove);
  fireEvent.click(screen.getByRole('button', { name: '确认移除此来源' }));
  await waitFor(() => expect(removalSignal).toBeTruthy());
  fireEvent.click(screen.getByRole('button', { name: '刷新来源' }));
  await waitFor(() => expect(sourceReads).toBe(2));
  const sourceReadSignal = fetcher.mock.calls.filter(([path]) => String(path).endsWith('/sources'))[1][1].signal as AbortSignal;
  setVisibility(true);
  expect(sourceReadSignal.aborted).toBe(true);
  expect(removalSignal.aborted).toBe(false);
  expect(fetcher.mock.calls.filter(([path]) => String(path).endsWith('/remove'))).toHaveLength(1);
  await act(async () => removal.resolve(response({ invalid: true })));
  await act(async () => sourceRefresh.resolve(response({ sources: [sourceFixture('source-late')], has_more: false })));
  view.unmount(); setVisibility(false);
});
