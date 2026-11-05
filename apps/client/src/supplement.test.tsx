import { act, fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, test, vi } from 'vitest';
import { Api } from './api';
import { App } from './App';
import { SourcePanel } from './SourcePanel';
import { canonicalSupplementUrl, collectionTerminal, isCollectionJob, isSupplement, parseSupplementUrls, trimSupplementQuestion, validSupplementQuestion } from './source-contracts';
import type { CollectionJob, CollectionPolicy, Supplement } from './source-contracts';
import { answer, ask, chatFetch, conversation, conversationPath, openChat } from './chat-test-utils';
import { chooseTopic, connect, deferred, installFetch, job as importJob, response, topicA, topicB } from './test-utils';

const taskId = '11111111-1111-1111-1111-111111111111';
const otherId = '22222222-2222-2222-2222-222222222222';
const sourceId = `web-${'a'.repeat(64)}`;
const supplement: Supplement = { question: '这项政策现在适用于哪些地区？', gap_kind: 'stale_evidence', request_limit: 3, run_seconds: 120 };
const queued: CollectionJob = { task_id: taskId, state: 'queued', phase: 'queued', request_count: 0, error_code: null, source_ids: [sourceId], index: null, supplement };
const unchanged: CollectionJob = { ...queued, phase: 'no_new_information', state: 'succeeded', request_count: 1 };
const indexing: CollectionJob = { ...queued, state: 'succeeded', phase: 'index_queued', request_count: 1, index: { ...importJob, inputs: [{ ...importJob.inputs[0], source_id: sourceId }] } };
const complete: CollectionJob = { ...indexing, phase: 'complete', index: { ...indexing.index!, state: 'succeeded', result_generation_id: otherId, result_index_revision: 1, result_current: true } };
const local: CollectionPolicy = { mode: 'local_only', allowed_hosts: [], revision: 1, expires_at: null, network_authorized: false, max_sources: 5, max_requests: 20, run_seconds: 600, search_provider: 'not_configured' };
const policy = (): CollectionPolicy => ({ ...local, mode: 'progressive', revision: 2, allowed_hosts: ['docs.example.org'], expires_at: new Date(Date.now() + 600_000).toISOString(), network_authorized: true });
const button = (name: string) => screen.getByRole('button', { name }) as HTMLButtonElement;
const change = (name: string, value: string) => fireEvent.change(screen.getByLabelText(name), { target: { value } });
const fields = { question: '待补充证据的问题', gap: '你认为的资料缺口', urls: '补采网址（每行一个 HTTPS URL，1–5 个）', limit: '本轮网页请求上限（1–20，至少为网址数）', seconds: '本轮总耗时上限（30–600 秒）' };
function fill(urls = 'https://docs.example.org/policy') {
  change(fields.question, `  ${supplement.question}  `); change(fields.gap, supplement.gap_kind); change(fields.urls, urls);
  change(fields.limit, String(supplement.request_limit)); change(fields.seconds, String(supplement.run_seconds));
}
async function mount(extra?: (path: string, init: RequestInit) => Response | Promise<Response> | undefined, authorization: unknown = policy()) {
  const fetcher = installFetch((path, init) => extra?.(path, init) ?? (path.endsWith('/collection-policy') ? response({ policy: authorization }) : undefined));
  const api = new Api('synthetic-supplement-token', vi.fn()); const changed = vi.fn(); const openChat = vi.fn();
  const view = render(<SourcePanel api={api} topicId="topic-a" initialKind="supplement" onFactsChanged={changed} onOpenChat={openChat} />);
  await act(async () => {});
  return { ...view, api, changed, openChat, fetcher };
}
const submit = () => fireEvent.click(button('提交本轮问题补采'));
const recover = () => fireEvent.click(button('仅查询原采集任务'));
const posts = (fetcher: ReturnType<typeof installFetch>) => fetcher.mock.calls.filter(([, init]) => init.method === 'POST');

describe('strict supplemental receipt boundary', () => {
  test('keeps ordinary receipts unmodified with absent/null metadata and accepts bounded supplement phases', () => {
    const { supplement: _unused, ...ordinary } = queued;
    for (const value of [ordinary, { ...ordinary, supplement: null }, queued, indexing, complete, unchanged, { ...unchanged, phase: 'index_stale' }]) {
      const before = JSON.stringify(value);
      expect(isCollectionJob(value)).toBe(true); expect(JSON.stringify(value)).toBe(before);
    }
    expect(Object.hasOwn(ordinary, 'supplement')).toBe(false);
    expect(collectionTerminal(unchanged)).toBe(true); expect(collectionTerminal(indexing)).toBe(false);
  });

  test.each([
    undefined, false, [], {}, 'question',
    { ...supplement, extra: true }, { ...supplement, question: '' }, { ...supplement, question: ' leading' },
    { ...supplement, question: 'a\nb' }, { ...supplement, question: 'a\tb' }, { ...supplement, question: 'a\u0085b' },
    { ...supplement, question: 'x'.repeat(2001) }, { ...supplement, question: '\ud800' },
    { ...supplement, gap_kind: 'automatically_verified_gap' }, { ...supplement, gap_kind: 'toString' },
    { ...supplement, request_limit: 0 }, { ...supplement, request_limit: 21 }, { ...supplement, request_limit: '3' },
    { ...supplement, request_limit: 1.5 }, { ...supplement, request_limit: true },
    { ...supplement, run_seconds: 29 }, { ...supplement, run_seconds: 601 }, { ...supplement, run_seconds: '120' },
    { ...supplement, run_seconds: 120.5 }, { ...supplement, run_seconds: Number.NaN },
  ])('rejects malformed optional metadata %#', value => {
    expect(isCollectionJob({ ...queued, supplement: value })).toBe(false);
  });

  test('question validation counts Unicode points and rejects controls before trimming', () => {
    for (const question of ['问', '问'.repeat(2000), '😀'.repeat(2000), '  问题  ']) expect(validSupplementQuestion(question)).toBe(true);
    for (const question of ['', '   ', '😀'.repeat(2001), '\n问题', '问题\t', 'a\0b', '\ud800']) expect(validSupplementQuestion(question)).toBe(false);
    for (const gap_kind of ['missing_evidence', 'stale_evidence', 'conflicting_evidence']) {
      expect(isSupplement({ ...supplement, gap_kind, question: '😀'.repeat(2000), request_limit: 20, run_seconds: 600 })).toBe(true);
    }
    expect(isSupplement({ ...supplement, request_limit: 1, run_seconds: 30 })).toBe(true);
  });

  test('all C0/C1 controls are rejected before trimming, while only whitespace is removed', () => {
    for (const point of [...Array.from({ length: 32 }, (_, i) => i), ...Array.from({ length: 33 }, (_, i) => 127 + i)]) {
      const control = String.fromCodePoint(point);
      expect(validSupplementQuestion(`${control}问题`)).toBe(false);
      expect(validSupplementQuestion(`问题${control}`)).toBe(false);
    }
    const literal = '\ufeffe\u0301 问题';
    expect(trimSupplementQuestion(` \u3000${literal}\u00a0 `)).toBe(literal);
    expect(isSupplement({ ...supplement, question: literal })).toBe(true);
  });

  test.each([
    { ...unchanged, supplement: null }, (() => { const { supplement: _unused, ...ordinary } = unchanged; return ordinary; })(),
    { ...unchanged, state: 'running' }, { ...unchanged, error_code: 'snapshot_stale' }, { ...unchanged, index: complete.index },
    { ...unchanged, phase: 'complete' }, { ...unchanged, phase: 'index_stale', supplement: null },
    { ...queued, phase: 'index_stale' }, { ...queued, phase: 'no_new_information' },
    { ...queued, request_count: 4 }, { ...queued, source_ids: ['hand-written-id'] },
    { ...queued, source_ids: [`web-${'A'.repeat(64)}`] }, { ...queued, source_ids: [`web-${'a'.repeat(63)}`] },
    { ...queued, source_ids: [sourceId, `web-${'b'.repeat(64)}`], supplement: { ...supplement, request_limit: 1 } },
    { ...complete, phase: 'no_new_information' },
  ])('rejects contradictory phases, identities or limits %#', value => expect(isCollectionJob(value)).toBe(false));
});

test('URL normalization detects equivalent duplicates and preserves chosen paths and queries', () => {
  expect(parseSupplementUrls('HTTPS://DOCS.example.org\nhttps://docs.example.org/')).toBe(null);
  expect(parseSupplementUrls('https://docs.example.org/文\nhttps://docs.example.org/%E6%96%87')).toBe(null);
  expect(parseSupplementUrls('https://docs.example.org?\nhttps://docs.example.org/')).toBe(null);
  expect(canonicalSupplementUrl('HTTPS://DOCS.example.org/a/../文?chosen=值?ok')).toBe('https://docs.example.org/a/../%E6%96%87?chosen=%E5%80%BC?ok');
  expect(parseSupplementUrls('  https://docs.example.org/a\nhttps://docs.example.org/b  ')).toEqual(['https://docs.example.org/a', 'https://docs.example.org/b']);
  for (const url of ['', 'http://docs.example.org', 'https://docs.example.org:443/a', 'https://user@docs.example.org', 'https://docs.example.org/#fragment', 'https://127.0.0.1/', 'https://docs.example.org/\\path', 'https://docs.example.org/%oops', 'https://docs.example.org/\ud800', `https://docs.example.org/${'x'.repeat(2048)}`]) expect(canonicalSupplementUrl(url)).toBe(null);
  expect(parseSupplementUrls(Array.from({ length: 6 }, (_, i) => `https://docs.example.org/${i}`).join('\n'))).toBe(null);
  expect(parseSupplementUrls(Array.from({ length: 5 }, (_, i) => `https://docs.example.org/${i}`).join('\n'))).toHaveLength(5);
});

test('requires explicit problem, gap and budgets, then sends only the frozen JSON using existing authorization', async () => {
  const { fetcher, api } = await mount(path => path.endsWith('/supplements') ? response({ job: queued }, 202) : undefined);
  expect(button('提交本轮问题补采').disabled).toBe(true);
  expect((screen.getByLabelText(fields.limit) as HTMLInputElement).value).toBe('');
  expect((screen.getByLabelText(fields.seconds) as HTMLInputElement).value).toBe(''); expect(posts(fetcher)).toHaveLength(0);
  fill('HTTPS://DOCS.example.org/policy'); expect(button('提交本轮问题补采').disabled).toBe(false);
  submit(); fireEvent.submit(screen.getByLabelText(fields.question).closest('form')!); await screen.findByRole('heading', { name: '采集排队中' });
  expect(posts(fetcher)).toHaveLength(1);
  const [path, init] = posts(fetcher)[0]; expect(path).toBe('/v1/topics/topic-a/supplements');
  const key = api.collectionKeys.get('topic-a')!; expect(key).toMatch(/^source-[\da-f-]{36}$/);
  expect(JSON.parse(init.body as string)).toEqual({ key, ...supplement, urls: ['https://docs.example.org/policy'] });
  expect(init).toMatchObject({ credentials: 'omit', cache: 'no-store', redirect: 'error', headers: { Authorization: 'Bearer synthetic-supplement-token', 'Content-Type': 'application/json' } });
  expect(fetcher.mock.calls.some(([url]) => String(url).includes(supplement.question))).toBe(false);
  expect(screen.getByText(/已发出 0 \/ 3 次网页请求/)).toBeTruthy(); expect(screen.getByText(/本轮总耗时上限 120 秒/)).toBeTruthy();
  expect(button('本地文件').disabled).toBe(true); expect(button('提交本轮问题补采').disabled).toBe(true);
});

test('invalid inputs stay disabled and URL-count changes never raise user budgets', async () => {
  const { fetcher } = await mount(); fill();
  const invalid: [string, string][] = [
    [fields.limit, '0'], [fields.limit, '21'], [fields.limit, '1e1'], [fields.limit, '1.5'],
    [fields.seconds, '29'], [fields.seconds, '601'], [fields.seconds, '1e2'], [fields.seconds, '60.5'],
    [fields.question, '   '], [fields.question, 'x\ny'], [fields.question, '😀'.repeat(2001)], [fields.gap, ''],
    [fields.urls, 'https://docs.example.org\nhttps://DOCS.example.org/'], [fields.urls, 'https://sub.docs.example.org/'],
    [fields.urls, 'https://other.example.org/'], [fields.urls, 'one https://docs.example.org/'],
  ];
  for (const [field, value] of invalid) { fill(); change(field, value); expect(button('提交本轮问题补采').disabled).toBe(true); }
  fill('https://docs.example.org/a\nhttps://docs.example.org/b'); change(fields.limit, '1');
  expect(button('提交本轮问题补采').disabled).toBe(true); expect((screen.getByLabelText(fields.limit) as HTMLInputElement).value).toBe('1');
  fireEvent.submit(screen.getByLabelText(fields.question).closest('form')!); expect(posts(fetcher)).toHaveLength(0);
  change(fields.limit, '2'); change(fields.seconds, '30'); expect(button('提交本轮问题补采').disabled).toBe(false);
});

test.each([local, { ...policy(), network_authorized: false }, { ...policy(), expires_at: '2020-01-01T00:00:00Z' }, { ...policy(), network_authorized: 'true' }])('unconfirmed, expired or revoked authorization never enables supplementation %#', async authorization => {
  const { fetcher } = await mount(undefined, authorization); fill(); expect(button('提交本轮问题补采').disabled).toBe(true); expect(posts(fetcher)).toHaveLength(0);
});

test('a live grant expires without writes or automatic extension', async () => {
  vi.useFakeTimers(); const authorization = { ...policy(), expires_at: new Date(Date.now() + 5000).toISOString() };
  const { fetcher } = await mount(undefined, authorization); fill(); expect(button('提交本轮问题补采').disabled).toBe(false);
  await act(async () => { await vi.advanceTimersByTimeAsync(5001); });
  expect(button('提交本轮问题补采').disabled).toBe(true); expect(fetcher.mock.calls).toHaveLength(1);
});

test.each([
  { ...queued, supplement: null }, { ...queued, supplement: { ...supplement, request_limit: 20 } },
  { ...queued, supplement: { ...supplement, question: 'other question' } }, { ...queued, source_ids: [sourceId, `web-${'b'.repeat(64)}`] },
])('mismatched supplement receipt stays unknown and locked without POST retries %#', async invalid => {
  const { fetcher, api, changed } = await mount(path => path.endsWith('/supplements') ? response({ job: invalid }) : undefined);
  fill(); submit(); await screen.findByText(/提交未确认，未自动重发/);
  expect(api.collectionKeys.has('topic-a')).toBe(true); expect(api.collectionTask('topic-a', api.collectionKeys.get('topic-a')!)).toBeUndefined();
  expect(changed).not.toHaveBeenCalled(); expect(button('提交本轮问题补采').disabled).toBe(true); expect(posts(fetcher)).toHaveLength(1);
});

test.each(['no_new_information', 'index_stale'] as const)('%s without a child index stops, releases its pending key and never reports an answer or index completion', async phase => {
  const { api, fetcher, changed, openChat } = await mount(path => path.endsWith('/supplements') ? response({ job: { ...unchanged, phase } }) : undefined);
  vi.useFakeTimers(); fill(); submit(); await act(async () => {});
  expect(screen.getByRole('heading', { name: phase === 'no_new_information' ? '指定网址的文字版本未变化，已停止补采' : '索引结果已过期，请刷新当前资料' })).toBeTruthy();
  if (phase === 'no_new_information') expect(screen.getByText(/不证明语义知识没有增益，也不证明问题已回答/)).toBeTruthy();
  expect(api.collectionKeys.has('topic-a')).toBe(false); expect(changed).not.toHaveBeenCalled(); expect(openChat).not.toHaveBeenCalled();
  expect(screen.queryByRole('button', { name: '返回会话，手动重新提问' })).toBe(null); expect(screen.queryByRole('heading', { name: '索引已完成，可检索本次资料' })).toBe(null);
  await act(async () => { await vi.advanceTimersByTimeAsync(600_000); }); expect(fetcher.mock.calls).toHaveLength(2);
});

test('successful collection waits for current index completion; returning to chat is explicit navigation only', async () => {
  const late = deferred<Response>(); let gets = 0;
  const { changed, api, fetcher, openChat } = await mount(path => {
    if (path.endsWith('/supplements')) return response({ job: indexing });
    if (path.endsWith(`/collections/${taskId}`)) { gets++; return late.promise; }
  });
  vi.useFakeTimers(); fill(); submit(); await act(async () => {});
  expect(screen.getByRole('heading', { name: /采集完成，索引排队中/ })).toBeTruthy(); expect(changed).not.toHaveBeenCalled();
  expect(screen.queryByRole('button', { name: '返回会话，手动重新提问' })).toBe(null);
  await act(async () => { await vi.advanceTimersByTimeAsync(20_000); }); expect(gets).toBe(1);
  await act(async () => late.resolve(response({ job: complete })));
  expect(screen.getByRole('heading', { name: '索引已完成，可检索本次资料' })).toBeTruthy();
  expect(changed).toHaveBeenCalledTimes(1); expect(api.collectionKeys.has('topic-a')).toBe(false); expect(openChat).not.toHaveBeenCalled();
  const before = fetcher.mock.calls.length; fireEvent.click(button('返回会话，手动重新提问'));
  expect(openChat).toHaveBeenCalledTimes(1); expect(fetcher.mock.calls).toHaveLength(before); expect(posts(fetcher)).toHaveLength(1);
});

test('unknown POST shares the ordinary collection lock across remount, retains it through 404 and recovers via collections only', async () => {
  let found = false;
  const { api, fetcher, changed, unmount } = await mount(path => {
    if (path.endsWith('/supplements')) return Promise.reject(new TypeError('synthetic lost receipt'));
    if (path.includes('/collections/by-key/')) return found ? response({ job: unchanged }) : response({ error: { code: 'not_found' } }, 404);
  });
  fill(); submit(); await screen.findByText(/提交未确认，未自动重发/);
  const key = api.collectionKeys.get('topic-a')!; unmount();
  render(<SourcePanel api={api} topicId="topic-a" onFactsChanged={changed} />); await act(async () => {});
  expect((screen.getByLabelText('采集恢复 key') as HTMLInputElement).value).toBe(key);
  expect(button('提交采集资料').disabled).toBe(true); expect(button('围绕问题补采').disabled).toBe(true);
  recover(); await screen.findByText(/404 也不能证明原提交未发生/); expect(api.collectionKeys.get('topic-a')).toBe(key);
  found = true; recover(); await screen.findByRole('heading', { name: '指定网址的文字版本未变化，已停止补采' });
  expect(api.collectionKeys.has('topic-a')).toBe(false); expect(changed).not.toHaveBeenCalled(); expect(posts(fetcher)).toHaveLength(1);
  const reads = fetcher.mock.calls.filter(([path]) => path === `/v1/topics/topic-a/collections/by-key/${key}`);
  expect(reads).toHaveLength(2); expect(reads.every(([, init]) => init.method === 'GET' && init.body === undefined)).toBe(true);
});

test.each(['true', 'false', 'unknown'] as const)('supplement cancel %s uses collection identity and remains query-only across views until its matching terminal', async outcome => {
  let terminal: CollectionJob = { ...unchanged, task_id: otherId };
  const { api, fetcher, changed, unmount } = await mount(path => {
    if (path.endsWith('/supplements')) return response({ job: queued });
    if (path.endsWith('/cancel')) return outcome === 'unknown' ? Promise.reject(new TypeError('lost reply')) : response({ cancelled: outcome === 'true' });
    if (path.includes('/collections/by-key/')) return response({ job: terminal });
  });
  fill(); submit(); await screen.findByRole('heading', { name: '采集排队中' }); const key = api.collectionKeys.get('topic-a')!;
  fireEvent.click(button('取消采集及未完成索引')); await act(async () => {});
  unmount(); render(<SourcePanel api={api} topicId="topic-a" onFactsChanged={changed} />); await act(async () => {});
  recover(); await screen.findByRole('alert'); expect(screen.getByRole('alert').textContent).toContain('响应格式不可用');
  expect(api.collectionKeys.get('topic-a')).toBe(key); expect(api.collectionTask('topic-a', key)).toEqual({ id: taskId, cancelRequested: true });
  terminal = queued; recover(); await screen.findByRole('heading', { name: '采集排队中' });
  expect(button('取消采集及未完成索引').disabled).toBe(true); fireEvent.click(button('取消采集及未完成索引')); expect(button('提交采集资料').disabled).toBe(true);
  terminal = { ...queued, phase: 'cancelled', state: 'cancelled', error_code: 'cancelled' };
  recover(); await screen.findByRole('heading', { name: '采集已取消' });
  expect(api.collectionKeys.has('topic-a')).toBe(false); expect(api.collectionTask('topic-a', key)?.cancelRequested).toBe(false); expect(changed).not.toHaveBeenCalled();
  expect(fetcher.mock.calls.filter(([path]) => path === `/v1/topics/topic-a/collections/${taskId}/cancel`)).toHaveLength(1); expect(posts(fetcher)).toHaveLength(2);
});

test('topic switches abort a pending supplement POST; its late terminal cannot unlock the original topic', async () => {
  const late = deferred<Response>(); let signal!: AbortSignal;
  const { api, changed, rerender } = await mount((path, init) => {
    if (path.endsWith('/supplements')) { signal = init.signal!; return late.promise; }
  });
  fill(); submit(); const key = api.collectionKeys.get('topic-a')!;
  rerender(<SourcePanel api={api} topicId="topic-b" initialKind="supplement" onFactsChanged={changed} />); await act(async () => {});
  expect(signal.aborted).toBe(true); await act(async () => late.resolve(response({ job: complete })));
  expect(changed).not.toHaveBeenCalled(); expect(screen.queryByRole('heading', { name: '索引已完成，可检索本次资料' })).toBe(null);
  expect(api.collectionKeys.get('topic-a')).toBe(key); expect(api.collectionKeys.has('topic-b')).toBe(false);
  rerender(<SourcePanel api={api} topicId="topic-a" initialKind="supplement" onFactsChanged={changed} />); await act(async () => {});
  expect(button('提交本轮问题补采').disabled).toBe(true); expect((screen.getByLabelText(fields.question) as HTMLTextAreaElement).value).toBe('');
});

test.each([topicA, topicB])('refusal explicitly prefills saved question in CURRENT $topic_id and preserves chat recovery without collection or charged retry', async topic => {
  const path = `/v1/topics/${topic.topic_id}/conversations/${conversation.conversation_id}`;
  const refusal = { ...answer, topic_id: topic.topic_id, question: '已保存的问题，与编辑草稿不同', result: { ...answer.result!, status: 'insufficient_evidence', citations: [], evidence_assessment: null } };
  const fetcher = chatFetch((url, init) => {
    if (url.endsWith('/collection-policy')) return response({ policy: policy() });
    if (url.endsWith('/conversations')) return response({ conversations: [{ ...conversation, topic_id: topic.topic_id }], next_after: null });
    if (url === `${path}/history`) return response({ conversation: { ...conversation, topic_id: topic.topic_id }, messages: [], next_after: null });
    if (url === `${path}/responses` && init.method === 'POST' || url.includes('/responses/by-key')) return response({ response: refusal });
  });
  render(<App />); connect(); await chooseTopic(topic.name);
  fireEvent.click(button('会话与聊天')); fireEvent.click(await screen.findByRole('button', { name: conversation.title }));
  await screen.findByText('还没有历史消息。'); ask(); await screen.findByRole('button', { name: '为此问题补采指定网址' });
  const key = (screen.getByLabelText('原响应恢复 key') as HTMLInputElement).value; change('你的问题', '未发送的新草稿');
  const before = fetcher.mock.calls.length; fireEvent.click(button('为此问题补采指定网址'));
  await screen.findByRole('heading', { name: '围绕问题补采指定网址' }); await act(async () => {});
  expect((screen.getByLabelText(fields.question) as HTMLTextAreaElement).value).toBe(refusal.question);
  expect((screen.getByLabelText(fields.gap) as HTMLSelectElement).value).toBe(''); expect((screen.getByLabelText(fields.urls) as HTMLTextAreaElement).value).toBe('');
  expect(button('提交本轮问题补采').disabled).toBe(true);
  const navigation = fetcher.mock.calls.slice(before); expect(navigation).toHaveLength(1);
  expect(navigation.every(([url, init]) => url === `/v1/topics/${topic.topic_id}/collection-policy` && init.method === 'GET')).toBe(true);
  fireEvent.click(button('会话与聊天')); fireEvent.click(await screen.findByRole('button', { name: conversation.title })); await screen.findByText('还没有历史消息。');
  expect((screen.getByLabelText('原响应恢复 key') as HTMLInputElement).value).toBe(key); expect(posts(fetcher)).toHaveLength(1);
});

test('workspace exposes supplementation independently of chat with the same pending key in materials', async () => {
  const fetcher = installFetch(path => {
    if (path.endsWith('/collection-policy')) return response({ policy: policy() });
    if (path.endsWith('/supplements')) return Promise.reject(new TypeError('lost receipt'));
  });
  render(<App />); connect(); await chooseTopic(); fireEvent.click(button('问题补采'));
  await screen.findByRole('heading', { name: '围绕问题补采指定网址' }); await act(async () => {});
  fill(); submit(); await screen.findByText(/提交未确认，未自动重发/);
  const key = (screen.getByLabelText('采集恢复 key') as HTMLInputElement).value;
  fireEvent.click(button('资料与检索')); await screen.findByRole('heading', { name: '采集资料' });
  expect((screen.getByLabelText('采集恢复 key') as HTMLInputElement).value).toBe(key); expect(button('提交采集资料').disabled).toBe(true);
  fireEvent.click(button('问题补采')); await screen.findByRole('heading', { name: '围绕问题补采指定网址' });
  expect((screen.getByLabelText('采集恢复 key') as HTMLInputElement).value).toBe(key); expect(button('提交本轮问题补采').disabled).toBe(true); expect(posts(fetcher)).toHaveLength(1);
});

test('answered results do not offer a refusal supplement shortcut', async () => {
  const fetcher = chatFetch((path, init) => {
    if (path.endsWith('/collection-policy')) return response({ policy: policy() });
    if (path === `${conversationPath}/responses` && init.method === 'POST') return response({ response: answer });
  });
  await openChat(); ask(); await screen.findByText(answer.result!.answer);
  expect(screen.queryByRole('button', { name: '为此问题补采指定网址' })).toBe(null); expect(posts(fetcher)).toHaveLength(1);
});
