import { Api, ApiError } from './api';
import { canonicalSupplementUrl, isCollectionJob } from './source-contracts';
import type { CollectionJob } from './source-contracts';

export type ResearchPolicy = {
  enabled: boolean; live: boolean; revision: number; urls: string[]; max_runs: number;
  per_run_request_limit: number; total_request_limit: number; run_seconds: number;
  expires_at: string | null; started_runs: number; allocated_requests: number;
  trigger: 'no_candidates' | 'no_candidates_or_partially_answered';
  discovery: 'registered_urls'; max_rounds: 1; model_calls: 0;
};
export type ResearchPolicyInput = {
  enabled: boolean; partial_answers_enabled: boolean; expected_revision: number; urls: string[]; max_runs: number;
  per_run_request_limit: number; total_request_limit: number; run_seconds: number; ttl_seconds: number;
};
export const researchReasons = {
  duplicate_question: '同一授权版本已为相同问题安排补采', budget_exhausted: '次数或请求预留额度已用尽',
  policy_expired: '自动补采授权已到期', authorization_required: '来源网络授权不可用',
  pending_limit: '等待或运行任务已达上限', source_rejected: '来源未通过采集校验', key_conflict: '任务身份发生冲突，未绑定采集',
} as const;
export type ResearchRun = {
  run_id: string; response_id: string; policy_revision: number; decision: 'queued' | 'stopped';
  reason: keyof typeof researchReasons | null; created_at: string; collection: CollectionJob | null;
};
const object = (value: unknown): value is Record<string, unknown> => !!value && typeof value === 'object' && !Array.isArray(value);
const exact = (value: Record<string, unknown>, keys: string[]) => Object.keys(value).length === keys.length && keys.every(key => Object.hasOwn(value, key));
const integer = (value: unknown, min = 0, max = Number.MAX_SAFE_INTEGER): value is number => typeof value === 'number' && Number.isSafeInteger(value) && value >= min && value <= max;
export const researchUuid = (value: unknown): value is string => typeof value === 'string' && /^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(value);
function timestamp(value: unknown): value is string {
  if (typeof value !== 'string' || !/^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?(?:Z|[+-](?:[01]\d|2[0-3]):[0-5]\d)$/.test(value) || !Number.isFinite(Date.parse(value))) return false;
  const [year, month, day, hour, minute, second] = value.slice(0, 19).split(/[-T:]/).map(Number);
  const end = new Date(0); end.setUTCFullYear(year, month, 0);
  return year >= 1 && month >= 1 && month <= 12 && day >= 1 && day <= end.getUTCDate() && hour <= 23 && minute <= 59 && second <= 59;
}
const validUrls = (value: unknown): value is string[] => Array.isArray(value) && value.length >= 1 && value.length <= 5 && value.every(url => typeof url === 'string' && canonicalSupplementUrl(url) === url) && new Set(value).size === value.length;
export function isResearchPolicy(value: unknown): value is ResearchPolicy {
  if (!object(value) || !exact(value, ['enabled', 'live', 'revision', 'urls', 'max_runs', 'per_run_request_limit', 'total_request_limit', 'run_seconds', 'expires_at', 'started_runs', 'allocated_requests', 'trigger', 'discovery', 'max_rounds', 'model_calls']) || typeof value.enabled !== 'boolean' || typeof value.live !== 'boolean' || !integer(value.revision) || !['no_candidates', 'no_candidates_or_partially_answered'].includes(value.trigger as string) || value.discovery !== 'registered_urls' || value.max_rounds !== 1 || value.model_calls !== 0) return false;
  if (!value.enabled) return !value.live && value.trigger === 'no_candidates' && Array.isArray(value.urls) && value.urls.length === 0 && value.expires_at === null && ['max_runs', 'per_run_request_limit', 'total_request_limit', 'run_seconds', 'started_runs', 'allocated_requests'].every(key => value[key] === 0);
  return value.revision >= 1 && validUrls(value.urls) && integer(value.max_runs, 1, 5) && integer(value.per_run_request_limit, value.urls.length, 20) && integer(value.total_request_limit, value.per_run_request_limit, 20) && integer(value.run_seconds, 30, 600) && timestamp(value.expires_at) && integer(value.started_runs, 0, value.max_runs) && integer(value.allocated_requests, 0, value.total_request_limit) && value.allocated_requests === value.started_runs * value.per_run_request_limit;
}
export function isResearchPolicyInput(value: unknown): value is ResearchPolicyInput {
  if (!object(value) || !exact(value, ['enabled', 'partial_answers_enabled', 'expected_revision', 'urls', 'max_runs', 'per_run_request_limit', 'total_request_limit', 'run_seconds', 'ttl_seconds']) || typeof value.enabled !== 'boolean' || typeof value.partial_answers_enabled !== 'boolean' || !integer(value.expected_revision, 0, Number.MAX_SAFE_INTEGER - 1)) return false;
  if (!value.enabled) return !value.partial_answers_enabled && Array.isArray(value.urls) && value.urls.length === 0 && ['max_runs', 'per_run_request_limit', 'total_request_limit', 'run_seconds', 'ttl_seconds'].every(key => value[key] === 0);
  return validUrls(value.urls) && integer(value.max_runs, 1, 5) && integer(value.per_run_request_limit, value.urls.length, 20) && integer(value.total_request_limit, value.per_run_request_limit, 20) && integer(value.run_seconds, 30, 600) && integer(value.ttl_seconds, 1, 86400);
}
export function isResearchRun(value: unknown, topicId?: string): value is ResearchRun {
  if (!object(value) || !exact(value, ['run_id', 'response_id', 'policy_revision', 'decision', 'reason', 'created_at', 'collection']) || !researchUuid(value.run_id) || !researchUuid(value.response_id) || !integer(value.policy_revision, 1) || !timestamp(value.created_at)) return false;
  if (value.decision === 'stopped') return value.collection === null && typeof value.reason === 'string' && Object.hasOwn(researchReasons, value.reason);
  return value.decision === 'queued' && value.reason === null && isCollectionJob(value.collection) && !!value.collection.supplement && value.collection.supplement.gap_kind === 'missing_evidence' && (!topicId || !value.collection.index || value.collection.index.scope_id === topicId);
}
const invalid = (): never => { throw new ApiError(502, 'invalid_response'); };
export function researchPolicy(value: unknown, submitted?: ResearchPolicyInput): ResearchPolicy {
  if (!isResearchPolicy(value)) return invalid();
  if (submitted && (value.revision !== submitted.expected_revision + 1 || value.enabled !== submitted.enabled || (value.trigger === 'no_candidates_or_partially_answered') !== submitted.partial_answers_enabled || JSON.stringify([...value.urls].sort()) !== JSON.stringify([...submitted.urls].sort()) || ['max_runs', 'per_run_request_limit', 'total_request_limit', 'run_seconds'].some(key => value[key as keyof ResearchPolicy] !== submitted[key as keyof ResearchPolicyInput]))) return invalid();
  return value;
}
/** Preserve microsecond ordering rather than rounding database timestamps to milliseconds. */
const instant = (date: string) => BigInt(Date.parse(date)) * 1000n + BigInt((/\.(\d+)/.exec(date)?.[1] ?? '').padEnd(6, '0').slice(3));
export function researchRuns(value: unknown, topicId?: string): { runs: ResearchRun[]; has_more: boolean } {
  if (!object(value) || !exact(value, ['runs', 'has_more']) || !Array.isArray(value.runs) || value.runs.length > 20 || !value.runs.every(run => isResearchRun(run, topicId)) || typeof value.has_more !== 'boolean') return invalid();
  const runs = value.runs as ResearchRun[];
  if (new Set(runs.map(run => run.run_id)).size !== runs.length || new Set(runs.map(run => run.response_id)).size !== runs.length || runs.some((run, index) => index > 0 && (instant(run.created_at) > instant(runs[index - 1].created_at) || instant(run.created_at) === instant(runs[index - 1].created_at) && run.run_id.toLowerCase() >= runs[index - 1].run_id.toLowerCase()))) return invalid();
  return { runs, has_more: value.has_more };
}
export function researchOutcome(value: unknown, responseId: string, expected?: ResearchRun, topicId?: string): ResearchRun | null {
  if (!researchUuid(responseId) || !object(value) || !exact(value, ['run']) || value.run !== null && !isResearchRun(value.run, topicId)) return invalid();
  const run = value.run as ResearchRun | null;
  if (run && run.response_id !== responseId || expected && (!run || !sameRun(expected, run))) return invalid();
  return run;
}
function sameRun(previous: ResearchRun, next: ResearchRun) {
  return previous.run_id === next.run_id && previous.response_id === next.response_id && previous.policy_revision === next.policy_revision && previous.created_at === next.created_at && previous.decision === next.decision && previous.reason === next.reason && previous.collection?.task_id === next.collection?.task_id &&
    sameSupplement(previous.collection?.supplement, next.collection?.supplement) &&
    (!previous.collection?.index || previous.collection.index.task_id === next.collection?.index?.task_id);
}
function sameSupplement(previous: CollectionJob['supplement'], next: CollectionJob['supplement']) {
  if (previous == null || next == null) return previous === next;
  return previous.question === next.question && previous.gap_kind === next.gap_kind && previous.request_limit === next.request_limit && previous.run_seconds === next.run_seconds;
}
type ResearchState = {
  policyAttempt: ResearchPolicyInput | null; cancellations: Map<string, string>; known: Map<string, ResearchRun>;
  readRecovery: { required: boolean; policy: boolean; runs: boolean }; outcomeRefreshRequired: Set<string>;
};
const sessions = new WeakMap<Api, { id: number; topics: Map<string, ResearchState> }>();
let nextId = 0;
/** API object and topic, never credentials, localStorage, or a replacement response key. */
export function researchSession(api: Api, topic: string) {
  let session = sessions.get(api);
  if (!session) { session = { id: ++nextId, topics: new Map() }; sessions.set(api, session); }
  let state = session.topics.get(topic);
  if (!state) { state = { policyAttempt: null, cancellations: new Map(), known: new Map(), readRecovery: { required: false, policy: false, runs: false }, outcomeRefreshRequired: new Set() }; session.topics.set(topic, state); }
  return { id: session.id, state };
}
export function rememberResearchRun(state: ResearchState, run: ResearchRun) {
  const previous = state.known.get(run.run_id);
  if (previous && !sameRun(previous, run) || [...state.known.values()].some(item => item.response_id === run.response_id && item.run_id !== run.run_id)) return invalid();
  state.known.set(run.run_id, run);
  return run;
}
