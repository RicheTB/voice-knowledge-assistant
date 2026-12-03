import { Api, ApiError } from './api';
import { identifier } from './contracts';

export const privacyRetained = ['billing_audit', 'owner_profile', 'deletion_receipt', 'external_backups'] as const;
export const privacyCountNames = ['sources', 'conversations', 'messages', 'memory_versions', 'knowledge_proposals', 'raw_bytes', 'pending_tasks'] as const;
export type PrivacyPreview = {
  topic_id: string; purged: boolean; confirmation_sha256: string;
  counts: Record<typeof privacyCountNames[number], number>; retained: typeof privacyRetained;
};
export type PrivacyReceipt = {
  topic_id: string; key: string; state: 'purged'; purged_at: string;
  retained: typeof privacyRetained; backup_cleanup_required: true;
};
export type PrivacyManifest = {
  schema_version: 1; instance_id: string; owner_id: string; topic_id: string;
  key: string; purged_at: string; manifest_sha256: string;
};
export type PrivacyAttempt = {
  topicId: string; key: string; expectedSha256?: string; receipt: PrivacyReceipt | null;
  message: string; ownerId: string; instanceId: string;
};
type PrivacySession = { id: number; attempts: Map<string, PrivacyAttempt> };
const sessions = new WeakMap<Api, PrivacySession>();
let nextSessionId = 0;
/** Connection and topic scoped, page memory only. Never store a credential or content. */
export function privacySession(api: Api): PrivacySession {
  let session = sessions.get(api);
  if (!session) { session = { id: ++nextSessionId, attempts: new Map() }; sessions.set(api, session); }
  return session;
}
export const privacyUuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
const hash = /^[0-9a-f]{64}$/;
const invalid = (): never => { throw new ApiError(502, 'invalid_response'); };
function exact(value: unknown, fields: readonly string[]): Record<string, unknown> {
  if (!value || typeof value !== 'object' || Array.isArray(value) ||
    Object.keys(value).length !== fields.length || !fields.every(field => Object.hasOwn(value, field))) return invalid();
  return value as Record<string, unknown>;
}
function retained(value: unknown) {
  return Array.isArray(value) && value.length === privacyRetained.length && value.every((item, index) => item === privacyRetained[index]);
}
function timestamp(value: unknown): value is string {
  if (typeof value !== 'string' || !/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2})$/.test(value) || !Number.isFinite(Date.parse(value))) return false;
  const [year, month, day, hour, minute, second] = value.slice(0, 19).split(/[-T:]/).map(Number);
  return year >= 1 && month >= 1 && month <= 12 && day >= 1 &&
    day <= new Date(Date.UTC(year, month, 0)).getUTCDate() && hour <= 23 && minute <= 59 && second <= 59;
}
export function privacyPreview(value: unknown, topicId: string): PrivacyPreview {
  const item = exact(value, ['topic_id', 'purged', 'confirmation_sha256', 'counts', 'retained']);
  if (!identifier.test(topicId) || item.topic_id !== topicId || typeof item.purged !== 'boolean' ||
    typeof item.confirmation_sha256 !== 'string' || !hash.test(item.confirmation_sha256) || !retained(item.retained)) return invalid();
  const counts = exact(item.counts, privacyCountNames);
  if (!privacyCountNames.every(name => Number.isSafeInteger(counts[name]) && (counts[name] as number) >= 0)) return invalid();
  return item as PrivacyPreview;
}
export function privacyReceipt(value: unknown, topicId: string, key: string, previous?: PrivacyReceipt | null): PrivacyReceipt {
  const item = exact(value, ['topic_id', 'key', 'state', 'purged_at', 'retained', 'backup_cleanup_required']);
  if (!identifier.test(topicId) || !privacyUuid.test(key) || item.topic_id !== topicId || item.key !== key ||
    item.state !== 'purged' || !timestamp(item.purged_at) || !retained(item.retained) || item.backup_cleanup_required !== true ||
    previous && item.purged_at !== previous.purged_at) return invalid();
  return item as PrivacyReceipt;
}
/** Validate against independent expected identity, never the manifest's own owner. */
export async function privacyManifest(value: unknown, receipt: PrivacyReceipt, ownerId: string, instanceId?: string): Promise<PrivacyManifest> {
  const item = exact(value, ['schema_version', 'instance_id', 'owner_id', 'topic_id', 'key', 'purged_at', 'manifest_sha256']);
  if (item.schema_version !== 1 || typeof item.instance_id !== 'string' || !privacyUuid.test(item.instance_id) ||
    !identifier.test(ownerId) || item.owner_id !== ownerId || instanceId && item.instance_id !== instanceId ||
    item.topic_id !== receipt.topic_id || item.key !== receipt.key || item.purged_at !== receipt.purged_at ||
    typeof item.manifest_sha256 !== 'string' || !hash.test(item.manifest_sha256)) return invalid();
  // Confirmed DEV022: compact sorted JSON, UTF-8, no ASCII escaping. Dates stay verbatim.
  const canonical = Object.fromEntries(Object.entries(item).filter(([key]) => key !== 'manifest_sha256').sort(([a], [b]) => a < b ? -1 : a > b ? 1 : 0));
  if (!globalThis.crypto?.subtle) return invalid();
  const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(JSON.stringify(canonical)));
  const actual = Array.from(new Uint8Array(digest), byte => byte.toString(16).padStart(2, '0')).join('');
  if (actual !== item.manifest_sha256) return invalid();
  return item as PrivacyManifest;
}
