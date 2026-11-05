import { act, fireEvent, screen } from '@testing-library/react';
import { expect, test, vi } from 'vitest';
import { appendEvent, position } from './chat-stream';
import type { PersistedEvent } from './chat-contracts';
import { answer, ask, chatFetch, conversation, conversationPath, eventResponse, inProgress, openChat, responsePath } from './chat-test-utils';
import { deferred, response } from './test-utils';

const event = (stream_seq: number, kind: PersistedEvent['kind'], text: string | null = null, batch_seq: number | null = null): PersistedEvent => ({ stream_id: answer.response_id, generation: 1, stream_seq, kind, text, batch_seq, state: kind === 'terminal' ? 'succeeded' : null });
const id = (sequence: number) => `${answer.response_id}:1:${sequence}`;

test('persistent SSE decodes split UTF8, deduplicates and exposes only revalidated terminal result', async () => {
  const verification = deferred<Response>();
  const fetcher = chatFetch((path, init) => {
    if (path === `${conversationPath}/responses` && init.method === 'POST') return response({ response: inProgress });
    if (String(path).endsWith('/snapshot')) return response({ response: inProgress, text: '', batch_seq: 0, cursor: id(0) });
    if (String(path).includes('/events?')) return eventResponse([
      { id: id(1), data: event(1, 'started') },
      { id: id(2), data: event(2, 'text', '未核验的中文事件正文', 1) },
      { id: id(2), data: event(2, 'text', '重复事件', 1) },
      { id: id(3), data: event(3, 'terminal') },
    ]);
    if (path === responsePath) return verification.promise;
  });
  await openChat(); ask(); await screen.findByRole('button', { name: '取消响应' });
  fireEvent.click(screen.getByRole('button', { name: '重连 / 重取快照' }));
  await vi.waitFor(() => expect(fetcher.mock.calls.some(([path]) => path === responsePath)).toBe(true));
  expect(screen.queryByText('未核验的中文事件正文')).toBe(null);
  expect(screen.queryByText(answer.result!.answer)).toBe(null);
  await act(async () => verification.resolve(response({ response: answer })));
  await screen.findByText(answer.result!.answer);
  const stream = fetcher.mock.calls.find(([path]) => String(path).includes('/events?'))!;
  expect(stream[0]).toBe(`${responsePath}/events?after=${encodeURIComponent(id(0))}`);
  expect(stream[1].headers).toEqual({ Authorization: 'Bearer synthetic-test-token', Accept: 'text/event-stream' });
  expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(1);
});

test('cursor conflict clears old text and requires explicit snapshot retry without repost', async () => {
  let attempts = 0;
  const fetcher = chatFetch((path, init) => {
    if (path === `${conversationPath}/responses` && init.method === 'POST') return response({ response: inProgress });
    if (String(path).endsWith('/snapshot')) { attempts++; return attempts === 1 ? response({ error: { code: 'cursor_invalid' } }, 409) : response({ response: answer, text: answer.result!.answer, batch_seq: 1, cursor: id(3) }); }
  });
  await openChat(); ask(); await screen.findByRole('button', { name: '取消响应' });
  fireEvent.click(screen.getByRole('button', { name: '重连 / 重取快照' }));
  await screen.findByText(/事件中断、游标失效或序列有缺口/);
  expect(attempts).toBe(1); expect(screen.queryByText(answer.result!.answer)).toBe(null);
  fireEvent.click(screen.getByRole('button', { name: '重连 / 重取快照' }));
  await screen.findByText(answer.result!.answer);
  expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(1);
});

test('event gap never becomes partial visible output or triggers automatic reconnect', async () => {
  const fetcher = chatFetch((path, init) => {
    if (path === `${conversationPath}/responses` && init.method === 'POST') return response({ response: inProgress });
    if (String(path).endsWith('/snapshot')) return response({ response: inProgress, text: '', batch_seq: 0, cursor: id(0) });
    if (String(path).includes('/events?')) return eventResponse([{ id: id(2), data: event(2, 'text', '不完整的敏感输出', 1) }]);
  });
  await openChat(); ask(); await screen.findByRole('button', { name: '取消响应' });
  fireEvent.click(screen.getByRole('button', { name: '重连 / 重取快照' }));
  await screen.findByText(/事件中断、游标失效或序列有缺口/);
  expect(screen.queryByText('不完整的敏感输出')).toBe(null);
  expect(fetcher.mock.calls.filter(([path]) => String(path).includes('/events?'))).toHaveLength(1);
});

test('sequence accounting rejects gaps, batch gaps, mismatched IDs and ignores exact duplicates', () => {
  const zero = position(answer.response_id, id(0), 0, '');
  const one = appendEvent(zero, id(1), event(1, 'started'));
  const two = appendEvent(one, id(2), event(2, 'text', '中文', 1));
  expect(appendEvent(two, id(2), event(2, 'text', '中文', 1))).toBe(two);
  expect(two.text).toBe('中文');
  expect(() => appendEvent(two, id(4), event(4, 'terminal'))).toThrow();
  expect(() => appendEvent(two, id(3), event(3, 'text', '缺口', 3))).toThrow();
  expect(() => appendEvent(two, 'wrong', event(3, 'terminal'))).toThrow();
  expect(() => position(answer.response_id, 'wrong:1:0', 0, '')).toThrow();
  expect(() => position(answer.response_id, id(513), 0, '')).toThrow();
  expect(() => position(answer.response_id, `${answer.response_id}:1:00`, 0, '')).toThrow();
  expect(() => position(answer.response_id, id(1), 2, '')).toThrow();
  expect(() => appendEvent(one, id(2), event(2, 'text', '中'.repeat(342), 1))).toThrow();
});

test('401 from persistent snapshot exits and clears authenticated chat', async () => {
  chatFetch((path, init) => {
    if (path === `${conversationPath}/responses` && init.method === 'POST') return response({ response: inProgress });
    if (path.endsWith('/snapshot')) return response({ error: { code: 'unauthorized' } }, 401);
  });
  await openChat(); ask(); await screen.findByRole('button', { name: '取消响应' });
  fireEvent.click(screen.getByRole('button', { name: '重连 / 重取快照' }));
  await screen.findByText('凭据无效或已过期，连接已退出，页面状态已清空。');
  expect(screen.queryByText('中文问题')).toBe(null);
});

test('backgrounding aborts open event reader; visibility return does not restart or repost', async () => {
  let cancelled = false;
  const fetcher = chatFetch((path, init) => {
    if (path === `${conversationPath}/responses` && init.method === 'POST') return response({ response: inProgress });
    if (path.endsWith('/snapshot')) return response({ response: inProgress, text: '', batch_seq: 0, cursor: id(0) });
    if (path.includes('/events?')) return new Response(new ReadableStream({ cancel() { cancelled = true; } }), { headers: { 'Content-Type': 'text/event-stream' } });
  });
  await openChat(); ask(); await screen.findByRole('button', { name: '取消响应' });
  fireEvent.click(screen.getByRole('button', { name: '重连 / 重取快照' }));
  await screen.findByText(/已连接持久事件/);
  act(() => { Object.defineProperty(document, 'hidden', { configurable: true, value: true }); document.dispatchEvent(new Event('visibilitychange')); });
  await vi.waitFor(() => expect(cancelled).toBe(true));
  act(() => { Object.defineProperty(document, 'hidden', { configurable: true, value: false }); document.dispatchEvent(new Event('visibilitychange')); });
  expect(fetcher.mock.calls.filter(([path]) => String(path).includes('/events?'))).toHaveLength(1);
  expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(1);
});

test('comment-only waiting stream closes after simulated 30 seconds and needs explicit fresh snapshot', async () => {
  let snapshots = 0;
  const fetcher = chatFetch((path, init) => {
    if (path === `${conversationPath}/responses` && init.method === 'POST') return response({ response: inProgress });
    if (path.endsWith('/snapshot')) {
      snapshots++;
      return response(snapshots === 1 ? { response: inProgress, text: '', batch_seq: 0, cursor: id(1) } : { response: answer, text: answer.result!.answer, batch_seq: 1, cursor: id(3) });
    }
    if (path.includes('/events?')) return new Response(new ReadableStream({ start(controller) {
      controller.enqueue(new TextEncoder().encode(': waiting for persisted output\n\n'));
      setTimeout(() => controller.close(), 30_000);
    } }), { headers: { 'Content-Type': 'text/event-stream' } });
  });
  await openChat(); ask(); await screen.findByRole('button', { name: '取消响应' });
  vi.useFakeTimers();
  await act(async () => { fireEvent.click(screen.getByRole('button', { name: '重连 / 重取快照' })); await vi.advanceTimersByTimeAsync(0); });
  expect(screen.getByText(/已连接持久事件/)).toBeTruthy();
  await act(async () => { await vi.advanceTimersByTimeAsync(30_000); });
  expect(screen.getByText(/事件连接已结束（最长 30 秒/)).toBeTruthy();
  await act(async () => { await vi.advanceTimersByTimeAsync(120_000); });
  expect(snapshots).toBe(1);
  expect(screen.queryByText(answer.result!.answer)).toBe(null);
  expect(document.body.textContent).not.toContain('waiting for persisted output');
  expect(fetcher.mock.calls.filter(([path]) => String(path).includes('/events?'))).toHaveLength(1);
  await act(async () => { fireEvent.click(screen.getByRole('button', { name: '重连 / 重取快照' })); await vi.advanceTimersByTimeAsync(0); });
  expect(screen.getByText(answer.result!.answer)).toBeTruthy();
  expect(snapshots).toBe(2);
  expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(1);
});

test('no-id resnapshot comment closes without content; next snapshot authorization_changed clears audit text', async () => {
  let snapshots = 0, submitted = false;
  const fetcher = chatFetch((path, init) => {
    if (path === `${conversationPath}/responses` && init.method === 'POST') { submitted = true; return response({ response: inProgress }); }
    if (path.endsWith('/history') && submitted) return response({ conversation, messages: [{ seq: 1, role: 'assistant', text: 'OLD_AUDIT_PRIVATE_TEXT', response_id: answer.response_id }], next_after: null });
    if (path.endsWith('/snapshot')) {
      snapshots++;
      return snapshots === 1 ? response({ response: inProgress, text: '', batch_seq: 0, cursor: id(1) }) : response({ error: { code: 'authorization_changed' } }, 409);
    }
    if (path.includes('/events?')) return new Response(': waiting for persisted output\n\n: resnapshot required\n\n', { headers: { 'Content-Type': 'text/event-stream' } });
  });
  await openChat(); ask(); await screen.findByRole('button', { name: '取消响应' });
  await screen.findByText('OLD_AUDIT_PRIVATE_TEXT');
  fireEvent.click(screen.getByRole('button', { name: '重连 / 重取快照' }));
  await screen.findByText(/事件连接已结束（最长 30 秒/);
  expect(snapshots).toBe(1);
  expect(document.body.textContent).not.toContain('resnapshot required');
  fireEvent.click(screen.getByRole('button', { name: '重连 / 重取快照' }));
  await screen.findByText(/授权已变更或自然到期/);
  expect(screen.queryByText('OLD_AUDIT_PRIVATE_TEXT')).toBe(null);
  expect(screen.queryByText(answer.result!.answer)).toBe(null);
  expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(1);
});

test('preflight invalid cursor 409 does not reconnect automatically; completed legacy snapshot cursor0 works', async () => {
  let snapshots = 0;
  const fetcher = chatFetch((path, init) => {
    if (path === `${conversationPath}/responses` && init.method === 'POST') return response({ response: inProgress });
    if (path.endsWith('/snapshot')) {
      snapshots++;
      return snapshots === 1 ? response({ response: inProgress, text: '', batch_seq: 0, cursor: id(1) }) : response({ response: answer, text: answer.result!.answer, batch_seq: 0, cursor: id(0) });
    }
    if (path.includes('/events?')) return response({ error: { code: 'invalid_cursor' } }, 409);
  });
  await openChat(); ask(); await screen.findByRole('button', { name: '取消响应' });
  fireEvent.click(screen.getByRole('button', { name: '重连 / 重取快照' }));
  await screen.findByText('持久事件游标无效或超前，请显式重取快照恢复。');
  expect(snapshots).toBe(1);
  fireEvent.click(screen.getByRole('button', { name: '重连 / 重取快照' }));
  await screen.findByText(answer.result!.answer);
  expect(snapshots).toBe(2);
  expect(fetcher.mock.calls.filter(([path]) => String(path).includes('/events?'))).toHaveLength(1);
});

test('grant expiry between text persistence and terminal GET never exposes the event body', async () => {
  const fetcher = chatFetch((path, init) => {
    if (path === `${conversationPath}/responses` && init.method === 'POST') return response({ response: inProgress });
    if (path.endsWith('/snapshot')) return response({ response: inProgress, text: '', batch_seq: 0, cursor: id(1) });
    if (path.includes('/events?')) return eventResponse([{ id: id(2), data: event(2, 'text', 'EXPIRED_EVENT_PRIVATE_BODY', 1) }, { id: id(3), data: event(3, 'terminal') }]);
    if (path === responsePath) return response({ error: { code: 'authorization_changed' } }, 409);
  });
  await openChat(); ask(); await screen.findByRole('button', { name: '取消响应' });
  fireEvent.click(screen.getByRole('button', { name: '重连 / 重取快照' }));
  await screen.findByText(/授权已变更或自然到期/);
  expect(document.body.textContent).not.toContain('EXPIRED_EVENT_PRIVATE_BODY');
  expect(screen.queryByText('引用 1 · 合成资料')).toBe(null);
  expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(1);
});

test.each(['query', 'snapshot'])('naturally expired grant invalidates visible success on %s with 409', async method => {
  const fetcher = chatFetch((path, init) => {
    if (path === `${conversationPath}/responses` && init.method === 'POST') return response({ response: answer });
    if (path === responsePath || path.endsWith('/snapshot')) return response({ error: { code: 'authorization_changed' } }, 409);
  });
  await openChat(); ask(); await screen.findByText(answer.result!.answer);
  fireEvent.click(screen.getByRole('button', { name: method === 'query' ? '核验当前响应' : '重连 / 重取快照' }));
  await screen.findByText(/授权已变更或自然到期/);
  expect(screen.queryByText(answer.result!.answer)).toBe(null);
  expect(screen.queryByText('引用 1 · 合成资料')).toBe(null);
  expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(1);
});
