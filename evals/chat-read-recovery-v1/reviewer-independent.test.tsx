import React from '../../apps/client/node_modules/react';
import { render, screen, fireEvent, waitFor } from '../../apps/client/node_modules/@testing-library/react';
import { test, expect, vi } from '../../apps/client/node_modules/vitest';
import { ChatPanel } from '../../apps/client/src/ChatPanel';
import { Api } from '../../apps/client/src/api';
import { conversationPage, conversationHistory } from '../../apps/client/src/conversation-contracts';

const id = (n: number) => `${n.toString(16).padStart(8, '0')}-0000-4000-8000-000000000000`;
const conv = (n: number) => ({ conversation_id: id(n), topic_id: 'topic-a', title: `会话${n}`, created_at: '2026-11-05T00:00:00+00:00', updated_at: '2026-11-05T00:00:00+00:00' });
const msg = (n: number) => ({ seq: n, role: 'user', text: `消息${n}`, response_id: id(999) });
const reply = (v: unknown) => new Response(JSON.stringify(v), { status: 200, headers: { 'content-type': 'application/json' } });
function mount(handler: (path: string, init: RequestInit) => Response | Promise<Response>) {
  const calls = vi.fn((path: RequestInfo | URL, init: RequestInit = {}) => handler(String(path), init));
  vi.stubGlobal('fetch', calls);
  render(<ChatPanel api={new Api('test', () => {})} topicId="topic-a" recovery={{}} remember={() => {}} />);
  return calls;
}
const cfg = { enabled: true, configured: true, provider: 'deepseek', model_id: 'fake', max_output_tokens: 5, profile: null };

test('contract rejects null, wrong topic, wrong conversation and backward cursors', () => {
  expect(() => conversationPage({ conversations: null, next_after: null }, 'topic-a')).toThrow();
  expect(() => conversationPage({ conversations: [{...conv(1), topic_id: 'other'}], next_after: null }, 'topic-a')).toThrow();
  expect(() => conversationHistory({ conversation: conv(2), messages: [], next_after: null }, 'topic-a', id(1))).toThrow();
  expect(() => conversationPage({conversations: [conv(1)], next_after: null}, 'topic-a', id(2))).toThrow();
  expect(() => conversationHistory({conversation: conv(1), messages: [msg(50)], next_after: null}, 'topic-a', id(1), 50)).toThrow();
});

test('valid full 50 pages and final short pages render using server cursors', async () => {
  const calls = mount((path) => {
    if (path.endsWith('/chat/config')) return reply(cfg);
    if (path.includes('/history')) return reply(path.includes('?after=50') ? {conversation: conv(1), messages: [msg(51)], next_after: null} : {conversation: conv(1), messages: Array.from({length: 50}, (_, i) => msg(i + 1)), next_after: 50});
    if (path.includes('/conversations?after=')) return reply({conversations: [conv(51)], next_after: null});
    return reply({conversations: Array.from({length: 50}, (_, i) => conv(i + 1)), next_after: id(50)});
  });
  fireEvent.click(await screen.findByRole('button', {name: '加载更多会话'}));
  await screen.findByRole('button', {name: '会话51'});
  fireEvent.click(screen.getByRole('button', {name: '会话1'}));
  fireEvent.click(await screen.findByRole('button', {name: '加载更多历史'}));
  await screen.findByText('消息51');
  expect(calls.mock.calls.some(([p]) => String(p).includes(`?after=${id(50)}`))).toBe(true);
  expect(calls.mock.calls.some(([p]) => String(p).includes('/history?after=50'))).toBe(true);
});

test('unknown creation response retains ID and refresh never replays POST', async () => {
  let original = '';
  const calls = mount((path, init) => {
    if (path.endsWith('/chat/config')) return reply(cfg);
    if (init.method === 'POST') { original = JSON.parse(String(init.body)).conversation_id; return reply({conversation: {...conv(2), conversation_id: original, topic_id: 'wrong', title: '新会话'}}); }
    return reply({conversations: [conv(1)], next_after: null});
  });
  await screen.findByRole('button', {name: '会话1'});
  await waitFor(() => expect((screen.getByRole('button', {name: '创建会话'}) as HTMLButtonElement).disabled).toBe(true));
  fireEvent.change(screen.getByLabelText('新会话标题'), {target: {value: '新会话'}});
  await waitFor(() => expect((screen.getByRole('button', {name: '创建会话'}) as HTMLButtonElement).disabled).toBe(false));
  fireEvent.click(screen.getByRole('button', {name: '创建会话'}));
  await screen.findByText(/请刷新会话目录核对原 ID/);
  expect(screen.getByText(original)).toBeTruthy();
  fireEvent.click(screen.getByRole('button', {name: '刷新会话'}));
  await waitFor(() => expect(calls.mock.calls.filter(([, i]) => i?.method === 'POST')).toHaveLength(1));
  expect((screen.getByRole('button', {name: '创建会话'}) as HTMLButtonElement).disabled).toBe(true);
});

test('failed first-page history refresh must not enable pagination past missing first page', async () => {
  let firstReads = 0;
  mount((path) => {
    if (path.endsWith('/chat/config')) return reply(cfg);
    if (path.includes('/history?after=50')) return reply({conversation: conv(1), messages: [msg(51)], next_after: null});
    if (path.includes('/history')) { firstReads++; return firstReads === 1 ? reply({conversation: conv(1), messages: Array.from({length:50}, (_, i) => msg(i + 1)), next_after: 50}) : reply({conversation: conv(1), messages: null, next_after: null}); }
    return reply({conversations: [conv(1)], next_after: null});
  });
  fireEvent.click(await screen.findByRole('button', {name: '会话1'}));
  await screen.findByRole('button', {name: '加载更多历史'});
  fireEvent.click(screen.getByRole('button', {name: '刷新历史'}));
  await screen.findByText(/服务端响应格式不可用/);
  expect(screen.queryByRole('button', {name: '加载更多历史'})).toBeNull();
});

test('failed refresh stays locked until valid first page, then paginates without posting', async () => {
  let firstReads = 0;
  const calls = mount((path) => {
    if (path.endsWith('/chat/config')) return reply(cfg);
    if (path.includes('/history?after=50')) return reply({conversation: conv(1), messages: [msg(51)], next_after: null});
    if (path.includes('/history')) {
      firstReads++;
      return firstReads === 2 ? reply({conversation: conv(1), messages: null, next_after: null}) : reply({conversation: conv(1), messages: Array.from({length:50}, (_, i) => msg(i + 1)), next_after: 50});
    }
    return reply({conversations: [conv(1)], next_after: null});
  });
  fireEvent.click(await screen.findByRole('button', {name: '会话1'}));
  await screen.findByRole('button', {name: '加载更多历史'});
  fireEvent.click(screen.getByRole('button', {name: '刷新历史'}));
  await screen.findByText(/服务端响应格式不可用/);
  expect(screen.queryByRole('button', {name: '加载更多历史'})).toBeNull();
  expect(screen.queryByText('消息1')).toBeNull();
  fireEvent.change(screen.getByLabelText('你的问题'), {target: {value: '继续提问'}});
  expect((screen.getByRole('button', {name: '发送问题'}) as HTMLButtonElement).disabled).toBe(true);
  expect(calls.mock.calls.some(([p]) => String(p).includes('/history?after=50'))).toBe(false);
  fireEvent.click(screen.getByRole('button', {name: '刷新历史'}));
  await screen.findByText('消息1');
  expect((screen.getByRole('button', {name: '发送问题'}) as HTMLButtonElement).disabled).toBe(false);
  fireEvent.click(screen.getByRole('button', {name: '加载更多历史'}));
  await screen.findByText('消息51');
  expect(screen.getByText('消息1')).toBeTruthy();
  expect(calls.mock.calls.filter(([, init]) => init?.method === 'POST')).toHaveLength(0);
});
