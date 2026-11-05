import { Api, ApiError } from './api';
import type { Conversation } from './chat-contracts';
import type { Job, Source } from './contracts';
import { identifier } from './contracts';
import { isImportJob } from './source-contracts';

export type RemovalReceipt = {
  source_id: string; version_sha256: string; removed: boolean; retention: 'audit_retained';
  index_state: 'unchanged' | 'empty' | 'rebuilding' | 'ready' | 'failed' | 'cancelled' | 'stale' | 'rebuild_required';
  index: Job | null;
};
export type SourceRemoval = { source: Source; receipt: RemovalReceipt | null; message: string };
export type ConversationRemoval = {
  conversation: Conversation; state: 'unknown' | 'available' | 'removed' | 'unavailable'; message: string;
};
type Session = { sources: SourceRemoval[]; conversations: ConversationRemoval[] };
// Like the existing collection recovery keys: page-memory only, scoped to the API
// session and topic. A panel/topic switch must not turn an unknown POST into a new one.
const sessions = new WeakMap<Api, Map<string, Session>>();
export function removalSession(api: Api, topicId: string): Session {
  let topics = sessions.get(api);
  if (!topics) { topics = new Map(); sessions.set(api, topics); }
  let session = topics.get(topicId);
  if (!session) { session = { sources: [], conversations: [] }; topics.set(topicId, session); }
  return session;
}
export const validRemovalSource = (source: Source) => identifier.test(source.source_id) && /^[0-9a-f]{64}$/.test(source.version_sha256);

/** Exact DEV021 response, bound to the original identity and original import job. */
export function removalReceipt(value: unknown, topicId: string, source: Source, previous?: RemovalReceipt | null): RemovalReceipt {
  const invalid = () => { throw new ApiError(502, 'invalid_response'); };
  if (!value || typeof value !== 'object' || Array.isArray(value)) return invalid();
  const item = value as RemovalReceipt;
  const keys = ['source_id', 'version_sha256', 'removed', 'retention', 'index_state', 'index'];
  if (Object.keys(item).length !== keys.length || !keys.every(key => Object.hasOwn(item, key)) ||
    item.source_id !== source.source_id || item.version_sha256 !== source.version_sha256 ||
    typeof item.removed !== 'boolean' || item.retention !== 'audit_retained') return invalid();
  if (!item.removed) {
    if (item.index_state !== 'unchanged' || item.index !== null) return invalid();
    return item;
  }
  if (item.index_state === 'rebuild_required' || item.index_state === 'empty' && item.index === null) {
    if (item.index !== null) return invalid();
    return item;
  }
  const job = item.index;
  if (!isImportJob(job) || job.scope_id !== topicId || job.inputs.some(input => input.source_id === source.source_id) ||
    previous?.index && previous.index.task_id !== job.task_id) return invalid();
  const state = job.state === 'succeeded' ? (job.result_current ? 'ready' : 'stale') :
    job.state === 'queued' || job.state === 'running' ? 'rebuilding' : job.state;
  // Current scope may have become empty after this original job was created.
  if (item.index_state !== 'empty' && item.index_state !== state) return invalid();
  return item;
}

export function deletedReceipt(value: unknown): boolean {
  if (!value || typeof value !== 'object' || Array.isArray(value) || Object.keys(value).length !== 1 ||
    !Object.hasOwn(value, 'deleted') || typeof (value as { deleted: unknown }).deleted !== 'boolean') throw new ApiError(502, 'invalid_response');
  return (value as { deleted: boolean }).deleted;
}

export const indexMessages: Record<RemovalReceipt['index_state'], string> = {
  unchanged: '原版本尚未确认移除。请刷新当前来源并重新核对；不会重发移除请求。',
  empty: '已移除；当前没有剩余资料，无需创建空索引任务。',
  rebuilding: '已移除；剩余资料索引正在排队或构建，暂时不可用。',
  ready: '已移除；剩余资料索引已就绪（本次查询时点有效）。',
  failed: '已移除；剩余资料索引失败，请查看原任务并检查本机服务。',
  cancelled: '已移除；剩余资料索引已取消。',
  stale: '已移除；原索引结果已过期，不能用作当前检索。',
  rebuild_required: '已移除；剩余快照超出重建限制或暂不能重建，需要显式整理完整批次后重建索引。',
};
