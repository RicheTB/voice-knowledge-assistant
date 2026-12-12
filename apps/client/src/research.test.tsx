import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, test, vi } from 'vitest';
import { Api } from './api';
import { ResearchOutcome, ResearchPanel } from './ResearchPanel';
import { researchReasons, isResearchPolicy, isResearchPolicyInput, isResearchRun, researchOutcome, researchPolicy, researchRuns, researchSession } from './research-contracts';
import type { ResearchPolicy, ResearchPolicyInput, ResearchRun } from './research-contracts';
import type { CollectionJob, CollectionPolicy } from './source-contracts';
import { spec, summary, answer, ask, chatFetch, conversationPath, openChat } from './chat-test-utils';
import { deferred, installFetch, job, response } from './test-utils';

const runId = '11111111-1111-4111-8111-111111111111';
const responseId = answer.response_id;
const taskId = '33333333-3333-4333-8333-333333333333';
const otherId = '44444444-4444-4444-8444-444444444444';
const sourceId = `web-${'a'.repeat(64)}`;
const urls = ['https://docs.example.org/chosen?version=1'];
const empty: ResearchPolicy = { enabled: false, live: false, revision: 0, urls: [], max_runs: 0, per_run_request_limit: 0, total_request_limit: 0, run_seconds: 0, expires_at: null, started_runs: 0, allocated_requests: 0, trigger: 'no_candidates', discovery: 'registered_urls', max_rounds: 1, model_calls: 0 };
const enabled: ResearchPolicy = { ...empty, enabled: true, live: true, revision: 1, urls, max_runs: 2, per_run_request_limit: 3, total_request_limit: 6, run_seconds: 120, expires_at: '2030-11-06T12:00:00Z' };
const input: ResearchPolicyInput = { enabled: true, partial_answers_enabled: false, expected_revision: 0, urls, max_runs: 2, per_run_request_limit: 3, total_request_limit: 6, run_seconds: 120, ttl_seconds: 3600 };
const local: CollectionPolicy = { mode: 'local_only', allowed_hosts: [], revision: 1, expires_at: null, network_authorized: false, max_sources: 5, max_requests: 20, run_seconds: 600, search_provider: 'not_configured' };
const network: CollectionPolicy = { ...local, mode: 'progressive', allowed_hosts: ['docs.example.org'], network_authorized: true, expires_at: new Date(Date.now() + 600_000).toISOString() };
const collection: CollectionJob = { task_id: taskId, state: 'queued', phase: 'queued', request_count: 0, error_code: null, source_ids: [sourceId], index: null, supplement: { question: '合成零候选问题', gap_kind: 'missing_evidence', request_limit: 3, run_seconds: 120 } };
const queued: ResearchRun = { run_id: runId, response_id: responseId, policy_revision: 1, decision: 'queued', reason: null, created_at: '2026-11-06T00:00:00.000001Z', collection };
const stopped: ResearchRun = { ...queued, decision: 'stopped', reason: 'budget_exhausted', collection: null };
const cancelled: ResearchRun = { ...queued, collection: { ...collection, state: 'cancelled', phase: 'cancelled', error_code: 'cancelled' } };
const indexing: CollectionJob = { ...collection, state: 'succeeded', phase: 'index_queued', request_count: 1, index: { ...job, task_id: otherId, inputs: [{ ...job.inputs[0], source_id: sourceId }] } };
const complete: ResearchRun = { ...queued, collection: { ...indexing, phase: 'complete', index: { ...indexing.index!, state: 'succeeded', result_generation_id: otherId, result_index_revision: 1, result_current: true } } };
const button = (name: string) => screen.getByRole('button', { name }) as HTMLButtonElement;
const change = (name: string, value: string) => fireEvent.change(screen.getByLabelText(name), { target: { value } });
const writes = (fetcher: ReturnType<typeof installFetch>) => fetcher.mock.calls.filter(([, init]) => init.method !== 'GET');
const api = () => new Api('synthetic-research-token', vi.fn());
function install(extra?: (path: string, init: RequestInit) => Response | Promise<Response> | undefined, policy: unknown = empty, authorization: unknown = network, runs: unknown = { runs: [], has_more: false }) {
  return installFetch((path, init) => extra?.(path, init) ??
    (path.endsWith('/research-policy') ? response(policy) :
      path.endsWith('/collection-policy') ? response({ policy: authorization }) :
        path.endsWith('/research-runs') ? response(runs) :
          path.endsWith('/research') ? response({ run: null }) : undefined));
}
async function mount(extra?: Parameters<typeof install>[0], policy: unknown = empty, authorization: unknown = network, runs?: unknown) {
  const fetcher = install(extra, policy, authorization, runs);
  const connection = api(); const view = render(<ResearchPanel api={connection} topicId="topic-a" />);
  await act(async () => {});
  return { ...view, connection, fetcher };
}
function fill() {
  fireEvent.click(screen.getByLabelText('启用已登记网址的自动补采'));
  change('精确 HTTPS 网址（每行一个，1–5 个）', 'HTTPS://DOCS.example.org/chosen?version=1');
  change('最多自动补采次数（1–5）', '2');
}
const save = () => fireEvent.click(button('确认保存新的补采授权'));
const refresh = () => fireEvent.click(button('只读刷新补采策略'));
function pageHidden(hidden: boolean) {
  Object.defineProperty(document, 'hidden', { configurable: true, value: hidden });
  act(() => document.dispatchEvent(new Event('visibilitychange')));
}

describe('frozen strict research policy boundary', () => {
  test('accepts absent/disabled, exhausted, expired and bounded policies without mutation', () => {
    for (const value of [empty, { ...empty, revision: 3 }, enabled, { ...enabled, live: false }, { ...enabled, started_runs: 2, allocated_requests: 6 }, { ...enabled, urls: Array.from({ length: 5 }, (_, i) => `https://docs.example.org/${i}`), max_runs: 5, per_run_request_limit: 20, total_request_limit: 20, run_seconds: 600 }]) {
      const before = JSON.stringify(value); expect(isResearchPolicy(value)).toBe(true); expect(JSON.stringify(value)).toBe(before);
    }
  });
  test.each([
    null, false, [], {}, { policy: enabled }, { ...enabled, extra: true }, { ...enabled, enabled: 1 },
    { ...enabled, live: 'true' }, { ...enabled, revision: 0 }, { ...enabled, revision: 1.5 }, { ...enabled, revision: Number.MAX_SAFE_INTEGER + 1 },
    { ...enabled, urls: [] }, { ...enabled, urls: [urls[0], urls[0]] }, { ...enabled, urls: ['HTTPS://docs.example.org/'] },
    { ...enabled, urls: ['https://docs.example.org'] }, { ...enabled, urls: ['https://user@docs.example.org/'] },
    { ...enabled, max_runs: 6 }, { ...enabled, max_runs: true }, { ...enabled, per_run_request_limit: 0 }, { ...enabled, per_run_request_limit: 21 },
    { ...enabled, urls: [...urls, 'https://docs.example.org/second'], per_run_request_limit: 1 },
    { ...enabled, total_request_limit: 2 }, { ...enabled, total_request_limit: 21 }, { ...enabled, total_request_limit: '6' },
    { ...enabled, run_seconds: 29 }, { ...enabled, run_seconds: 601 }, { ...enabled, expires_at: null },
    { ...enabled, expires_at: '2026-02-30T00:00:00Z' }, { ...enabled, expires_at: '2026-11-06T24:00:00Z' },
    { ...enabled, started_runs: 3, allocated_requests: 9 }, { ...enabled, allocated_requests: 1 },
    { ...enabled, started_runs: 2, allocated_requests: 7 }, { ...enabled, trigger: 'model_abstained' },
    { ...enabled, discovery: 'open_search' }, { ...enabled, max_rounds: 2 }, { ...enabled, model_calls: 1 },
    { ...empty, live: true }, { ...empty, urls }, { ...empty, allocated_requests: 3 },
  ])('rejects malformed policy %#', value => expect(isResearchPolicy(value)).toBe(false));
  test('validates exact PUT bodies and the independent CAS acknowledgement', () => {
    expect(isResearchPolicyInput(input)).toBe(true);
    expect(researchPolicy(enabled, input)).toEqual(enabled);
    expect(researchPolicy({ ...enabled, urls: [...urls, 'https://docs.example.org/a'].sort() }, { ...input, urls: [...urls, 'https://docs.example.org/a'] }).urls).toEqual([...urls, 'https://docs.example.org/a'].sort());
    const off = { ...input, enabled: false, urls: [], max_runs: 0, per_run_request_limit: 0, total_request_limit: 0, run_seconds: 0, ttl_seconds: 0 };
    expect(isResearchPolicyInput(off)).toBe(true);
    for (const value of [{ ...input, ttl_seconds: 0 }, { ...input, ttl_seconds: 86401 }, { ...input, ttl_seconds: '3' }, { ...input, expected_revision: -1 }, { ...input, expected_revision: Number.MAX_SAFE_INTEGER }, { ...input, trigger: 'no_candidates' }, { ...off, urls }, { ...off, ttl_seconds: 1 }]) expect(isResearchPolicyInput(value)).toBe(false);
    for (const value of [{ ...enabled, revision: 2 }, { ...enabled, urls: ['https://docs.example.org/unselected'] }, { ...enabled, max_runs: 3 }, { ...enabled, run_seconds: 150 }, empty]) expect(() => researchPolicy(value, input)).toThrow();
  });
});

describe('research reads pause in the background', () => {
  test('a panel opened while hidden waits for explicit policy and decision refreshes', async () => {
    pageHidden(true);
    const fetcher = install(); const connection = api();
    render(<ResearchPanel api={connection} topicId="topic-a" />);
    expect(fetcher.mock.calls).toHaveLength(0);
    pageHidden(false); await act(async () => {});
    expect(fetcher.mock.calls).toHaveLength(0);
    expect(button('只读刷新补采策略').disabled).toBe(false);
    expect(button('刷新最近补采决定').disabled).toBe(false);
    refresh(); await screen.findByText(/当前授权版本 0/);
    fireEvent.click(button('刷新最近补采决定'));
    await screen.findByText('暂无已绑定的自动补采决定。');
    expect(fetcher.mock.calls.map(([path]) => String(path)).sort()).toEqual([
      '/v1/topics/topic-a/collection-policy', '/v1/topics/topic-a/research-policy', '/v1/topics/topic-a/research-runs',
    ]);
    expect(writes(fetcher)).toHaveLength(0);
  });

  test('hiding cancels policy, source-policy and recent-decision reads and rejects late replies', async () => {
    pageHidden(false);
    const policyPending = deferred<Response>(); const sourcePending = deferred<Response>(); const runsPending = deferred<Response>();
    const signals: AbortSignal[] = []; const reads = new Map<string, number>();
    const fetcher = install((path, init) => {
      const key = path.endsWith('/research-policy') ? 'policy' : path.endsWith('/collection-policy') ? 'source' : path.endsWith('/research-runs') ? 'runs' : '';
      if (!key) return undefined;
      const count = (reads.get(key) ?? 0) + 1; reads.set(key, count);
      if (count === 1) {
        signals.push(init.signal!);
        return key === 'policy' ? policyPending.promise : key === 'source' ? sourcePending.promise : runsPending.promise;
      }
      return undefined;
    });
    render(<ResearchPanel api={api()} topicId="topic-a" />); await act(async () => {});
    expect(reads).toEqual(new Map([['policy', 1], ['source', 1], ['runs', 1]]));
    pageHidden(true);
    expect(signals).toHaveLength(3); expect(signals.every(signal => signal.aborted)).toBe(true);
    await act(async () => {
      policyPending.resolve(response(enabled)); sourcePending.resolve(response({ policy: network })); runsPending.resolve(response({ runs: [queued], has_more: false }));
    });
    expect(screen.queryByText(/当前授权版本 1/)).toBe(null);
    expect(screen.queryByText('采集排队')).toBe(null);
    pageHidden(false); await act(async () => {});
    expect(reads).toEqual(new Map([['policy', 1], ['source', 1], ['runs', 1]]));
    refresh(); fireEvent.click(button('刷新最近补采决定'));
    await screen.findByText(/当前授权版本 0/);
    await screen.findByText('暂无已绑定的自动补采决定。');
    expect(reads).toEqual(new Map([['policy', 2], ['source', 2], ['runs', 2]]));
    expect(writes(fetcher)).toHaveLength(0);
  });

  test('hiding cancels reads but lets an explicit policy write finish without starting background verification', async () => {
    const pendingWrite = deferred<Response>(); let writeSignal!: AbortSignal; let runReads = 0;
    const { fetcher } = await mount((path, init) => {
      if (path.endsWith('/research-policy') && init.method === 'PUT') { writeSignal = init.signal!; return pendingWrite.promise; }
      if (path.endsWith('/research-runs')) runReads++;
      return undefined;
    });
    fill(); save(); await screen.findByText(/正在保存新授权/);
    expect(runReads).toBe(1);
    pageHidden(true);
    expect(writeSignal.aborted).toBe(false);
    await act(async () => pendingWrite.resolve(response(enabled)));
    expect(runReads).toBe(1);
    pageHidden(false); await act(async () => {});
    expect(runReads).toBe(1);
    refresh(); fireEvent.click(button('刷新最近补采决定'));
    await screen.findByText('暂无已绑定的自动补采决定。');
    expect(runReads).toBe(2);
    expect(writes(fetcher)).toHaveLength(1);
  });

  test('an outcome read is canceled on hide, ignores its late reply and resumes only after manual refresh', async () => {
    pageHidden(false);
    const late = deferred<Response>(); let signal!: AbortSignal; let reads = 0;
    const fetcher = install((path, init) => {
      if (path.endsWith('/research')) {
        reads++;
        if (reads === 1) { signal = init.signal!; return late.promise; }
        return response({ run: complete });
      }
      return undefined;
    });
    render(<ResearchOutcome api={api()} topicId="topic-a" responseId={responseId} onRestoreQuestion={vi.fn()} />);
    expect(reads).toBe(1);
    pageHidden(true); expect(signal.aborted).toBe(true);
    await act(async () => late.resolve(response({ run: complete })));
    expect(screen.queryByText('索引可用')).toBe(null);
    expect(screen.queryByRole('button', { name: '带入补采问题（不发送）' })).toBe(null);
    pageHidden(false); await act(async () => {});
    expect(reads).toBe(1);
    expect(button('刷新此响应补采').disabled).toBe(false);
    fireEvent.click(button('刷新此响应补采'));
    await screen.findByText(/请显式再次提问以使用新资料/);
    expect(reads).toBe(2);
    expect(writes(fetcher)).toHaveLength(0);
  });
});

describe('strict run, collection and read identity boundary', () => {
  test('reuses existing collection validation, including supplemental/index phases', () => {
    for (const value of [queued, stopped, complete, { ...queued, collection: indexing }, { ...queued, collection: { ...collection, state: 'succeeded', phase: 'no_new_information' } }, { ...queued, collection: { ...collection, state: 'succeeded', phase: 'index_stale' } }]) expect(isResearchRun(value)).toBe(true);
    expect(researchOutcome({ run: queued }, responseId)).toEqual(queued);
    expect(researchOutcome({ run: null }, responseId)).toBe(null);
  });
  test.each([
    null, [], {}, { ...queued, extra: 1 }, { ...queued, run_id: 'key' }, { ...queued, response_id: 'bad' },
    { ...queued, policy_revision: 0 }, { ...queued, policy_revision: true }, { ...queued, decision: 'running' },
    { ...queued, reason: 'budget_exhausted' }, { ...queued, collection: null }, { ...stopped, reason: null },
    { ...stopped, reason: 'toString' }, { ...stopped, collection }, { ...queued, created_at: '2026-02-29T00:00:00Z' },
    { ...queued, collection: { ...collection, extra: true } }, { ...queued, collection: { ...collection, request_count: 4 } },
    { ...queued, collection: { ...collection, phase: 'complete' } }, { ...queued, collection: { ...collection, supplement: { ...collection.supplement, model_calls: 1 } } },
  ])('rejects malformed decision/child %#', value => expect(isResearchRun(value)).toBe(false));
  test('rejects response/run/collection rebinding and null recovery for a known decision', () => {
    for (const value of [
      { run: { ...queued, response_id: otherId } }, { run: null }, { run: { ...queued, run_id: otherId } },
      { run: { ...queued, collection: { ...queued.collection!, task_id: otherId } } },
      { run: { ...queued, collection: { ...queued.collection!, supplement: { ...queued.collection!.supplement!, question: '替换后的问题' } } } },
      { run: { ...queued, policy_revision: 2 } }, { run: stopped }, { run: queued, extra: 1 },
    ]) expect(() => researchOutcome(value, responseId, queued)).toThrow();
    expect(researchOutcome({ run: cancelled }, responseId, queued)).toEqual(cancelled);
    expect(() => researchOutcome({ run: { ...complete, collection: { ...complete.collection!, index: { ...complete.collection!.index!, task_id: taskId } } } }, responseId, complete)).toThrow();
  });
  test('enforces recent 20 exact envelope, uniqueness and microsecond descending ordering', () => {
    const recent = Array.from({ length: 20 }, (_, i) => ({ ...stopped, run_id: `${String(10000000 + 20 - i)}-1111-4111-8111-111111111111`, response_id: `${String(20000000 + 20 - i)}-1111-4111-8111-111111111111` }));
    expect(researchRuns({ runs: recent, has_more: true }).runs).toHaveLength(20);
    const older = { ...stopped, run_id: otherId, response_id: otherId, created_at: '2026-11-06T00:00:00.000000+00:00' };
    expect(researchRuns({ runs: [stopped, older], has_more: false }).runs).toHaveLength(2);
    for (const value of [{ runs: [...recent, older], has_more: true }, { runs: [stopped, stopped], has_more: false }, { runs: [older, stopped], has_more: false }, { runs: [...recent].reverse(), has_more: false }, { runs: [], has_more: 0 }, { runs: [], has_more: false, next: 'cursor' }]) expect(() => researchRuns(value)).toThrow();
  });
  test('every frozen stop reason is valid and unknown ones stay rejected', () => {
    for (const reason of Object.keys(researchReasons)) expect(isResearchRun({ ...stopped, reason })).toBe(true);
  });
  test('keeps session locks isolated by actual Api object and topic identity', () => {
    const first = api(); const second = api();
    researchSession(first, 'topic-a').state.policyAttempt = input;
    expect(researchSession(first, 'topic-a').state.policyAttempt).toBe(input);
    expect(researchSession(first, 'topic-b').state.policyAttempt).toBe(null);
    expect(researchSession(second, 'topic-a').state.policyAttempt).toBe(null);
  });
});

test('initial reads never authorize, collect, search or generate; preview explains reservations', async () => {
  const { fetcher } = await mount();
  expect(fetcher.mock.calls.map(([path]) => String(path)).sort()).toEqual(['/v1/topics/topic-a/collection-policy', '/v1/topics/topic-a/research-policy', '/v1/topics/topic-a/research-runs']);
  expect(writes(fetcher)).toHaveLength(0);
  expect(screen.getByLabelText('启用已登记网址的自动补采').getAttribute('checked')).toBe(null);
  expect(screen.getByLabelText('精确 HTTPS 网址（每行一个，1–5 个）').textContent).toBe('');
  expect(screen.getByText(/未用额度与未知结果均不退还/)).toBeTruthy();
  expect(screen.getByText(/人工采集不受影响/)).toBeTruthy();
});

test('explicitly saves canonical selected URLs and CAS numeric limits with PUT', async () => {
  const { fetcher } = await mount((path, init) => path.endsWith('/research-policy') && init.method === 'PUT' ? response(enabled) : undefined);
  fill(); save(); await screen.findByText('已保存新的明确授权，额度从本版本重新计算。');
  const calls = writes(fetcher); expect(calls).toHaveLength(1); expect(calls[0][1].method).toBe('PUT');
  expect(JSON.parse(calls[0][1].body as string)).toEqual(input);
  expect(calls[0][1].headers).toMatchObject({ Authorization: 'Bearer synthetic-research-token', 'Content-Type': 'application/json' });
});

test('partial-answer collection requires a separate explicit opt-in', async () => {
  const expanded = { ...enabled, trigger: 'no_candidates_or_partially_answered' as const };
  const { fetcher } = await mount((path, init) => path.endsWith('/research-policy') && init.method === 'PUT' ? response(expanded) : undefined);
  fill();
  fireEvent.click(screen.getByLabelText('另行授权对部分回答的明确缺答项自动补采'));
  save();
  await screen.findByText('已保存新的明确授权，额度从本版本重新计算。');
  expect(JSON.parse(writes(fetcher)[0][1].body as string)).toEqual({ ...input, partial_answers_enabled: true, max_runs: 2 });
  expect((screen.getByLabelText('另行授权对部分回答的明确缺答项自动补采') as HTMLInputElement).checked).toBe(true);
  fireEvent.click(screen.getByLabelText('启用已登记网址的自动补采'));
  expect((screen.getByLabelText('另行授权对部分回答的明确缺答项自动补采') as HTMLInputElement).checked).toBe(false);
});

test('explicit disable zeros every configurable limit, URL and TTL with original revision', async () => {
  const { fetcher } = await mount((path, init) => path.endsWith('/research-policy') && init.method === 'PUT' ? response({ ...empty, revision: 2 }) : undefined, enabled);
  fireEvent.click(screen.getByLabelText('启用已登记网址的自动补采'));
  fireEvent.click(button('确认停用自动补采')); await screen.findByText(/自动补采已停用/);
  expect(JSON.parse(writes(fetcher)[0][1].body as string)).toEqual({ enabled: false, partial_answers_enabled: false, expected_revision: 1, urls: [], max_runs: 0, per_run_request_limit: 0, total_request_limit: 0, run_seconds: 0, ttl_seconds: 0 });
});

test.each([local, { ...network, network_authorized: false }, { ...network, expires_at: '2020-11-06T00:00:00Z' }])('closed source network gate stays unavailable without a hidden enabling write %#', async authorization => {
  const { fetcher } = await mount(undefined, empty, authorization);
  fill(); expect(button('确认保存新的补采授权').matches(':disabled')).toBe(true);
  expect(screen.getByText(/来源网络授权未开放或已到期/)).toBeTruthy(); expect(writes(fetcher)).toHaveLength(0);
});

test.each([403, 404, 503])('sources HTTP gate %s is clearly unavailable and keeps all writes disabled', async status => {
  const { fetcher } = await mount(path => path.endsWith('/research-policy') ? response({ error: { code: 'sources_disabled' } }, status) : undefined);
  expect(screen.getByText(/自动补采不可用：来源接口/)).toBeTruthy();
  expect(button('确认停用自动补采').matches(':disabled')).toBe(true); expect(writes(fetcher)).toHaveLength(0);
});

test('URL authorization and limits reject unchosen hosts, too few requests and fractional numbers', async () => {
  await mount(); fill();
  change('精确 HTTPS 网址（每行一个，1–5 个）', 'https://unselected.example.org/a');
  expect(button('确认保存新的补采授权').matches(':disabled')).toBe(true);
  change('精确 HTTPS 网址（每行一个，1–5 个）', `${urls[0]}\nhttps://docs.example.org/b`);
  change('每轮请求预留（1–20，至少为网址数）', '1'); expect(button('确认保存新的补采授权').matches(':disabled')).toBe(true);
  change('每轮请求预留（1–20，至少为网址数）', '3'); change('本版本请求总预留上限（1–20）', '2'); expect(button('确认保存新的补采授权').matches(':disabled')).toBe(true);
  change('本版本请求总预留上限（1–20）', '6'); change('最多自动补采次数（1–5）', '1.5'); expect(button('确认保存新的补采授权').matches(':disabled')).toBe(true);
});

test('CAS 409 does not retry and requires a fresh read before another explicit save', async () => {
  let current: ResearchPolicy = empty;
  const { fetcher, connection } = await mount((path, init) => path.endsWith('/research-policy') ? init.method === 'PUT' ? response({ error: { code: 'version_conflict' } }, 409) : response(current) : undefined);
  fill(); save(); await screen.findByText(/保存未获接受/);
  expect(writes(fetcher)).toHaveLength(1); expect(researchSession(connection, 'topic-a').state.policyAttempt).toBe(null);
  expect(button('确认保存新的补采授权').matches(':disabled')).toBe(true);
  current = { ...enabled, revision: 2 }; refresh(); await screen.findByText(/当前授权版本 2/);
  expect(writes(fetcher)).toHaveLength(1);
});

test('unknown policy save survives remount; equal revision stays locked and advanced GET reconciles without PUT', async () => {
  let current: ResearchPolicy = empty;
  const { fetcher, connection, unmount } = await mount((path, init) => path.endsWith('/research-policy') ? init.method === 'PUT' ? Promise.reject(new TypeError('synthetic lost reply')) : response(current) : undefined);
  fill(); save(); await screen.findByText(/保存结果未知，写入已锁定/);
  expect(researchSession(connection, 'topic-a').state.policyAttempt).toEqual(input);
  unmount(); render(<ResearchPanel api={connection} topicId="topic-a" />); await act(async () => {});
  expect(screen.getByText(/当前读取未显示版本推进/)).toBeTruthy();
  expect(button('确认停用自动补采').matches(':disabled')).toBe(true);
  current = enabled; refresh(); await screen.findByText(/已只读核对更新后的授权版本/);
  expect(researchSession(connection, 'topic-a').state.policyAttempt).toBe(null);
  expect(button('确认保存新的补采授权').matches(':disabled')).toBe(false); expect(writes(fetcher)).toHaveLength(1);
});

test.each([
  { ...enabled, revision: 2 }, { ...enabled, urls: ['https://docs.example.org/other'] }, { ...enabled, surprise: 1 },
])('invalid successful PUT acknowledgement locks recovery rather than retrying %#', async invalid => {
  const { fetcher, connection } = await mount((path, init) => path.endsWith('/research-policy') && init.method === 'PUT' ? response(invalid) : undefined);
  fill(); save(); await screen.findByText(/保存结果未知，写入已锁定/);
  expect(researchSession(connection, 'topic-a').state.policyAttempt).toEqual(input); expect(writes(fetcher)).toHaveLength(1);
});

test('late PUT after topic switch cannot populate another topic; original topic remains read-only until reconciled', async () => {
  const pending = deferred<Response>();
  const { rerender, connection, fetcher } = await mount((path, init) => path.endsWith('/research-policy') && init.method === 'PUT' ? pending.promise : undefined);
  fill(); save(); rerender(<ResearchPanel api={connection} topicId="topic-b" />); await act(async () => {});
  await act(async () => pending.resolve(response(enabled)));
  expect(screen.getByText(/当前授权版本 0/)).toBeTruthy(); expect(screen.queryByText(/已保存新的明确授权/)).toBe(null);
  expect(researchSession(connection, 'topic-a').state.policyAttempt).toEqual(input);
  expect(researchSession(connection, 'topic-b').state.policyAttempt).toBe(null); expect(writes(fetcher)).toHaveLength(1);
});

test('late initial GETs are isolated on API object change as well as topic change', async () => {
  const pending = deferred<Response>(); const first = api(); const second = api();
  let reads = 0;
  install(path => path.endsWith('/research-policy') && ++reads === 1 ? pending.promise : undefined);
  const { rerender } = render(<ResearchPanel api={first} topicId="topic-a" />);
  rerender(<ResearchPanel api={second} topicId="topic-b" />); await act(async () => {});
  await act(async () => pending.resolve(response(enabled)));
  expect(screen.getByText(/当前授权版本 0/)).toBeTruthy(); expect(screen.queryByText(/当前授权版本 1/)).toBe(null);
});

test('recent decisions show reservation usage, stops and exact run cancellation; no manual collection endpoint', async () => {
  const { fetcher } = await mount((path, init) => path.endsWith('/cancel') && init.method === 'POST' ? response({ run: cancelled }) : undefined, { ...enabled, started_runs: 1, allocated_requests: 3 }, network, { runs: [queued], has_more: false });
  expect(screen.getByText(/已分配请求预留 3 \/ 6/)).toBeTruthy();
  expect(screen.getByText('采集排队')).toBeTruthy(); fireEvent.click(button('取消此自动补采'));
  await screen.findByText('采集已取消');
  expect(writes(fetcher).map(([path, init]) => [path, init.method, init.body])).toEqual([[`/v1/topics/topic-a/research-runs/${runId}/cancel`, 'POST', '{}']]);
});

test.each([0, 502, 404])('cancel failure %s survives remount, only original-response GET recovery is offered', async status => {
  const { fetcher, unmount, connection } = await mount((path, init) => path.endsWith('/cancel') && init.method === 'POST' ? status === 0 ? Promise.reject(new TypeError('lost cancel')) : response({ error: { code: 'failed' } }, status) : path.endsWith('/research') ? response({ run: cancelled }) : undefined, enabled, network, { runs: [queued], has_more: false });
  fireEvent.click(button('取消此自动补采')); await screen.findByText(/取消未确认/);
  expect(button('取消此自动补采').matches(':disabled')).toBe(true);
  unmount(); render(<ResearchPanel api={connection} topicId="topic-a" />); await act(async () => {});
  expect(button('取消此自动补采').matches(':disabled')).toBe(true);
  fireEvent.click(button('仅查询原响应的补采决定')); await screen.findByText('采集已取消');
  expect(fetcher.mock.calls.filter(([path]) => String(path) === `/v1/topics/topic-a/responses/${responseId}/research`)).toHaveLength(1);
  expect(writes(fetcher)).toHaveLength(1);
});

test('mismatched cancellation acknowledgement cannot adopt a different response or child task', async () => {
  const { fetcher } = await mount(path => path.endsWith('/cancel') ? response({ run: { ...cancelled, collection: { ...cancelled.collection!, task_id: otherId } } }) : undefined, enabled, network, { runs: [queued], has_more: false });
  fireEvent.click(button('取消此自动补采')); await screen.findByText(/取消未确认/);
  expect(screen.getByText('采集排队')).toBeTruthy(); expect(button('取消此自动补采').matches(':disabled')).toBe(true); expect(writes(fetcher)).toHaveLength(1);
});

test('recent list rejects identity changes and does not invent a replacement run', async () => {
  let replacement = false;
  await mount(path => path.endsWith('/research-runs') ? response({ runs: [replacement ? { ...queued, response_id: otherId } : queued], has_more: false }) : undefined);
  replacement = true; fireEvent.click(button('刷新最近补采决定')); await screen.findByRole('alert');
  expect(screen.queryByText('采集排队')).toBe(null);
});

test('cancelled run detail cannot clear a newer recent-list loading state', async () => {
  const detail = deferred<Response>(); const latestList = deferred<Response>(); let listReads = 0; let detailCancelled = false;
  await mount((path, init) => {
    if (path.endsWith(`/responses/${responseId}/research`)) {
      init.signal?.addEventListener('abort', () => { detailCancelled = true; detail.resolve(response({ run: null })); }, { once: true });
      return detail.promise;
    }
    if (path.endsWith('/research-policy') && init.method === 'PUT') return response(enabled);
    if (path.endsWith('/research-runs') && ++listReads > 1) return latestList.promise;
    return undefined;
  }, empty, network, { runs: [queued], has_more: false });

  fireEvent.click(button('仅查询原响应的补采决定'));
  fill(); save(); await screen.findByText('已保存新的明确授权，额度从本版本重新计算。');
  expect(detailCancelled).toBe(true);
  expect(screen.getByText('正在读取补采决定…')).toBeTruthy();
  expect(button('刷新最近补采决定').disabled).toBe(true);

  await act(async () => {});
  expect(screen.getByText('正在读取补采决定…')).toBeTruthy();
  expect(button('刷新最近补采决定').disabled).toBe(true);
  expect(screen.queryByText('暂无已绑定的自动补采决定。')).toBe(null);

  await act(async () => latestList.resolve(response({ runs: [queued], has_more: false })));
  await screen.findByText('采集排队');
  expect(screen.queryByText('正在读取补采决定…')).toBe(null);
  expect(button('刷新最近补采决定').disabled).toBe(false);
});

test.each([
  [stopped, /停止原因：次数或请求预留额度已用尽/],
  [{ ...queued, collection: indexing }, /采集完成，索引排队/],
  [{ ...queued, collection: { ...collection, state: 'succeeded', phase: 'no_new_information' } }, /没有新文字，已停止/],
  [complete, /请显式再次提问以使用新资料/],
] as const)('outcome renders persisted state without a new search, answer or collection %#', async (run, text) => {
  const fetcher = install(path => path.endsWith('/research') ? response({ run }) : undefined);
  const restore = vi.fn();
  render(<ResearchOutcome api={api()} topicId="topic-a" responseId={responseId} onRestoreQuestion={restore} />);
  expect(await screen.findByText(text)).toBeTruthy();
  if (run.collection?.phase === 'complete') expect(await screen.findByRole('button', { name: '带入补采问题（不发送）' })).toBeTruthy();
  else expect(screen.queryByRole('button', { name: '带入补采问题（不发送）' })).toBe(null);
  expect(restore).not.toHaveBeenCalled(); expect(fetcher.mock.calls).toHaveLength(1); expect(writes(fetcher)).toHaveLength(0);
});

test('outcome null is read-only; saved response state transition refreshes original binding', async () => {
  let current: ResearchRun | null = null;
  const fetcher = install(path => path.endsWith('/research') ? response({ run: current }) : undefined);
  const connection = api(); const open = vi.fn();
  const { rerender } = render(<ResearchOutcome api={connection} topicId="topic-a" responseId={responseId} responseState="running" onOpenPolicy={open} />);
  await screen.findByText(/暂无已绑定的补采决定/); current = stopped;
  rerender(<ResearchOutcome api={connection} topicId="topic-a" responseId={responseId} responseState="succeeded" onOpenPolicy={open} />);
  await screen.findByText(/停止原因/); fireEvent.click(button('查看自动补采授权')); expect(open).toHaveBeenCalledOnce();
  expect(fetcher.mock.calls).toHaveLength(2); expect(writes(fetcher)).toHaveLength(0);
});

test('zero-candidate response carries its exact question into manual supplement without a write', async () => {
  const question = '中文问题';
  const missing = { ...answer, question, result: { ...answer.result!, status: 'insufficient_evidence', answer: '当前资料没有相关证据，请补充资料后再问。', citations: [], snapshot: null, evidence_assessment: { outcome: 'no_candidates', provided_count: 0 }, model_id: null, usage: { input_tokens: 0, output_tokens: 0 } } };
  const fetcher = chatFetch((path, init) => {
    if (path === `${conversationPath}/responses` && init.method === 'POST') return response({ response: missing });
    if (path.endsWith('/research')) return response({ run: null });
    if (path.endsWith('/research-policy')) return response(empty);
    if (path.endsWith('/research-runs')) return response({ runs: [], has_more: false });
    if (path.endsWith('/collection-policy')) return response({ policy: network });
    return undefined;
  });
  await openChat(); ask();
  const outcome = await screen.findByLabelText('此响应的自动补采');
  await screen.findByText('此响应暂无已绑定的补采决定。查询不会触发采集，也不会自动重新提问。');
  fireEvent.click(within(outcome).getByRole('button', { name: '把原问题带入问题补采' }));
  await screen.findByRole('heading', { name: '围绕问题补采指定网址' });
  expect(screen.getByDisplayValue(question)).toBeTruthy();
  expect((screen.getByLabelText('你认为的资料缺口') as HTMLSelectElement).value).toBe('missing_evidence');
  expect(writes(fetcher).map(([path]) => String(path))).toEqual([`${conversationPath}/responses`]);
});

test('zero-candidate handoff is absent until the initial read confirms no bound run', () => {
  const markup = renderToStaticMarkup(<ResearchOutcome api={api()} topicId="topic-a" responseId={responseId} responseState="succeeded" question="中文问题" missingEvidence onOpenSupplement={vi.fn()} />);
  expect(markup).not.toContain('把原问题带入问题补采');
  expect(markup).not.toContain('此响应暂无已绑定的补采决定');
});

test.each([
  ['failed response', 'failed', true, { run: null }, 200, false],
  ['existing automatic decision', 'succeeded', true, { run: queued }, 200, false],
  ['failed decision read', 'succeeded', true, { error: { code: 'internal_error' } }, 503, false],
  ['background paused read', 'succeeded', true, { run: null }, 200, true],
])('zero-candidate supplement CTA stays hidden for %s', async (_name, responseState, missingEvidence, payload, status, hidden) => {
  pageHidden(false);
  if (hidden) pageHidden(true);
  const fetcher = install(path => path.endsWith('/research') ? response(payload, status) : undefined);
  const openSupplement = vi.fn();
  const view = render(<ResearchOutcome api={api()} topicId="topic-a" responseId={responseId} responseState={responseState} question="中文问题" missingEvidence={missingEvidence} onOpenSupplement={openSupplement} />);
  if (hidden) await screen.findByText(/页面处于后台暂停状态/);
  else if (status >= 400) await screen.findByRole('alert');
  else if ('run' in payload && payload.run) await screen.findByText('采集排队');
  else await screen.findByText(/暂无已绑定的补采决定/);
  expect(screen.queryByRole('button', { name: '把原问题带入问题补采' })).toBeNull();
  expect(openSupplement).not.toHaveBeenCalled();
  expect(writes(fetcher)).toHaveLength(0);
  view.unmount();
  pageHidden(false);
});

test.each([
  ['ordinary answer', { ...answer, result: { ...answer.result!, evidence_assessment: { outcome: 'citations_validated' as const, provided_count: 1 } } }],
  ['model refusal', { ...answer, result: { ...answer.result!, status: 'insufficient_evidence', answer: '已检索到资料片段，但模型未能据此给出有证据支持的回答。请补充相关资料，或缩小问题范围后重试。', citations: [], snapshot: null, evidence_assessment: { outcome: 'model_abstained' as const, provided_count: 1 }, model_id: 'synthetic-model', usage: { input_tokens: 12, output_tokens: 5 } } }],
])('real %s response does not expose the zero-candidate supplement handoff', async (_name, chatResponse) => {
  const fetcher = chatFetch((path, init) => {
    if (path === `${conversationPath}/responses` && init.method === 'POST') return response({ response: chatResponse });
    if (path.endsWith('/research')) return response({ run: null });
    if (path.endsWith('/research-policy')) return response(empty);
    if (path.endsWith('/research-runs')) return response({ runs: [], has_more: false });
    if (path.endsWith('/collection-policy')) return response({ policy: network });
  });
  pageHidden(false);
  await openChat(); ask();
  const outcome = await screen.findByLabelText('此响应的自动补采');
  await within(outcome).findByText(/暂无已绑定的补采决定/);
  expect(within(outcome).queryByRole('button', { name: '把原问题带入问题补采' })).toBeNull();
  expect(writes(fetcher).map(([path]) => String(path))).toEqual([`${conversationPath}/responses`]);
});

test('outcome clears progress on an invalid or null read for the known original response', async () => {
  let current: ResearchRun | null = queued;
  install(path => path.endsWith('/research') ? response({ run: current }) : undefined);
  render(<ResearchOutcome api={api()} topicId="topic-a" responseId={responseId} />); await screen.findByText('采集排队');
  current = null; fireEvent.click(button('刷新此响应补采')); await screen.findByRole('alert');
  expect(screen.queryByText('采集排队')).toBe(null); expect(screen.queryByText(/暂无已绑定/)).toBe(null);
});

test.each(['response', 'topic', 'api'])('late outcome read cannot cross changed %s identity', async identity => {
  const pending = deferred<Response>(); let reads = 0;
  const fetcher = install(path => path.endsWith('/research') ? ++reads === 1 ? pending.promise : response({ run: null }) : undefined);
  const first = api(); const { rerender } = render(<ResearchOutcome api={first} topicId="topic-a" responseId={responseId} />);
  rerender(<ResearchOutcome api={identity === 'api' ? api() : first} topicId={identity === 'topic' ? 'topic-b' : 'topic-a'} responseId={identity === 'response' ? otherId : responseId} />);
  await screen.findByText(/暂无已绑定/); await act(async () => pending.resolve(response({ run: queued })));
  expect(screen.queryByText('采集排队')).toBe(null); expect(writes(fetcher)).toHaveLength(0);
});

test('outcome refuses a different response binding even on the first read', async () => {
  install(path => path.endsWith('/research') ? response({ run: { ...queued, response_id: otherId } }) : undefined);
  render(<ResearchOutcome api={api()} topicId="topic-a" responseId={responseId} />); await screen.findByRole('alert');
  expect(screen.queryByText('采集排队')).toBe(null);
});

test('workspace tab and saved chat response GET integrate without an extra paid answer', async () => {
  const fetcher = chatFetch((path, init) => {
    if (path === `${conversationPath}/responses` && init.method === 'POST') return response({ response: answer });
    if (path.endsWith('/research')) return response({ run: stopped });
    if (path.endsWith('/research-policy')) return response(empty);
    if (path.endsWith('/research-runs')) return response({ runs: [stopped], has_more: false });
    if (path.endsWith('/collection-policy')) return response({ policy: network });
  });
  await openChat(); expect(screen.queryByLabelText('此响应的自动补采')).toBe(null);
  ask(); const outcome = await screen.findByLabelText('此响应的自动补采');
  expect(await within(outcome).findByText(/停止原因/)).toBeTruthy();
  expect(fetcher.mock.calls.filter(([path]) => String(path).endsWith('/research'))).toHaveLength(1);
  fireEvent.click(within(outcome).getByRole('button', { name: '查看自动补采授权' }));
  await screen.findByLabelText('自动补采设置'); expect(button('自动补采').getAttribute('aria-pressed')).toBe('true');
  expect(writes(fetcher).map(([path]) => String(path))).toEqual([`${conversationPath}/responses`]);
});


test('source authorization expiry disables a filled form without issuing any write', async () => {
  vi.useFakeTimers();
  const expiring = { ...network, expires_at: new Date(Date.now() + 1000).toISOString() };
  const { fetcher } = await mount(undefined, empty, expiring); fill();
  expect(button('确认保存新的补采授权').matches(':disabled')).toBe(false);
  await act(async () => { await vi.advanceTimersByTimeAsync(1001); });
  expect(button('确认保存新的补采授权').matches(':disabled')).toBe(true);
  expect(screen.getByText(/来源网络授权未开放或已到期/)).toBeTruthy(); expect(writes(fetcher)).toHaveLength(0);
});

test('source authorization expiry between render and effect refreshes the filled policy form', async () => {
  vi.useFakeTimers();
  const expires = Date.now() + 10_000;
  const expiring = { ...network, expires_at: new Date(expires).toISOString() };
  const sourcePolicy = deferred<Response>();
  const { fetcher } = await mount(path => path.endsWith('/collection-policy') ? sourcePolicy.promise : undefined);
  const now = vi.spyOn(Date, 'now').mockImplementationOnce(() => expires - 1).mockImplementationOnce(() => expires + 1);
  await act(async () => sourcePolicy.resolve(response({ policy: expiring })));
  now.mockRestore();
  fill();
  expect(button('确认保存新的补采授权').matches(':disabled')).toBe(false);
  vi.setSystemTime(expires + 1);
  await act(async () => { await vi.advanceTimersByTimeAsync(1); });
  expect(button('确认保存新的补采授权').matches(':disabled')).toBe(true);
  expect(screen.getByText(/来源网络授权未开放或已到期/)).toBeTruthy();
  expect(writes(fetcher)).toHaveLength(0);
});

test('a replayed source-policy revocation immediately gates the mounted research draft', async () => {
  const fetcher = install();
  const connection = api();
  const view = render(<ResearchPanel api={connection} topicId="topic-a" policyRefreshVersion={0} />);
  await screen.findByText(/当前授权版本 0 · 未启用/);
  fill();
  expect(button('确认保存新的补采授权').matches(':disabled')).toBe(false);
  const localRevocation: CollectionPolicy = { ...local, revision: 3 };
  view.rerender(<ResearchPanel api={connection} topicId="topic-a" policyRefreshVersion={1} refreshedSourcePolicyVersion={1} refreshedSourcePolicy={localRevocation} />);
  expect((screen.getByLabelText('启用已登记网址的自动补采') as HTMLInputElement).checked).toBe(true);
  expect((screen.getByLabelText('精确 HTTPS 网址（每行一个，1–5 个）') as HTMLTextAreaElement).value).toBe('HTTPS://DOCS.example.org/chosen?version=1');
  expect(button('确认保存新的补采授权').matches(':disabled')).toBe(true);
  expect(screen.getByText(/来源网络授权未开放或已到期/)).toBeTruthy();
  expect(writes(fetcher)).toHaveLength(0);
});

test('recent directory advertises its 20-record bound and rejects an invalid envelope', async () => {
  const recent = Array.from({ length: 20 }, (_, i) => ({ ...stopped, run_id: `${String(10000000 + 20 - i)}-1111-4111-8111-111111111111`, response_id: `${String(20000000 + 20 - i)}-1111-4111-8111-111111111111` }));
  let invalid = false;
  await mount(path => path.endsWith('/research-runs') ? response({ runs: invalid ? [...recent, queued] : recent, has_more: true }) : undefined);
  expect(screen.getByText(/仅展示最近 20 条，还有更早记录/)).toBeTruthy();
  expect(screen.getAllByRole('article')).toHaveLength(20); invalid = true;
  fireEvent.click(button('刷新最近补采决定')); await screen.findByRole('alert');
  expect(screen.queryAllByRole('article')).toHaveLength(0);
});


test('policy expiry followed by source expiry schedules both UI updates', async () => {
  vi.useFakeTimers();
  const { fetcher } = await mount(undefined, { ...enabled, expires_at: new Date(Date.now() + 1000).toISOString() }, { ...network, expires_at: new Date(Date.now() + 2000).toISOString() });
  expect(screen.getByText(/当前授权版本 1 · 有效/)).toBeTruthy();
  await act(async () => { await vi.advanceTimersByTimeAsync(1001); });
  expect(screen.getByText(/当前授权版本 1 · 当前不可运行/)).toBeTruthy();
  await act(async () => { await vi.advanceTimersByTimeAsync(1000); });
  expect(button('确认保存新的补采授权').matches(':disabled')).toBe(true);
  expect(writes(fetcher)).toHaveLength(0);
});


describe('DEV023 independent review regressions', () => {
  test('requires the automatic supplement metadata', () => {
    expect(isResearchRun({ ...queued, collection: { ...collection, supplement: undefined } })).toBe(false);
    expect(isResearchRun({ ...queued, collection: { ...collection, supplement: null } })).toBe(false);
  });
  test('rejects a child index belonging to another topic', async () => {
    const wrong = { ...complete, collection: { ...complete.collection!, index: { ...complete.collection!.index!, scope_id: 'other-topic' } } };
    expect(() => researchOutcome({ run: wrong }, responseId, undefined, 'topic-a')).toThrow();
    expect(() => researchRuns({ runs: [wrong], has_more: false }, 'topic-a')).toThrow();
    install(() => response({ run: wrong }));
    render(<ResearchOutcome api={api()} topicId="topic-a" responseId={responseId} responseState="succeeded" />);
    await act(async () => {});
    expect(screen.queryByText('资料索引已可用')).toBeNull();
  });
});

test.each(['panel', 'outcome'] as const)('published %s refreshes facts once without writes or a notification loop', async kind => {
  let current: ResearchRun = queued;
  const fetcher = install(path => path.endsWith('/research') ? response({ run: current }) : path.endsWith('/research-runs') ? response({ runs: [current], has_more: false }) : undefined);
  const changed = vi.fn(), connection = api();
  const view = render(kind === 'panel' ? <ResearchPanel api={connection} topicId="topic-a" onIndexed={changed} /> : <ResearchOutcome api={connection} topicId="topic-a" responseId={responseId} onIndexed={changed} />);
  await act(async () => {}); expect(changed).not.toHaveBeenCalled();
  current = complete;
  const label = kind === 'panel' ? '刷新最近补采决定' : '刷新此响应补采';
  fireEvent.click(button(label)); await act(async () => {});
  expect(changed).toHaveBeenCalledOnce();
  fireEvent.click(button(label)); await act(async () => {});
  expect(changed).toHaveBeenCalledOnce(); expect(writes(fetcher)).toHaveLength(0);
  view.unmount();
});

test('a completed partial supplement restores only the saved missing questions', async () => {
  const target = '周日开放吗？ 可以  预约吗？';
  const run = { ...complete, collection: { ...complete.collection!, supplement: { ...collection.supplement!, question: target } } };
  const fetcher = install(path => path.endsWith('/research') ? response({ run }) : undefined);
  const restore = vi.fn();
  render(<ResearchOutcome api={api()} topicId="topic-a" responseId={responseId} question={`资料室在哪里？${target}`} onRestoreQuestion={restore} />);
  await screen.findByText(/本轮补采问题：周日开放吗/);
  expect(restore).not.toHaveBeenCalled();
  fireEvent.click(button('带入补采问题（不发送）'));
  expect(restore.mock.calls).toEqual([[target, responseId]]);
  expect(writes(fetcher)).toHaveLength(0);
});

const consent = '同意额外一次模型费用，索引成功后自动重答原问题';
test.each(['success', 'revoked', 'hidden', 'unknown', 'switch', 'rejected', 'busy', 'rate'] as const)('one-shot reanswer: %s', async mode => {
  const bound = (run: ResearchRun) => response({ run: { ...run, collection: { ...run.collection!, supplement: { ...collection.supplement!, question: answer.question } } } });
  const indexed = deferred<Response>();
  let reads = 0;
  const posts: unknown[] = [];
  const original = { ...answer, result: { ...answer.result!, status: 'insufficient_evidence', citations: [], snapshot: null,
    evidence_assessment: { outcome: 'no_candidates', provided_count: 0 }, model_id: null, usage: { input_tokens: 0, output_tokens: 0 } } };
  chatFetch((path, init) => {
    if (path === `${conversationPath}/responses` && init.method === 'POST') {
      posts.push(JSON.parse(String(init.body)));
      if (posts.length === 1) return response({ response: original });
      if (mode === 'busy') return response({error:{code:'conversation_busy'}}, 409);
      if (mode === 'rate') return response({error:{code:'chat_busy'}}, 429);
      if (mode === 'rejected') return response({error:{code:'invalid_request'}}, 422);
      if (mode === 'unknown') return response({}, 503);
      return response({ response: { ...original, response_id: otherId } });
    }
    if (path.endsWith(`/${responseId}/research`)) return ++reads === 1 ? bound(queued) : indexed.promise;
    if (path.endsWith('/research')) return response({ run: { ...complete, response_id: otherId } });
    if (path.endsWith('/research-policy')) return response(enabled);
    if (path.endsWith('/collection-policy')) return response({ policy: network });
    if (path.endsWith('/model-policy')) return response({ ...summary, grant: { version: 1, active: mode !== 'revoked', spec: { ...spec, expires_at: enabled.expires_at } } });
  });
  await openChat(); ask();
  const optIn = await screen.findByRole('button', { name: consent });
  fireEvent.change(screen.getByLabelText('你的问题'), { target: { value: '另一份草稿' } });
  expect(posts).toHaveLength(1);
  fireEvent.click(optIn);
  expect(reads).toBe(2);
  if (mode === 'hidden') { pageHidden(true); pageHidden(false); }
  if (mode === 'switch') fireEvent.click(button('查看自动补采授权'));
  await act(async () => { indexed.resolve(bound(complete)); });
  if (mode === 'rejected' || mode === 'busy' || mode === 'rate') {
    expect(screen.getByText(/重答未获准/)).toBeTruthy();
    expect(button('发送问题').getAttribute('aria-disabled')).toBe('false');
    expect(button('发送问题').disabled).toBe(false);
    return;
  }
  if (mode === 'success' || mode === 'unknown') {
    expect(posts.slice(1)).toEqual([{ question: answer.question, key: `research-reanswer:${responseId}:1:1` }]);
    expect(screen.getByDisplayValue('另一份草稿')).toBeTruthy();
    if (mode === 'unknown') {
      expect(screen.getByText(/提交结果待核对/)).toBeTruthy();
      fireEvent.click(button('发送问题'));
      expect(posts).toHaveLength(2);
    } else expect(screen.getByText(otherId, { selector: 'code' })).toBeTruthy();
  } else {
    expect(posts).toHaveLength(1);
    if (mode === 'revoked') expect(screen.getByText(/已停止自动重答/)).toBeTruthy();
  }
});

test.each([1, 2])('polling binds the original grant and stops after completion (version %i)', async version => {
  let reads = 0;
  const reanswer = vi.fn();
  install(path => {
    if (path.endsWith('/research')) return response({ run: ++reads < 3 ? queued : complete });
    if (path.endsWith('/chat/config')) return response({ enabled: true, configured: true, provider: spec.provider, model_id: spec.model_id });
    if (path.endsWith('/model-policy')) return response({ ...summary, grant: { active: true, version: reads < 3 ? 1 : version, spec: { ...spec, expires_at: enabled.expires_at } } });
  }, enabled);
  render(<ResearchOutcome api={api()} topicId="topic-a" responseId={responseId} responseState="succeeded" question="完整原问题" onReanswer={reanswer} />);
  const choice = await screen.findByRole('button', { name: consent });
  vi.useFakeTimers();
  try {
    await act(async () => { fireEvent.click(choice); });
    expect(reanswer).not.toHaveBeenCalled();
    await act(async () => { await vi.advanceTimersByTimeAsync(12000); });
    expect(reads).toBe(3);
    expect(reanswer).toHaveBeenCalledTimes(version === 1 ? 1 : 0);
  } finally { vi.useRealTimers(); }
});
