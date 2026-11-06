import { act, fireEvent, render, screen } from '@testing-library/react';
import { expect, test } from 'vitest';
import { Api } from '../../apps/client/src/api';
import type { SearchResult } from '../../apps/client/src/contracts';
import { parseRelations, validSearch } from '../../apps/client/src/Relations';
import { SearchPanel } from '../../apps/client/src/SearchPanel';
import { deferred, installFetch, response } from '../../apps/client/src/test-utils';
import wire from './reviewer-wire.json';

const search = wire.search as SearchResult;
const graph = wire.relations;
const q1 = graph.edges[0].quote;
const label = '查看候选原文声明的关系';
const clone = <T,>(v: T): T => structuredClone(v);
function mount() {
  const api = new Api('reviewer-synthetic', () => {});
  const view = render(<SearchPanel api={api} topicId="topic-a" />);
  return { api, view };
}
async function query(value = '资料室') {
  fireEvent.change(screen.getByLabelText('检索内容'), { target: { value } });
  fireEvent.click(screen.getByRole('button', { name: /检索候选/ }));
  await screen.findByRole('button', { name: label });
}
function relations() { fireEvent.click(screen.getByRole('button', { name: label })); }
function shown() { return screen.queryByRole('heading', { name: '候选原文声明的关系' }); }
const invalidGraphs: [string, (g: typeof graph) => void][] = [
  ['foreign topic', g => { g.topic_id = 'topic-b'; }],
  ['wrong profile', g => { g.snapshot.profile_id = 'forged'; }],
  ['wrong generation', g => { g.snapshot.generation_id = '22345678-abcd-1234-abcd-123456789abc'; }],
  ['index ABA', g => { g.snapshot.index_revision += 2; }],
  ['data ABA', g => { g.snapshot.data_revision += 2; }],
  ['wrong source', g => { g.edges[0].source_id = 'source-b'; }],
  ['wrong version', g => { g.edges[0].version_sha256 = 'f'.repeat(64); }],
  ['unknown chunk', g => { g.edges[0].chunk_id = 'f'.repeat(64); }],
  ['UTF16 instead of codepoints', g => { g.edges[0].start++; g.edges[0].end++; }],
  ['start outside candidate', g => { g.edges[0].start = 0; }],
  ['end outside candidate', g => { g.edges[0].end = 250000; }],
  ['zero span', g => { g.edges[0].end = g.edges[0].start; }],
  ['fractional span', g => { g.edges[0].start += 0.5; }],
  ['quote forged', g => { g.edges[0].quote = '伪造'; }],
  ['field forged', g => { g.edges[0].subject = '伪造'; }],
  ['self-loop forged', g => { g.edges[0].object = g.edges[0].subject; }],
  ['duplicate edge', g => { g.edges.push(clone(g.edges[0])); }],
  ['duplicate overlapping citation', g => { const e = clone(g.edges[0]); e.chunk_id = search.evidence[1].chunk_id; g.edges.push(e); }],
  ['duplicate path', g => { g.paths.push([0, 1]); }],
  ['path index outside graph', g => { g.paths = [[0, 2]]; }],
  ['path direction reversed', g => { g.paths = [[1, 0]]; }],
  ['path three edges', g => { g.paths = [[0, 1, 0]]; }],
  ['too many edges', g => { g.edges = Array.from({ length: 17 }, () => clone(g.edges[0])); }],
  ['too many paths', g => { g.paths = Array.from({ length: 13 }, () => [0, 1]); }],
];

test('actual ASGI search and relation JSON accepted, with Unicode overlap citation', async () => {
  expect(validSearch(wire.search)).toBe(true);
  expect(parseRelations(graph, 'topic-a', search)?.edges).toHaveLength(2);
  const fetcher = installFetch(path => path.endsWith('/search') ? response(search) : response(graph));
  mount(); await query(); relations();
  await screen.findByRole('heading', { name: '候选原文声明的关系' });
  expect(screen.getByText(/Unicode 码点 \[28,/).textContent).toContain(graph.edges[0].version_sha256);
  expect(screen.getByText('青岚资料室 → 位于 → 书林路 → 属于 → 城区')).toBeTruthy();
  expect(JSON.parse(String(fetcher.mock.calls[1][1].body))).toEqual(wire.request);
  expect(screen.getByRole('link', { name: '关系 1' }).getAttribute('href')).toBe('#relation-edge-0');
});

test.each(invalidGraphs)('rejects forged relation: %s', (_name, mutate) => {
  const g = clone(graph); mutate(g);
  expect(parseRelations(g, 'topic-a', search)).toBeNull();
});

test('duplicate candidate is rejected before relation use', () => {
  const s = clone(search); s.evidence.push(clone(s.evidence[0]));
  expect(validSearch(s)).toBe(false);
});

test.each(['\t', '\u200b', '\u2028', '\u2029', '｜', '【', '】'])('forbidden marker content %j cannot render', c => {
  const g = clone(graph), s = clone(search);
  const quote = `【关系：A${c}｜在｜B】`;
  s.evidence = [{ ...s.evidence[0], text: quote, start: 0, end: Array.from(quote).length }];
  g.edges = [{ ...g.edges[0], subject: `A${c}`, predicate: '在', object: 'B', quote, start: 0, end: Array.from(quote).length }];
  g.paths = [];
  expect(parseRelations(g, 'topic-a', s)).toBeNull();
});

test.each(['query', 'topic', 'query ABA', 'count', 'unmount'])('late relation JSON ignored after %s', async mode => {
  const pendingJSON = deferred<unknown>(), entered = deferred<void>();
  installFetch(path => path.endsWith('/search') ? response(search) : Object.assign(response({}), {
    json: () => { entered.resolve(); return pendingJSON.promise; },
  }));
  const { api, view } = mount(); await query(); relations(); await entered.promise;
  if (mode === 'query' || mode === 'query ABA') {
    fireEvent.change(screen.getByLabelText('检索内容'), { target: { value: '新查询' } });
    if (mode === 'query ABA') fireEvent.change(screen.getByLabelText('检索内容'), { target: { value: '资料室' } });
  } else if (mode === 'topic') view.rerender(<SearchPanel api={api} topicId="topic-b" />);
  else if (mode === 'count') fireEvent.change(screen.getByLabelText('候选数量'), { target: { value: '3' } });
  else view.unmount();
  await act(async () => pendingJSON.resolve(graph));
  expect(shown()).toBeNull();
  expect(screen.queryByText(search.evidence[0].text)).toBeNull();
  if (mode !== 'unmount') expect(screen.queryByText('正在核验当前候选的关系声明…')).toBeNull();
});

test.each([200, 409])('late old status %s cannot overwrite or clear a newer successful query', async oldStatus => {
  const old = deferred<Response>(); let calls = 0;
  installFetch(path => path.endsWith('/search') ? response(search) : ++calls === 1 ? old.promise : response(graph));
  mount(); await query(); relations();
  await query('第二次查询'); relations();
  await screen.findByRole('heading', { name: '候选原文声明的关系' });
  await act(async () => old.resolve(response(oldStatus === 200 ? graph : wire.stale, oldStatus)));
  expect(shown()).toBeTruthy();
  expect(screen.queryByText(/旧正文已清除/)).toBeNull();
  expect(screen.queryByRole('alert')).toBeNull();
});

test.each([409, 410])('already displayed relations and all candidate bodies clear on status %s', async status => {
  let calls = 0;
  installFetch(path => path.endsWith('/search') ? response(search) : ++calls === 1 ? response(graph) : response(wire.stale, status));
  mount(); await query(); relations();
  await screen.findByRole('heading', { name: '候选原文声明的关系' });
  relations(); await screen.findByText(/旧正文已清除/);
  expect(shown()).toBeNull();
  expect(screen.queryByText(search.evidence[0].text)).toBeNull();
  expect(screen.queryByText(q1)).toBeNull();
  expect(screen.queryByRole('button', { name: label })).toBeNull();
});

test('resolve expiry after displaying relations also clears graph and old sources', async () => {
  installFetch(path => path.endsWith('/search') ? response(search) : path.endsWith('/relations') ? response(graph) : response(wire.stale, 409));
  mount(); await query(); relations();
  await screen.findByRole('heading', { name: '候选原文声明的关系' });
  fireEvent.click(screen.getAllByRole('button', { name: '核验并选用此证据' })[0]);
  await screen.findByText(/旧正文已清除/);
  expect(shown()).toBeNull(); expect(screen.queryByText(search.evidence[0].text)).toBeNull();
});

test('resolve takes over a pending relation; late graph cannot reappear', async () => {
  const pending = deferred<Response>();
  installFetch(path => path.endsWith('/search') ? response(search) : path.endsWith('/relations') ? pending.promise : response({
    schema_version: 1, snapshot: search.snapshot, evidence: search.evidence.map(({ score: _score, ...e }) => e), missing_chunk_ids: [],
  }));
  mount(); await query(); relations();
  fireEvent.click(screen.getAllByRole('button', { name: '核验并选用此证据' })[0]);
  await screen.findByRole('heading', { name: '本次核验通过的原文' });
  await act(async () => pending.resolve(response(graph)));
  expect(shown()).toBeNull();
  expect(screen.getByRole('heading', { name: '本次核验通过的原文' })).toBeTruthy();
});
