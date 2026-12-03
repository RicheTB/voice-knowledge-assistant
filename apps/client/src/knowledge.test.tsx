import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, expect, test, vi } from 'vitest';
import { Api } from './api';
import { KnowledgePanel } from './KnowledgePanel';
import { knowledgeProposals } from './knowledge-contracts';
import type { KnowledgeProposal } from './knowledge-contracts';
import { deferred, installFetch, response } from './test-utils';

const topic = 'topic-a';
const proposalId = '12345678-1234-4234-8234-123456789012';
const proposal: KnowledgeProposal = {
  proposal_id: proposalId, topic_id: topic,
  generation_id: '22345678-1234-4234-8234-123456789012',
  source_id: 'source-one', version_sha256: 'a'.repeat(64), chunk_id: 'b'.repeat(64),
  start: 0, end: 11, subject: '甲', predicate: '位于', object: '乙',
  quote: '【关系：甲｜位于｜乙】', valid_from: null, valid_until: null,
  status: 'pending', version: 1, evidence_current: true, conflicts_with: [],
  created_at: '2026-11-26T00:00:00Z', reviewed_at: null,
};
const listPath = `/v1/topics/${topic}/knowledge-proposals`;

beforeEach(() => { Object.defineProperty(document, 'hidden', { configurable: true, value: false }); });
function visibility(hidden: boolean) {
  Object.defineProperty(document, 'hidden', { configurable: true, value: hidden });
  act(() => document.dispatchEvent(new Event('visibilitychange')));
}

test('knowledge proposal response rejects cross-topic, malformed, and dangling conflict data', () => {
  expect(() => knowledgeProposals({ topic_id: 'topic-b', proposals: [] }, topic)).toThrow();
  expect(() => knowledgeProposals({ topic_id: topic, proposals: [{ ...proposal, end: 13 }] }, topic)).toThrow();
  expect(() => knowledgeProposals({ topic_id: topic, proposals: [{ ...proposal, conflicts_with: ['32345678-1234-4234-8234-123456789012'] }] }, topic)).toThrow();
});

test('knowledge review requires explicit import and submits a versioned decision', async () => {
  let rows = [proposal];
  const fetcher = installFetch((path, init) => {
    if (path === listPath && init.method === 'GET') return response({ topic_id: topic, proposals: rows });
    if (path === `${listPath}/import` && init.method === 'POST') {
      return response({ created_count: 0, existing_count: 1 });
    }
    if (path === `${listPath}/${proposalId}/review` && init.method === 'POST') {
      rows = [{ ...proposal, status: 'accepted', version: 2, valid_from: '2026-01-01T00:00:00Z', reviewed_at: '2026-11-26T00:00:00Z' }];
      return response({ proposal_id: proposalId, status: 'accepted', version: 2 });
    }
  });
  render(<KnowledgePanel api={new Api('synthetic', vi.fn())} topicId={topic} />);
  await screen.findByText('甲 · 位于 · 乙');
  expect(screen.queryByText(/尚无候选/)).toBeNull();
  expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(0);

  fireEvent.click(screen.getByRole('button', { name: '从当前索引生成候选' }));
  await screen.findByText('已按当前主题状态完成只读核对。');
  expect(fetcher.mock.calls.filter(([path, init]) => path === `${listPath}/import` && init.method === 'POST')).toHaveLength(1);
  expect(rows).toHaveLength(1);

  fireEvent.change(screen.getByLabelText('生效日期（可选）'), { target: { value: '2026-01-01' } });
  fireEvent.click(screen.getByRole('button', { name: '接受此提案' }));
  await screen.findByText('已接受');
  const review = fetcher.mock.calls.find(([path, init]) => String(path).endsWith('/review') && init.method === 'POST');
  expect(review).toBeDefined();
  expect(JSON.parse(String(review![1].body))).toEqual({
    decision: 'accepted', expected_version: 1, valid_from: '2026-01-01T00:00:00Z', valid_until: null,
  });
  expect(screen.getByText(/提案状态版本 2/)).toBeTruthy();
});

test('unknown review result locks writes until a read-only refresh confirms the current state', async () => {
  let reads = 0;
  let posts = 0;
  installFetch((path, init) => {
    if (path === listPath && init.method === 'GET') {
      reads++;
      return response({ topic_id: topic, proposals: [proposal] });
    }
    if (String(path).endsWith('/review') && init.method === 'POST') {
      posts++;
      return Promise.reject(new TypeError('synthetic lost response'));
    }
  });
  render(<KnowledgePanel api={new Api('synthetic', vi.fn())} topicId={topic} />);
  await screen.findByText('甲 · 位于 · 乙');
  fireEvent.click(screen.getByRole('button', { name: '接受此提案' }));
  await screen.findByText(/请刷新候选列表核对结果/);
  expect(posts).toBe(1);
  expect((screen.getByRole('button', { name: '接受此提案' }) as HTMLButtonElement).disabled).toBe(true);

  fireEvent.click(screen.getByRole('button', { name: '刷新候选' }));
  await waitFor(() => expect(reads).toBe(2));
  await screen.findByText('甲 · 位于 · 乙');
  expect(posts).toBe(1);
});

test('initially hidden knowledge review waits for an explicit foreground refresh', async () => {
  Object.defineProperty(document, 'hidden', { configurable: true, value: true });
  const fetcher = installFetch(path => path === listPath ? response({ topic_id: topic, proposals: [] }) : undefined);
  render(<KnowledgePanel api={new Api('synthetic', vi.fn())} topicId={topic} />);
  expect(fetcher).not.toHaveBeenCalled();
  expect(screen.queryByText(/尚无候选/)).toBeNull();

  visibility(false);
  await act(async () => {});
  expect(fetcher).not.toHaveBeenCalled();
  expect(screen.queryByText(/尚无候选/)).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: '刷新候选' }));
  await screen.findByText(/尚无候选/);
  expect(fetcher.mock.calls.filter(([path, init]) => path === listPath && init.method === 'GET')).toHaveLength(1);
});

test('announces an empty proposal list only after the initial read succeeds', async () => {
  const pending = deferred<Response>();
  installFetch(path => path === listPath ? pending.promise : undefined);
  render(<KnowledgePanel api={new Api('synthetic', vi.fn())} topicId={topic} />);
  expect(screen.queryByText(/尚无候选/)).toBeNull();

  await act(async () => {
    pending.resolve(response({ topic_id: topic, proposals: [] }));
    await pending.promise;
  });
  const empty = await screen.findByText(/先在资料中使用显式关系标记/);
  expect(empty.closest('[role="status"]')).toBeTruthy();
  expect(screen.getAllByRole('status')).toHaveLength(1);
});

test('empty mutation readback has one explicit status announcement', async () => {
  let reads = 0;
  installFetch((path, init) => {
    if (path === listPath && init.method === 'GET') {
      reads++;
      return response({ topic_id: topic, proposals: reads === 1 ? [proposal] : [] });
    }
    if (path === `${listPath}/import` && init.method === 'POST') return response({ created_count: 0, existing_count: 0 });
  });
  render(<KnowledgePanel api={new Api('synthetic', vi.fn())} topicId={topic} />);
  await screen.findByText('甲 · 位于 · 乙');
  fireEvent.click(screen.getByRole('button', { name: '从当前索引生成候选' }));

  const status = await screen.findByText('已核对当前主题状态：尚无候选。');
  expect(status.closest('[role="status"]')).toBeTruthy();
  expect(screen.getAllByRole('status')).toHaveLength(1);
  const guidance = screen.getByText(/先在资料中使用显式关系标记/);
  expect(guidance.closest('[role="status"]')).toBeNull();
});

test('hiding cancels a proposal read and ignores a late response until manual refresh', async () => {
  const late = deferred<Response>(); let signal!: AbortSignal; let reads = 0;
  installFetch((path, init) => {
    if (path !== listPath || init.method !== 'GET') return undefined;
    reads++; signal = init.signal!;
    return reads === 1 ? late.promise : response({ topic_id: topic, proposals: [proposal] });
  });
  render(<KnowledgePanel api={new Api('synthetic', vi.fn())} topicId={topic} />);
  await waitFor(() => expect(reads).toBe(1));

  visibility(true);
  expect(signal.aborted).toBe(true);
  expect(screen.queryByText('甲 · 位于 · 乙')).toBeNull();
  await act(async () => { late.resolve(response({ topic_id: topic, proposals: [proposal] })); await late.promise; });
  expect(screen.queryByText('甲 · 位于 · 乙')).toBeNull();
  expect(screen.queryByText(/正在读取当前主题候选/)).toBeNull();

  visibility(false);
  expect(reads).toBe(1);
  fireEvent.click(screen.getByRole('button', { name: '刷新候选' }));
  await screen.findByText('甲 · 位于 · 乙');
  expect(reads).toBe(2);
});

test('hiding ignores a late proposal-read rejection and keeps recovery manual', async () => {
  let reject!: (reason: unknown) => void; let reads = 0;
  const late = new Promise<Response>((_resolve, rejectPromise) => { reject = rejectPromise; });
  installFetch(path => {
    if (path !== listPath) return undefined;
    reads++;
    return reads === 1 ? late : response({ topic_id: topic, proposals: [] });
  });
  render(<KnowledgePanel api={new Api('synthetic', vi.fn())} topicId={topic} />);
  await waitFor(() => expect(reads).toBe(1));

  visibility(true);
  await act(async () => { reject(new TypeError('late synthetic failure')); await Promise.resolve(); });
  expect(screen.getByText(/页面隐藏期间已暂停候选读取/)).toBeTruthy();
  expect(screen.queryByRole('alert')).toBeNull();
  expect(screen.queryByText(/尚无候选/)).toBeNull();
  visibility(false);
  expect(reads).toBe(1);
  fireEvent.click(screen.getByRole('button', { name: '刷新候选' }));
  await screen.findByText(/尚无候选/);
  expect(reads).toBe(2);
});

test('hiding after proposals were displayed clears stale evidence and foreground does not reload', async () => {
  const fetcher = installFetch(path => path === listPath ? response({ topic_id: topic, proposals: [proposal] }) : undefined);
  render(<KnowledgePanel api={new Api('synthetic', vi.fn())} topicId={topic} />);
  await screen.findByText('甲 · 位于 · 乙');
  expect(fetcher.mock.calls.filter(([path, init]) => path === listPath && init.method === 'GET')).toHaveLength(1);

  visibility(true);
  expect(screen.queryByText('甲 · 位于 · 乙')).toBeNull();
  visibility(false);
  expect(fetcher.mock.calls.filter(([path, init]) => path === listPath && init.method === 'GET')).toHaveLength(1);
  expect(screen.getByText(/返回后请显式刷新/)).toBeTruthy();

  fireEvent.click(screen.getByRole('button', { name: '刷新候选' }));
  await screen.findByText('甲 · 位于 · 乙');
  expect(fetcher.mock.calls.filter(([path, init]) => path === listPath && init.method === 'GET')).toHaveLength(2);
});

test('failed visibility recovery stays retryable without claiming a write is uncertain', async () => {
  let reads = 0;
  installFetch(path => {
    if (path !== listPath) return undefined;
    reads++;
    if (reads === 1) return response({ topic_id: topic, proposals: [proposal] });
    if (reads === 2) return Promise.reject(new TypeError('synthetic offline'));
    return response({ topic_id: topic, proposals: [] });
  });
  render(<KnowledgePanel api={new Api('synthetic', vi.fn())} topicId={topic} />);
  await screen.findByText('甲 · 位于 · 乙');
  visibility(true); visibility(false);
  fireEvent.click(screen.getByRole('button', { name: '刷新候选' }));
  await screen.findByRole('alert');
  expect(screen.queryByText('甲 · 位于 · 乙')).toBeNull();
  expect(screen.queryByText(/尚无候选/)).toBeNull();
  expect(screen.queryByText(/写入核对仍未完成/)).toBeNull();
  expect(screen.getByText(/返回后请显式刷新/)).toBeTruthy();
  expect(reads).toBe(2);
  fireEvent.click(screen.getByRole('button', { name: '刷新候选' }));
  await screen.findByText(/尚无候选/);
  expect(reads).toBe(3);
});

test('hiding never aborts an in-flight proposal write and requires readback before another write', async () => {
  const late = deferred<Response>(); let postSignal!: AbortSignal; let posts = 0; let reads = 0;
  installFetch((path, init) => {
    if (path === listPath && init.method === 'GET') { reads++; return response({ topic_id: topic, proposals: [proposal] }); }
    if (path === `${listPath}/import` && init.method === 'POST') { posts++; postSignal = init.signal!; return late.promise; }
    return undefined;
  });
  render(<KnowledgePanel api={new Api('synthetic', vi.fn())} topicId={topic} />);
  await screen.findByText('甲 · 位于 · 乙');
  fireEvent.click(screen.getByRole('button', { name: '从当前索引生成候选' }));
  await waitFor(() => expect(posts).toBe(1));

  visibility(true);
  expect(postSignal.aborted).toBe(false);
  await act(async () => { late.resolve(response({ created_count: 0, existing_count: 1 })); await late.promise; });
  expect(posts).toBe(1);
  expect(reads).toBe(1);
  visibility(false);
  expect(reads).toBe(1);
  expect((screen.getByRole('button', { name: '从当前索引生成候选' }) as HTMLButtonElement).disabled).toBe(true);

  fireEvent.click(screen.getByRole('button', { name: '刷新候选' }));
  await screen.findByText('已按当前主题状态完成只读核对。');
  expect(posts).toBe(1);
  expect(reads).toBe(2);
  expect((screen.getByRole('button', { name: '从当前索引生成候选' }) as HTMLButtonElement).disabled).toBe(false);
});

test.each([
  { name: 'review receipt while hidden', outcome: 'success', foregroundBeforeReturn: false },
  { name: 'unknown review outcome while hidden', outcome: 'unknown', foregroundBeforeReturn: false },
  { name: 'unknown review outcome after foreground return', outcome: 'unknown', foregroundBeforeReturn: true },
] as const)('keeps review writes isolated: $name', async ({ outcome, foregroundBeforeReturn }) => {
  let resolvePost!: (value: Response) => void; let rejectPost!: (reason: unknown) => void;
  let reviewed = proposal; let posts = 0; let reads = 0; let postSignal!: AbortSignal;
  const pending = new Promise<Response>((resolve, reject) => { resolvePost = resolve; rejectPost = reject; });
  const reviewPath = `${listPath}/${proposalId}/review`;
  installFetch((path, init) => {
    if (path === listPath && init.method === 'GET') { reads++; return response({ topic_id: topic, proposals: [reviewed] }); }
    if (path === reviewPath && init.method === 'POST') { posts++; postSignal = init.signal!; return pending; }
    return undefined;
  });
  render(<KnowledgePanel api={new Api('synthetic', vi.fn())} topicId={topic} />);
  await screen.findByText('甲 · 位于 · 乙');
  fireEvent.click(screen.getByRole('button', { name: '接受此提案' }));
  await waitFor(() => expect(posts).toBe(1));

  visibility(true);
  expect(postSignal.aborted).toBe(false);
  if (foregroundBeforeReturn) visibility(false);
  await act(async () => {
    if (outcome === 'success') {
      reviewed = { ...proposal, status: 'accepted', version: 2, reviewed_at: '2026-12-03T00:00:00Z' };
      resolvePost(response({ proposal_id: proposalId, status: 'accepted', version: 2 }));
    } else rejectPost(new TypeError('synthetic lost review response'));
    await pending.catch(() => undefined);
    await Promise.resolve();
  });

  expect(reads).toBe(1);
  expect(posts).toBe(1);
  if (!foregroundBeforeReturn) visibility(false);
  expect(reads).toBe(1);
  expect((screen.getByRole('button', { name: '刷新候选' }) as HTMLButtonElement).disabled).toBe(false);
  if (outcome === 'success') await screen.findByText(/审核请求已返回/);
  else await screen.findByText(/请刷新候选列表核对结果/);

  fireEvent.click(screen.getByRole('button', { name: '刷新候选' }));
  await screen.findByText('已按当前主题状态完成只读核对。');
  expect(reads).toBe(2);
  expect(posts).toBe(1);
  if (outcome === 'success') expect(screen.getByText('已接受')).toBeTruthy();
  else expect(screen.getByRole('button', { name: '接受此提案' })).toBeTruthy();
});
