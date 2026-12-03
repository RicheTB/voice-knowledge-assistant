import { identifier, type Snapshot } from './contracts';
export type Conversation = { conversation_id: string; topic_id: string; title: string; created_at: string; updated_at: string };
export type Message = { seq: number; role: string; text: string; response_id: string };
export type Citation = { chunk_id: string; quote: string; source_id: string; version_sha256: string; start: number; end: number };
export type EvidenceAssessment = { outcome: 'no_candidates' | 'model_abstained' | 'citations_validated' | 'location_unverified' | 'time_unverified' | 'possible_conflict'; provided_count: number };
export type ChatResponse = {
  response_id: string; conversation_id: string; topic_id: string; state: string; question: string;
  result: null | { status: string; answer: string; citations: Citation[]; unanswered_questions?: string[] | null; snapshot: Omit<Snapshot, 'profile_id'> | null; context_revision: number; context_limited: boolean; model_id: string | null; usage: { input_tokens?: number; output_tokens?: number } | null; evidence_assessment?: EvidenceAssessment | null };
  error_code: string | null; created_at: string; updated_at: string;
};
export type StreamSnapshot = { response: ChatResponse; text: string; batch_seq: number; cursor: string };
export type PersistedEvent = { stream_id: string; generation: number; stream_seq: number; kind: 'started' | 'text' | 'terminal'; batch_seq: number | null; text: string | null; state: string | null };
export const running = (response: ChatResponse) => response.state === 'running';
const responseUuidPattern = /^[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}(?![\s\S])/;
function isResponseSnapshot(value: unknown): value is Omit<Snapshot, 'profile_id'> {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return false;
  const snapshot = value as Record<string, unknown>;
  const fields = ['generation_id', 'index_revision', 'data_revision'];
  if (Object.keys(snapshot).length !== fields.length || !fields.every(field => Object.hasOwn(snapshot, field))) return false;
  return typeof snapshot.generation_id === 'string'
    && snapshot.generation_id.length === 36 && responseUuidPattern.test(snapshot.generation_id)
    && Number.isSafeInteger(snapshot.index_revision) && (snapshot.index_revision as number) >= 0
    && Number.isSafeInteger(snapshot.data_revision) && (snapshot.data_revision as number) >= 0;
}
function isPartialCitation(value: unknown): value is Citation {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return false;
  const citation = value as Record<string, unknown>;
  const fields = ['chunk_id', 'source_id', 'version_sha256', 'quote', 'start', 'end'];
  if (Object.keys(citation).length !== fields.length || !fields.every(field => Object.hasOwn(citation, field))) return false;
  const { chunk_id, source_id, version_sha256, quote, start, end } = citation;
  if (typeof chunk_id !== 'string' || !/^[a-f0-9]{64}(?![\s\S])/.test(chunk_id)
      || typeof source_id !== 'string' || !/^[A-Za-z0-9][A-Za-z0-9._-]{0,127}(?![\s\S])/.test(source_id)
      || typeof version_sha256 !== 'string' || !/^[a-f0-9]{64}(?![\s\S])/.test(version_sha256)
      || typeof quote !== 'string' || Array.from(quote).length < 2 || Array.from(quote).length > 1200
      || !quote.trim() || quote !== quote.normalize('NFC')
      || /[\p{Cc}\p{Cs}\p{Cf}]/u.test(quote.replace(/[\t\n]/g, ''))
      || !Number.isSafeInteger(start) || !Number.isSafeInteger(end)
      || (start as number) < 0 || (start as number) >= (end as number) || (end as number) > 250000
      || (end as number) - (start as number) !== Array.from(quote).length) return false;
  return true;
}
export function isChatResponse(value: unknown): value is ChatResponse {
  if (!value || typeof value !== 'object') return false;
  const item = value as ChatResponse;
  if (![item.response_id, item.conversation_id, item.topic_id, item.question].every(field => typeof field === 'string') || !['running', 'succeeded', 'failed', 'cancelled'].includes(item.state)) return false;
  if (item.state !== 'succeeded') return item.result === null;
  const result = item.result;
  if (!result || typeof result !== 'object' || typeof result.answer !== 'string' || !['answered', 'partially_answered', 'insufficient_evidence', 'conflicting_evidence'].includes(result.status) || !Array.isArray(result.citations)) return false;
  // Status and citation consistency applies to historical results too.
  if ((result.status !== 'insufficient_evidence') !== (result.citations.length > 0)) return false;
  if (result.status === 'partially_answered') {
    const { answer } = result;
    if (!answer.trim() || Array.from(answer).length > 4000
        || /\p{C}/u.test(answer.replace(/[\n\t]/g, ''))) return false;
    const unanswered = result.unanswered_questions;
    if (!Array.isArray(unanswered) || unanswered.length < 1 || unanswered.length > 5
        || new Set(unanswered).size !== unanswered.length
        || !result.snapshot
        || result.evidence_assessment?.outcome !== 'citations_validated'
        || !unanswered.every(question => typeof question === 'string' && Array.from(question).length >= 2 && Array.from(question).length <= 160
          && question === question.trim() && question === question.normalize('NFC') && item.question.includes(question)
          && !/[\p{C}]/u.test(question))) return false;
  } else if (result.unanswered_questions !== undefined && result.unanswered_questions !== null
      && (!Array.isArray(result.unanswered_questions) || result.unanswered_questions.length > 0)) return false;
  if (typeof result.context_limited !== 'boolean' || !Number.isSafeInteger(result.context_revision) || (result.model_id !== null && typeof result.model_id !== 'string')) return false;
  if (!result.citations.every(citation => citation && [citation.chunk_id, citation.quote, citation.source_id, citation.version_sha256].every(field => typeof field === 'string') && Number.isSafeInteger(citation.start) && Number.isSafeInteger(citation.end))) return false;
  if (result.status === 'partially_answered'
      && (result.citations.length < 1 || result.citations.length > 8 || !result.citations.every(isPartialCitation))) return false;
  if (result.snapshot !== null && !isResponseSnapshot(result.snapshot)) return false;
  if (result.usage !== null && (!result.usage || typeof result.usage !== 'object' || [result.usage.input_tokens, result.usage.output_tokens].some(count => count !== undefined && (!Number.isSafeInteger(count) || count < 0)))) return false;
  const assessment = result.evidence_assessment;
  if (result.status === 'conflicting_evidence' && assessment?.outcome !== 'possible_conflict') return false;
  // Missing/null means unrecorded: never infer a classification from model/usage.
  if (assessment !== undefined && assessment !== null) {
    if (typeof assessment !== 'object' || Array.isArray(assessment) || Object.keys(assessment).length !== 2 || !Object.hasOwn(assessment, 'outcome') || !Object.hasOwn(assessment, 'provided_count')) return false;
    const count = assessment.provided_count;
    if (!Number.isSafeInteger(count) || count < 0 || count > 5) return false;
    switch (assessment.outcome) {
      case 'no_candidates':
        if (result.status !== 'insufficient_evidence' || count !== 0 || result.model_id !== null || result.usage?.input_tokens !== 0 || result.usage?.output_tokens !== 0) return false;
        break;
      case 'model_abstained':
        if (result.status !== 'insufficient_evidence' || count < 1) return false;
        break;
      case 'time_unverified':
        if (result.status !== 'insufficient_evidence' || count < 1 || result.answer !== '所引原文未包含回答中的全部时刻。请核对原文中的具体时间后再问。') return false;
        break;
      case 'location_unverified':
        if (result.status !== 'insufficient_evidence' || count < 1 || result.citations.length !== 0 || result.answer !== '回答中的位置陈述没有得到所引原文的逐句支持。请核对资料中的地点、时间或限定条件后再问。') return false;
        break;
      case 'citations_validated':
        if (!['answered', 'partially_answered'].includes(result.status) || count < 1 || new Set(result.citations.map(citation => citation.chunk_id)).size > count) return false;
        break;
      case 'possible_conflict': {
        if (result.status !== 'conflicting_evidence' || count < 2 || result.citations.length !== 2 || !result.snapshot) return false;
        if (typeof result.model_id !== 'string' || !result.model_id.trim() || !result.usage
            || Object.keys(result.usage).length !== 2 || ![result.usage.input_tokens, result.usage.output_tokens]
              .every(n => typeof n === 'number' && Number.isSafeInteger(n) && n >= 0 && n <= 1_000_000)) return false;
        const snapshot = result.snapshot;
        if (Object.keys(snapshot).length !== 3) return false;
        if (!/^[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}(?![\s\S])/.test(snapshot.generation_id) || snapshot.index_revision < 0 || snapshot.data_revision < 0) return false;
        const [first, second] = result.citations;
        const digest = /^[0-9a-f]{64}(?![\s\S])/;
        const compact = (quote: string) => quote.normalize('NFC').replace(/[\p{White_Space}\u001c-\u001f]/gu, '');
        if (!result.citations.every(citation => {
          const length = Array.from(citation.quote).length;
          return Object.keys(citation).length === 6 && identifier.test(citation.source_id) && !/[\r\n\u2028\u2029]/u.test(citation.source_id) && digest.test(citation.chunk_id) && digest.test(citation.version_sha256) &&
            length >= 2 && length <= 1200 && compact(citation.quote).length > 0 && !/[\p{Cc}\p{Cs}\p{Cf}]/u.test(citation.quote.replace(/[\t\n]/g, '')) &&
            citation.start >= 0 && citation.end <= 250000 && citation.end - citation.start === length;
        })) return false;
        if (first.source_id === second.source_id || first.chunk_id === second.chunk_id || compact(first.quote) === compact(second.quote)) return false;
        if (result.answer !== `两份资料的说法可能不一致。请核对日期和适用范围。\n\n来源 ${first.source_id}：${first.quote}\n\n来源 ${second.source_id}：${second.quote}`) return false;
        break;
      }
      default: return false;
    }
  }
  return true;
}
export type ChatRecovery = Record<string, { key: string; pending: boolean }>;
export const dataLabels = { question: '当前问题', evidence: '资料证据', history: '会话历史', topic_memory: '主题记忆', profile_memory: '个人记忆' };
export type DataKind = keyof typeof dataLabels;
export type ModelConfig = { enabled: boolean; provider: string; configured: boolean; model_id: string | null; max_output_tokens: number; profile: null | { price_version: string; input_price_microusd_per_million: number; output_price_microusd_per_million: number; input_token_limit: number; endpoint: string } };
export type PolicySpec = NonNullable<ModelConfig['profile']> & { provider: 'deepseek'; model_id: string; monthly_limit_microusd: number; topic_limit_microusd: number; call_limit_microusd: number; output_token_limit: number; allowed_data: DataKind[]; expires_at: string };
export type PolicySummary = { month: string; owner_version: number; monthly_limit_microusd: number | null; spent: number; reserved: number; frozen: boolean; grant: null | { version: number; active: boolean; spec: PolicySpec }; topic_spent: number; topic_reserved: number };
export type Operation = { operation_id: string; response_id: string; topic_id: string; month: string; grant_version: number; spec: PolicySpec; data_kinds: DataKind[]; snapshot: unknown; context_revision: number; input_tokens_bound: number; output_tokens_bound: number; state: 'dispatching' | 'unknown' | 'settled' | 'released'; input_tokens: number | null; output_tokens: number | null; overrun: boolean; reserved_microusd: number; actual_microusd: number | null; created_at: string; updated_at: string; deadline_at: string };
/** Decimal arithmetic only: reject hidden precision, scientific notation and unsafe integers. */
export function usdToMicro(value: string): number | null {
  if (value.length > 20 || !/^(0|[1-9]\d*)(\.\d{1,6})?$/.test(value)) return null;
  const [whole, fraction = ''] = value.split('.');
  const amount = BigInt(whole) * 1_000_000n + BigInt(fraction.padEnd(6, '0'));
  return amount > 0n && amount <= 1_000_000_000_000n ? Number(amount) : null;
}
export const normalizedText = (value: string) => value.replace(/\r\n?/g, '\n').normalize('NFC').trim();
export function validText(value: string, limit = 2000) {
  const text = normalizedText(value);
  return Array.from(text).length > 0 && Array.from(text).length <= limit && new TextEncoder().encode(text).length <= 8192 && !/[\p{C}]/u.test(text.replace(/[\n\t]/g, ''));
}
export function microToUsd(value: number | null) {
  if (value === null) return '未配置';
  if (!Number.isSafeInteger(value) || value < 0) return '不可用';
  return `${Math.floor(value / 1_000_000)}.${String(value % 1_000_000).padStart(6, '0')} USD`;
}
