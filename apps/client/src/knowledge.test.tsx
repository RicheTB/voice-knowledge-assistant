import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { expect, test, vi } from 'vitest';
import { Api } from './api';
import { KnowledgePanel } from './KnowledgePanel';
import { knowledgeProposals } from './knowledge-contracts';
import type { KnowledgeProposal } from './knowledge-contracts';
import { installFetch, response } from './test-utils';

const topic = 'topic-a';
const proposalId = '12345678-1234-4234-8234-123456789012';
const proposal: KnowledgeProposal = {
  proposal_id: proposalId, topic_id: topic,
  generation_id: '22345678-1234-4234-8234-123456789012',
  source_id: 'source-one', version_sha256: 'a'.repeat(64), chunk_id: 'b'.repeat(64),
  start: 0, end: 11, subject: '甲', predicate: '位于', object: '乙',
  quote: '【关系：甲｜位于｜乙】', valid_from: null, valid_until: null,
  status: 'pending', version: 1, evidence_current: true, conflicts_with: [],
  created_at: '2026-11-26T00:00:00Z', reviewed_at: null,
};
const listPath = `/v1/topics/${topic}/knowledge-proposals`;

test('knowledge proposal response rejects cross-topic, malformed, and dangling conflict data', () => {
  expect(() => knowledgeProposals({ topic_id: 'topic-b', proposals: [] }, topic)).toThrow();
  expect(() => knowledgeProposals({ topic_id: topic, proposals: [{ ...proposal, end: 13 }] }, topic)).toThrow();
  expect(() => knowledgeProposals({ topic_id: topic, proposals: [{ ...proposal, conflicts_with: ['32345678-1234-4234-8234-123456789012'] }] }, topic)).toThrow();
});

test('knowledge review requires explicit import and submits a versioned decision', async () => {
  let rows = [proposal];
  const fetcher = installFetch((path, init) => {
    if (path === listPath && init.method === 'GET') return response({ topic_id: topic, proposals: rows });
    if (path === `${listPath}/import` && init.method === 'POST') {
      return response({ created_count: 0, existing_count: 1 });
    }
    if (path === `${listPath}/${proposalId}/review` && init.method === 'POST') {
      rows = [{ ...proposal, status: 'accepted', version: 2, valid_from: '2026-01-01T00:00:00Z', reviewed_at: '2026-11-26T00:00:00Z' }];
      return response({ proposal_id: proposalId, status: 'accepted', version: 2 });
    }
  });
  render(<KnowledgePanel api={new Api('synthetic', vi.fn())} topicId={topic} />);
  await screen.findByText('甲 · 位于 · 乙');
  expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(0);

  fireEvent.click(screen.getByRole('button', { name: '从当前索引生成候选' }));
  await screen.findByText('已按当前主题状态完成只读核对。');
  expect(fetcher.mock.calls.filter(([path, init]) => path === `${listPath}/import` && init.method === 'POST')).toHaveLength(1);
  expect(rows).toHaveLength(1);

  fireEvent.change(screen.getByLabelText('生效日期（可选）'), { target: { value: '2026-01-01' } });
  fireEvent.click(screen.getByRole('button', { name: '接受此提案' }));
  await screen.findByText('已接受');
  const review = fetcher.mock.calls.find(([path, init]) => String(path).endsWith('/review') && init.method === 'POST');
  expect(review).toBeDefined();
  expect(JSON.parse(String(review![1].body))).toEqual({
    decision: 'accepted', expected_version: 1, valid_from: '2026-01-01T00:00:00Z', valid_until: null,
  });
  expect(screen.getByText(/提案状态版本 2/)).toBeTruthy();
});

test('unknown review result locks writes until a read-only refresh confirms the current state', async () => {
  let reads = 0;
  let posts = 0;
  installFetch((path, init) => {
    if (path === listPath && init.method === 'GET') {
      reads++;
      return response({ topic_id: topic, proposals: [proposal] });
    }
    if (String(path).endsWith('/review') && init.method === 'POST') {
      posts++;
      return Promise.reject(new TypeError('synthetic lost response'));
    }
  });
  render(<KnowledgePanel api={new Api('synthetic', vi.fn())} topicId={topic} />);
  await screen.findByText('甲 · 位于 · 乙');
  fireEvent.click(screen.getByRole('button', { name: '接受此提案' }));
  await screen.findByText(/请刷新候选列表核对结果/);
  expect(posts).toBe(1);
  expect((screen.getByRole('button', { name: '接受此提案' }) as HTMLButtonElement).disabled).toBe(true);

  fireEvent.click(screen.getByRole('button', { name: '刷新候选' }));
  await waitFor(() => expect(reads).toBe(2));
  await screen.findByText('甲 · 位于 · 乙');
  expect(posts).toBe(1);
});
