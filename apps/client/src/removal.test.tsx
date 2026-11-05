import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { expect, test, vi } from 'vitest';
import { Api } from './api';
import { App } from './App';
import { ChatPanel } from './ChatPanel';
import { MaterialRemoval } from './MaterialRemoval';
import type { Job, Source } from './contracts';
import { indexMessages, removalReceipt } from './removal-contracts';
import type { RemovalReceipt } from './removal-contracts';
import { answer, ask, chatFetch, conversation, conversationPath, inProgress, openChat } from './chat-test-utils';
import { connect, deferred, digest, installFetch, job, response, searchResult } from './test-utils';

const source: Source = { source_id: 'source-one', version_sha256: digest, char_count: 8 };
const removalPath = '/v1/topics/topic-a/sources/source-one';
const remainingJob: Job = { ...job, inputs: [{ ...job.inputs[0], source_id: 'source-two' }] };
const readyJob: Job = { ...remainingJob, state: 'succeeded', result_generation_id: job.task_id, result_index_revision: 2, result_current: true };
const receipt = (index_state: RemovalReceipt['index_state'] = 'empty', index: Job | null = null): RemovalReceipt => ({
  source_id: source.source_id, version_sha256: digest, removed: index_state !== 'unchanged', retention: 'audit_retained', index_state, index,
});
const cases: [RemovalReceipt['index_state'], Job | null][] = [
  ['unchanged', null], ['empty', null], ['rebuilding', remainingJob], ['ready', readyJob],
  ['failed', { ...remainingJob, state: 'failed', error_code: 'index_failed' }],
  ['cancelled', { ...remainingJob, state: 'cancelled' }],
  ['stale', { ...readyJob, result_current: false }], ['rebuild_required', null],
  ['empty', { ...remainingJob, state: 'cancelled' }],
];
function mountRemoval(api = new Api('synthetic-removal', () => {}), props = {}) {
  const onStart = vi.fn(), onChanged = vi.fn();
  const view = render(<MaterialRemoval api={api} topicId="topic-a" sources={[source]} sourcesReady hasMore={false} onStart={onStart} onChanged={onChanged} {...props} />);
  return { ...view, api, onStart, onChanged };
}
function confirmSource() {
  fireEvent.click(screen.getByRole('button', { name: '移除来源 source-one' }));
  fireEvent.click(screen.getByRole('button', { name: '确认移除此来源' }));
}
const posts = (fetcher: ReturnType<typeof installFetch>) => fetcher.mock.calls.filter(([, init]) => init.method === 'POST');

test.each(cases)('source confirmation shows retention and validates %s progress', async (state, index) => {
  const fetcher = installFetch(path => path === `${removalPath}/remove` ? response(receipt(state, index)) : undefined);
  const callbacks = mountRemoval(undefined, { hasMore: true });
  expect(screen.getByText(/主题还有更多来源/)).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: '移除来源 source-one' }));
  expect(screen.getByRole('group', { name: '确认移除来源' }).textContent).toContain('保留审计与备份');
  expect(fetcher).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: '暂不移除来源' }));
  expect(fetcher).not.toHaveBeenCalled();
  confirmSource();
  await screen.findByText(indexMessages[state]);
  expect(callbacks.onStart).toHaveBeenCalledTimes(1);
  expect(callbacks.onChanged).toHaveBeenCalledTimes(state === 'unchanged' ? 0 : 1);
  expect(fetcher).toHaveBeenCalledTimes(1);
  const [path, init] = fetcher.mock.calls[0];
  expect(path).toBe(`${removalPath}/remove`);
  expect(init.method).toBe('POST');
  expect(JSON.parse(String(init.body))).toEqual({ expected_version_sha256: digest });
  expect(init.credentials).toBe('omit');
  expect(init.redirect).toBe('error');
  expect(init.headers).toEqual({ Authorization: 'Bearer synthetic-removal', 'Content-Type': 'application/json' });
  if (index) expect(screen.getByText(index.task_id)).toBeTruthy();
  expect((screen.getByRole('button', { name: '移除来源 source-one' }) as HTMLButtonElement).disabled).toBe(true);
});

test.each([404, 409, 503, 0, 502])('source %s outcome retains original version across remount, GET never reposts', async status => {
  const fetcher = installFetch((path, init) => {
    if (path === `${removalPath}/remove`) {
      if (status === 0) return Promise.reject(new TypeError('offline'));
      if (status === 502) return response({ ...receipt(), retention: 'purged' });
      return response({ error: { code: status === 409 ? 'version_conflict' : 'not_found' } }, status);
    }
    if (path === `${removalPath}/removal?version_sha256=${digest}`) {
      expect(init.method).toBe('GET'); expect(init.body).toBeUndefined();
      return response({ error: { code: 'not_found' } }, 404);
    }
  });
  const mounted = mountRemoval();
  confirmSource(); await screen.findByText(/原 ID 和版本已保留/);
  mounted.unmount();
  mountRemoval(mounted.api, { sources: [] });
  expect(screen.getByText(`原版本 ${digest}`)).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: '查询来源 source-one 的移除状态' }));
  await screen.findByText(/仍不能确认移除结果/);
  expect(posts(fetcher)).toHaveLength(1);
  expect(fetcher.mock.calls).toHaveLength(2);
});

test('aborting an in-flight source POST preserves identity; late receipt cannot change another topic', async () => {
  const pending = deferred<Response>();
  const fetcher = installFetch(path => path.endsWith('/remove') ? pending.promise : path.includes('/removal?') ? response(receipt()) : undefined);
  const first = mountRemoval(); confirmSource();
  first.unmount();
  expect(fetcher.mock.calls[0][1].signal?.aborted).toBe(true);
  const other = mountRemoval(first.api, { topicId: 'topic-b', sources: [] });
  await act(async () => pending.resolve(response(receipt())));
  expect(screen.queryByText(/来源移除核对/)).toBeNull();
  expect(other.onChanged).not.toHaveBeenCalled();
  other.unmount(); mountRemoval(first.api);
  expect((screen.getByRole('button', { name: '移除来源 source-one' }) as HTMLButtonElement).disabled).toBe(true);
  fireEvent.click(screen.getByRole('button', { name: '查询来源 source-one 的移除状态' }));
  await screen.findByText(indexMessages.empty);
  expect(posts(fetcher)).toHaveLength(1);
});

test('source timeout keeps the original version and only explicit GET can recover', async () => {
  vi.useFakeTimers();
  const never = deferred<Response>();
  const fetcher = installFetch(path => path.endsWith('/remove') ? never.promise : path.includes('/removal?') ? response(receipt()) : undefined);
  mountRemoval(); confirmSource();
  // A real fetch rejects on signal abort. Reproduce that transport behavior here.
  const signal = fetcher.mock.calls[0][1].signal!;
  await act(async () => {
    await vi.advanceTimersByTimeAsync(45_000);
    expect(signal.aborted).toBe(true);
    never.resolve(response(receipt()));
  });
  expect(screen.getByText(/原 ID 和版本已保留/).textContent).toContain('请求超时');
  vi.useRealTimers();
  fireEvent.click(screen.getByRole('button', { name: '查询来源 source-one 的移除状态' }));
  await screen.findByText(indexMessages.empty);
  expect(posts(fetcher)).toHaveLength(1);
});

test('read-only progress keeps the original job identity after an invalid later receipt', async () => {
  let reads = 0;
  const fetcher = installFetch(path => {
    if (path.endsWith('/remove')) return response(receipt('rebuilding', remainingJob));
    if (path.includes('/removal?')) {
      reads++;
      return response(reads === 1 ? receipt('ready', { ...readyJob, task_id: '82345678-1234-4234-8234-123456789012' }) : receipt('empty', { ...remainingJob, state: 'cancelled' }));
    }
  });
  mountRemoval(); confirmSource(); await screen.findByText(indexMessages.rebuilding);
  fireEvent.click(screen.getByRole('button', { name: '查询来源 source-one 的移除状态' }));
  await screen.findByText(/仍不能确认移除结果/);
  expect(screen.queryByText(indexMessages.ready)).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: '查询来源 source-one 的移除状态' }));
  await screen.findByText(indexMessages.empty);
  expect(posts(fetcher)).toHaveLength(1);
  expect(fetcher.mock.calls.every(([path]) => String(path).startsWith(removalPath))).toBe(true);
});

test('strict source receipts reject extra fields, wrong identity, scope and inconsistent current results', () => {
  const invalid = [
    { ...receipt(), extra: true }, { ...receipt(), source_id: 'other' }, { ...receipt(), version_sha256: 'b'.repeat(64) },
    { ...receipt(), retention: 'purged' }, { ...receipt(), removed: false }, receipt('ready', null),
    receipt('ready', { ...readyJob, result_current: false }), receipt('stale', readyJob),
    receipt('rebuilding', { ...remainingJob, scope_id: 'topic-b' }),
    receipt('rebuilding', { ...remainingJob, inputs: job.inputs }),
    receipt('empty', { ...remainingJob, scope_id: 'topic-b' }),
    receipt('rebuild_required', remainingJob), { removal: receipt() },
  ];
  for (const value of invalid) expect(() => removalReceipt(value, 'topic-a', source)).toThrow('invalid_response');
});

test('source list refresh must not silently substitute a new version into an open confirmation', () => {
  const fetcher = installFetch();
  const api = new Api('synthetic', () => {});
  const mounted = mountRemoval(api);
  fireEvent.click(screen.getByRole('button', { name: '移除来源 source-one' }));
  mounted.rerender(<MaterialRemoval api={api} topicId="topic-a" sources={[{ ...source, version_sha256: 'b'.repeat(64) }]} sourcesReady hasMore={false} onStart={() => {}} onChanged={() => {}} />);
  expect((screen.getByRole('button', { name: '确认移除此来源' }) as HTMLButtonElement).disabled).toBe(true);
  expect(fetcher).not.toHaveBeenCalled();
});

test('version conflict requires a refreshed source and a separate explicit confirmation of its new version', async () => {
  const nextSource = { ...source, version_sha256: 'b'.repeat(64) };
  const fetcher = installFetch((path, init) => {
    if (path.endsWith('/remove')) return JSON.parse(String(init.body)).expected_version_sha256 === digest ?
      response({ error: { code: 'version_conflict' } }, 409) : response({ ...receipt(), version_sha256: nextSource.version_sha256 });
    if (path.includes('/removal?')) return response({ error: { code: 'version_conflict' } }, 409);
  });
  const mounted = mountRemoval(); confirmSource();
  await screen.findByText(/原 ID 和版本已保留/);
  mounted.rerender(<MaterialRemoval api={mounted.api} topicId="topic-a" sources={[nextSource]} sourcesReady hasMore={false} onStart={() => {}} onChanged={() => {}} />);
  expect(posts(fetcher)).toHaveLength(1);
  fireEvent.click(screen.getByRole('button', { name: '查询来源 source-one 的移除状态' }));
  await screen.findByText(/仍不能确认移除结果/);
  expect(fetcher.mock.calls.at(-1)![0]).toBe(`${removalPath}/removal?version_sha256=${digest}`);
  confirmSource();
  await screen.findByText(indexMessages.empty);
  expect(posts(fetcher).map(([, init]) => JSON.parse(String(init.body)))).toEqual([
    { expected_version_sha256: digest }, { expected_version_sha256: nextSource.version_sha256 },
  ]);
});

async function openSourceWorkspace() {
  render(<App />); connect();
  fireEvent.click(await screen.findByRole('button', { name: /主题甲/ }));
  await screen.findByRole('button', { name: '移除来源 source-one' });
}
test.each(['search', 'resolve'])('source POST clears old %s responses immediately and refreshes sources/jobs/directory on success', async mode => {
  const late = deferred<Response>(), removal = deferred<Response>();
  let removed = false;
  const fetcher = installFetch(path => {
    if (path.endsWith('/sources')) return response({ sources: removed ? [] : [source], has_more: false });
    if (path.endsWith('/search')) return mode === 'search' ? late.promise : response(searchResult);
    if (path.endsWith('/resolve')) return late.promise;
    if (path.endsWith('/remove')) return removal.promise;
  });
  await openSourceWorkspace();
  fireEvent.change(screen.getByLabelText('检索内容'), { target: { value: '合成问题' } });
  fireEvent.click(screen.getByRole('button', { name: /检索候选/ }));
  if (mode === 'resolve') {
    await screen.findByText('合成原文');
    fireEvent.click(screen.getByRole('button', { name: '核验并选用此证据' }));
  }
  confirmSource();
  expect(screen.queryByText('合成原文')).toBeNull();
  const old = fetcher.mock.calls.find(([path]) => String(path).endsWith(`/${mode}`))!;
  expect(old[1].signal?.aborted).toBe(true);
  await act(async () => late.resolve(response(mode === 'search' ? searchResult : { schema_version: 1, snapshot: searchResult.snapshot, evidence: [searchResult.evidence[0]], missing_chunk_ids: [] })));
  expect(screen.queryByText('合成原文')).toBeNull();
  removed = true;
  await act(async () => removal.resolve(response(receipt())));
  await screen.findByText(indexMessages.empty);
  await waitFor(() => expect(screen.queryByRole('button', { name: '移除来源 source-one' })).toBeNull());
  expect(fetcher.mock.calls.filter(([path]) => path === '/v1/topics').length).toBeGreaterThan(1);
  expect(fetcher.mock.calls.filter(([path]) => String(path).endsWith('/jobs')).length).toBeGreaterThan(1);
  expect(posts(fetcher).map(([path]) => path)).toEqual(['/v1/topics/topic-a/search', ...(mode === 'resolve' ? ['/v1/topics/topic-a/evidence/resolve'] : []), `${removalPath}/remove`]);
});

function confirmConversation() {
  fireEvent.click(screen.getByRole('button', { name: '移除此会话' }));
  fireEvent.click(screen.getByRole('button', { name: '确认移除此会话' }));
}
test('conversation confirmation cancels in-flight question and rejects its late answer and recovery key', async () => {
  const late = deferred<Response>(), removal = deferred<Response>();
  const fetcher = chatFetch(path => {
    if (path === `${conversationPath}/responses`) return late.promise;
    if (path === `${conversationPath}/delete`) return removal.promise;
  });
  await openChat(); ask();
  const oldKey = (screen.getByLabelText('原响应恢复 key') as HTMLInputElement).value;
  expect(oldKey).not.toBe('');
  fireEvent.click(screen.getByRole('button', { name: '移除此会话' }));
  expect(screen.getByRole('group', { name: '确认移除会话' }).textContent).toContain('仍可能收费');
  expect(posts(fetcher).filter(([path]) => String(path).endsWith('/delete'))).toHaveLength(0);
  fireEvent.click(screen.getByRole('button', { name: '暂不移除会话' }));
  confirmConversation();
  expect(screen.queryByLabelText('原响应恢复 key')).toBeNull();
  const sending = fetcher.mock.calls.find(([path]) => path === `${conversationPath}/responses`)!;
  expect(sending[1].signal?.aborted).toBe(true);
  await act(async () => late.resolve(response({ response: answer })));
  expect(screen.queryByText(answer.result!.answer)).toBeNull();
  await act(async () => removal.resolve(response({ deleted: true })));
  await screen.findByText(/会话已逻辑移除/);
  // Simulate a stale directory returning the old ID, then an explicit history check
  // finding it available again. The erased response key must never reappear.
  fireEvent.click(screen.getByRole('button', { name: '按原会话 ID 核对移除状态' }));
  await screen.findByText(/原会话仍可访问/);
  fireEvent.click(screen.getByRole('button', { name: conversation.title }));
  await screen.findByLabelText('原响应恢复 key');
  expect((screen.getByLabelText('原响应恢复 key') as HTMLInputElement).value).toBe('');
  const deletes = posts(fetcher).filter(([path]) => String(path).endsWith('/delete'));
  expect(deletes).toHaveLength(1);
  expect(JSON.parse(String(deletes[0][1].body))).toEqual({});
});

test.each(['false', 'offline', 'malformed', '404', '409'])('conversation %s stays GET-only across view changes and directory absence', async mode => {
  let attempted = false;
  const fetcher = chatFetch(path => {
    if (path === `${conversationPath}/delete`) {
      attempted = true;
      return mode === 'offline' ? Promise.reject(new TypeError('offline')) :
        mode === '404' || mode === '409' ? response({ error: { code: mode === '404' ? 'not_found' : 'version_conflict' } }, Number(mode)) :
        response(mode === 'false' ? { deleted: false } : { deleted: 'yes' });
    }
    if (attempted && path.endsWith('/conversations')) return response({ conversations: [], next_after: null });
    if (attempted && path === `${conversationPath}/history`) return response({ error: { code: 'not_found' } }, 404);
  });
  await openChat(); confirmConversation();
  await screen.findByText(mode === 'false' ? /未收到移除成功确认/ : /原会话 ID 已保留/);
  fireEvent.click(screen.getByRole('button', { name: '资料与检索' }));
  fireEvent.click(screen.getByRole('button', { name: '会话与聊天' }));
  await screen.findByRole('button', { name: '按原会话 ID 核对移除状态' });
  expect(screen.queryByText(/当前不可访问（404）/)).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: '按原会话 ID 核对移除状态' }));
  await screen.findByText(/原会话当前不可访问（404）/);
  expect(posts(fetcher).filter(([path]) => String(path).endsWith('/delete'))).toHaveLength(1);
  const check = fetcher.mock.calls.filter(([path]) => path === `${conversationPath}/history`).at(-1)!;
  expect(check[1].method).toBe('GET'); expect(check[1].body).toBeUndefined();
  expect(fetcher.mock.calls.every(([path]) => String(path).startsWith('/v1/'))).toBe(true);
});

test('confirmed conversation removal clears an already visible answer and a delayed history reply', async () => {
  const history = deferred<Response>();
  let delayed = false;
  chatFetch(path => {
    if (path === `${conversationPath}/responses`) return response({ response: answer });
    if (path === `${conversationPath}/history` && delayed) return history.promise;
    if (path === `${conversationPath}/delete`) return response({ deleted: true });
  });
  await openChat(); ask(); await screen.findByText(answer.result!.answer);
  delayed = true;
  fireEvent.click(screen.getByRole('button', { name: '刷新历史' }));
  confirmConversation(); await screen.findByText(/会话已逻辑移除/);
  await act(async () => history.resolve(response({ conversation, messages: [{ seq: 1, role: 'assistant', text: '迟到历史正文', response_id: answer.response_id }], next_after: null })));
  expect(screen.queryByText(answer.result!.answer)).toBeNull();
  expect(screen.queryByText('迟到历史正文')).toBeNull();
});

test('conversation in-flight snapshot is cancelled and does not restore a response after removal', async () => {
  const snapshot = deferred<Response>();
  const fetcher = chatFetch(path => {
    if (path === `${conversationPath}/responses`) return response({ response: inProgress });
    if (path.endsWith('/snapshot')) return snapshot.promise;
    if (path === `${conversationPath}/delete`) return response({ deleted: true });
  });
  await openChat(); ask(); await screen.findByRole('button', { name: '重连 / 重取快照' });
  fireEvent.click(screen.getByRole('button', { name: '重连 / 重取快照' }));
  confirmConversation(); await screen.findByText(/会话已逻辑移除/);
  expect(fetcher.mock.calls.find(([path]) => String(path).endsWith('/snapshot'))![1].signal?.aborted).toBe(true);
  await act(async () => snapshot.resolve(response({ response: answer, text: answer.result!.answer, batch_seq: 0, cursor: 'invalid-late-cursor' })));
  expect(screen.queryByText(answer.result!.answer)).toBeNull();
});

test('history recovery verifies original conversation and topic identity', async () => {
  const forget = vi.fn();
  const fetcher = chatFetch(path => {
    if (path === `${conversationPath}/delete`) return response({ deleted: false });
    if (path === `${conversationPath}/history`) return response({ conversation: { ...conversation, topic_id: 'topic-b' }, messages: [], next_after: null });
  });
  render(<ChatPanel api={new Api('synthetic', () => {})} topicId="topic-a" recovery={{}} remember={() => {}} forgetConversation={forget} />);
  fireEvent.click(await screen.findByRole('button', { name: conversation.title }));
  confirmConversation(); await screen.findByText(/未收到移除成功确认/);
  fireEvent.click(screen.getByRole('button', { name: '按原会话 ID 核对移除状态' }));
  await screen.findByText(/尚不能确认移除结果/);
  expect(forget).not.toHaveBeenCalled();
  expect(posts(fetcher)).toHaveLength(1);
});

test('history 404 recovery erases only the original conversation recovery key', async () => {
  const forget = vi.fn();
  let attempted = false;
  chatFetch(path => {
    if (path === `${conversationPath}/delete`) { attempted = true; return response({ deleted: false }); }
    if (attempted && path === `${conversationPath}/history`) return response({ error: { code: 'not_found' } }, 404);
  });
  render(<ChatPanel api={new Api('synthetic', () => {})} topicId="topic-a" recovery={{ [conversation.conversation_id]: { key: 'original-pending-key', pending: true } }} remember={() => {}} forgetConversation={forget} />);
  fireEvent.click(await screen.findByRole('button', { name: conversation.title }));
  await screen.findByLabelText('原响应恢复 key');
  confirmConversation(); await screen.findByText(/未收到移除成功确认/);
  expect(forget).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: '按原会话 ID 核对移除状态' }));
  await screen.findByText(/原会话当前不可访问（404）/);
  expect(forget).toHaveBeenCalledExactlyOnceWith(conversation.conversation_id);
});
