import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { expect, test } from 'vitest';
import { Api } from './api';
import { SearchPanel } from './SearchPanel';
import { parseEntityRelations } from './EntityRelations';
import { deferred, evidence, installFetch, response, searchResult } from './test-utils';

const q1 = '【关系：甲｜连接｜乙】', q2 = '【关系：乙｜属于｜丙】';
const text = `😀${q1}${q2}`;
const fragment = { ...evidence, text, start: 10, end: 10 + Array.from(text).length };
const edge = (subject: string, predicate: string, object: string, quote: string, start: number) => ({ subject, predicate, object, quote, start, end: start + Array.from(quote).length, chunk_id: fragment.chunk_id, source_id: fragment.source_id, version_sha256: fragment.version_sha256 });
const edges = [edge('甲', '连接', '乙', q1, 11), edge('乙', '属于', '丙', q2, 11 + Array.from(q1).length)];
const receipt = { schema_version: 1, topic_id: 'topic-a', entity: '甲', direction: 'outgoing', snapshot: searchResult.snapshot, edges, paths: [[0, 1]], truncated: false, evidence: [fragment] };
const api = () => new Api('synthetic', () => {});
function request(name = '甲') { fireEvent.change(screen.getByLabelText('实体名称'), { target: { value: name } }); fireEvent.click(screen.getByRole('button', { name: '查询实体关系' })); }
function pageVisibility(hidden: boolean) {
  act(() => {
    Object.defineProperty(document, 'hidden', { configurable: true, value: hidden });
    document.dispatchEvent(new Event('visibilitychange'));
  });
}

test('explicit independent query displays evidence and path, and supports incoming', async () => {
  const fetcher = installFetch(() => response(receipt)); render(<SearchPanel api={api()} topicId="topic-a" />); expect(fetcher).not.toHaveBeenCalled(); request(' 甲 ');
  await screen.findByText(q1); expect(JSON.parse(String(fetcher.mock.calls[0][1].body))).toEqual({ entity: '甲', direction: 'outgoing' });
  expect(String(fetcher.mock.calls[0][0])).toContain('/topics/topic-a/relations/explore');
  expect(screen.getByText('直接关系 ·')).toBeTruthy(); expect(screen.getByText('两跳关系 ·')).toBeTruthy();
  expect(screen.getByText(/甲 → 连接 → 乙 → 属于 → 丙/)).toBeTruthy(); expect(screen.getByText(new RegExp(`版本 ${fragment.version_sha256}.*\\[11,`))).toBeTruthy();
  expect(parseEntityRelations({ ...receipt, entity: '丙', direction: 'incoming' }, 'topic-a', '丙', 'incoming')).not.toBeNull();
});

test.each([
  { ...receipt, topic_id: 'other' }, { ...receipt, entity: '乙' }, { ...receipt, direction: 'incoming' },
  { ...receipt, snapshot: { ...receipt.snapshot, index_revision: -1 } }, { ...receipt, extra: 1 },
  { ...receipt, evidence: [{ ...fragment, score: 0 }] }, { ...receipt, evidence: [fragment, fragment] },
  { ...receipt, evidence: [{ ...fragment, text: '伪造' }] }, { ...receipt, evidence: [] },
  { ...receipt, edges: [{ ...edges[0], version_sha256: 'b'.repeat(64) }] },
  { ...receipt, edges: [{ ...edges[0], quote: '伪造' }] }, { ...receipt, edges: [edges[1]], paths: [] },
  { ...receipt, paths: [[1, 0]] }, { ...receipt, paths: [[0, 1], [0, 1]] },
  { ...receipt, edges: Array(17).fill(edges[0]) }, { ...receipt, paths: Array(13).fill([0, 1]) },
  { ...receipt, evidence: [fragment, { ...fragment, chunk_id: 'c'.repeat(64) }] },
])('rejects invalid receipt %#', invalid => { expect(parseEntityRelations(invalid, 'topic-a', '甲', 'outgoing')).toBeNull(); });

test('empty and truncated results and an unmaterialized index are explained', async () => {
  let notReady = false; installFetch(() => notReady ? response({ error: { code: 'relation_index_not_ready' } }, 409) : response({ ...receipt, edges: [], paths: [], evidence: [], truncated: true }));
  render(<SearchPanel api={api()} topicId="topic-a" />); request(); await screen.findByText(/当前主题中没有可展示的关系声明/); expect(screen.getByText(/结果达到上限/)).toBeTruthy();
  notReady = true; fireEvent.click(screen.getByRole('button', { name: '查询实体关系' })); await screen.findByRole('alert'); expect(screen.getByText(/重建当前主题索引/)).toBeTruthy();
});

test.each(['entity', 'direction', 'topic', 'refresh'])('%s change discards late response', async change => {
  const pending = deferred<Response>(); installFetch(() => pending.promise);
  const client = api(); const view = render(<SearchPanel key="old" api={client} topicId="topic-a" />); request();
  if (change === 'entity') fireEvent.change(screen.getByLabelText('实体名称'), { target: { value: '' } });
  if (change === 'direction') fireEvent.change(screen.getByLabelText('关系方向'), { target: { value: 'incoming' } });
  if (change === 'topic') view.rerender(<SearchPanel key="old" api={client} topicId="topic-b" />);
  if (change === 'refresh') view.rerender(<SearchPanel key="new" api={client} topicId="topic-a" />);
  await act(async () => pending.resolve(response(receipt))); expect(screen.queryByText(q1)).toBeNull();
});

test('candidate and entity views keep separate anchors', async () => {
  const candidate = { ...fragment, score: 0.8 };
  const candidateReceipt = { schema_version: 1, topic_id: 'topic-a', snapshot: receipt.snapshot, edges, paths: [[0, 1]], truncated: false };
  installFetch(path => path.endsWith('/search') ? response({ ...searchResult, evidence: [candidate] }) : path.endsWith('/explore') ? response(receipt) : response(candidateReceipt));
  render(<SearchPanel api={api()} topicId="topic-a" />); request(); await screen.findByText(q1);
  fireEvent.change(screen.getByLabelText('检索内容'), { target: { value: '甲' } }); fireEvent.click(screen.getByRole('button', { name: /检索候选/ }));
  await screen.findByText(text); fireEvent.click(screen.getByRole('button', { name: '查看候选原文声明的关系' }));
  const cv = await screen.findByRole('region', { name: '候选原文声明的关系' }); const ev = screen.getByRole('region', { name: '实体原文声明的关系' });
  expect(within(cv).getByRole('link', { name: '关系 1' }).getAttribute('href')).toBe('#relation-edge-0');
  expect(within(ev).getByRole('link', { name: '关系 1' }).getAttribute('href')).toBe('#entity-relation-edge-0');
  const ids = Array.from(document.querySelectorAll('[id]'), el => el.id); expect(new Set(ids).size).toBe(ids.length);
});

test.each([409, 410])('status %s clears previous result', async status => {
  let stale = false;
  installFetch(() => stale ? response({ error: { code: 'snapshot_changed' } }, status) : response(receipt));
  render(<SearchPanel api={api()} topicId="topic-a" />); request(); await screen.findByText(q1);
  stale = true; fireEvent.click(screen.getByRole('button', { name: '查询实体关系' }));
  await screen.findByRole('alert'); expect(screen.queryByText(q1)).toBeNull();
});

test('direction change clears displayed result and sends incoming query only on submit', async () => {
  const incoming = { ...receipt, entity: '丙', direction: 'incoming' };
  const fetcher = installFetch((_path, init) => response(JSON.parse(String(init?.body)).direction === 'incoming' ? incoming : receipt));
  render(<SearchPanel api={api()} topicId="topic-a" />); request(); await screen.findByText(q1);
  fireEvent.change(screen.getByLabelText('实体名称'), { target: { value: '丙' } });
  fireEvent.change(screen.getByLabelText('关系方向'), { target: { value: 'incoming' } });
  expect(screen.queryByText(q1)).toBeNull(); expect(fetcher).toHaveBeenCalledTimes(1);
  fireEvent.click(screen.getByRole('button', { name: '查询实体关系' })); await screen.findByText(q1);
  expect(JSON.parse(String(fetcher.mock.calls[1][1].body))).toEqual({ entity: '丙', direction: 'incoming' });
});

test('initially hidden entity query waits; hidden in-flight query clears and requires explicit retry', async () => {
  const pending = deferred<Response>(); let calls = 0;
  const fetcher = installFetch(() => { calls++; return calls === 1 ? pending.promise : response(receipt); });
  pageVisibility(true); render(<SearchPanel api={api()} topicId="topic-a" />);
  expect(fetcher).not.toHaveBeenCalled();
  expect((screen.getByRole('button', { name: '查询实体关系' }) as HTMLButtonElement).disabled).toBe(true);
  pageVisibility(false);
  expect(fetcher).not.toHaveBeenCalled();

  request('甲');
  await waitFor(() => expect(calls).toBe(1));
  const signal = fetcher.mock.calls[0][1].signal!;
  pageVisibility(true);
  expect(signal.aborted).toBe(true);
  expect((screen.getByLabelText('实体名称') as HTMLInputElement).value).toBe('甲');
  expect(screen.getByText(/请返回前台后显式重新查询/)).toBeTruthy();
  await act(async () => pending.resolve(response(receipt)));
  expect(screen.queryByText(q1)).toBeNull();
  expect(screen.queryByRole('alert')).toBeNull();
  pageVisibility(false);
  expect(calls).toBe(1);

  fireEvent.click(screen.getByRole('button', { name: '查询实体关系' }));
  await screen.findByText(q1);
  expect(calls).toBe(2);
  pageVisibility(false);
});

test('hiding after entity results are visible clears the snapshot and preserves incoming query inputs', async () => {
  const incoming = { ...receipt, entity: '丙', direction: 'incoming' };
  const fetcher = installFetch(() => response(incoming));
  render(<SearchPanel api={api()} topicId="topic-a" />);
  fireEvent.change(screen.getByLabelText('实体名称'), { target: { value: '丙' } });
  fireEvent.change(screen.getByLabelText('关系方向'), { target: { value: 'incoming' } });
  fireEvent.click(screen.getByRole('button', { name: '查询实体关系' }));
  await screen.findByText(q1);
  expect(fetcher).toHaveBeenCalledTimes(1);

  pageVisibility(true);
  expect(screen.queryByText(q1)).toBeNull();
  expect(screen.queryByText(/查询快照/)).toBeNull();
  expect((screen.getByLabelText('实体名称') as HTMLInputElement).value).toBe('丙');
  expect((screen.getByLabelText('关系方向') as HTMLSelectElement).value).toBe('incoming');
  pageVisibility(false);
  expect(fetcher).toHaveBeenCalledTimes(1);
  expect(screen.getByText(/请返回前台后显式重新查询/)).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: '查询实体关系' }));
  await screen.findByText(q1);
  expect(fetcher).toHaveBeenCalledTimes(2);
  expect(JSON.parse(String(fetcher.mock.calls[1][1].body))).toEqual({ entity: '丙', direction: 'incoming' });
  pageVisibility(false);
});
