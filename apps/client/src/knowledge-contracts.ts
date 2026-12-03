import { ApiError } from './api';
import { validText } from './chat-contracts';

export type KnowledgeProposal = {
  proposal_id: string; topic_id: string; generation_id: string; source_id: string;
  version_sha256: string; chunk_id: string; start: number; end: number;
  subject: string; predicate: string; object: string; quote: string;
  valid_from: string | null; valid_until: string | null;
  status: 'pending' | 'accepted' | 'rejected'; version: number;
  evidence_current: boolean; conflicts_with: string[]; created_at: string; reviewed_at: string | null;
};
const invalid = () => new ApiError(502, 'invalid_response');
const uuid = /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i;
const digest = /^[0-9a-f]{64}$/;
function iso(value: unknown): value is string {
  return typeof value === 'string' && /(?:Z|[+-]\d{2}:\d{2})$/.test(value) && Number.isFinite(Date.parse(value));
}
function nullableIso(value: unknown): value is string | null { return value === null || iso(value); }
function isProposal(value: unknown, topicId: string): value is KnowledgeProposal {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return false;
  const p = value as Record<string, unknown>;
  const keys = ['proposal_id', 'topic_id', 'generation_id', 'source_id', 'version_sha256', 'chunk_id', 'start', 'end', 'subject', 'predicate', 'object', 'quote', 'valid_from', 'valid_until', 'status', 'version', 'evidence_current', 'conflicts_with', 'created_at', 'reviewed_at'];
  if (Object.keys(p).length !== keys.length || keys.some(key => !(key in p))) return false;
  if (typeof p.proposal_id !== 'string' || !uuid.test(p.proposal_id) || p.topic_id !== topicId ||
    typeof p.generation_id !== 'string' || !uuid.test(p.generation_id) ||
    typeof p.source_id !== 'string' || !/^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$/.test(p.source_id) ||
    typeof p.version_sha256 !== 'string' || !digest.test(p.version_sha256) ||
    typeof p.chunk_id !== 'string' || !digest.test(p.chunk_id) ||
    !Number.isSafeInteger(p.start) || (p.start as number) < 0 ||
    !Number.isSafeInteger(p.end) || (p.end as number) <= (p.start as number) ||
    typeof p.subject !== 'string' || p.subject.length < 1 || p.subject.length > 64 || !validText(p.subject) ||
    typeof p.predicate !== 'string' || p.predicate.length < 1 || p.predicate.length > 32 || !validText(p.predicate) ||
    typeof p.object !== 'string' || p.object.length < 1 || p.object.length > 64 || !validText(p.object) ||
    typeof p.quote !== 'string' || p.quote.length < 1 || p.quote.length > 200 || !validText(p.quote) ||
    (p.end as number) - (p.start as number) !== p.quote.length ||
    !nullableIso(p.valid_from) || !nullableIso(p.valid_until) ||
    !['pending', 'accepted', 'rejected'].includes(String(p.status)) ||
    !Number.isSafeInteger(p.version) || (p.version as number) < 1 ||
    typeof p.evidence_current !== 'boolean' || !Array.isArray(p.conflicts_with) ||
    p.conflicts_with.some(id => typeof id !== 'string' || !uuid.test(id) || id === p.proposal_id) ||
    new Set(p.conflicts_with).size !== p.conflicts_with.length || !iso(p.created_at) ||
    !nullableIso(p.reviewed_at) || (p.status === 'pending') !== (p.reviewed_at === null)) return false;
  if (p.valid_from && p.valid_until && Date.parse(p.valid_from as string) >= Date.parse(p.valid_until as string)) return false;
  return true;
}
export function knowledgeProposals(value: unknown, topicId: string): KnowledgeProposal[] {
  if (!value || typeof value !== 'object' || Array.isArray(value) || Object.keys(value).length !== 2 ||
    !('topic_id' in value) || !('proposals' in value) || value.topic_id !== topicId || !Array.isArray(value.proposals) || value.proposals.length > 500 ||
    !value.proposals.every((item: unknown) => isProposal(item, topicId))) throw invalid();
  const proposals = value.proposals as KnowledgeProposal[];
  if (new Set(proposals.map(item => item.proposal_id)).size !== proposals.length ||
    proposals.some(item => item.conflicts_with.some(id => !proposals.some(other => other.proposal_id === id)))) throw invalid();
  return proposals;
}
export function knowledgeImportReceipt(value: unknown) {
  if (!value || typeof value !== 'object' || Array.isArray(value) || Object.keys(value).length !== 2 ||
    !Number.isSafeInteger((value as Record<string, unknown>).created_count) ||
    !Number.isSafeInteger((value as Record<string, unknown>).existing_count) ||
    ((value as Record<string, number>).created_count + (value as Record<string, number>).existing_count) > 500) throw invalid();
  return value as { created_count: number; existing_count: number };
}
export function knowledgeReviewReceipt(value: unknown, proposalId: string, status: 'accepted' | 'rejected', expectedVersion: number) {
  if (!value || typeof value !== 'object' || Array.isArray(value) || Object.keys(value).length !== 3 ||
    (value as Record<string, unknown>).proposal_id !== proposalId ||
    (value as Record<string, unknown>).status !== status ||
    (value as Record<string, unknown>).version !== expectedVersion + 1) throw invalid();
  return value as { proposal_id: string; status: 'accepted' | 'rejected'; version: number };
}
