import { act, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, test, vi } from 'vitest';
import { readFileSync } from 'node:fs';
import { Api } from '../../../apps/client/src/api';
import { SourcePanel } from '../../../apps/client/src/SourcePanel';
import { TrialDiscovery, appendTrialTarget } from '../../../apps/client/src/TrialDiscovery';

const route = '/v1/trial/discovery-preview';
const contracts = JSON.parse(readFileSync('/Users/zyb/Desktop/mcp/voice-knowledge-assistant/evals/trial-discovery-v1/reviewer-independent/real-asgi-contract.json', 'utf8'));
const shell = readFileSync('/Users/zyb/Desktop/mcp/voice-knowledge-assistant/evals/trial-discovery-v1/reviewer-independent/temporary-shell.html', 'utf8');
const local = { mode: 'local_only', allowed_hosts: [], revision: 1, expires_at: null, network_authorized: false, max_sources: 5, max_requests: 20, run_seconds: 600, search_provider: 'not_configured' };
const active = (hosts = ['example.org'], ttl = 600_000) => ({ ...local, mode: 'progressive', allowed_hosts: hosts, expires_at: new Date(Date.now() + ttl).toISOString(), network_authorized: true });
const response = (value: unknown, status = 200) => new Response(JSON.stringify(value), { status, headers: { 'Content-Type': 'application/json' } });
function deferred<T>() { let resolve!: (v: T) => void; let reject!: (v: unknown) => void; const promise = new Promise<T>((a, b) => { resolve = a; reject = b; }); return { promise, resolve, reject }; }
const button = (name: string | RegExp) => screen.getByRole('button', { name }) as HTMLButtonElement;
const draft = () => screen.getByLabelText(/指定网址（每行/) as HTMLTextAreaElement;
const input = () => screen.getByLabelText('模拟目录查询') as HTMLInputElement;
const writeQuery = (q: string) => fireEvent.change(input(), { target: { value: q } });
const preview = () => fireEvent.click(button('预览模拟候选'));
const add = (title: string) => button(`添加到网址草稿 · ${title}`);
const posts = (fetcher: ReturnType<typeof vi.fn>) => fetcher.mock.calls.filter(([, init]) => init.method === 'POST');
afterEach(() => document.querySelectorAll('.vka-trial-banner').forEach(el => el.remove()));

async function mount(opts: { policy?: unknown; banner?: boolean; api?: Api; topic?: string; handler?: (path: string, init: RequestInit) => Response | Promise<Response> | undefined } = {}) {
  if (opts.banner !== false) {
    const fragment = new DOMParser().parseFromString(shell, 'text/html').querySelector('.vka-trial-banner')!;
    document.body.append(document.importNode(fragment, true));
  }
  const fetcher = vi.fn(async (path: string, init: RequestInit) => {
    const result = opts.handler?.(path, init);
    if (result !== undefined) return result;
    if (path.endsWith('/collection-policy') && init.method === 'GET') return response({ policy: opts.policy ?? local });
    if (path === route && init.method === 'POST') {
      const q = JSON.parse(String(init.body)).query;
      if (!(q in contracts)) throw new Error(`No actual ASGI receipt for ${q}`);
      return response(contracts[q]);
    }
    throw new Error(`Unexpected request ${init.method} ${path}`);
  });
  vi.stubGlobal('fetch', fetcher);
  const api = opts.api ?? new Api('synthetic-reviewer-token', vi.fn());
  const changed = vi.fn();
  const view = render(<SourcePanel api={api} topicId={opts.topic ?? 'private-topic'} onFactsChanged={changed} />);
  await act(async () => {});
  fireEvent.click(button('指定 HTTPS 网址'));
  return { ...view, fetcher, api, changed };
}

test.each(['开放', '费用', '借阅', '资料室', '不存在', '😀'.repeat(120), '\ufeff开放'])('actual ASGI response accepted for %s', async q => {
  const { fetcher, api, changed } = await mount();
  writeQuery(q); preview();
  await act(async () => {});
  const result = contracts[q];
  for (const item of result.candidates) expect(add(item.title)).toBeTruthy();
  if (!result.candidates.length) expect(screen.getByText('没有匹配的模拟候选。')).toBeTruthy();
  expect(posts(fetcher).map(([path, init]) => [path, JSON.parse(init.body)])).toEqual([[route, { query: q }]]);
  expect(draft().value).toBe(''); expect(api.collectionKeys.size).toBe(0); expect(changed).not.toHaveBeenCalled();
});

test('private supplement, URL draft and unsaved authorization never enter query; latest draft appends only', async () => {
  const { fetcher, api } = await mount();
  fireEvent.click(button('围绕问题补采'));
  fireEvent.change(screen.getByLabelText('待补充证据的问题'), { target: { value: '私密历史问题，禁止发送给发现端' } });
  fireEvent.click(button('指定 HTTPS 网址'));
  const keep = 'private-id https://private.example/path?secret=KEEP';
  fireEvent.change(draft(), { target: { value: keep } });
  writeQuery('　开放　'); preview(); await act(async () => {});
  fireEvent.change(draft(), { target: { value: keep + '\nfees-local https://example.org/fees' } });
  fireEvent.click(add('开放时间'));
  expect(draft().value).toBe(keep + '\nfees-local https://example.org/fees\ntrial-hours https://example.org/hours');
  expect(add('开放时间').disabled).toBe(true);
  expect(button('提交采集资料').disabled).toBe(true);
  expect(posts(fetcher).map(([p, i]) => [p, JSON.parse(i.body)])).toEqual([[route, { query: '开放' }]]);
  expect(api.collectionKeys.size).toBe(0);
  fireEvent.click(button('围绕问题补采'));
  expect((screen.getByLabelText('待补充证据的问题') as HTMLTextAreaElement).value).toContain('私密历史问题');
});

test.each([local, active(['sub.example.org']), active(['example.org'], -1000), { ...active(), network_authorized: false }])('discovery never grants missing/wrong/expired authorization %#', async policy => {
  const { fetcher } = await mount({ policy });
  writeQuery('费用'); preview(); await act(async () => {}); fireEvent.click(add('查阅与复印费用'));
  expect(draft().value).toBe('trial-fees https://example.org/fees');
  expect(button('提交采集资料').disabled).toBe(true);
  fireEvent.submit(button('提交采集资料').closest('form')!);
  expect(posts(fetcher).map(([p]) => p)).toEqual([route]);
});

test('active exact host still requires explicit submit; unknown result locks collection and preview', async () => {
  const { fetcher, api, changed } = await mount({ policy: active(), handler: (p, i) => p.endsWith('/collections') && i.method === 'POST' ? response({ error: { code: 'storage_outcome_unknown' } }, 503) : undefined });
  writeQuery('资料室'); preview(); await act(async () => {});
  fireEvent.click(add('开放时间')); fireEvent.click(add('查阅与复印费用')); fireEvent.click(add('借阅规则'));
  expect(posts(fetcher)).toHaveLength(1); expect(button('提交采集资料').disabled).toBe(false);
  fireEvent.click(button('提交采集资料')); await act(async () => {});
  const sent = posts(fetcher); expect(sent).toHaveLength(2);
  expect(sent[1][0]).toBe('/v1/topics/private-topic/collections');
  const body = JSON.parse(sent[1][1].body);
  expect(Object.keys(body).sort()).toEqual(['key', 'sources']);
  expect(body.sources).toEqual(contracts['资料室'].candidates.map(({ source_id, url }: any) => ({ source_id, url })));
  expect(api.collectionKeys.get('private-topic')).toBe(body.key);
  expect(input().disabled).toBe(true); expect(button('预览模拟候选').disabled).toBe(true);
  expect(button('提交采集资料').disabled).toBe(true); expect(changed).not.toHaveBeenCalled();
});

test('expires between selecting and submitting: handler checks fresh time', async () => {
  const { fetcher } = await mount({ policy: active() });
  writeQuery('开放'); preview(); await act(async () => {}); fireEvent.click(add('开放时间'));
  expect(button('提交采集资料').disabled).toBe(false);
  vi.spyOn(Date, 'now').mockReturnValue(Date.now() + 700_000);
  fireEvent.submit(button('提交采集资料').closest('form')!);
  expect(posts(fetcher)).toHaveLength(1);
});

test('Enter previews once, IME Enter does not preview, neither submits parent form', async () => {
  const { fetcher } = await mount({ policy: active() });
  fireEvent.change(draft(), { target: { value: 'keep https://example.org/fees' } }); writeQuery('开放');
  fireEvent.keyDown(input(), { key: 'Enter', isComposing: true }); expect(posts(fetcher)).toHaveLength(0);
  fireEvent.keyDown(input(), { key: 'Enter' }); fireEvent.keyDown(input(), { key: 'Enter' });
  await act(async () => {}); expect(posts(fetcher).map(([p]) => p)).toEqual([route]);
});

test.each(['', ' ', 'a'.repeat(121), '😀'.repeat(121), 'a\u0085b', 'a\u0001b', '\ud800'])('invalid Unicode query cannot send %#', async q => {
  const { fetcher } = await mount(); writeQuery(q); preview();
  expect(button('预览模拟候选').disabled).toBe(true); expect(posts(fetcher)).toHaveLength(0);
});

test.each(['edit', 'topic', 'mode', 'unmount', 'dispose'])('late JSON is fenced after %s', async reason => {
  const decoded = deferred<unknown>(); let signal!: AbortSignal;
  const { rerender, unmount, api } = await mount({ handler: (p, i) => {
    if (p !== route) return;
    signal = i.signal!;
    return { ok: true, status: 200, json: () => decoded.promise } as Response;
  } });
  writeQuery('开放'); preview(); await act(async () => {});
  if (reason === 'edit') writeQuery('费用');
  if (reason === 'topic') rerender(<SourcePanel api={api} topicId="other-topic" onFactsChanged={vi.fn()} />);
  if (reason === 'mode') fireEvent.click(button('围绕问题补采'));
  if (reason === 'unmount') unmount();
  if (reason === 'dispose') api.dispose();
  expect(signal.aborted).toBe(true);
  await act(async () => decoded.resolve(contracts['开放']));
  expect(screen.queryByRole('button', { name: '添加到网址草稿 · 开放时间' })).toBeNull();
});

test('old reply settles after a new reply: latest loading/results stay correct', async () => {
  const old = deferred<Response>(); let first = true;
  const { fetcher } = await mount({ handler: (p) => { if (p === route && first) { first = false; return old.promise; } } });
  writeQuery('开放'); preview(); writeQuery('费用'); preview(); await act(async () => {});
  expect(add('查阅与复印费用')).toBeTruthy();
  await act(async () => old.resolve(response(contracts['开放'])));
  expect(add('查阅与复印费用')).toBeTruthy(); expect(screen.queryByText('开放时间')).toBeNull();
  expect(button('预览模拟候选').disabled).toBe(false); expect(posts(fetcher)).toHaveLength(2);
});

test('disabled prop cancels JSON and clears previous result; re-enable cannot resurrect', async () => {
  const decoded = deferred<unknown>(); let signal!: AbortSignal;
  vi.stubGlobal('fetch', vi.fn(async (_p, init) => { signal = init.signal; return { ok: true, status: 200, json: () => decoded.promise }; }));
  const api = new Api('synthetic', vi.fn()); const onAdd = vi.fn();
  const { rerender } = render(<TrialDiscovery api={api} urls="" onAdd={onAdd} disabled={false} />);
  writeQuery('开放'); preview(); await act(async () => {});
  rerender(<TrialDiscovery api={api} urls="" onAdd={onAdd} disabled />); expect(signal.aborted).toBe(true);
  await act(async () => decoded.resolve(contracts['开放']));
  rerender(<TrialDiscovery api={api} urls="" onAdd={onAdd} disabled={false} />);
  expect(screen.queryByText('开放时间')).toBeNull(); expect(onAdd).not.toHaveBeenCalled();
});

test('formal shell has no discovery entry and makes no discovery call', async () => {
  const { fetcher } = await mount({ banner: false });
  expect(screen.queryByLabelText('模拟目录查询')).toBeNull();
  expect(posts(fetcher)).toHaveLength(0);
});

test('literal candidate markup remains text and has no live link or script', async () => {
  const value = structuredClone(contracts['开放']); value.candidates[0].title = '<script>reviewer()</script>'; value.candidates[0].excerpt = '<img src=x onerror=reviewer()>';
  await mount({ handler: p => p === route ? response(value) : undefined }); writeQuery('开放'); preview(); await act(async () => {});
  expect(screen.getByText(value.candidates[0].excerpt)).toBeTruthy();
  expect(document.querySelector('.trial-discovery script, .trial-discovery img, .trial-discovery a')).toBeNull();
});

const mutations: [string, (v: any) => void][] = [
  ['provider', v => { v.provider = 'external'; }], ['query', v => { v.query = 'private-other'; }],
  ['extra', v => { v.sources = []; }], ['duplicate', v => { v.candidates.push(v.candidates[0]); }],
  ['title bound', v => { v.candidates[0].title = 'a'.repeat(129); }],
  ['excerpt bound', v => { v.candidates[0].excerpt = 'a'.repeat(2049); }],
  ['title control', v => { v.candidates[0].title += '\u0001'; }],
  ['url query', v => { v.candidates[0].url += '?x=1'; }],
  ['url host', v => { v.candidates[0].url = 'https://example.org.evil.invalid/hours'; }],
  ['url terminal LF', v => { v.candidates[0].url += '\n'; }],
  ['url terminal CR', v => { v.candidates[0].url += '\r'; }],
  ['url terminal separator', v => { v.candidates[0].url += '\u2028'; }],
];
test.each(mutations)('reject corrupted actual receipt: %s', async (_name, mutate) => {
  const value = structuredClone(contracts['开放']); mutate(value);
  const { fetcher } = await mount({ handler: p => p === route ? response(value) : undefined });
  fireEvent.change(draft(), { target: { value: 'keep https://example.org/fees' } }); writeQuery('开放'); preview(); await act(async () => {});
  expect(screen.queryByRole('button', { name: /添加到网址草稿/ })).toBeNull();
  expect(screen.getByText(/预览回执格式无效/)).toBeTruthy();
  expect(draft().value).toBe('keep https://example.org/fees'); expect(posts(fetcher)).toHaveLength(1);
});

test('append guard preserves byte spelling, rejects collisions/full/bad drafts and enforces 11000', () => {
  const item = contracts['开放'].candidates[0];
  expect(appendTrialTarget(' keep  https://example.org/fees  \n', item)).toBe(' keep  https://example.org/fees  \ntrial-hours https://example.org/hours');
  for (const current of ['broken', 'trial-hours https://example.org/fees', 'other https://example.org/hours',
    'a https://example.org/fees\nb https://EXAMPLE.org/fees',
    Array.from({ length: 5 }, (_, i) => `id${i} https://example.org/${i}`).join('\n')]) expect(appendTrialTarget(current, item)).toBeNull();
  const line = `\n${item.source_id} ${item.url}`;
  const base = 'keep https://example.org/fees';
  const exact = base + ' '.repeat(11000 - line.length - base.length);
  expect(appendTrialTarget(exact, item)?.length).toBe(11000);
  expect(appendTrialTarget(exact + ' ', item)).toBeNull();
});
