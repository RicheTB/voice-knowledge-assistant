import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, test } from 'vitest';
import { Api } from './api';
import { SearchPanel } from './SearchPanel';
import { deferred, evidence, installFetch, response, searchResult } from './test-utils';

function mount() { render(<SearchPanel api={new Api('synthetic', () => {})} topicId="topic-a" />); }
function search(text = '研究问题') {
  fireEvent.change(screen.getByLabelText('检索内容'), { target: { value: text } });
  fireEvent.click(screen.getByRole('button', { name: /检索候选/ }));
}
function pageVisibility(hidden: boolean) {
  act(() => {
    Object.defineProperty(document, 'hidden', { configurable: true, value: hidden });
    document.dispatchEvent(new Event('visibilitychange'));
  });
}
test('empty state describes all supported source paths and waits for indexing', () => {
  installFetch(); mount();
  expect(screen.getByText('先在“采集资料”添加本地文件或指定网址，等待索引完成后再检索。')).toBeTruthy();
  expect(screen.getByText('先在“采集资料”添加本地文件或指定网址，等待索引完成后再检索。').closest('[role="status"]')).toBe(null);
});
test('zero-result search uses the existing count announcement without a second live empty state', async () => {
  const emptyResult = { ...searchResult, evidence: [] };
  installFetch(path => path.endsWith('/search') ? response(emptyResult) : undefined);
  mount(); search();
  const empty = await screen.findByText('本次没有候选片段。可调整关键词；空结果不能证明资料中没有答案。');
  expect(empty.closest('[role="status"]')).toBe(null);
  expect(screen.getByRole('status').textContent).toBe('0 条候选证据。');
});
test('query edit discards a delayed search result even if fetch ignores abort', async () => {
  const old = deferred<Response>();
  const fetcher = installFetch(path => path.endsWith('/search') ? old.promise : undefined);
  mount(); search('旧查询');
  fireEvent.change(screen.getByLabelText('检索内容'), { target: { value: '新查询' } });
  expect(fetcher.mock.calls[0][1].signal?.aborted).toBe(true);
  await act(async () => old.resolve(response(searchResult)));
  expect(screen.queryByText('合成原文')).toBe(null);
  expect((screen.getByLabelText('检索内容') as HTMLTextAreaElement).value).toBe('新查询');
});
test('search keeps keyboard focus while pending and announces the completed result count', async () => {
  const user = userEvent.setup();
  const pending = deferred<Response>();
  const fetcher = installFetch(path => path.endsWith('/search') ? pending.promise : undefined);
  mount();
  const query = screen.getByLabelText('检索内容');
  await user.tab();
  expect(document.activeElement).toBe(query);
  await user.type(query, '研究问题');
  await user.tab();
  expect(document.activeElement).toBe(screen.getByLabelText('候选数量'));
  await user.tab();
  const submit = screen.getByRole('button', { name: /检索候选/ });
  expect(document.activeElement).toBe(submit);
  const status = screen.getByRole('status');
  expect(status.textContent).toBe('');
  await user.keyboard('{Enter}');
  expect(submit.getAttribute('aria-disabled')).toBe('true');
  expect(document.activeElement).toBe(submit);
  await user.keyboard(' ');
  expect(fetcher.mock.calls.filter(([path]) => String(path).endsWith('/search'))).toHaveLength(1);
  await act(async () => pending.resolve(response(searchResult)));
  expect(status.textContent).toContain('1 条候选证据');
  expect(submit.getAttribute('aria-disabled')).toBe('false');
  expect(document.activeElement).toBe(submit);
  await user.tab();
  expect(document.activeElement).toBe(screen.getByText(/检索快照/));
});
test.each(['conflict', 'missing'])('%s resolve clears every stale candidate and selected body', async mode => {
  const fetcher = installFetch(path => {
    if (path.endsWith('/search')) return response(searchResult);
    if (path.endsWith('/resolve')) return mode === 'conflict' ? response({ error: { code: 'snapshot_changed' } }, 409) : response({ schema_version: 1, snapshot: searchResult.snapshot, evidence: [], missing_chunk_ids: [evidence.chunk_id] });
  });
  mount(); search(); await screen.findByText('合成原文');
  fireEvent.click(screen.getByRole('button', { name: '核验并选用此证据' }));
  await screen.findByText(/旧正文已清除/);
  expect(screen.queryByText('合成原文')).toBe(null);
  expect(screen.queryByText('1 条候选证据')).toBe(null);
  const resolve = fetcher.mock.calls.find(([path]) => String(path).endsWith('/resolve'))!;
  expect(JSON.parse(String(resolve[1].body))).toEqual({ snapshot: { generation_id: searchResult.snapshot.generation_id, index_revision: 2, data_revision: 3 }, chunk_ids: [evidence.chunk_id] });
});
test('every selection re-resolves, and literal HTML remains text', async () => {
  const literal = '<img src=x onerror=alert(1)><script>synthetic</script>';
  const current = { ...evidence, text: literal, end: literal.length };
  const fetcher = installFetch(path => {
    if (path.endsWith('/search')) return response({ ...searchResult, evidence: [{ ...current, score: 0.5 }] });
    if (path.endsWith('/resolve')) return response({ schema_version: 1, snapshot: searchResult.snapshot, evidence: [current], missing_chunk_ids: [] });
  });
  mount(); search(); await screen.findByText(literal);
  fireEvent.click(screen.getByRole('button', { name: '核验并选用此证据' }));
  await screen.findByRole('heading', { name: '本次核验通过的原文' });
  expect(screen.getAllByText(literal)).toHaveLength(2);
  expect(document.querySelector('img,script')).toBe(null);
  fireEvent.click(screen.getByRole('button', { name: '核验并选用此证据' }));
  await screen.findByRole('heading', { name: '本次核验通过的原文' });
  expect(fetcher.mock.calls.filter(([path]) => String(path).endsWith('/resolve'))).toHaveLength(2);
});
test('query change during slow resolve clears the selected excerpt and rejects late text', async () => {
  const old = deferred<Response>();
  installFetch(path => path.endsWith('/search') ? response(searchResult) : path.endsWith('/resolve') ? old.promise : undefined);
  mount(); search(); await screen.findByText('合成原文');
  fireEvent.click(screen.getByRole('button', { name: '核验并选用此证据' }));
  fireEvent.change(screen.getByLabelText('检索内容'), { target: { value: '后续查询' } });
  await act(async () => old.resolve(response({ schema_version: 1, snapshot: searchResult.snapshot, evidence: [evidence], missing_chunk_ids: [] })));
  expect(screen.queryByText('合成原文')).toBe(null);
  expect(screen.queryByRole('heading', { name: '本次核验通过的原文' })).toBe(null);
});

test('hiding during search clears candidates, ignores late success, and requires explicit search', async () => {
  const pending = deferred<Response>(); let searches = 0;
  const fetcher = installFetch(path => {
    if (!path.endsWith('/search')) return;
    searches++;
    return searches === 1 ? pending.promise : response(searchResult);
  });
  mount(); search('后台搜索');
  expect(fetcher.mock.calls).toHaveLength(1);
  const signal = fetcher.mock.calls[0][1].signal!;
  pageVisibility(true);
  expect(signal.aborted).toBe(true);
  expect((screen.getByLabelText('检索内容') as HTMLTextAreaElement).value).toBe('后台搜索');
  expect(screen.queryByText('合成原文')).toBe(null);
  expect(screen.getByText(/请返回前台后显式重新检索/)).toBeTruthy();
  await act(async () => pending.resolve(response(searchResult)));
  expect(screen.queryByText('合成原文')).toBe(null);
  pageVisibility(false);
  expect(searches).toBe(1);
  fireEvent.click(screen.getByRole('button', { name: /检索候选/ }));
  await screen.findByText('合成原文');
  expect(searches).toBe(2);
  pageVisibility(false);
});

test.each(['resolve', 'relations'] as const)('hiding during candidate %s clears the snapshot and ignores late replies', async operation => {
  const pending = deferred<Response>();
  const fetcher = installFetch(path => path.endsWith('/search') ? response(searchResult) : pending.promise);
  mount(); search(); await screen.findByText('合成原文');
  if (operation === 'resolve') fireEvent.click(screen.getByRole('button', { name: '核验并选用此证据' }));
  else fireEvent.click(screen.getByRole('button', { name: '查看候选原文声明的关系' }));
  await waitFor(() => expect(fetcher.mock.calls).toHaveLength(2));
  const signal = fetcher.mock.calls[1][1].signal!;
  pageVisibility(true);
  expect(signal.aborted).toBe(true);
  expect(screen.queryByText('合成原文')).toBe(null);
  expect(screen.getByText(/请返回前台后显式重新检索/)).toBeTruthy();
  if (operation === 'resolve') {
    await act(async () => pending.resolve(response({ schema_version: 1, snapshot: searchResult.snapshot, evidence: [evidence], missing_chunk_ids: [] })));
  } else {
    await act(async () => pending.resolve(response({ error: { code: 'synthetic_late_failure' } }, 503)));
  }
  expect(screen.queryByText('合成原文')).toBe(null);
  expect(screen.queryByRole('alert')).toBe(null);
  pageVisibility(false);
  expect(fetcher.mock.calls).toHaveLength(2);
  pageVisibility(false);
});

test('hiding while verified excerpt is visible clears candidates and verified text while preserving inputs', async () => {
  const quote = '【关系：甲｜连接｜乙】';
  const candidate = { ...evidence, text: quote, end: quote.length, score: 0.8 };
  const verified = { ...evidence, text: quote, end: quote.length };
  const fetcher = installFetch(path => path.endsWith('/search') ? response({ ...searchResult, evidence: [candidate] })
    : response({ schema_version: 1, snapshot: searchResult.snapshot, evidence: [verified], missing_chunk_ids: [] }));
  mount();
  fireEvent.change(screen.getByLabelText('候选数量'), { target: { value: '7' } });
  search('后台前结果');
  await screen.findByText(quote);
  fireEvent.click(screen.getByRole('button', { name: '核验并选用此证据' }));
  await screen.findByRole('heading', { name: '本次核验通过的原文' });
  expect(fetcher).toHaveBeenCalledTimes(2);

  pageVisibility(true);
  expect(screen.queryByText(quote)).toBeNull();
  expect(screen.queryByRole('heading', { name: '本次核验通过的原文' })).toBeNull();
  expect(screen.queryByRole('heading', { name: '1 条候选证据' })).toBeNull();
  expect((screen.getByLabelText('检索内容') as HTMLTextAreaElement).value).toBe('后台前结果');
  expect((screen.getByLabelText('候选数量') as HTMLInputElement).value).toBe('7');
  pageVisibility(false);
  expect(fetcher).toHaveBeenCalledTimes(2);
  expect(screen.getByText(/请返回前台后显式重新检索/)).toBeTruthy();
  pageVisibility(false);
});

test('hiding visible candidate relations clears them and a fresh search cannot restore stale relations', async () => {
  const quote = '【关系：甲｜连接｜乙】';
  const candidate = { ...evidence, text: quote, end: quote.length, score: 0.8 };
  const edge = { subject: '甲', predicate: '连接', object: '乙', quote, start: 0, end: quote.length, chunk_id: evidence.chunk_id, source_id: evidence.source_id, version_sha256: evidence.version_sha256 };
  const relationReceipt = { schema_version: 1, topic_id: 'topic-a', snapshot: searchResult.snapshot, edges: [edge], paths: [], truncated: false };
  let searches = 0;
  const fetcher = installFetch(path => {
    if (path.endsWith('/search')) return response({ ...searchResult, evidence: searches++ === 0 ? [candidate] : [{ ...evidence, text: '新的候选原文', end: '新的候选原文'.length, score: 0.6 }] });
    return response(relationReceipt);
  });
  mount();
  fireEvent.change(screen.getByLabelText('候选数量'), { target: { value: '7' } });
  search('旧关系');
  await screen.findByText(quote);
  fireEvent.click(screen.getByRole('button', { name: '查看候选原文声明的关系' }));
  const region = await screen.findByRole('region', { name: '候选原文声明的关系' });
  expect(region.textContent).toContain(quote);
  expect(fetcher).toHaveBeenCalledTimes(2);

  pageVisibility(true);
  expect(screen.queryByRole('region', { name: '候选原文声明的关系' })).toBeNull();
  expect(screen.queryByText(quote)).toBeNull();
  expect((screen.getByLabelText('检索内容') as HTMLTextAreaElement).value).toBe('旧关系');
  expect((screen.getByLabelText('候选数量') as HTMLInputElement).value).toBe('7');
  pageVisibility(false);
  expect(fetcher).toHaveBeenCalledTimes(2);

  search('更新后查询');
  await screen.findByText('新的候选原文');
  expect(screen.queryByText(quote)).toBeNull();
  expect(screen.queryByRole('region', { name: '候选原文声明的关系' })).toBeNull();
  expect(fetcher).toHaveBeenCalledTimes(3);
  pageVisibility(false);
});

test('initially hidden search starts no request and does not auto-search when visible', () => {
  const fetcher = installFetch(); pageVisibility(true); mount();
  expect(fetcher).not.toHaveBeenCalled();
  expect((screen.getByRole('button', { name: /检索候选/ }) as HTMLButtonElement).disabled).toBe(true);
  pageVisibility(false);
  expect(fetcher).not.toHaveBeenCalled();
  pageVisibility(false);
});

test('verified PDF uses code point offsets to locate the literal query within a multi-page chunk', async () => {
  const current = { ...evidence, start: 10, end: 16, text: '🌙甲乙望月厅', pdf_page_map: {
    page_count: 2, ranges: [{ page: 1, start: 10, end: 13 }, { page: 2, start: 13, end: 16 }],
  } };
  installFetch(path => {
    if (path.endsWith('/search')) return response({ ...searchResult, evidence: [{ ...evidence, text: current.text, start: 10, end: 16, score: 0.8 }] });
    if (path.endsWith('/resolve')) return response({ schema_version: 1, snapshot: searchResult.snapshot, evidence: [current], missing_chunk_ids: [] });
  });
  mount(); search('望月厅');
  fireEvent.click(await screen.findByRole('button', { name: '核验并选用此证据' }));
  expect(await screen.findByText('PDF 第 1–2 页 · 检索词原文位于第 2 页')).toBeTruthy();
});
