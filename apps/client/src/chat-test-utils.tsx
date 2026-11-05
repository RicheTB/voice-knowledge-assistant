import { fireEvent, render, screen } from '@testing-library/react';
import { App } from './App';
import { chooseTopic, connect, installFetch, response as json } from './test-utils';
import type { ChatResponse, Conversation, ModelConfig, Operation, PolicySpec, PolicySummary } from './chat-contracts';

export const conversation: Conversation = { conversation_id: '12345678-1234-4234-8234-123456789012', topic_id: 'topic-a', title: '中文测试会话', created_at: '2026-11-05T00:00:00Z', updated_at: '2026-11-05T00:00:00Z' };
export const config: ModelConfig = { enabled: true, provider: 'deepseek', configured: true, model_id: 'deepseek-v4-flash', max_output_tokens: 1024, profile: { endpoint: 'https://api.deepseek.com', price_version: 'deepseek-usd-2026-11-05-peak', input_price_microusd_per_million: 300000, output_price_microusd_per_million: 1200000, input_token_limit: 1048576 } };
export const spec: PolicySpec = { ...config.profile!, provider: 'deepseek', model_id: config.model_id!, monthly_limit_microusd: 1000000, topic_limit_microusd: 1000000, call_limit_microusd: 500000, output_token_limit: 1024, allowed_data: ['question', 'evidence'], expires_at: '2026-11-06T00:00:00Z' };
export const summary: PolicySummary = { month: '2026-11', owner_version: 0, monthly_limit_microusd: null, spent: 0, reserved: 0, frozen: false, grant: null, topic_spent: 0, topic_reserved: 0 };
export const answer: ChatResponse = { response_id: '22345678-1234-4234-8234-123456789012', conversation_id: conversation.conversation_id, topic_id: 'topic-a', state: 'succeeded', question: '中文问题', result: { status: 'answered', answer: '已保存的中文答案', citations: [{ chunk_id: 'chunk-1', quote: '合成原文', source_id: '合成资料', version_sha256: 'a'.repeat(64), start: 0, end: 4 }], snapshot: { generation_id: '32345678-1234-4234-8234-123456789012', index_revision: 1, data_revision: 2 }, context_revision: 3, context_limited: true, model_id: config.model_id, usage: { input_tokens: 12, output_tokens: 5 } }, error_code: null, created_at: '2026-11-05T00:00:00Z', updated_at: '2026-11-05T00:00:00Z' };
export const inProgress: ChatResponse = { ...answer, state: 'running', result: null };
export const operation: Operation = { operation_id: '42345678-1234-4234-8234-123456789012', response_id: answer.response_id, topic_id: 'topic-a', month: '2026-10', grant_version: 1, spec, data_kinds: ['question', 'evidence'], snapshot: null, context_revision: 3, input_tokens_bound: 1048576, output_tokens_bound: 1024, state: 'unknown', input_tokens: null, output_tokens: null, overrun: false, reserved_microusd: 315803, actual_microusd: null, created_at: '2026-10-31T23:59:00Z', updated_at: '2026-11-01T00:01:00Z', deadline_at: '2026-11-01T00:01:00Z' };
export const conversationPath = `/v1/topics/topic-a/conversations/${conversation.conversation_id}`;
export const responsePath = `/v1/topics/topic-a/responses/${answer.response_id}`;
export function chatFetch(extra?: (path: string, init: RequestInit) => Response | Promise<Response> | undefined) {
  return installFetch((path, init) => {
    const custom = extra?.(path, init); if (custom) return custom;
    if (path === '/v1/chat/config') return json(config);
    if (path.endsWith('/conversations')) return json({ conversations: [conversation], next_after: null });
    if (path.includes('/history')) return json({ conversation, messages: [], next_after: null });
    if (path.endsWith('/model-policy')) return json(summary);
    if (path.includes('/model-operations')) return json({ operations: [], next_after: null });
    if (path.startsWith('/v1/memories')) return json({ memories: [] });
  });
}
export async function workspace() { render(<App />); connect(); await chooseTopic(); }
export async function openChat() {
  await workspace(); fireEvent.click(screen.getByRole('button', { name: '会话与聊天' }));
  fireEvent.click(await screen.findByRole('button', { name: conversation.title }));
  await screen.findByText('还没有历史消息。');
}
export function ask() {
  fireEvent.change(screen.getByLabelText('你的问题'), { target: { value: '中文问题' } });
  fireEvent.click(screen.getByRole('button', { name: '发送问题' }));
}
export function eventResponse(events: { id: string; data: unknown }[]) {
  const bytes = new TextEncoder().encode(events.map(event => `: heartbeat\r\nid: ${event.id}\r\ndata: ${JSON.stringify(event.data)}\r\n\r\n`).join(''));
  return new Response(new ReadableStream({ start(controller) { for (const byte of bytes) controller.enqueue(new Uint8Array([byte])); controller.close(); } }), { headers: { 'Content-Type': 'text/event-stream' } });
}
