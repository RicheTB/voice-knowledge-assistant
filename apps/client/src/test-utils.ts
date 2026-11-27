import { vi } from 'vitest';
import { fireEvent, screen } from '@testing-library/react';
import type { Evidence, Job, SearchResult, Topic } from './contracts';

export const response = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
export function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>(done => { resolve = done; });
  return { promise, resolve };
}
export const topicA: Topic = { topic_id: 'topic-a', name: '主题甲', source_count: 0, indexed: false };
export const topicB: Topic = { topic_id: 'topic-b', name: '主题乙', source_count: 0, indexed: true };
export const digest = 'a'.repeat(64);
export const evidence: Evidence = { chunk_id: digest, source_id: 'source-one', version_sha256: 'b'.repeat(64), chunker: 'test-chunker', ordinal: 0, start: 0, end: 4, text: '合成原文' };
export const searchResult: SearchResult = { schema_version: 1, result_kind: 'evidence_candidates', retrieval_mode: 'dense', snapshot: { generation_id: '12345678-1234-1234-1234-123456789012', index_revision: 2, data_revision: 3, profile_id: 'test-profile' }, evidence: [{ ...evidence, score: 0.8 }] };
export const job: Job = { task_id: '12345678-1234-1234-1234-123456789012', state: 'queued', attempts: 0, owner_id: 'local', scope_id: 'topic-a', profile_id: 'test-profile', base_data_revision: 0, base_index_revision: 0, result_generation_id: null, result_index_revision: null, result_current: false, error_code: null, inputs: [{ source_id: 'source-one', raw_sha256: digest, raw_size: 12, version_sha256: digest }] };
export function installFetch(extra?: (path: string, init: RequestInit) => Response | Promise<Response> | undefined) {
  const fetcher = vi.fn((input: RequestInfo | URL, init: RequestInit) => {
    const path = String(input);
    const custom = extra?.(path, init);
    if (custom) return Promise.resolve(custom);
    if (path === '/v1/topics') return Promise.resolve(response({ topics: [topicA, topicB], next_after: null }));
    if (path.endsWith('/sources')) return Promise.resolve(response({ sources: [], has_more: false }));
    if (path.endsWith('/jobs')) return Promise.resolve(response({ jobs: [], has_more: false }));
    throw new Error(`Unexpected test request: ${path}`);
  });
  vi.stubGlobal('fetch', fetcher);
  return fetcher;
}
export function connect(token = 'synthetic-test-token') {
  fireEvent.change(screen.getByLabelText('访问令牌'), { target: { value: token } });
  fireEvent.click(screen.getByRole('button', { name: /进入工作区/ }));
}
export async function chooseTopic(name = '主题甲') {
  fireEvent.click(await screen.findByRole('button', { name: new RegExp(name) }));
  const advanced = screen.getByText('高级操作：完整 TXT / Markdown 快照导入').closest('details');
  if (advanced && !advanced.open) fireEvent.click(screen.getByText('高级操作：完整 TXT / Markdown 快照导入'));
  await screen.findByText('暂无来源，可以开始第一批导入。');
}
export function syntheticFile(name = '资料.txt', text = '合成资料') {
  const bytes = new TextEncoder().encode(text);
  const file = new File([bytes], name, { type: 'text/plain' });
  Object.defineProperty(file, 'arrayBuffer', { value: async () => bytes.buffer });
  return file;
}
