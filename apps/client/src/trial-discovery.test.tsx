import { act, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, test, vi } from 'vitest';
import { Api } from './api';
import { SourcePanel } from './SourcePanel';
import { deferred, installFetch, response } from './test-utils';
import { appendTrialSupplementUrl } from './TrialDiscovery';
const policy = { mode: 'local_only', allowed_hosts: [], revision: 1, expires_at: null, network_authorized: false, max_sources: 5, max_requests: 20, run_seconds: 600, search_provider: 'not_configured' };
const item = { source_id: 'trial-hours', title: '开放时间', url: 'https://example.org/hours', excerpt: '模拟内容' };
const reply = (query = '营业时间', candidates: unknown[] = [item]) => ({ provider: 'trial_catalog_v1', query, candidates });
afterEach(() => document.querySelector('.vka-trial-banner')?.remove());
async function mount(handler?: (path: string, init: RequestInit) => Response | Promise<Response> | undefined, enabled = true, initialKind: 'urls' | 'supplement' = 'urls') {
  if (enabled) { const banner = document.createElement('div'); banner.className = 'vka-trial-banner'; banner.dataset.vkaDiscovery = 'trial_catalog_v1'; document.body.append(banner); }
  const fetcher = installFetch((path, init) => handler?.(path, init) ?? (path.endsWith('/collection-policy') ? response({ policy }) : undefined));
  const api = new Api('token', vi.fn());
  const view = render(<SourcePanel api={api} topicId="private-topic" initialKind={initialKind}
    initialQuestion={initialKind === 'supplement' ? '这项规则周日开放吗？' : undefined}
    initialGapKind={initialKind === 'supplement' ? 'missing_evidence' : undefined} onFactsChanged={vi.fn()} />);
  await screen.findByText(/精确主机：/);
  if (initialKind === 'urls') fireEvent.click(screen.getByRole('button', { name: '指定 HTTPS 网址' }));
  return { fetcher, api, ...view };
}
function query(value = '营业时间') { fireEvent.change(screen.getByLabelText('模拟目录查询'), { target: { value } }); }
function preview() { fireEvent.click(screen.getByRole('button', { name: '预览模拟候选' })); }
test('模拟查询独立，选择只追加草稿且不自动采集', async () => {
  const { fetcher } = await mount(path => path === '/v1/trial/discovery-preview' ? response(reply()) : undefined);
  const draft = screen.getByLabelText(/指定网址（每行/) as HTMLTextAreaElement;
  fireEvent.change(draft, { target: { value: 'other https://docs.example.org/path\n\n' } });
  query('  营业时间  '); fireEvent.keyDown(screen.getByLabelText('模拟目录查询'), { key: 'Enter' });
  const add = await screen.findByRole('button', { name: '添加到网址草稿 · 开放时间' });
  expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST').map(([path, init]) => [path, JSON.parse(String(init.body))])).toEqual([['/v1/trial/discovery-preview', { query: '营业时间' }]]);
  fireEvent.click(add); expect(draft.value).toBe('other https://docs.example.org/path\ntrial-hours https://example.org/hours');
  expect((add as HTMLButtonElement).disabled).toBe(true); expect((screen.getByRole('button', { name: '提交采集资料' }) as HTMLButtonElement).disabled).toBe(true);
  expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(1);
  fireEvent.click(screen.getByRole('button', { name: '本地文件' })); expect(screen.queryByLabelText('模拟目录查询')).toBeNull();
});
test('候选状态使用与追加一致的规范化网址判断', async () => {
  await mount(path => path === '/v1/trial/discovery-preview' ? response(reply()) : undefined);
  const draft = screen.getByLabelText(/指定网址（每行/) as HTMLTextAreaElement;
  fireEvent.change(draft, { target: { value: 'trial-hours https://EXAMPLE.ORG/hours' } });
  query(); preview();
  const existing = await screen.findByRole('button', { name: '已在草稿中 · 开放时间' });
  expect((existing as HTMLButtonElement).disabled).toBe(true);
  expect(screen.queryByRole('button', { name: '无法加入草稿（重复、格式无效或已达上限） · 开放时间' })).toBeNull();
});
test('正式界面不显示预览', async () => { await mount(undefined, false); expect(screen.queryByLabelText('模拟目录查询')).toBeNull(); });
test('问题补采将当前问题带入模拟目录，但仍需用户点击预览', async () => {
  const question = '这项规则周日开放吗？';
  const { fetcher } = await mount(path => path === '/v1/trial/discovery-preview' ? response(reply(question, [item])) : undefined, true, 'supplement');
  const input = screen.getByLabelText('模拟目录查询') as HTMLInputElement;
  expect(input.value).toBe(question);
  expect(fetcher.mock.calls.filter(([path]) => path === '/v1/trial/discovery-preview')).toHaveLength(0);
  preview();
  expect(await screen.findByRole('button', { name: '添加到补采草稿 · 开放时间' })).toBeTruthy();
  const requests = fetcher.mock.calls.filter(([path]) => path === '/v1/trial/discovery-preview');
  expect(requests).toHaveLength(1);
  expect(JSON.parse(String(requests[0][1].body))).toEqual({ query: question });
  expect(fetcher.mock.calls.filter(([path]) => String(path).endsWith('/supplements'))).toHaveLength(0);
});
test('未手动改过的目录查询跟随补采问题；手动修改后保留用户查询', async () => {
  const { fetcher } = await mount(undefined, true, 'supplement');
  const question = screen.getByLabelText('待补充证据的问题') as HTMLTextAreaElement;
  const input = screen.getByLabelText('模拟目录查询') as HTMLInputElement;
  fireEvent.change(question, { target: { value: '最新的费用规则是什么？' } });
  expect(input.value).toBe('最新的费用规则是什么？');
  fireEvent.change(input, { target: { value: '借阅期限' } });
  fireEvent.change(question, { target: { value: '开放时间有没有变化？' } });
  expect(input.value).toBe('借阅期限');
  expect(fetcher.mock.calls.filter(([path]) => path === '/v1/trial/discovery-preview')).toHaveLength(0);
});
test('补采问题变化清除旧候选和预览错误且不自动重查', async () => {
  let previews = 0;
  const { fetcher } = await mount(path => {
    if (path !== '/v1/trial/discovery-preview') return undefined;
    return ++previews === 1 ? response(reply('这项规则周日开放吗？', [item])) : response({}, 503);
  }, true, 'supplement');
  const question = screen.getByLabelText('待补充证据的问题');
  preview();
  expect(await screen.findByRole('button', { name: '添加到补采草稿 · 开放时间' })).toBeTruthy();
  fireEvent.change(question, { target: { value: '这项规则最近有变化吗？' } });
  expect(screen.queryByRole('button', { name: '添加到补采草稿 · 开放时间' })).toBeNull();
  expect(screen.queryByText('开放时间')).toBeNull();
  expect(previews).toBe(1);
  preview();
  expect(await screen.findByText(/请手动重试预览/)).toBeTruthy();
  fireEvent.change(question, { target: { value: '周日究竟开放到几点？' } });
  expect(screen.queryByText(/请手动重试预览/)).toBeNull();
  expect(previews).toBe(2);
  expect(fetcher.mock.calls.filter(([path]) => String(path).endsWith('/supplements'))).toHaveLength(0);
});
test('补采问题变化取消在途预览并隔离迟到回执', async () => {
  const late = deferred<Response>();
  const originalQuestion = '这项规则周日开放吗？';
  let signal!: AbortSignal;
  const { fetcher } = await mount((path, init) => {
    if (path !== '/v1/trial/discovery-preview') return undefined;
    signal = init.signal!;
    return late.promise;
  }, true, 'supplement');
  preview();
  expect((screen.getByRole('button', { name: '正在预览…' }) as HTMLButtonElement).disabled).toBe(true);
  fireEvent.change(screen.getByLabelText('待补充证据的问题'), { target: { value: '这项规则最近有变化吗？' } });
  expect(signal.aborted).toBe(true);
  expect((screen.getByLabelText('模拟目录查询') as HTMLInputElement).value).toBe('这项规则最近有变化吗？');
  expect(await screen.findByRole('button', { name: '预览模拟候选' })).toBeTruthy();
  await act(async () => late.resolve(response(reply(originalQuestion, [item]))));
  expect(screen.queryByText('开放时间')).toBeNull();
  expect(fetcher.mock.calls.filter(([path]) => path === '/v1/trial/discovery-preview')).toHaveLength(1);
  expect(fetcher.mock.calls.filter(([path]) => String(path).endsWith('/supplements'))).toHaveLength(0);
});
test('问题补采从模拟目录追加纯网址并保留问题与缺口；选择不提交', async () => {
  const { fetcher } = await mount(path => path === '/v1/trial/discovery-preview' ? response(reply('开放', [item])) : undefined, true, 'supplement');
  const draft = screen.getByLabelText('补采网址（每行一个 HTTPS URL，1–5 个）') as HTMLTextAreaElement;
  fireEvent.change(draft, { target: { value: 'https://example.org/rules\n\n' } });
  query('开放'); preview();
  fireEvent.click(await screen.findByRole('button', { name: '添加到补采草稿 · 开放时间' }));
  expect(draft.value).toBe('https://example.org/rules\n' + item.url);
  expect((screen.getByLabelText('待补充证据的问题') as HTMLTextAreaElement).value).toBe('这项规则周日开放吗？');
  expect((screen.getByLabelText('你认为的资料缺口') as HTMLSelectElement).value).toBe('missing_evidence');
  expect(screen.getByText(/请检查候选状态，再由你显式提交/)).toBeTruthy();
  expect(screen.queryByText(/重新确认授权/)).toBeNull();
  fireEvent.change(screen.getByLabelText('本轮网页请求上限（1–20，至少为网址数）'), { target: { value: '2' } });
  fireEvent.change(screen.getByLabelText('本轮总耗时上限（30–600 秒）'), { target: { value: '30' } });
  expect((screen.getByRole('button', { name: '提交本轮问题补采' }) as HTMLButtonElement).disabled).toBe(true);
  expect(fetcher.mock.calls.filter(([path]) => String(path).endsWith('/supplements'))).toHaveLength(0);
});
test('多候选部分成功时逐条显示草稿状态和容量限制', async () => {
  const fees = { source_id: 'trial-fees', title: '费用说明', url: 'https://example.org/fees', excerpt: '模拟费用' };
  const { fetcher } = await mount(path => path === '/v1/trial/discovery-preview' ? response(reply('开放', [item, fees])) : undefined);
  const draft = screen.getByLabelText(/指定网址（每行/) as HTMLTextAreaElement;
  const fullExceptOne = Array.from({ length: 4 }, (_, index) => `source-${index} https://example.org/page-${index}`).join('\n');
  fireEvent.change(draft, { target: { value: fullExceptOne } });
  query('开放'); preview();
  fireEvent.click(await screen.findByRole('button', { name: '添加到网址草稿 · 开放时间' }));
  expect(draft.value.split('\n')).toHaveLength(5);
  expect(screen.getByRole('button', { name: '已在草稿中 · 开放时间' }).getAttribute('disabled')).not.toBeNull();
  expect(screen.getByRole('button', { name: '无法加入草稿（重复、格式无效或已达上限） · 费用说明' }).getAttribute('disabled')).not.toBeNull();
  expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(1);
});
test('问题补采拒绝重复候选和超出五网址的草稿且保留原文', async () => {
  await mount(path => path === '/v1/trial/discovery-preview' ? response(reply('开放', [item])) : undefined, true, 'supplement');
  query('开放'); preview();
  const add = await screen.findByRole('button', { name: '添加到补采草稿 · 开放时间' }) as HTMLButtonElement;
  const draft = screen.getByLabelText('补采网址（每行一个 HTTPS URL，1–5 个）') as HTMLTextAreaElement;
  fireEvent.change(draft, { target: { value: item.url } });
  expect(add.disabled).toBe(true); fireEvent.click(add); expect(draft.value).toBe(item.url);
  const full = Array.from({ length: 5 }, (_, index) => 'https://example.org/page-' + index).join('\n');
  fireEvent.change(draft, { target: { value: full } });
  expect(add.disabled).toBe(true); fireEvent.click(add); expect(draft.value).toBe(full);
  expect(appendTrialSupplementUrl(full, item.url)).toBeNull();
});
test('问题补采候选只在模拟目录出现，授权有效后仍须显式提交一次', async () => {
  const authorized = { ...policy, mode: 'progressive', allowed_hosts: ['example.org'], network_authorized: true,
    expires_at: new Date(Date.now() + 600000).toISOString() };
  const supplement = { question: '这项规则周日开放吗？', gap_kind: 'missing_evidence', request_limit: 1, run_seconds: 30 };
  const job = { task_id: '11111111-1111-4111-8111-111111111111', state: 'queued', phase: 'queued',
    request_count: 0, error_code: null, source_ids: ['web-' + '0'.repeat(64)], index: null, supplement };
  const { fetcher } = await mount(path => {
    if (path.endsWith('/collection-policy')) return response({ policy: authorized });
    if (path === '/v1/trial/discovery-preview') return response(reply('开放', [item]));
    if (path.endsWith('/supplements')) return response({ job }, 202);
    return undefined;
  }, true, 'supplement');
  query('开放'); preview();
  const add = await screen.findByRole('button', { name: '添加到补采草稿 · 开放时间' });
  fireEvent.click(add);
  expect(fetcher.mock.calls.some(([path]) => String(path).endsWith('/supplements'))).toBe(false);
  fireEvent.change(screen.getByLabelText('本轮网页请求上限（1–20，至少为网址数）'), { target: { value: '1' } });
  fireEvent.change(screen.getByLabelText('本轮总耗时上限（30–600 秒）'), { target: { value: '30' } });
  fireEvent.click(screen.getByRole('button', { name: '提交本轮问题补采' }));
  await screen.findByText(/补采任务已受理/);
  const submits = fetcher.mock.calls.filter(([path]) => path === '/v1/topics/private-topic/supplements');
  expect(submits).toHaveLength(1);
  expect(JSON.parse(String(submits[0][1].body))).toMatchObject({
    question: supplement.question, gap_kind: supplement.gap_kind, request_limit: 1, run_seconds: 30, urls: [item.url],
  });
});
test('正式界面的问题补采不显示模拟候选', async () => { await mount(undefined, false, 'supplement'); expect(screen.queryByLabelText('模拟目录查询')).toBeNull(); });
test.each([
  { ...reply(), query: '旧查询' }, { ...reply(), provider: 'other' }, { ...reply(), extra: true },
  reply('营业时间', [{ ...item, url: 'https://example.org/hours?x=1' }]), reply('营业时间', [{ ...item, source_id: 'trial-fees' }]),
  reply('营业时间', [item, item]), reply('营业时间', [item, item, item, item]),
])('拒绝异常回执 %# 并保留草稿', async invalid => {
  await mount(path => path === '/v1/trial/discovery-preview' ? response(invalid) : undefined);
  const draft = screen.getByLabelText(/指定网址（每行/) as HTMLTextAreaElement;
  fireEvent.change(draft, { target: { value: 'keep https://example.org/fees' } }); query(); preview();
  await screen.findByText(/预览回执格式无效/); expect(draft.value).toBe('keep https://example.org/fees');
  expect(screen.queryByRole('button', { name: /添加到网址草稿/ })).toBeNull();
});
test('错误、重复、满额草稿不能追加；输入校验阻止请求', async () => {
  const { fetcher } = await mount(path => path === '/v1/trial/discovery-preview' ? response(reply()) : undefined);
  for (const value of [' ', 'a'.repeat(121), 'a\u0001b']) { query(value); expect((screen.getByRole('button', { name: '预览模拟候选' }) as HTMLButtonElement).disabled).toBe(true); }
  expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(0);
  query(); preview(); const add = await screen.findByRole('button', { name: /添加到网址草稿/ });
  const draft = screen.getByLabelText(/指定网址（每行/) as HTMLTextAreaElement;
  for (const value of ['invalid', 'other https://example.org/hours', Array.from({ length: 5 }, (_, i) => `id${i} https://example.org/${i}`).join('\n')]) {
    fireEvent.change(draft, { target: { value } }); expect((add as HTMLButtonElement).disabled).toBe(true); fireEvent.click(add); expect(draft.value).toBe(value);
  }
});
test('新查询和主题切换取消迟到回执', async () => {
  const first = deferred<Response>(); const second = deferred<Response>(); let count = 0; const signals: AbortSignal[] = [];
  const { rerender, api } = await mount((path, init) => { if (path === '/v1/trial/discovery-preview') { signals.push(init.signal!); return ++count === 1 ? first.promise : second.promise; } });
  query(); preview(); query('新查询'); expect(signals[0].aborted).toBe(true); preview();
  await act(async () => first.resolve(response(reply()))); expect(screen.queryByText('开放时间')).toBeNull();
  rerender(<SourcePanel api={api} topicId="other-topic" onFactsChanged={vi.fn()} />); expect(signals[1].aborted).toBe(true);
  await act(async () => second.resolve(response(reply('新查询')))); expect(screen.queryByText('开放时间')).toBeNull();
});
test('模式切换取消预览，待确认采集锁禁止预览和添加', async () => {
  const late = deferred<Response>(); let signal!: AbortSignal;
  const { api, rerender } = await mount((path, init) => { if (path === '/v1/trial/discovery-preview') { signal = init.signal!; return late.promise; } });
  query(); preview(); fireEvent.click(screen.getByRole('button', { name: '本地文件' }));
  expect(signal.aborted).toBe(true); await act(async () => late.resolve(response(reply())));
  fireEvent.click(screen.getByRole('button', { name: '指定 HTTPS 网址' })); expect(screen.queryByText('开放时间')).toBeNull();
  api.collectionKeys.set('locked-topic', 'source-pending');
  rerender(<SourcePanel api={api} topicId="locked-topic" onFactsChanged={vi.fn()} />);
  expect((screen.getByRole('button', { name: '指定 HTTPS 网址' }) as HTMLButtonElement).disabled).toBe(true);
  expect(screen.queryByLabelText('模拟目录查询')).toBeNull();
});
test('服务错误显示回执并保留草稿', async () => {
  await mount(path => path === '/v1/trial/discovery-preview' ? response({ error: { code: 'operation_failed' } }, 503) : undefined);
  const draft = screen.getByLabelText(/指定网址（每行/) as HTMLTextAreaElement;
  fireEvent.change(draft, { target: { value: 'keep https://example.org/fees' } }); query(); preview();
  await screen.findByText(/请手动重试预览/); expect(draft.value).toBe('keep https://example.org/fees');
});

test('已授权主机的候选在用户提交后才进入当前主题的采集队列', async () => {
  const authorized = { ...policy, mode: 'progressive', network_authorized: true,
    allowed_hosts: ['example.org'], expires_at: new Date(Date.now() + 600000).toISOString() };
  const job = { task_id: '11111111-1111-4111-8111-111111111111', state: 'queued', phase: 'queued',
    request_count: 0, error_code: null, source_ids: ['trial-hours'], index: null };
  const { fetcher } = await mount(path => {
    if (path.endsWith('/collection-policy')) return response({ policy: authorized });
    if (path === '/v1/trial/discovery-preview') return response(reply());
    if (path.endsWith('/collections')) return response({ job }, 202);
  });
  query();
  preview();
  fireEvent.click(await screen.findByRole('button', { name: '添加到网址草稿 · 开放时间' }));
  expect(fetcher.mock.calls.some(([path]) => String(path).endsWith('/collections'))).toBe(false);
  fireEvent.click(screen.getByRole('button', { name: '提交采集资料' }));
  await screen.findByText(/任务已受理/);
  const submits = fetcher.mock.calls.filter(([path]) => path === '/v1/topics/private-topic/collections');
  expect(submits).toHaveLength(1);
  expect(JSON.parse(String(submits[0][1].body))).toEqual({
    key: expect.any(String), sources: [{ source_id: 'trial-hours', url: 'https://example.org/hours' }],
  });
});
