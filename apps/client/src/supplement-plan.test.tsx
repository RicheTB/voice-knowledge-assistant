import { act, fireEvent, render, screen } from '@testing-library/react';
import { expect, test, vi } from 'vitest';
import { Api, ApiError } from './api';
import { SupplementPlan, decodeSupplementPlan } from './SupplementPlan';
import { SourcePanel } from './SourcePanel';
import { answer, ask, chatFetch, conversationPath, openChat, responsePath } from './chat-test-utils';
import { deferred, installFetch, response } from './test-utils';
import type { ChatResponse } from './chat-contracts';

const citations = [
  { chunk_id: 'a'.repeat(64), source_id: 'source-a', quote: '第一份原文', version_sha256: 'c'.repeat(64), start: 0, end: 5 },
  { chunk_id: 'b'.repeat(64), source_id: 'source-b', quote: '第二份原文', version_sha256: 'd'.repeat(64), start: 2, end: 7 },
];
const conflict: ChatResponse = { ...answer, result: { ...answer.result!, status: 'conflicting_evidence', citations, answer: '两份资料的说法可能不一致。请核对日期和适用范围。\n\n来源 source-a：第一份原文\n\n来源 source-b：第二份原文', evidence_assessment: { outcome: 'possible_conflict', provided_count: 2 } } };
const partialQuestion = '青岚资料室在哪里？周日几点开放？';
const missingQuestion = '周日几点开放？';
const partial: ChatResponse = { ...answer, question: partialQuestion, result: { ...answer.result!, status: 'partially_answered', answer: '青岚资料室位于南门。', citations: [citations[0]], unanswered_questions: [missingQuestion], evidence_assessment: { outcome: 'citations_validated', provided_count: 1 } } };
const steps = [{ kind: 'effective_date', question: '核对生效日期？' }, { kind: 'applicability', question: '核对适用范围？' }];
const plan = () => ({ response: structuredClone(conflict), steps: structuredClone(steps) });
const partialPlan = () => ({ response: structuredClone(partial), steps: [{ kind: 'missing_evidence', question: missingQuestion }] });
const api = () => new Api('synthetic-token', vi.fn());
function expectInvalidPlan(value: unknown, expected: ChatResponse) {
  let caught: unknown;
  try { decodeSupplementPlan(value, expected); } catch (cause) { caught = cause; }
  expect(caught).toBeInstanceOf(ApiError);
  expect((caught as ApiError).code).toBe('invalid_response');
}

test('rejects changed status, negative context revision, and changed context limitation before selection', () => {
  const staleStatus = partialPlan();
  staleStatus.response.result = { ...staleStatus.response.result!, status: 'insufficient_evidence', answer: '已检索到资料片段，但模型未能据此给出有证据支持的回答。请补充相关资料，或缩小问题范围后重试。', citations: [], snapshot: null, unanswered_questions: undefined, evidence_assessment: { outcome: 'model_abstained', provided_count: 1 } };
  expectInvalidPlan(staleStatus, partial);

  const negativeExpected = { ...partial, result: { ...partial.result!, context_revision: -1 } };
  const negativePlan = partialPlan();
  negativePlan.response.result = { ...negativePlan.response.result!, context_revision: -1 };
  expectInvalidPlan(negativePlan, negativeExpected);

  const changedLimit = partialPlan();
  changedLimit.response.result!.context_limited = !partial.result!.context_limited;
  expectInvalidPlan(changedLimit, partial);
});

test('compares evidence classification by values rather than JSON key order', () => {
  const value = partialPlan();
  value.response.result!.evidence_assessment = { provided_count: 1, outcome: 'citations_validated' };
  expect(decodeSupplementPlan(value, partial).steps).toEqual([{ kind: 'missing_evidence', question: missingQuestion }]);
});

test('strictly binds both complete citations, snapshot, context, original identity and bounded steps', () => {
  expect(decodeSupplementPlan(plan(), conflict).steps).toEqual(steps);
  const mutations: ((p: ReturnType<typeof plan>) => void)[] = [
    p => { p.response.topic_id = 'other'; }, p => { p.response.conversation_id = 'other'; }, p => { p.response.response_id = 'other'; }, p => { p.response.question = 'other'; },
    p => { p.response.result!.context_revision++; }, p => { p.response.result!.snapshot!.data_revision++; },
    p => { p.response.result!.citations[0].version_sha256 = 'e'.repeat(64); }, p => { p.response.result!.citations.reverse(); },
    p => { p.steps[0].kind = 'other'; }, p => { p.steps[1].question = 'x\n'; }, p => { p.steps[0].question = 'x'.repeat(2001); },
    p => { (p.steps[0] as Record<string, unknown>).extra = true; },
  ];
  for (const mutate of mutations) { const p = plan(); mutate(p); expect(() => decodeSupplementPlan(p, conflict)).toThrow(); }
});

test('preview and selection make separate GETs and open an editable manual draft without URL or submission', async () => {
  const fetcher = installFetch(path => path.endsWith('/supplement-plan') ? response(plan()) : undefined);
  const client = api(); const select = vi.fn();
  const view = render(<SupplementPlan api={client} response={conflict} onSelect={select} />);
  fireEvent.click(screen.getByText('读取核对建议')); fireEvent.click(await screen.findByText('选择生效日期'));
  await act(async () => {}); expect(select).toHaveBeenCalledOnce(); expect(select).toHaveBeenCalledWith(steps[0].question, 'conflicting_evidence');
  expect(fetcher.mock.calls.filter(([path]) => String(path).endsWith('/supplement-plan')).map(([, init]) => init.method)).toEqual(['GET', 'GET']);
  view.unmount(); render(<SourcePanel api={client} topicId="topic-a" initialKind="supplement" initialQuestion={steps[0].question} initialGapKind="conflicting_evidence" onFactsChanged={vi.fn()} />); await act(async () => {});
  expect((screen.getByLabelText('待补充证据的问题') as HTMLTextAreaElement).value).toBe(steps[0].question);
  expect((screen.getByLabelText('你认为的资料缺口') as HTMLSelectElement).value).toBe('conflicting_evidence');
  expect((screen.getByLabelText('补采网址（每行一个 HTTPS URL，1–5 个）') as HTMLTextAreaElement).value).toBe('');
  fireEvent.change(screen.getByLabelText('待补充证据的问题'), { target: { value: '编辑后的问题' } });
  expect((screen.getByLabelText('待补充证据的问题') as HTMLTextAreaElement).value).toBe('编辑后的问题');
  expect(fetcher.mock.calls.some(([, init]) => init.method === 'POST')).toBe(false);
});

test('partial-answer plan carries each exact unanswered question into a manual missing-evidence draft', async () => {
  const fetcher = installFetch(path => path.endsWith('/supplement-plan') ? response(partialPlan()) : undefined);
  const client = api(); const select = vi.fn();
  const view = render(<SupplementPlan api={client} response={partial} onSelect={select} />);
  fireEvent.click(screen.getByText('读取未答问题'));
  fireEvent.click(await screen.findByText('选择此问题'));
  await act(async () => {});
  expect(select).toHaveBeenCalledOnce();
  expect(select).toHaveBeenCalledWith(missingQuestion, 'missing_evidence');
  expect(fetcher.mock.calls.filter(([path]) => String(path).endsWith('/supplement-plan')).map(([, init]) => init.method)).toEqual(['GET', 'GET']);
  view.unmount();
  render(<SourcePanel api={client} topicId="topic-a" initialKind="supplement" initialQuestion={missingQuestion} initialGapKind="missing_evidence" onFactsChanged={vi.fn()} />);
  await act(async () => {});
  expect((screen.getByLabelText('待补充证据的问题') as HTMLTextAreaElement).value).toBe(missingQuestion);
  expect((screen.getByLabelText('你认为的资料缺口') as HTMLSelectElement).value).toBe('missing_evidence');
  expect((screen.getByLabelText('补采网址（每行一个 HTTPS URL，1–5 个）') as HTMLTextAreaElement).value).toBe('');
  expect(fetcher.mock.calls.some(([, init]) => init.method === 'POST')).toBe(false);
});

test('invalidated response on selection clears the old plan instead of retaining stale answer state', async () => {
  const staleStatus = structuredClone(partial);
  staleStatus.result = { ...staleStatus.result!, status: 'insufficient_evidence', answer: '已检索到资料片段，但模型未能据此给出有证据支持的回答。请补充相关资料，或缩小问题范围后重试。', citations: [], snapshot: null, unanswered_questions: undefined, evidence_assessment: { outcome: 'model_abstained', provided_count: 1 } };
  let count = 0;
  installFetch(path => path.endsWith('/supplement-plan') ? response(++count === 1 ? partialPlan() : { response: staleStatus, steps: [{ kind: 'missing_evidence', question: missingQuestion }] }) : undefined);
  const invalidate = vi.fn(); const select = vi.fn();
  render(<SupplementPlan api={api()} response={partial} onSelect={select} onInvalidated={invalidate} />);
  fireEvent.click(screen.getByText('读取未答问题'));
  fireEvent.click(await screen.findByText('选择此问题'));
  await screen.findByText(/核对建议不可用或已变化/);
  expect(invalidate).toHaveBeenCalledOnce();
  expect(select).not.toHaveBeenCalled();
});

test('changed revalidation discards old suggestions', async () => {
  let count = 0;
  installFetch(path => path.endsWith('/supplement-plan') ? response(++count === 1 ? plan() : { ...plan(), steps: [steps[0], { ...steps[1], question: '新问题' }] }) : undefined);
  const select = vi.fn(); render(<SupplementPlan api={api()} response={conflict} onSelect={select} />);
  fireEvent.click(screen.getByText('读取核对建议')); fireEvent.click(await screen.findByText('选择适用范围'));
  await screen.findByText(/核对建议不可用或已变化/); expect(screen.queryByText('选择适用范围')).toBeNull(); expect(select).not.toHaveBeenCalled();
});

test('double clicks and late responses after unmount cannot select a plan', async () => {
  const late = deferred<Response>(); let count = 0;
  const fetcher = installFetch(path => path.endsWith('/supplement-plan') ? (++count === 1 ? response(plan()) : late.promise) : undefined);
  const select = vi.fn(); const view = render(<SupplementPlan api={api()} response={conflict} onSelect={select} />);
  fireEvent.click(screen.getByText('读取核对建议')); const button = await screen.findByText('选择生效日期'); fireEvent.click(button); fireEvent.click(button);
  view.unmount(); await act(async () => { late.resolve(response(plan())); });
  expect(select).not.toHaveBeenCalled(); expect(fetcher.mock.calls.filter(([path]) => String(path).endsWith('/supplement-plan'))).toHaveLength(2);
});


test('chat conflict flows through workspace into the chosen manual draft', async () => {
  const fetcher = chatFetch((path, init) => {
    if (path === `${conversationPath}/responses` && init.method === 'POST') return response({ response: conflict });
    if (path.endsWith('/supplement-plan')) return response(plan());
  });
  await openChat(); ask();
  fireEvent.click(await screen.findByText('读取核对建议'));
  fireEvent.click(await screen.findByText('选择适用范围'));
  expect((await screen.findByLabelText('待补充证据的问题') as HTMLTextAreaElement).value).toBe(steps[1].question);
  expect((screen.getByLabelText('你认为的资料缺口') as HTMLSelectElement).value).toBe('conflicting_evidence');
  expect((screen.getByLabelText('补采网址（每行一个 HTTPS URL，1–5 个）') as HTMLTextAreaElement).value).toBe('');
  expect(fetcher.mock.calls.filter(([path]) => String(path).endsWith('/supplement-plan'))).toHaveLength(2);
  expect(fetcher.mock.calls.filter(([path, init]) => String(path).endsWith('/supplements') && init.method === 'POST')).toHaveLength(0);
});

test('partial answer flows through workspace into the exact missing-evidence draft without starting collection', async () => {
  const fetcher = chatFetch((path, init) => {
    if (path === `${conversationPath}/responses` && init.method === 'POST') return response({ response: partial });
    if (path === `${responsePath}/supplement-plan` && init.method === 'GET') return response(partialPlan());
  });

  await openChat();
  fireEvent.change(screen.getByLabelText('你的问题'), { target: { value: partialQuestion } });
  fireEvent.click(screen.getByRole('button', { name: '发送问题' }));
  await screen.findByText('部分问题已回答');
  expect(screen.getByText(missingQuestion)).toBeTruthy();
  const chatRequest = fetcher.mock.calls.find(([path, init]) => String(path) === `${conversationPath}/responses` && init.method === 'POST');
  expect(chatRequest).toBeTruthy();
  expect(JSON.parse(chatRequest![1].body as string).question).toBe(partialQuestion);

  const beforePlan = fetcher.mock.calls.length;
  fireEvent.click(screen.getByText('读取未答问题'));
  await screen.findByText('选择此问题');
  const planReads = () => fetcher.mock.calls.filter(([path, init]) => String(path) === `${responsePath}/supplement-plan` && init.method === 'GET');
  expect(planReads()).toHaveLength(1);
  fireEvent.click(screen.getByText('选择此问题'));

  expect((await screen.findByLabelText('待补充证据的问题') as HTMLTextAreaElement).value).toBe(missingQuestion);
  expect((screen.getByLabelText('你认为的资料缺口') as HTMLSelectElement).value).toBe('missing_evidence');
  expect((screen.getByLabelText('补采网址（每行一个 HTTPS URL，1–5 个）') as HTMLTextAreaElement).value).toBe('');
  expect(planReads()).toHaveLength(2);
  expect(fetcher.mock.calls.slice(beforePlan).filter(([, init]) => (init.method ?? 'GET').toUpperCase() !== 'GET')).toHaveLength(0);
});

test('network failure on selection clears the preview', async () => {
  let count = 0;
  installFetch(path => path.endsWith('/supplement-plan') ? (++count === 1 ? response(plan()) : Promise.reject(new TypeError('offline'))) : undefined);
  const select = vi.fn(); render(<SupplementPlan api={api()} response={conflict} onSelect={select} />);
  fireEvent.click(screen.getByText('读取核对建议')); fireEvent.click(await screen.findByText('选择生效日期'));
  await screen.findByText(/核对建议不可用或已变化/); expect(screen.queryByText('选择生效日期')).toBeNull(); expect(select).not.toHaveBeenCalled();
});

test.each([404, 410])('a removed response or topic clears the answer and the manual shortcut (%i)', async status => {
  let reads = 0;
  chatFetch((path, init) => {
    if (path === `${conversationPath}/responses` && init.method === 'POST') return response({ response: conflict });
    if (path.endsWith('/supplement-plan')) {
      return ++reads === 1 ? response(plan()) : response({ error: { code: status === 404 ? 'not_found' : 'topic_purged' } }, status);
    }
  });
  await openChat();
  ask();
  fireEvent.click(await screen.findByText('读取核对建议'));
  fireEvent.click(await screen.findByText('选择适用范围'));
  await screen.findByText(/旧回答与引用已清除/);
  expect(screen.queryByLabelText('回答与证据')).toBeNull();
  expect(screen.queryByText('为此问题补采指定网址')).toBeNull();
  expect(screen.queryByLabelText('待补充证据的问题')).toBeNull();
});

test('a pending plan read releases response recovery after a transient failure', async () => {
  const gate = deferred<Response>();
  chatFetch((path, init) => {
    if (path === `${conversationPath}/responses` && init.method === 'POST') return response({ response: conflict });
    if (path.endsWith('/supplement-plan')) return gate.promise;
  });
  await openChat();
  ask();
  fireEvent.click(await screen.findByText('读取核对建议'));
  const verify = screen.getByRole('button', { name: '核验当前响应' }) as HTMLButtonElement;
  const reconnect = screen.getByRole('button', { name: '重连 / 重取快照' }) as HTMLButtonElement;
  expect(verify.disabled && reconnect.disabled).toBe(true);
  await act(async () => { gate.resolve(response({ error: { code: 'operation_failed' } }, 503)); });
  await screen.findByText(/核对建议不可用/);
  expect(verify.disabled || reconnect.disabled).toBe(false);
  expect(screen.queryByLabelText('回答与证据')).not.toBeNull();
});
