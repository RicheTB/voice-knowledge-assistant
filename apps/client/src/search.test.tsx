import { act, fireEvent, render, screen } from '@testing-library/react';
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
test('empty state describes all supported source paths and waits for indexing', () => {
  installFetch(); mount();
  expect(screen.getByText('先在“采集资料”添加本地文件或指定网址，等待索引完成后再检索。')).toBeTruthy();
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
