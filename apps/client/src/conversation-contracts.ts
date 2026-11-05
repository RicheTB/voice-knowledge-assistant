import { ApiError } from './api';
import { validText } from './chat-contracts';
import type { Conversation, Message } from './chat-contracts';

type RecordValue = Record<string, unknown>;
const invalid = () => new ApiError(502, 'invalid_response');
const uuid = (value: unknown): value is string => typeof value === 'string' && /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/.test(value);
function record(value: unknown, keys: string[]): RecordValue {
  if (!value || typeof value !== 'object' || Array.isArray(value) || Object.keys(value).length !== keys.length || !keys.every(key => Object.hasOwn(value, key))) throw invalid();
  return value as RecordValue;
}
function conversation(value: unknown, topicId: string, id?: string): Conversation {
  const item = record(value, ['conversation_id', 'topic_id', 'title', 'created_at', 'updated_at']);
  if (!uuid(item.conversation_id) || item.topic_id !== topicId || (id !== undefined && item.conversation_id !== id) ||
      typeof item.title !== 'string' || !validText(item.title, 128) ||
      ![item.created_at, item.updated_at].every(time => typeof time === 'string' && time.length <= 64 && Number.isFinite(Date.parse(time)))) throw invalid();
  return item as Conversation;
}
export function conversationCreated(value: unknown, topicId: string, id: string, title: string): Conversation {
  const envelope = record(value, ['conversation']);
  const item = conversation(envelope.conversation, topicId, id);
  if (item.title !== title) throw invalid();
  return item;
}
export function conversationPage(value: unknown, topicId: string, after?: string): { conversations: Conversation[]; next_after: string | null } {
  const envelope = record(value, ['conversations', 'next_after']);
  if (!Array.isArray(envelope.conversations) || envelope.conversations.length > 50) throw invalid();
  let previous = after ?? '';
  const items = envelope.conversations.map(value => {
    const item = conversation(value, topicId);
    if (item.conversation_id <= previous) throw invalid();
    previous = item.conversation_id;
    return item;
  });
  const cursor = envelope.next_after;
  if (cursor !== null && (!uuid(cursor) || items.length !== 50 || cursor !== previous)) throw invalid();
  return { conversations: items, next_after: cursor as string | null };
}
export function conversationHistory(value: unknown, topicId: string, id: string, after = 0): { conversation: Conversation; messages: Message[]; next_after: number | null } {
  const envelope = record(value, ['conversation', 'messages', 'next_after']);
  const current = conversation(envelope.conversation, topicId, id);
  if (!Array.isArray(envelope.messages) || envelope.messages.length > 50) throw invalid();
  let previous = after;
  const messages = envelope.messages.map(value => {
    const item = record(value, ['seq', 'role', 'text', 'response_id']);
    if (!Number.isSafeInteger(item.seq) || (item.seq as number) <= previous || !['user', 'assistant'].includes(item.role as string) || typeof item.text !== 'string' || !uuid(item.response_id)) throw invalid();
    previous = item.seq as number;
    return item as Message;
  });
  const cursor = envelope.next_after;
  if (cursor !== null && (!Number.isSafeInteger(cursor) || messages.length !== 50 || cursor !== previous)) throw invalid();
  return { conversation: current, messages, next_after: cursor as number | null };
}
