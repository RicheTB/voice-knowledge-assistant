// Public fields match workspace routes and import_routes.py / search_routes.py.
export type Topic = { topic_id: string; name: string; source_count: number; indexed: boolean };
export type Source = { source_id: string; version_sha256: string; char_count: number };
export type Job = {
  task_id: string;
  state: 'queued' | 'running' | 'succeeded' | 'cancelled' | 'failed';
  attempts: number;
  owner_id: string;
  scope_id: string;
  profile_id: string;
  base_data_revision: number;
  base_index_revision: number;
  result_generation_id: string | null;
  result_index_revision: number | null;
  result_current: boolean;
  error_code: string | null;
  inputs: { source_id: string; raw_sha256: string; raw_size: number; version_sha256: string }[];
};
export type Snapshot = {
  generation_id: string; index_revision: number; data_revision: number; profile_id: string;
};
export type Evidence = {
  chunk_id: string; source_id: string; version_sha256: string; chunker: string;
  ordinal: number; start: number; end: number; text: string;
};
export type SearchResult = {
  schema_version: 1; result_kind: 'evidence_candidates'; retrieval_mode: 'dense' | 'hybrid';
  snapshot: Snapshot; evidence: (Evidence & { score: number })[];
};
export type PDFPageMap = {
  page_count: number | null;
  ranges: { page: number; start: number; end: number }[] | null;
};
export type ResolveResult = {
  schema_version: 1; snapshot: Snapshot;
  evidence: (Evidence & { pdf_page_map: PDFPageMap | null })[]; missing_chunk_ids: string[];
};
export type UploadDocument = { source_id: string; filename: string; content_base64: string };
export const identifier = /^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$/;
export const topicPath = (id: string) => `/v1/topics/${encodeURIComponent(id)}`;
export const pending = (job: Job) => job.state === 'queued' || job.state === 'running';
