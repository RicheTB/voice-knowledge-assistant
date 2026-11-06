import { act, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, test, vi } from 'vitest';
import { Api } from './api';
import { SourcePanel } from './SourcePanel';
import { deferred, installFetch, response } from './test-utils';
const policy = { mode: 'local_only', allowed_hosts: [], revision: 1, expires_at: null, network_authorized: false, max_sources: 5, max_requests: 20, run_seconds: 600, search_provider: 'not_configured' };
const item = { source_id: 'trial-hours', title: '开放时间', url: 'https://example.org/hours', excerpt: '模拟内容' };
const reply = (query = '营业时间', candidates: unknown[] = [item]) => ({ provider: 'trial_catalog_v1', query, candidates });
afterEach(() => document.querySelector('.vka-trial-banner')?.remove());
async function mount(handler?: (path: string, init: RequestInit) => Response | Promise<Response> | undefined, enabled = true) {
  if (enabled) { const banner = document.createElement('div'); banner.className = 'vka-trial-banner'; banner.dataset.vkaDiscovery = 'trial_catalog_v1'; document.body.append(banner); }
  const fetcher = installFetch((path, init) => handler?.(path, init) ?? (path.endsWith('/collection-policy') ? response({ policy }) : undefined));
  const api = new Api('token', vi.fn());
  const view = render(<SourcePanel api={api} topicId="private-topic" onFactsChanged={vi.fn()} />);
  await screen.findByText(/精确主机：/); fireEvent.click(screen.getByRole('button', { name: '指定 HTTPS 网址' }));
  return { fetcher, api, ...view };
}
function query(value = '营业时间') { fireEvent.change(screen.getByLabelText('模拟目录查询'), { target: { value } }); }
function preview() { fireEvent.click(screen.getByRole('button', { name: '预览模拟候选' })); }
test('模拟查询独立，选择只追加草稿且不自动采集', async () => {
  const { fetcher } = await mount(path => path === '/v1/trial/discovery-preview' ? response(reply()) : undefined);
  const draft = screen.getByLabelText(/指定网址（每行/) as HTMLTextAreaElement;
  fireEvent.change(draft, { target: { value: 'other https://docs.example.org/path' } });
  query('  营业时间  '); fireEvent.keyDown(screen.getByLabelText('模拟目录查询'), { key: 'Enter' });
  const add = await screen.findByRole('button', { name: '添加到网址草稿 · 开放时间' });
  expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST').map(([path, init]) => [path, JSON.parse(String(init.body))])).toEqual([['/v1/trial/discovery-preview', { query: '营业时间' }]]);
  fireEvent.click(add); expect(draft.value).toBe('other https://docs.example.org/path\ntrial-hours https://example.org/hours');
  expect((add as HTMLButtonElement).disabled).toBe(true); expect((screen.getByRole('button', { name: '提交采集资料' }) as HTMLButtonElement).disabled).toBe(true);
  expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(1);
  fireEvent.click(screen.getByRole('button', { name: '本地文件' })); expect(screen.queryByLabelText('模拟目录查询')).toBeNull();
});
test('正式界面不显示预览', async () => { await mount(undefined, false); expect(screen.queryByLabelText('模拟目录查询')).toBeNull(); });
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
