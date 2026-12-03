import { Component } from 'react';
import type { ReactNode } from 'react';
import { act, fireEvent, render, screen } from '@testing-library/react';
import { expect, test } from 'vitest';
import { App } from './App';
import { chatFetch, conversation } from './chat-test-utils';
import { chooseTopic, connect, deferred, response } from './test-utils';
import { conversationHistory, conversationPage } from './conversation-contracts';

class Boundary extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false };
  static getDerivedStateFromError() { return { failed: true }; }
  render() { return this.state.failed ? <p>WORKSPACE_RENDER_FAILED</p> : this.props.children; }
}

test('an invalid conversation list stays recoverable without crashing the workspace', async () => {
  let invalid = true;
  const fetcher = chatFetch(path => path.endsWith('/conversations') && invalid ? response({ conversations: null, next_after: null }) : undefined);
  render(<Boundary><App /></Boundary>); connect(); await chooseTopic();
  await act(async () => { fireEvent.click(screen.getByRole('button', { name: '会话与聊天' })); });
  expect(screen.queryByText('WORKSPACE_RENDER_FAILED')).toBeNull();
  expect((screen.getByRole('button', { name: '刷新会话' }) as HTMLButtonElement).disabled).toBe(false);
  invalid = false; fireEvent.click(screen.getByRole('button', { name: '刷新会话' }));
  await screen.findByRole('button', { name: '中文测试会话' });
  expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(0);
});

test.each([
  { conversations: [{ ...conversation, topic_id: 'topic-b', title: 'CORRUPTED_DIRECTORY' }], next_after: null },
  { conversations: [conversation, conversation], next_after: null },
  { conversations: [conversation], next_after: conversation.conversation_id },
  { conversations: [{ ...conversation, title: {} }], next_after: null },
])('invalid directory identity, ordering or cursor never enters the page: %j', async bad => {
  let invalid = true;
  chatFetch(path => path.endsWith('/conversations') && invalid ? response(bad) : undefined);
  render(<Boundary><App /></Boundary>); connect(); await chooseTopic();
  fireEvent.click(screen.getByRole('button', { name: '会话与聊天' }));
  await screen.findByText(/服务端响应格式不可用/);
  expect(screen.queryByText('WORKSPACE_RENDER_FAILED')).toBeNull();
  expect(screen.queryByText('CORRUPTED_DIRECTORY')).toBeNull();
  expect(screen.queryByRole('button', { name: conversation.title })).toBeNull();
  invalid = false; fireEvent.click(screen.getByRole('button', { name: '刷新会话' }));
  await screen.findByRole('button', { name: conversation.title });
});

const message = { seq: 1, role: 'user', text: 'CORRUPTED_HISTORY', response_id: '22345678-1234-4234-8234-123456789012' };
test.each([
  { conversation, messages: null, next_after: null },
  { conversation: { ...conversation, topic_id: 'topic-b' }, messages: [message], next_after: null },
  { conversation: { ...conversation, conversation_id: message.response_id }, messages: [message], next_after: null },
  { conversation, messages: [message, message], next_after: null },
  { conversation, messages: [{ ...message, seq: Number.MAX_SAFE_INTEGER + 1 }], next_after: null },
  { conversation, messages: [{ ...message, text: {} }], next_after: null },
  { conversation, messages: [message], next_after: 1 },
])('invalid history remains read-only and recovers by GET: %j', async bad => {
  let invalid = true;
  const fetcher = chatFetch(path => path.includes('/history') && invalid ? response(bad) : undefined);
  render(<Boundary><App /></Boundary>); connect(); await chooseTopic();
  fireEvent.click(screen.getByRole('button', { name: '会话与聊天' }));
  fireEvent.click(await screen.findByRole('button', { name: conversation.title }));
  await screen.findByText(/服务端响应格式不可用/);
  expect(screen.queryByText('WORKSPACE_RENDER_FAILED')).toBeNull();
  expect(screen.queryByText('CORRUPTED_HISTORY')).toBeNull();
  fireEvent.change(screen.getByLabelText('你的问题'), { target: { value: '待核对上下文' } });
  expect((screen.getByRole('button', { name: '发送问题' }) as HTMLButtonElement).disabled).toBe(true);
  invalid = false; fireEvent.click(screen.getByRole('button', { name: '刷新历史' }));
  await screen.findByText('还没有历史消息。');
  expect((screen.getByRole('button', { name: '发送问题' }) as HTMLButtonElement).disabled).toBe(false);
  expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(0);
});

test('background cancels a pending history read and requires explicit refresh after return', async () => {
  const late = deferred<Response>();
  const lateMessage = { ...message, text: 'BACKGROUND_LATE_HISTORY' };
  const captured: { signal?: AbortSignal } = {};
  let historyReads = 0;
  const fetcher = chatFetch((path, init) => {
    if (path.includes('/history')) {
      historyReads++;
      captured.signal = init.signal ?? undefined;
      return historyReads === 1 ? late.promise : response({ conversation, messages: [lateMessage], next_after: null });
    }
    return undefined;
  });
  Object.defineProperty(document, 'hidden', { configurable: true, value: false });
  render(<Boundary><App /></Boundary>); connect(); await chooseTopic();
  fireEvent.click(screen.getByRole('button', { name: '会话与聊天' }));
  fireEvent.click(await screen.findByRole('button', { name: conversation.title }));
  await screen.findByText('正在读取历史…');
  fireEvent.change(screen.getByLabelText('你的问题'), { target: { value: '恢复后再发送的问题' } });
  expect((screen.getByRole('button', { name: '发送问题' }) as HTMLButtonElement).disabled).toBe(true);

  await act(async () => {
    Object.defineProperty(document, 'hidden', { configurable: true, value: true });
    document.dispatchEvent(new Event('visibilitychange'));
  });
  expect(captured.signal?.aborted).toBe(true);
  expect((screen.getByRole('button', { name: '刷新历史' }) as HTMLButtonElement).disabled).toBe(false);
  const pauseNotice = await screen.findByText(/历史读取已取消/);
  expect(screen.getByText('会话历史（审计记录，引用未作当前核验）').closest('details')?.open).toBe(false);
  expect(pauseNotice.closest('details')).toBeNull();
  await act(async () => { late.resolve(response({ conversation, messages: [lateMessage], next_after: null })); });
  expect(screen.queryByText('BACKGROUND_LATE_HISTORY')).toBeNull();
  expect((screen.getByRole('button', { name: '发送问题' }) as HTMLButtonElement).disabled).toBe(true);

  await act(async () => {
    Object.defineProperty(document, 'hidden', { configurable: true, value: false });
    document.dispatchEvent(new Event('visibilitychange'));
  });
  expect(historyReads).toBe(1);
  fireEvent.click(screen.getByRole('button', { name: '刷新历史' }));
  await screen.findByText('BACKGROUND_LATE_HISTORY');
  expect(screen.queryByText(/历史读取已取消/)).toBeNull();
  expect((screen.getByRole('button', { name: '发送问题' }) as HTMLButtonElement).disabled).toBe(false);
  expect(historyReads).toBe(2);
  expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(0);
});

test('unknown creation receipt retains the original ID and never automatically recreates', async () => {
  let attempted = '';
  const fetcher = chatFetch((path, init) => {
    if (path.endsWith('/conversations') && init.method === 'POST') {
      attempted = JSON.parse(String(init.body)).conversation_id;
      return response({ conversation: { ...conversation, conversation_id: attempted, topic_id: 'topic-b', title: '新建会话' } });
    }
    return undefined;
  });
  render(<Boundary><App /></Boundary>); connect(); await chooseTopic();
  fireEvent.click(screen.getByRole('button', { name: '会话与聊天' }));
  await screen.findByRole('button', { name: conversation.title });
  fireEvent.change(screen.getByLabelText('新会话标题'), { target: { value: '新建会话' } });
  fireEvent.click(screen.getByRole('button', { name: '创建会话' }));
  await screen.findByText(/请刷新会话目录核对原 ID/);
  expect(screen.getByText(attempted)).toBeTruthy();
  expect((screen.getByRole('button', { name: '创建会话' }) as HTMLButtonElement).disabled).toBe(true);
  fireEvent.click(screen.getByRole('button', { name: '刷新会话' }));
  await screen.findByRole('button', { name: conversation.title });
  expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(1);
});

test('real 50-row pagination advances and rejects replayed or backward pages', () => {
  const items = Array.from({ length: 50 }, (_, i) => ({ ...conversation, conversation_id: `${(i + 1).toString(16).padStart(8, '0')}-1234-4234-8234-123456789012` }));
  const last = items.at(-1)!.conversation_id;
  expect(conversationPage({ conversations: items, next_after: last }, 'topic-a').next_after).toBe(last);
  expect(() => conversationPage({ conversations: items, next_after: last }, 'topic-a', last)).toThrow();
  const messages = Array.from({ length: 50 }, (_, i) => ({ ...message, seq: i + 1 }));
  expect(conversationHistory({ conversation, messages, next_after: 50 }, 'topic-a', conversation.conversation_id).next_after).toBe(50);
  expect(() => conversationHistory({ conversation, messages, next_after: 50 }, 'topic-a', conversation.conversation_id, 50)).toThrow();
  expect(conversationHistory({ conversation, messages: [{ ...message, seq: 51 }], next_after: null }, 'topic-a', conversation.conversation_id, 50).messages[0].seq).toBe(51);
});

test('failed first-page refresh discards the old history cursor until a valid first page recovers', async () => {
  let invalid = false;
  const messages = Array.from({ length: 50 }, (_, i) => ({ ...message, text: `有效历史 ${i + 1}`, seq: i + 1 }));
  const fetcher = chatFetch(path => {
    if (path.endsWith('/history')) return response({ conversation, messages: invalid ? null : messages, next_after: invalid ? null : 50 });
    if (path.endsWith('/history?after=50')) return response({ conversation, messages: [{ ...message, seq: 51, text: '有效后续页' }], next_after: null });
    return undefined;
  });
  render(<Boundary><App /></Boundary>); connect(); await chooseTopic();
  fireEvent.click(screen.getByRole('button', { name: '会话与聊天' }));
  fireEvent.click(await screen.findByRole('button', { name: conversation.title }));
  await screen.findByRole('button', { name: '加载更多历史', hidden: true });
  invalid = true; fireEvent.click(screen.getByRole('button', { name: '刷新历史' }));
  await screen.findByText(/服务端响应格式不可用/);
  expect(screen.queryByRole('button', { name: '加载更多历史', hidden: true })).toBeNull();
  fireEvent.change(screen.getByLabelText('你的问题'), { target: { value: '仍需恢复首屏' } });
  expect((screen.getByRole('button', { name: '发送问题' }) as HTMLButtonElement).disabled).toBe(true);
  expect(fetcher.mock.calls.filter(([path]) => String(path).endsWith('/history?after=50'))).toHaveLength(0);
  invalid = false; fireEvent.click(screen.getByRole('button', { name: '刷新历史' }));
  fireEvent.click(await screen.findByRole('button', { name: '加载更多历史', hidden: true }));
  await screen.findByText('有效后续页');
  expect(screen.getByText('有效历史 1')).toBeTruthy();
  expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(0);
});
