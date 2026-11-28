import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { describe, expect, test, vi } from 'vitest';
import { App } from './App';
import { Api } from './api';
import { ChatResult } from './ChatResult';
import { isChatResponse } from './chat-contracts';
import type { ChatResponse, EvidenceAssessment } from './chat-contracts';
import { answer, ask, chatFetch, conversation, conversationPath, openChat, responsePath } from './chat-test-utils';
import { chooseTopic, connect, deferred, installFetch, response, topicA, topicB } from './test-utils';

type Result = NonNullable<ChatResponse['result']>;
const result = (overrides: Partial<Result> = {}): ChatResponse => ({ ...answer, result: { ...answer.result!, ...overrides } });
const partialCitation = { source_id: 'source-1', chunk_id: 'a'.repeat(64), version_sha256: 'b'.repeat(64), quote: '合成原文', start: 0, end: 4 };
function citationPageVisibility(hidden: boolean) {
  act(() => {
    Object.defineProperty(document, 'hidden', { configurable: true, value: hidden });
    document.dispatchEvent(new Event('visibilitychange'));
  });
}
// Exact backend INSUFFICIENT_ANSWERS; legacy fixtures deliberately keep their old text.
const refusalAnswers = {
  no_candidates: '本次检索没有返回可用资料片段。请补充资料，或明确问题中的对象和时间范围后重试。',
  model_abstained: '已检索到资料片段，但模型未能据此给出有证据支持的回答。请补充相关资料，或缩小问题范围后重试。',
};
const refusal = (assessment?: EvidenceAssessment | null) => result({
  status: 'insufficient_evidence',
  answer: assessment?.outcome === 'no_candidates' || assessment?.outcome === 'model_abstained' ? refusalAnswers[assessment.outcome] : '当前资料不足，请补充资料。',
  citations: [],
  evidence_assessment: assessment,
});
const noCandidates = () => result({ ...refusal({ outcome: 'no_candidates', provided_count: 0 }).result!, model_id: null, usage: { input_tokens: 0, output_tokens: 0 } });
const locationAnswer = '回答中的位置陈述没有得到所引原文的逐句支持。请核对资料中的地点、时间或限定条件后再问。';
const locationRefusal = () => result({ status: 'insufficient_evidence', answer: locationAnswer, citations: [], evidence_assessment: { outcome: 'location_unverified', provided_count: 2 }, model_id: 'synthetic-model', usage: { input_tokens: 123, output_tokens: 45 } });

const conflict = () => {
  const citations = [
    { source_id: 'source-1', chunk_id: 'a'.repeat(64), version_sha256: 'c'.repeat(64), quote: '😀上午预约', start: 10, end: 15 },
    { source_id: 'source-2', chunk_id: 'b'.repeat(64), version_sha256: 'd'.repeat(64), quote: '下午预约', start: 20, end: 24 },
  ];
  return result({ status: 'conflicting_evidence', citations, answer: `两份资料的说法可能不一致。请核对日期和适用范围。\n\n来源 ${citations[0].source_id}：${citations[0].quote}\n\n来源 ${citations[1].source_id}：${citations[1].quote}`, snapshot: { generation_id: '12345678-1234-1234-9234-123456789abc', index_revision: 0, data_revision: 1 }, evidence_assessment: { outcome: 'possible_conflict', provided_count: 2 }, model_id: 'synthetic-model', usage: { input_tokens: 123, output_tokens: 45 } });
};

test('DEV046 strictly validates every non-null response snapshot', () => {
  const validSnapshot = answer.result!.snapshot!;
  const question = '资料室在哪里？周日开放吗？';
  const responseWithSnapshot = (snapshot: unknown, partial = false) => ({
    ...answer,
    question: partial ? question : answer.question,
    result: {
      ...answer.result!,
      status: partial ? 'partially_answered' : 'answered',
      snapshot,
      ...(partial ? { citations: [partialCitation] } : {}),
      ...(partial ? {
        unanswered_questions: ['周日开放吗？'],
        evidence_assessment: { outcome: 'citations_validated', provided_count: 1 },
      } : {}),
    },
  });
  const invalidSnapshots = [
    { ...validSnapshot, generation_id: 'not-a-uuid' },
    { ...validSnapshot, generation_id: '12345678-1234-4234-1234-123456789012\n' },
    { ...validSnapshot, index_revision: -1 },
    { ...validSnapshot, data_revision: -1 },
    { ...validSnapshot, extra: true },
  ];
  const apiValidGenerationId = 'ABCDEFAB-CDEF-0ABC-0ABC-ABCDEFABCDEF';

  expect(isChatResponse(responseWithSnapshot(validSnapshot))).toBe(true);
  expect(isChatResponse(responseWithSnapshot(validSnapshot, true))).toBe(true);
  expect(isChatResponse(responseWithSnapshot({ ...validSnapshot, generation_id: apiValidGenerationId }))).toBe(true);
  expect(isChatResponse(responseWithSnapshot({ ...validSnapshot, generation_id: apiValidGenerationId }, true))).toBe(true);
  for (const snapshot of invalidSnapshots) {
    expect(isChatResponse(responseWithSnapshot(snapshot))).toBe(false);
    expect(isChatResponse(responseWithSnapshot(snapshot, true))).toBe(false);
  }
  expect(isChatResponse(responseWithSnapshot(null, true))).toBe(false);
});

test('DEV039 strictly decodes two distinct traceable citations and canonical text', () => {
  const valid = conflict().result!;
  for (const provided_count of [2, 5]) expect(isChatResponse(result({ ...valid, evidence_assessment: { outcome: 'possible_conflict', provided_count } }))).toBe(true);
  const [first, second] = valid.citations;
  const invalid: Partial<Result>[] = [
    { model_id: null }, { model_id: ' ' }, { usage: null }, { usage: { input_tokens: 10 } },
    { evidence_assessment: undefined }, { evidence_assessment: null },
    { evidence_assessment: { outcome: 'citations_validated', provided_count: 2 } },
    { evidence_assessment: { outcome: 'possible_conflict', provided_count: 1 } }, { evidence_assessment: { outcome: 'possible_conflict', provided_count: 6 } },
    { status: 'answered' }, { status: 'insufficient_evidence' }, { snapshot: null },
    { snapshot: { ...valid.snapshot!, generation_id: '' } }, { snapshot: { ...valid.snapshot!, index_revision: -1 } },
    { citations: [first] }, { citations: [first, second, first] },
    { citations: [first, { ...second, source_id: first.source_id }] }, { citations: [first, { ...second, chunk_id: first.chunk_id }] },
    { citations: [first, { ...second, source_id: 'bad id' }] }, { citations: [first, { ...second, chunk_id: 'b'.repeat(64) + '\n' }] },
    { citations: [first, { ...second, version_sha256: 'D'.repeat(64) }] },
    { citations: [{ ...first, start: -1 }, second] }, { citations: [{ ...first, end: 16 }, second] }, { citations: [first, { ...second, end: 250001 }] },
    { citations: [first, { ...second, quote: '  ', end: 22 }] },
    { answer: valid.answer + ' ' },
  ];
  for (const change of invalid) expect(isChatResponse(result({ ...valid, ...change }))).toBe(false);
  const same = [{ ...first, quote: 'é 中', end: 13 }, { ...second, quote: 'e\u0301中', end: 23 }];
  const sameAnswer = `两份资料的说法可能不一致。请核对日期和适用范围。\n\n来源 ${same[0].source_id}：${same[0].quote}\n\n来源 ${same[1].source_id}：${same[1].quote}`;
  expect(isChatResponse(result({ ...valid, citations: same, answer: sameAnswer }))).toBe(false);
});

test('DEV039 displays both quotes once with locations and only explicit navigation', () => {
  const value = conflict();
  const onOpenMaterials = vi.fn(); const onOpenSupplement = vi.fn();
  render(<ChatResult response={value} onOpenMaterials={onOpenMaterials} onOpenSupplement={onOpenSupplement} />);
  expect(screen.getByText('证据分类：两份资料可能存在分歧')).toBeTruthy();
  expect(screen.getByText('两份资料的说法可能不一致。请核对日期和适用范围。')).toBeTruthy();
  for (const citation of value.result!.citations) {
    expect(screen.getAllByText(citation.quote)).toHaveLength(1);
    expect(screen.getByText(citation.version_sha256)).toBeTruthy();
    expect(screen.getByText(`${citation.start}–${citation.end}`)).toBeTruthy();
    expect(screen.getByText(new RegExp(citation.source_id))).toBeTruthy();
  }
  expect(onOpenMaterials).not.toHaveBeenCalled(); expect(onOpenSupplement).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: '前往当前主题“资料与检索”' }));
  fireEvent.click(screen.getByRole('button', { name: '为此问题补采指定网址' }));
  expect(onOpenMaterials).toHaveBeenCalledTimes(1); expect(onOpenSupplement).toHaveBeenCalledWith(value.question);
});

test('DEV-078 re-resolves a citation against its saved snapshot and checks Unicode code-point offsets', async () => {
  const citation = { source_id: 'source-one', chunk_id: 'a'.repeat(64), version_sha256: 'b'.repeat(64), quote: '😀中', start: 2, end: 4 };
  const snapshot = { generation_id: '12345678-1234-1234-1234-123456789012', index_revision: 2, data_revision: 3 };
  const current = { chunk_id: citation.chunk_id, source_id: citation.source_id, version_sha256: citation.version_sha256, chunker: 'test-chunker', ordinal: 0, start: 0, end: 5, text: '甲乙😀中丙' };
  const fetcher = installFetch(path => path === '/v1/topics/topic-a/evidence/resolve'
    ? response({ schema_version: 1, snapshot: { ...snapshot, profile_id: 'test-profile' }, evidence: [current], missing_chunk_ids: [] })
    : undefined);
  render(<ChatResult api={new Api('synthetic', () => {})} response={result({ citations: [citation], snapshot })} />);

  const resolveCalls = () => fetcher.mock.calls.filter(([path]) => String(path).includes('/evidence/resolve'));
  expect(resolveCalls()).toHaveLength(0);
  fireEvent.click(screen.getByRole('button', { name: '重新核验原文' }));
  expect(await screen.findByText('当前资料快照已重新核验：引用文字与原文位置一致。')).toBeTruthy();
  expect(screen.getByText(current.text)).toBeTruthy();
  const request = resolveCalls()[0];
  expect(resolveCalls()).toHaveLength(1);
  expect(String(request?.[0])).toBe('/v1/topics/topic-a/evidence/resolve');
  expect(request?.[1].method).toBe('POST');
  expect(JSON.parse(String(request?.[1].body))).toEqual({ snapshot, chunk_ids: [citation.chunk_id] });
});

test.each([
  ['source ID', { source_id: 'source-two' }],
  ['source version', { version_sha256: 'c'.repeat(64) }],
])('DEV-078 clears prior excerpt when the resolved %s no longer matches', async (_label, mismatch) => {
  const citation = { source_id: 'source-one', chunk_id: 'a'.repeat(64), version_sha256: 'b'.repeat(64), quote: '合成原文', start: 0, end: 4 };
  const snapshot = { generation_id: '12345678-1234-1234-1234-123456789012', index_revision: 2, data_revision: 3 };
  const valid = { chunk_id: citation.chunk_id, source_id: citation.source_id, version_sha256: citation.version_sha256, chunker: 'test-chunker', ordinal: 0, start: 0, end: 4, text: '合成原文' };
  const changed = { ...valid, ...mismatch };
  let calls = 0;
  installFetch(path => path.endsWith('/evidence/resolve')
    ? (++calls === 1
      ? response({ schema_version: 1, snapshot: { ...snapshot, profile_id: 'test-profile' }, evidence: [valid], missing_chunk_ids: [] })
      : response({ schema_version: 1, snapshot: { ...snapshot, profile_id: 'test-profile' }, evidence: [changed], missing_chunk_ids: [] }))
    : undefined);
  render(<ChatResult api={new Api('synthetic', () => {})} response={result({ citations: [citation], snapshot })} />);

  fireEvent.click(screen.getByRole('button', { name: '重新核验原文' }));
  expect(await screen.findByText('当前资料快照已重新核验：引用文字与原文位置一致。')).toBeTruthy();
  expect(document.querySelector('.resolved-evidence')).not.toBe(null);
  fireEvent.click(screen.getByRole('button', { name: '重新核验原文' }));
  expect(await screen.findByText('当前资料快照中的引用或原文位置不匹配，已清除核验正文；请刷新响应后再检查。')).toBeTruthy();
  expect(document.querySelector('.resolved-evidence')).toBe(null);
});

test('DEV-078 does not expose an excerpt when the saved evidence snapshot has expired', async () => {
  const citation = { source_id: 'source-one', chunk_id: 'a'.repeat(64), version_sha256: 'b'.repeat(64), quote: '合成原文', start: 0, end: 4 };
  const snapshot = { generation_id: '12345678-1234-1234-1234-123456789012', index_revision: 2, data_revision: 3 };
  const current = { chunk_id: citation.chunk_id, source_id: citation.source_id, version_sha256: citation.version_sha256, chunker: 'test-chunker', ordinal: 0, start: 0, end: 4, text: '合成原文' };
  let calls = 0;
  installFetch(path => path.endsWith('/evidence/resolve')
    ? (++calls === 1
      ? response({ schema_version: 1, snapshot: { ...snapshot, profile_id: 'test-profile' }, evidence: [current], missing_chunk_ids: [] })
      : response({ error: { code: 'snapshot_changed' } }, 409))
    : undefined);
  render(<ChatResult api={new Api('synthetic', () => {})} response={result({ citations: [citation], snapshot })} />);

  fireEvent.click(screen.getByRole('button', { name: '重新核验原文' }));
  expect(await screen.findByText('当前资料快照已重新核验：引用文字与原文位置一致。')).toBeTruthy();
  expect(document.querySelector('.resolved-evidence')).not.toBe(null);
  fireEvent.click(screen.getByRole('button', { name: '重新核验原文' }));
  expect((await screen.findByRole('alert')).textContent).toContain('资料快照已变化');
  expect(document.querySelector('.resolved-evidence')).toBe(null);
});

test.each([
  ['non-integer citation coordinates', { quote: '😀中', start: 2.5, end: 4.5 }, { start: 0, end: 5, text: '甲乙😀中丙' }],
  ['resolved text/code-point length mismatch', { quote: '😀中', start: 2, end: 4 }, { start: 0, end: 4, text: '甲乙😀中丙' }],
  ['citation outside the declared chunk range', { quote: '😀中', start: 2, end: 4 }, { start: 0, end: 2, text: '甲乙' }],
])('DEV-078 rejects %s independently', async (_label, range, chunk) => {
  const citation = { source_id: 'source-one', chunk_id: 'a'.repeat(64), version_sha256: 'b'.repeat(64), ...range };
  const snapshot = { generation_id: '12345678-1234-1234-1234-123456789012', index_revision: 2, data_revision: 3 };
  const current = { chunk_id: citation.chunk_id, source_id: citation.source_id, version_sha256: citation.version_sha256, chunker: 'test-chunker', ordinal: 0, ...chunk };
  installFetch(path => path.endsWith('/evidence/resolve')
    ? response({ schema_version: 1, snapshot: { ...snapshot, profile_id: 'test-profile' }, evidence: [current], missing_chunk_ids: [] })
    : undefined);
  render(<ChatResult api={new Api('synthetic', () => {})} response={result({ citations: [citation], snapshot })} />);

  fireEvent.click(screen.getByRole('button', { name: '重新核验原文' }));
  expect(await screen.findByText('当前资料快照中的引用或原文位置不匹配，已清除核验正文；请刷新响应后再检查。')).toBeTruthy();
  expect(document.querySelector('.resolved-evidence')).toBe(null);
});

test.each([
  ['citation only', 'topic-a', { data_revision: 3 }, true],
  ['snapshot only', 'topic-a', { data_revision: 4 }, false],
  ['topic only', 'topic-b', { data_revision: 3 }, false],
])('DEV-078 resets prior verification when %s changes', async (_label, updatedTopic, updatedSnapshot, changeCitation) => {
  const first = { source_id: 'source-one', chunk_id: 'a'.repeat(64), version_sha256: 'b'.repeat(64), quote: '第一引文', start: 0, end: 4 };
  const second = { ...first, quote: '第二引文', start: 4, end: 8 };
  const snapshot = { generation_id: '12345678-1234-1234-1234-123456789012', index_revision: 2, data_revision: 3 };
  const current = { chunk_id: first.chunk_id, source_id: first.source_id, version_sha256: first.version_sha256, chunker: 'test-chunker', ordinal: 0, start: 0, end: 8, text: '第一引文第二引文' };
  const api = new Api('synthetic', () => {});
  const fetcher = installFetch(path => path.endsWith('/evidence/resolve')
    ? response({ schema_version: 1, snapshot: { ...snapshot, profile_id: 'test-profile' }, evidence: [current], missing_chunk_ids: [] })
    : undefined);
  const view = render(<ChatResult api={api} response={{ ...result({ citations: [first], snapshot }), topic_id: 'topic-a' }} />);
  fireEvent.click(screen.getByRole('button', { name: '重新核验原文' }));
  expect(await screen.findByText('当前资料快照已重新核验：引用文字与原文位置一致。')).toBeTruthy();
  expect(document.querySelector('.resolved-evidence')).not.toBe(null);
  view.rerender(<ChatResult api={api} response={{ ...result({ citations: [changeCitation ? second : first], snapshot: { ...snapshot, ...updatedSnapshot } }), topic_id: updatedTopic }} />);
  expect(screen.queryByText('当前资料快照已重新核验：引用文字与原文位置一致。')).toBe(null);
  expect(document.querySelector('.resolved-evidence')).toBe(null);
  expect(fetcher.mock.calls.filter(([path]) => String(path).includes('/evidence/resolve'))).toHaveLength(1);
});

test('DEV-078 ignores an old resolve reply after the topic alone changes', async () => {
  const first = { source_id: 'source-one', chunk_id: 'a'.repeat(64), version_sha256: 'b'.repeat(64), quote: '第一引文', start: 0, end: 4 };
  const snapshot = { generation_id: '12345678-1234-1234-1234-123456789012', index_revision: 2, data_revision: 3 };
  const current = { chunk_id: first.chunk_id, source_id: first.source_id, version_sha256: first.version_sha256, chunker: 'test-chunker', ordinal: 0, start: 0, end: 8, text: '第一引文第二引文' };
  const old = deferred<Response>();
  const fetcher = installFetch(path => path.endsWith('/evidence/resolve') ? old.promise : undefined);
  const api = new Api('synthetic', () => {});
  const view = render(<ChatResult api={api} response={result({ citations: [first], snapshot })} />);
  fireEvent.click(screen.getByRole('button', { name: '重新核验原文' }));
  view.rerender(<ChatResult api={api} response={{ ...result({ citations: [first], snapshot }), topic_id: 'topic-b' }} />);
  expect((fetcher.mock.calls[0][1].signal as AbortSignal).aborted).toBe(true);
  await act(async () => old.resolve(response({ schema_version: 1, snapshot: { ...snapshot, profile_id: 'test-profile' }, evidence: [current], missing_chunk_ids: [] })));
  expect(screen.queryByText('当前资料快照已重新核验：引用文字与原文位置一致。')).toBe(null);
  expect(document.querySelector('.resolved-evidence')).toBe(null);
  expect(fetcher.mock.calls.filter(([path]) => String(path).includes('/evidence/resolve'))).toHaveLength(1);
});

test('DEV-078 stale cancelled requests cannot unlock a newer verification', async () => {
  const citation = { source_id: 'source-one', chunk_id: 'a'.repeat(64), version_sha256: 'b'.repeat(64), quote: '合成原文', start: 0, end: 4 };
  const snapshot = { generation_id: '12345678-1234-1234-1234-123456789012', index_revision: 2, data_revision: 3 };
  const current = { chunk_id: citation.chunk_id, source_id: citation.source_id, version_sha256: citation.version_sha256, chunker: 'test-chunker', ordinal: 0, start: 0, end: 4, text: '合成原文' };
  const old = deferred<Response>(); const latest = deferred<Response>(); let calls = 0;
  const fetcher = installFetch(path => path.endsWith('/evidence/resolve')
    ? (++calls === 1 ? old.promise : latest.promise)
    : undefined);
  render(<ChatResult api={new Api('synthetic', () => {})} response={result({ citations: [citation], snapshot })} />);
  const button = screen.getByRole('button', { name: '重新核验原文' }) as HTMLButtonElement;
  fireEvent.click(button);
  citationPageVisibility(true);
  expect((fetcher.mock.calls[0][1].signal as AbortSignal).aborted).toBe(true);
  citationPageVisibility(false);
  fireEvent.click(button);
  expect(button.disabled).toBe(true);
  await act(async () => old.resolve(response({ schema_version: 1, snapshot: { ...snapshot, profile_id: 'test-profile' }, evidence: [current], missing_chunk_ids: [] })));
  expect(button.disabled).toBe(true);
  await act(async () => latest.resolve(response({ schema_version: 1, snapshot: { ...snapshot, profile_id: 'test-profile' }, evidence: [current], missing_chunk_ids: [] })));
  expect(await screen.findByText('当前资料快照已重新核验：引用文字与原文位置一致。')).toBeTruthy();
  citationPageVisibility(false);
});

test('DEV038 location_unverified strictly decodes the new refusal', () => {
  for (const provided_count of [1, 5]) {
    const value = locationRefusal();
    value.result!.evidence_assessment!.provided_count = provided_count;
    expect(isChatResponse(value)).toBe(true);
  }
  const valid = locationRefusal().result!;
  for (const invalid of [
    { ...valid, status: 'answered', citations: answer.result!.citations },
    { ...valid, citations: answer.result!.citations },
    { ...valid, answer: `${locationAnswer} ` },
    { ...valid, evidence_assessment: { outcome: 'location_unverified', provided_count: 0 } },
    { ...valid, evidence_assessment: { outcome: 'location_unverified', provided_count: 6 } },
    { ...valid, evidence_assessment: { outcome: 'location_unverified', provided_count: 1, extra: true } },
  ]) expect(isChatResponse({ ...answer, result: invalid })).toBe(false);
});

test('DEV038 location_unverified displays validation refusal and preserves explicit actions and usage', () => {
  const onOpenMaterials = vi.fn();
  const onOpenSupplement = vi.fn();
  const value = locationRefusal();
  render(<ChatResult response={value} onOpenMaterials={onOpenMaterials} onOpenSupplement={onOpenSupplement} />);
  expect(screen.getByText('证据分类：位置陈述未通过校验，已拒答')).toBeTruthy();
  expect(screen.queryByText('证据分类：模型未能据资料作答')).toBe(null);
  expect(screen.getByText(locationAnswer)).toBeTruthy();
  expect(screen.getByText(/模型 synthetic-model/)).toBeTruthy();
  expect(screen.getByText(/输入 123 \/ 输出 45 token/)).toBeTruthy();
  expect(onOpenMaterials).not.toHaveBeenCalled();
  expect(onOpenSupplement).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: '前往当前主题“资料与检索”' }));
  fireEvent.click(screen.getByRole('button', { name: '为此问题补采指定网址' }));
  expect(onOpenMaterials).toHaveBeenCalledTimes(1);
  expect(onOpenSupplement).toHaveBeenCalledWith(value.question);
});

describe('evidence assessment response boundary', () => {
  test('accepts omitted/null historical metadata without modifying the stored text or adding metadata', () => {
    for (const historical of [answer, result({ evidence_assessment: null }), refusal(), refusal(null)]) {
      const before = JSON.stringify(historical);
      expect(isChatResponse(historical)).toBe(true);
      expect(JSON.stringify(historical)).toBe(before);
    }
    expect(Object.hasOwn(answer.result!, 'evidence_assessment')).toBe(false);
  });

  test('accepts all three exact classifications including count bounds and multiple quotes in one chunk', () => {
    expect(isChatResponse(noCandidates())).toBe(true);
    for (const provided_count of [1, 5]) {
      expect(isChatResponse(refusal({ outcome: 'model_abstained', provided_count }))).toBe(true);
      expect(isChatResponse(result({ evidence_assessment: { outcome: 'citations_validated', provided_count } }))).toBe(true);
    }
    expect(isChatResponse(result({
      evidence_assessment: { outcome: 'citations_validated', provided_count: 1 },
      citations: [answer.result!.citations[0], { ...answer.result!.citations[0], quote: '同块第二段原文' }],
    }))).toBe(true);
  });

  test.each([
    'no_candidates', 0, false, [], {},
    { outcome: 'citations_validated' }, { provided_count: 1 },
    { outcome: 'semantic_quality_certified', provided_count: 1 },
    { outcome: 'citations_validated', provided_count: 1, confidence: 1 },
    { outcome: 'citations_validated', provided_count: '1' },
    { outcome: 'citations_validated', provided_count: true },
    { outcome: 'citations_validated', provided_count: null },
    { outcome: 'citations_validated', provided_count: -1 },
    { outcome: 'citations_validated', provided_count: 0.5 },
    { outcome: 'citations_validated', provided_count: 6 },
    { outcome: 'citations_validated', provided_count: Number.NaN },
    { outcome: 'citations_validated', provided_count: Number.POSITIVE_INFINITY },
  ])('rejects malformed/extra assessment fields: %j', evidence_assessment => {
    expect(isChatResponse({ ...answer, result: { ...answer.result, evidence_assessment } })).toBe(false);
  });

  test.each([
    ['historical answered without citation', result({ citations: [] })],
    ['historical refusal with citation', result({ status: 'insufficient_evidence' })],
    ['null metadata answered without citation', result({ citations: [], evidence_assessment: null })],
    ['null metadata refusal with citation', result({ status: 'insufficient_evidence', evidence_assessment: null })],
    ['no_candidates answered', result({ evidence_assessment: { outcome: 'no_candidates', provided_count: 0 } })],
    ['no_candidates with citation', result({ ...noCandidates().result!, citations: answer.result!.citations })],
    ['no_candidates count one', result({ ...noCandidates().result!, evidence_assessment: { outcome: 'no_candidates', provided_count: 1 } })],
    ['no_candidates with model', result({ ...noCandidates().result!, model_id: 'synthetic-model' })],
    ['no_candidates unknown usage', result({ ...noCandidates().result!, usage: null })],
    ['no_candidates incomplete usage', result({ ...noCandidates().result!, usage: { input_tokens: 0 } })],
    ['no_candidates nonzero input', result({ ...noCandidates().result!, usage: { input_tokens: 1, output_tokens: 0 } })],
    ['no_candidates nonzero output', result({ ...noCandidates().result!, usage: { input_tokens: 0, output_tokens: 1 } })],
    ['model_abstained answered', result({ evidence_assessment: { outcome: 'model_abstained', provided_count: 1 } })],
    ['model_abstained with citation', result({ status: 'insufficient_evidence', evidence_assessment: { outcome: 'model_abstained', provided_count: 1 } })],
    ['model_abstained count zero', refusal({ outcome: 'model_abstained', provided_count: 0 })],
    ['citations_validated refusal', refusal({ outcome: 'citations_validated', provided_count: 1 })],
    ['citations_validated without citation', result({ citations: [], evidence_assessment: { outcome: 'citations_validated', provided_count: 1 } })],
    ['citations_validated count zero', result({ evidence_assessment: { outcome: 'citations_validated', provided_count: 0 } })],
    ['unique citation chunks exceed provided count', result({ evidence_assessment: { outcome: 'citations_validated', provided_count: 1 }, citations: [answer.result!.citations[0], { ...answer.result!.citations[0], chunk_id: 'chunk-2' }] })],
  ])('rejects contradictory result: %s', (_name, value) => {
    expect(isChatResponse(value)).toBe(false);
  });
});

describe('evidence explanation and explicit guidance', () => {
  test.each([
    ['未返回片段', noCandidates(), 0],
    ['模型未能据资料作答', refusal({ outcome: 'model_abstained', provided_count: 5 }), 5],
    ['引用位置已核验', result({ evidence_assessment: { outcome: 'citations_validated', provided_count: 1 } }), 1],
  ])('shows the fixed classification %s with counts separated from confidence', (label, value, count) => {
    render(<ChatResult response={value} />);
    expect(screen.getByText(`证据分类：${label}`)).toBeTruthy();
    expect(screen.getByText(new RegExp(`本次提供给生成模型的资料片段数：${count}。`)).textContent).toContain('不是置信度，也不是全库匹配数');
    const caveat = value.result!.status === 'answered' ? '引用与原文一致，不代表答案已被证据充分支持；请对照原文核对。' : '本次未形成带引用的回答。请补充相关资料，或缩小问题范围。';
    expect(screen.getByText(caveat)).toBeTruthy();
    if (value.result!.status === 'insufficient_evidence') expect(screen.queryByText(/引用与原文一致/)).toBe(null);
    expect(screen.getByRole('region', { name: '回答与证据' }).getAttribute('aria-describedby')).toBeTruthy();
    expect(screen.queryByText('证据分类：旧结果未记录，分类未知')).toBe(null);
  });

  test.each([undefined, null])('historical metadata %j remains unknown even for null model and zero usage', evidence_assessment => {
    const oldText = '旧版原始拒答正文，保持历史记录。';
    render(<ChatResult response={result({ ...noCandidates().result!, answer: oldText, evidence_assessment })} />);
    expect(screen.getByText('证据分类：旧结果未记录，分类未知')).toBeTruthy();
    expect(screen.getByText(oldText)).toBeTruthy();
    expect(screen.queryByText(/本次提供给生成模型的资料片段数/)).toBe(null);
    expect(screen.queryByText(/本次未调用生成模型/)).toBe(null);
    expect(screen.getByText(/模型 未记录模型/)).toBeTruthy();
    expect(screen.queryByRole('button', { name: '前往当前主题“资料与检索”' })).toBe(null);
  });

  test('refusal guidance is concrete and callback is optional, invoked only by an explicit click', () => {
    const onOpenMaterials = vi.fn();
    render(<ChatResult response={refusal({ outcome: 'model_abstained', provided_count: 2 })} onOpenMaterials={onOpenMaterials} />);
    expect(screen.getByText(/缩小问题.*对象、时间和适用范围/)).toBeTruthy();
    expect(screen.getByText(/原始资料，等待索引完成后再显式提问/)).toBeTruthy();
    expect(onOpenMaterials).not.toHaveBeenCalled();
    const button = screen.getByRole('button', { name: '前往当前主题“资料与检索”' });
    expect(button.getAttribute('type')).toBe('button');
    fireEvent.click(button);
    expect(onOpenMaterials).toHaveBeenCalledTimes(1);
  });

  test('answered result explains literal citation validation and does not offer refusal guidance', () => {
    render(<ChatResult response={result({ evidence_assessment: { outcome: 'citations_validated', provided_count: 2 } })} onOpenMaterials={vi.fn()} />);
    expect(screen.getByText('证据分类：引用位置已核验')).toBeTruthy();
    expect(screen.getByText('引用与原文一致，不代表答案已被证据充分支持；请对照原文核对。')).toBeTruthy();
    expect(screen.queryByRole('button', { name: '前往当前主题“资料与检索”' })).toBe(null);
    expect(screen.getByText('引用 1 · 合成资料')).toBeTruthy();
  });

  test('partial answer displays its supported claim and exact unanswered question', () => {
    const value = {
      ...result({
        status: 'partially_answered',
        citations: [partialCitation],
        answer: '青岚资料室位于书林路。',
        unanswered_questions: ['周日开放吗？'],
        evidence_assessment: { outcome: 'citations_validated', provided_count: 1 },
      }),
      question: '资料室在哪里？周日开放吗？',
    };
    const onOpenMaterials = vi.fn();

    expect(isChatResponse(value)).toBe(true);
    render(<ChatResult response={value} onOpenMaterials={onOpenMaterials} />);
    expect(screen.getByRole('heading', { name: '部分问题已回答' })).toBeTruthy();
    expect(screen.getByText('青岚资料室位于书林路。')).toBeTruthy();
    expect(screen.getByRole('note', { name: '本次未能回答' }).textContent).toContain('周日开放吗？');
    expect(screen.getByText(/模型将下方内容标记为部分回答/)).toBeTruthy();
    expect(screen.getByText('证据分类：引用位置已核验')).toBeTruthy();
    expect(onOpenMaterials).not.toHaveBeenCalled();
  });

  test.each([
    ['empty', '', false],
    ['Unicode whitespace only', ' \t\n\u00a0\u3000', false],
    ['4000 supplementary code points', '😀'.repeat(4000), true],
    ['4001 supplementary code points', '😀'.repeat(4001), false],
    ['tabs, line feeds and decomposed text', '\te\u0301\n', true],
    ['embedded carriage return', 'a\rb', false],
    ['embedded NUL', 'a\0b', false],
    ['format character', 'a\u200db', false],
    ['isolated surrogate', 'a\ud800b', false],
    ['private-use character', 'a\ue000b', false],
    ['unassigned code point', 'a\u0378b', false],
  ] as const)('partial answer body: %s', (_label, body, valid) => {
    const value = result({
      status: 'partially_answered',
      citations: [partialCitation],
      answer: body,
      unanswered_questions: ['周日开放吗？'],
      evidence_assessment: { outcome: 'citations_validated', provided_count: 1 },
    });
    expect(isChatResponse({ ...value, question: '资料室在哪里？周日开放吗？' })).toBe(valid);
  });

  test('answered responses retain their historical answer body contract', () => {
    expect(isChatResponse(result({ status: 'answered', answer: ' ' }))).toBe(true);
  });

  test('partial response decoder rejects absent, duplicate, or off-question gaps', () => {
    const value = {
      ...result({
        status: 'partially_answered',
        citations: [partialCitation],
        unanswered_questions: ['周日开放吗？'],
        evidence_assessment: { outcome: 'citations_validated', provided_count: 1 },
      }),
      question: '资料室在哪里？周日开放吗？',
    };
    expect(isChatResponse(value)).toBe(true);
    for (const unanswered_questions of [undefined, [], ['周日开放吗？', '周日开放吗？'], ['周六开放吗？']]) {
      expect(isChatResponse({ ...value, result: { ...value.result!, unanswered_questions } })).toBe(false);
    }
    for (const evidence_assessment of [undefined, null]) {
      expect(isChatResponse({ ...value, result: { ...value.result!, evidence_assessment } })).toBe(false);
    }
    expect(isChatResponse({ ...value, result: { ...value.result!, status: 'answered' } })).toBe(false);
  });

  test('partial citations match the strict API shape and Unicode span rules', () => {
    const value = {
      ...result({
        status: 'partially_answered',
        citations: [partialCitation],
        unanswered_questions: ['周日开放吗？'],
        evidence_assessment: { outcome: 'citations_validated', provided_count: 1 },
      }),
      question: '资料室在哪里？周日开放吗？',
    };
    expect(isChatResponse(value)).toBe(true);

    const invalidCitations = [
      [],
      [{ ...partialCitation, chunk_id: 'chunk-1' }],
      [{ ...partialCitation, chunk_id: `${'a'.repeat(64)}\n` }],
      [{ ...partialCitation, source_id: 'bad id' }],
      [{ ...partialCitation, source_id: 'source-1\n' }],
      [{ ...partialCitation, version_sha256: 'A'.repeat(64) }],
      [{ ...partialCitation, version_sha256: `${'b'.repeat(64)}\n` }],
      [{ ...partialCitation, quote: '  ', start: 0, end: 2 }],
      [{ ...partialCitation, quote: 'x', start: 0, end: 1 }],
      [{ ...partialCitation, quote: 'e\u0301x', start: 0, end: 3 }],
      [{ ...partialCitation, quote: 'a\u0000b', start: 0, end: 3 }],
      [{ ...partialCitation, quote: 'a\u200Db', start: 0, end: 3 }],
      [{ ...partialCitation, quote: `a${'b'.repeat(1200)}`, start: 0, end: 1201 }],
      [{ ...partialCitation, start: -1 }],
      [{ ...partialCitation, end: 250001 }],
      [{ ...partialCitation, end: 3 }],
      [{ ...partialCitation, start: 0.5, end: 4.5 }],
      [{ ...partialCitation, extra: true }],
      Array.from({ length: 9 }, () => partialCitation),
    ];
    for (const citations of invalidCitations) {
      expect(isChatResponse({ ...value, result: { ...value.result!, citations } })).toBe(false);
    }

    const supplementaryQuote = { ...partialCitation, quote: '😀ab', start: 20, end: 23 };
    expect(isChatResponse({ ...value, result: { ...value.result!, citations: [supplementaryQuote] } })).toBe(true);
    expect(isChatResponse({ ...value, result: { ...value.result!, citations: [{ ...supplementaryQuote, end: 24 }] } })).toBe(false);

    const legacyCitation = { ...partialCitation, chunk_id: 'chunk-1', source_id: '合成资料', version_sha256: 'A'.repeat(64), quote: '\u0000', start: -1, end: 1, extra: true };
    expect(isChatResponse(result({ citations: [legacyCitation] }))).toBe(true);
    expect(isChatResponse({ ...value, result: { ...value.result!, citations: [legacyCitation] } })).toBe(false);
  });

  test('partial response gap length counts Unicode code points like Python', () => {
    const question = `${'🔒'.repeat(80)}？`;
    const value = {
      ...result({
        status: 'partially_answered',
        citations: [partialCitation],
        unanswered_questions: [question],
        evidence_assessment: { outcome: 'citations_validated', provided_count: 1 },
      }),
      question,
    };
    expect(question.length).toBe(161);
    expect(Array.from(question).length).toBe(81);
    expect(isChatResponse(value)).toBe(true);
  });
});

test.each([topicA, topicB])('guidance opens CURRENT topic $topic_id materials with GETs only and retains the original key', async topic => {
  const currentConversation = { ...conversation, topic_id: topic.topic_id };
  const path = `/v1/topics/${topic.topic_id}/conversations/${conversation.conversation_id}`;
  const currentRefusal = { ...refusal({ outcome: 'model_abstained', provided_count: 2 }), topic_id: topic.topic_id };
  const fetcher = chatFetch((url, init) => {
    if (url.endsWith('/collection-policy')) return response({ error: { code: 'not_found' } }, 404);
    if (url === `/v1/topics/${topic.topic_id}/conversations`) return response({ conversations: [currentConversation], next_after: null });
    if (url === `${path}/history`) return response({ conversation: currentConversation, messages: [], next_after: null });
    if (url === `${path}/responses` && init.method === 'POST') return response({ response: currentRefusal });
    if (url.includes('/responses/by-key')) return response({ response: currentRefusal });
  });
  render(<App />); connect(); await chooseTopic(topic.name);
  fireEvent.click(screen.getByRole('button', { name: '会话与聊天' }));
  fireEvent.click(await screen.findByRole('button', { name: conversation.title }));
  await screen.findByText('还没有历史消息。');
  ask(); await screen.findByText('证据分类：模型未能据资料作答');
  const original = (screen.getByLabelText('原响应恢复 key') as HTMLInputElement).value;
  const before = fetcher.mock.calls.length;
  fireEvent.click(screen.getByRole('button', { name: '前往当前主题“资料与检索”' }));
  await screen.findByRole('heading', { name: '从原文寻找证据' });
  await screen.findByText(/采集路由未启用，当前未配置/);
  expect(screen.getByRole('heading', { name: topic.name, level: 1 })).toBeTruthy();
  expect(screen.getByRole('button', { name: '资料与检索' }).getAttribute('aria-pressed')).toBe('true');
  const navigationCalls = fetcher.mock.calls.slice(before);
  expect(navigationCalls.length).toBeGreaterThan(0);
  expect(navigationCalls.every(([url, init]) => String(url).startsWith(`/v1/topics/${topic.topic_id}/`) && init.method === 'GET')).toBe(true);
  expect(navigationCalls.some(([url]) => /\/search|\/responses|\/collections|\/source-uploads/.test(String(url)))).toBe(false);
  fireEvent.click(screen.getByRole('button', { name: '会话与聊天' }));
  fireEvent.click(await screen.findByRole('button', { name: conversation.title }));
  await screen.findByText('还没有历史消息。');
  expect((screen.getByLabelText('原响应恢复 key') as HTMLInputElement).value).toBe(original);
  expect(screen.queryByText(currentRefusal.result!.answer)).toBe(null);
  expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(1);
  fireEvent.click(screen.getByRole('button', { name: '按原 key 查询响应' }));
  await screen.findByText('证据分类：模型未能据资料作答');
  expect(fetcher.mock.calls.find(([url]) => String(url).includes('/responses/by-key'))![0]).toBe(`${path}/responses/by-key?key=${original}`);
  expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(1);
});

test('an old refusal guidance path preserves a newer unknown submission lock without retries', async () => {
  const oldRefusal = refusal(null);
  const fetcher = chatFetch((path, init) => {
    if (path.endsWith('/collection-policy')) return response({ error: { code: 'not_found' } }, 404);
    if (path === `${conversationPath}/responses` && init.method === 'POST') return Promise.reject(new TypeError('synthetic lost receipt'));
    if (path.endsWith('/history')) return response({ conversation, messages: [{ seq: 1, role: 'assistant', text: '旧拒答审计记录', response_id: oldRefusal.response_id }], next_after: null });
    if (path === responsePath) return response({ response: oldRefusal });
  });
  render(<App />); connect(); await chooseTopic();
  fireEvent.click(screen.getByRole('button', { name: '会话与聊天' }));
  fireEvent.click(await screen.findByRole('button', { name: conversation.title }));
  await screen.findByText('旧拒答审计记录');
  ask(); await screen.findByText(/提交结果待核对/);
  const original = (screen.getByLabelText('原响应恢复 key') as HTMLInputElement).value;
  fireEvent.click(screen.getByRole('button', { name: `核验响应 ${oldRefusal.response_id}`, hidden: true }));
  await screen.findByText('证据分类：旧结果未记录，分类未知');
  fireEvent.click(screen.getByRole('button', { name: '前往当前主题“资料与检索”' }));
  await screen.findByRole('heading', { name: '从原文寻找证据' });
  fireEvent.click(screen.getByRole('button', { name: '会话与聊天' }));
  fireEvent.click(await screen.findByRole('button', { name: conversation.title }));
  await screen.findByText('旧拒答审计记录');
  const key = screen.getByLabelText('原响应恢复 key') as HTMLInputElement;
  expect(key.value).toBe(original); expect(key.readOnly).toBe(true);
  expect(screen.getByRole('button', { name: '发送问题' }).getAttribute('aria-disabled')).toBe('true');
  fireEvent.submit(screen.getByLabelText('你的问题').closest('form')!);
  await act(async () => {});
  expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(1);
  expect(fetcher.mock.calls.some(([path]) => String(path).includes('/responses/by-key'))).toBe(false);
});

test('a contradictory successful receipt is hidden and keeps its original key pending without automatic POST retry', async () => {
  const invalid = result({ evidence_assessment: { outcome: 'no_candidates', provided_count: 0 }, answer: 'CONTRADICTORY_ANSWER_SENTINEL' });
  const fetcher = chatFetch((path, init) => path === `${conversationPath}/responses` && init.method === 'POST' ? response({ response: invalid }) : undefined);
  await openChat(); ask(); await screen.findByText(/提交结果待核对/);
  expect(document.body.textContent).not.toContain('CONTRADICTORY_ANSWER_SENTINEL');
  const key = screen.getByLabelText('原响应恢复 key') as HTMLInputElement;
  expect(key.value).toMatch(/^[a-f\d-]{36}$/); expect(key.readOnly).toBe(true);
  await waitFor(() => expect(screen.getByRole('button', { name: '发送问题' }).getAttribute('aria-disabled')).toBe('true'));
  fireEvent.submit(screen.getByLabelText('你的问题').closest('form')!);
  expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(1);
});

test('DEV082 decodes and displays a canonical time refusal', () => {
  const text = '所引原文未包含回答中的全部时刻。请核对原文中的具体时间后再问。';
  const value = result({ ...locationRefusal().result!, answer: text, evidence_assessment: { outcome: 'time_unverified', provided_count: 1 } });
  expect(isChatResponse(value)).toBe(true);
  for (const change of [
    { answer: '08:05。' }, { status: 'answered' }, { citations: answer.result!.citations },
    { evidence_assessment: { outcome: 'time_unverified', provided_count: 0 } },
    { unanswered_questions: ['周日呢？'] },
  ]) expect(isChatResponse({ ...value, result: { ...value.result, ...change } })).toBe(false);
  render(<ChatResult response={value} />);
  expect(screen.getByText(text)).toBeTruthy();
  expect(screen.getByText('证据分类：时刻缺少引文支持，已拒答')).toBeTruthy();
});
