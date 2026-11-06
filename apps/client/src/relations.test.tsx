import { act, fireEvent, render, screen } from '@testing-library/react';
import { expect, test } from 'vitest';
import { Api } from './api';
import { SearchPanel } from './SearchPanel';
import { deferred, evidence, installFetch, response, searchResult } from './test-utils';

const text = '😀【关系：青岚资料室｜位于｜书林路】【关系：书林路｜属于｜城区】';
const candidate = { ...evidence, text, start: 10, end: 10 + Array.from(text).length, score: 0.8 };
const search = { ...searchResult, evidence: [candidate] };
const quote1 = '【关系：青岚资料室｜位于｜书林路】';
const quote2 = '【关系：书林路｜属于｜城区】';
const edge = (subject: string, predicate: string, object: string, quote: string, start: number) => ({ subject, predicate, object, quote, start, end: start + Array.from(quote).length, chunk_id: candidate.chunk_id, source_id: candidate.source_id, version_sha256: candidate.version_sha256 });
const relations = { schema_version: 1, topic_id: 'topic-a', snapshot: search.snapshot, edges: [edge('青岚资料室', '位于', '书林路', quote1, 11), edge('书林路', '属于', '城区', quote2, 11 + Array.from(quote1).length)], paths: [[0, 1]], truncated: false };
function mount() { return render(<SearchPanel api={new Api('synthetic', () => {})} topicId="topic-a" />); }
async function start() { fireEvent.change(screen.getByLabelText('检索内容'), { target: { value: '查询' } }); fireEvent.click(screen.getByRole('button', { name: /检索候选/ })); await screen.findByText(text); }
function request() { fireEvent.click(screen.getByRole('button', { name: '查看候选原文声明的关系' })); }
test('explicit request displays source, version, codepoint quote and two-hop path', async () => {
  const fetcher = installFetch(path => path.endsWith('/search') ? response(search) : path.endsWith('/relations') ? response(relations) : undefined);
  mount(); await start(); expect(fetcher).toHaveBeenCalledTimes(1); request();
  await screen.findByText(quote1); expect(screen.getByRole('link', { name: '关系 1' }).getAttribute('href')).toBe('#relation-edge-0');
  expect(screen.getByRole('link', { name: '关系 2' }).getAttribute('href')).toBe('#relation-edge-1');
  expect(screen.getByText('青岚资料室 → 位于 → 书林路 → 属于 → 城区')).toBeTruthy();
  expect(screen.getByText(new RegExp(`版本 ${candidate.version_sha256}.*\\[11,`))).toBeTruthy();
  expect(JSON.parse(String(fetcher.mock.calls[1][1].body))).toEqual({ snapshot: { generation_id: search.snapshot.generation_id, index_revision: 2, data_revision: 3 }, chunk_ids: [candidate.chunk_id] });
});
test.each([
  { ...relations, topic_id: 'other' },
  { ...relations, snapshot: { ...relations.snapshot, profile_id: 'other' } },
  { ...relations, edges: [{ ...relations.edges[0], source_id: 'other' }] },
  { ...relations, edges: [{ ...relations.edges[0], quote: '伪造' }] },
  { ...relations, edges: [{ ...relations.edges[0], subject: '伪造' }] },
  { ...relations, paths: [[0, 2]] },
  { ...relations, paths: [[1, 0]] },
  { ...relations, truncated: 'yes' },
])('rejects malformed or mismatched relation response %#', async invalid => {
  installFetch(path => path.endsWith('/search') ? response(search) : path.endsWith('/relations') ? response(invalid) : undefined);
  mount(); await start(); request(); await screen.findByRole('alert'); expect(screen.queryByText(quote1)).toBeNull();
});
test.each([409, 410])('status %s clears stale candidates', async status => {
  installFetch(path => path.endsWith('/search') ? response(search) : path.endsWith('/relations') ? response({ error: { code: 'stale' } }, status) : undefined);
  mount(); await start(); request(); await screen.findByText(/旧正文已清除/); expect(screen.queryByText(text)).toBeNull();
});
test('query and topic changes reject late replies', async () => {
  const pending = deferred<Response>();
  installFetch(path => path.endsWith('/search') ? response(search) : path.endsWith('/relations') ? pending.promise : undefined);
  const api = new Api('synthetic', () => {}); const view = render(<SearchPanel api={api} topicId="topic-a" />);
  await start(); request(); fireEvent.change(screen.getByLabelText('检索内容'), { target: { value: '另一查询' } });
  view.rerender(<SearchPanel api={api} topicId="topic-b" />);
  await act(async () => pending.resolve(response(relations))); expect(screen.queryByText(quote1)).toBeNull(); expect(screen.queryByText(text)).toBeNull();
});
test('malformed search candidate is rejected without rendering', async () => {
  installFetch(path => path.endsWith('/search') ? response({ ...search, evidence: [{ ...candidate, score: null }] }) : undefined);
  mount(); fireEvent.change(screen.getByLabelText('检索内容'), { target: { value: '查询' } }); fireEvent.click(screen.getByRole('button', { name: /检索候选/ }));
  await screen.findByRole('alert'); expect(screen.queryByText(text)).toBeNull();
});
test('empty and truncated result explains its scope and limits', async () => {
  installFetch(path => path.endsWith('/search') ? response(search) : path.endsWith('/relations') ? response({ ...relations, edges: [], paths: [], truncated: true }) : undefined);
  mount(); await start(); request(); await screen.findByText(/没有可展示的关系声明/);
  expect(screen.getByText(/结果达到上限/)).toBeTruthy(); expect(screen.getByText(/未显示关系不代表/)).toBeTruthy();
});
test('material refresh unmount rejects late response', async () => {
  const pending = deferred<Response>();
  installFetch(path => path.endsWith('/search') ? response(search) : path.endsWith('/relations') ? pending.promise : undefined);
  const api = new Api('synthetic', () => {}); const view = render(<SearchPanel key="old" api={api} topicId="topic-a" />);
  await start(); request(); view.rerender(<SearchPanel key="new" api={api} topicId="topic-a" />);
  await act(async () => pending.resolve(response(relations))); expect(screen.queryByText(text)).toBeNull(); expect(screen.queryByText(quote1)).toBeNull();
});
