import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { useLayoutEffect, useState } from 'react';
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import { Api, ApiError } from './api';
import { App } from './App';
import { SourcePanel } from './SourcePanel';
import { cancelledResponse, canonicalHost, envelope, isCollectionJob, isImportJob, isPolicy, isProvenance, parseTargets, specifiedUrl, uploadLimit } from './source-contracts';
import type { CollectionJob, CollectionPolicy, Provenance } from './source-contracts';
import { chooseTopic, connect, deferred, digest, installFetch, job as importJob, response } from './test-utils';

const taskId = '11111111-1111-1111-1111-111111111111';
const otherId = '22222222-2222-2222-2222-222222222222';
const local: CollectionPolicy = { mode: 'local_only', allowed_hosts: [], revision: 1, expires_at: null, network_authorized: false, max_sources: 5, max_requests: 20, run_seconds: 600, search_provider: 'not_configured' };
const progressive = (): CollectionPolicy => ({ ...local, mode: 'progressive', revision: 2, allowed_hosts: ['docs.example.org', 'cdn.example.org'], expires_at: new Date(Date.now() + 600_000).toISOString(), network_authorized: true });
const queued: CollectionJob = { task_id: taskId, state: 'queued', phase: 'queued', request_count: 0, error_code: null, source_ids: ['source-one'], index: null };
const indexing: CollectionJob = { ...queued, state: 'succeeded', phase: 'index_queued', index: { ...importJob } };
const complete: CollectionJob = { ...indexing, phase: 'complete', index: { ...importJob, state: 'succeeded', result_generation_id: otherId, result_index_revision: 1, result_current: true } };
const completedOverviewJob: CollectionJob = { ...complete, source_ids: ['overview-01'], index: { ...complete.index!, inputs: complete.index!.inputs.map(input => ({ ...input, source_id: 'overview-01' })) } };
const provenance: Provenance = { raw_sha256: digest, raw_size: 12, media_type: 'text/html', original_uri: 'https://docs.example.org/page', resolved_uri: 'https://cdn.example.org/page', fetched_at: '2026-11-05T00:00:00Z', title: '<img src=x onerror="alert(1)"><script>unsafe()</script>', page_count: null, parser_version: 'fixture-v1', version_sha256: digest };
const button = (name: string) => screen.getByRole('button', { name }) as HTMLButtonElement;
const binaryBytes = new Uint8Array([0, 255, 37, 80, 68, 70, 13, 10]);
function RestorePageInLayout({ api }: { api: Api }) {
  const [complete, setComplete] = useState(false);
  useLayoutEffect(() => {
    if (!complete) return;
    Object.defineProperty(document, 'hidden', { configurable: true, value: false });
    document.dispatchEvent(new Event('visibilitychange'));
  }, [complete]);
  return <SourcePanel api={api} topicId="topic-a" onFactsChanged={() => setComplete(true)} />;
}
const fixtureBytes = new WeakMap<Blob, ArrayBuffer>();
const nativeRead = FileReader.prototype.readAsArrayBuffer;
// Keep the existing polling fake-clock tests independent of jsdom's filesystem task queue.
// The readiness suite separately exercises real jsdom reads and delayed/failing readers.
beforeEach(() => {
  vi.spyOn(FileReader.prototype, 'readAsArrayBuffer').mockImplementation(function (this: FileReader, blob: Blob) {
    const bytes = fixtureBytes.get(blob);
    if (!bytes) throw new Error('Unexpected file fixture');
    Object.defineProperty(this, 'result', { configurable: true, value: bytes.slice(0) });
    this.onload?.call(this, new ProgressEvent('load') as ProgressEvent<FileReader>);
  });
});
afterEach(() => { document.querySelectorAll('.vka-trial-banner[data-vka-discovery="trial_catalog_v1"]').forEach(node => node.remove()); });
function readBytes(blob: Blob): Promise<ArrayBuffer> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result as ArrayBuffer);
    reader.onerror = reject;
    nativeRead.call(reader, blob);
  });
}
function uploadFile(name = 'private-filename.pdf', size?: number) {
  const file = new File([binaryBytes], name, { type: 'application/octet-stream' });
  fixtureBytes.set(file, binaryBytes.buffer);
  if (size !== undefined) Object.defineProperty(file, 'size', { value: size });
  fireEvent.change(screen.getByLabelText('选择采集文件'), { target: { files: [file] } });
  fireEvent.change(screen.getByLabelText('文件来源 ID'), { target: { value: 'source-one' } });
  return file;
}
async function mount(extra?: (path: string, init: RequestInit) => Response | Promise<Response> | undefined, policy = local) {
  const fetcher = installFetch((path, init) => extra?.(path, init) ?? (path.endsWith('/collection-policy') ? response({ policy }) : undefined));
  const api = new Api('synthetic-source-token', vi.fn()); const changed = vi.fn();
  const view = render(<SourcePanel api={api} topicId="topic-a" onFactsChanged={changed} />);
  await act(async () => {});
  expect(screen.getByText(/精确主机：/)).toBeTruthy();
  return { fetcher, api, changed, ...view };
}
function recover(key: string) {
  fireEvent.click(screen.getByText('按恢复 key 查询采集'));
  fireEvent.change(screen.getByLabelText('采集恢复 key'), { target: { value: key } });
  fireEvent.click(button('仅查询原采集任务'));
}
function policyPageVisibility(hidden: boolean) {
  Object.defineProperty(document, 'hidden', { configurable: true, value: hidden });
  act(() => document.dispatchEvent(new Event('visibilitychange')));
}

test('default is local only; policy route 404 stays unconfigured and performs no automatic writes', async () => {
  const fetcher = installFetch(path => path.endsWith('/collection-policy') ? response({ error: { code: 'not_found' } }, 404) : undefined);
  render(<SourcePanel api={new Api('synthetic', vi.fn())} topicId="topic-a" onFactsChanged={vi.fn()} />);
  await screen.findByText(/采集路由未启用，当前未配置/);
  fireEvent.click(screen.getByText('网页采集授权（默认仅本地）'));
  expect((screen.getByLabelText('采集模式') as HTMLSelectElement).value).toBe('local_only');
  expect(screen.queryByRole('checkbox')).toBe(null);
  uploadFile(); expect(button('提交采集资料').disabled).toBe(true);
  expect(fetcher.mock.calls.every(([, init]) => init.method === 'GET')).toBe(true);
  expect(document.body.textContent).toContain('无 OCR'); expect(document.body.textContent).toContain('64 KiB / 64 块');
  expect(document.body.textContent).not.toMatch(/bytea|IPC|base64/);
});

test('policy read failure stays outside the collapsed settings panel', async () => {
  const deferredPolicy = deferred<Response>();
  const fetcher = installFetch(path => path.endsWith('/collection-policy') ? deferredPolicy.promise : undefined);
  render(<SourcePanel api={new Api('synthetic', vi.fn())} topicId="topic-a" onFactsChanged={vi.fn()} />);
  const loading = await screen.findByText(/正在核对当前主题的已保存采集授权/);
  expect(loading.closest('details')).toBeNull();
  await act(async () => deferredPolicy.resolve(response({ error: { code: 'storage_unavailable' } }, 503)));
  const error = await screen.findByText(/存储或本机检索暂不可用/);
  expect(error.closest('details')).toBeNull();
  expect(fetcher.mock.calls.every(([, init]) => init.method !== 'POST')).toBe(true);
});

test.each([['f.txt', 'text/plain'], ['f.md', 'text/markdown'], ['f.html', 'text/html'], ['f.pdf', 'application/pdf']])('file %s reaches fetch as a prepared Blob with exact bytes and media %s', async (name, media) => {
  const { fetcher, changed } = await mount((path, init) => path.includes('/source-uploads/') && init.method === 'POST' ? response({ job: queued }, 202) : undefined);
  const file = uploadFile(name); fireEvent.click(button('提交采集资料'));
  await screen.findByRole('heading', { name: '采集排队中' });
  const posts = fetcher.mock.calls.filter(([, init]) => init.method === 'POST');
  expect(posts).toHaveLength(1);
  const [path, init] = posts[0];
  expect(path).toMatch(/^\/v1\/topics\/topic-a\/source-uploads\/source-one\/source-[\da-f-]{36}$/);
  expect(path).not.toContain('?'); expect(path).not.toContain(name);
  expect(init.body).toBeInstanceOf(Blob); expect(init.body).not.toBe(file);
  expect(init.body).not.toBeInstanceOf(File); expect((init.body as Blob).type).toBe(media);
  expect(new Uint8Array(await readBytes(init.body as Blob))).toEqual(binaryBytes);
  expect(init.headers).toEqual({ Authorization: 'Bearer synthetic-source-token', 'Content-Type': media });
  expect(init).toMatchObject({ credentials: 'omit', cache: 'no-store', redirect: 'error' });
  expect(button('提交采集资料').disabled).toBe(true); expect(changed).not.toHaveBeenCalled();
});

test('empty, unsupported and over-20MiB files cannot be submitted; exactly 20MiB is accepted locally', async () => {
  const { fetcher } = await mount();
  for (const [name, size] of [['empty.pdf', 0], ['large.pdf', uploadLimit + 1], ['wrong.docx', 12]] as const) {
    uploadFile(name, size); expect(button('提交采集资料').disabled).toBe(true);
  }
  uploadFile('limit.pdf', uploadLimit); expect(button('提交采集资料').disabled).toBe(false);
  expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(0);
});

test.each(['before policy recovery', 'after policy recovery'] as const)('hiding cancels file preparation whose reader completes late %s', async completion => {
  const { api, fetcher } = await mount(path => path.includes('/source-uploads/') ? response({ job: queued }, 202) : undefined);
  const file = uploadFile();
  const uuid = vi.spyOn(crypto, 'randomUUID');
  const abort = vi.spyOn(FileReader.prototype, 'abort').mockImplementation(() => {});
  let completeRead!: () => void;
  vi.mocked(FileReader.prototype.readAsArrayBuffer).mockImplementationOnce(function (this: FileReader) {
    const loaded = this.onload!;
    Object.defineProperty(this, 'readyState', { configurable: true, value: FileReader.LOADING });
    completeRead = () => {
      Object.defineProperty(this, 'result', { configurable: true, value: binaryBytes.buffer.slice(0) });
      Object.defineProperty(this, 'readyState', { configurable: true, value: FileReader.DONE });
      loaded.call(this, new ProgressEvent('load') as ProgressEvent<FileReader>);
    };
  });
  fireEvent.click(screen.getByText('网页采集授权（默认仅本地）'));
  fireEvent.click(button('提交采集资料'));
  expect(screen.getByText(/正在读取本机文件，尚未发送/)).toBeTruthy();
  policyPageVisibility(true);
  policyPageVisibility(false);
  expect(abort).toHaveBeenCalledTimes(1);
  expect(screen.queryByText(/正在读取本机文件，尚未发送/)).toBeNull();
  expect(screen.getByRole('alert').textContent).toContain('文件尚未发送，未创建恢复 key。请读取当前采集授权后重新提交。');
  expect(button('提交采集资料').disabled).toBe(true);

  if (completion === 'before policy recovery') {
    await act(async () => completeRead());
    expect(button('提交采集资料').disabled).toBe(true);
    expect(fetcher.mock.calls.map(([, init]) => init.method)).toEqual(['GET']);
  }
  fireEvent.click(button('读取当前采集授权'));
  await screen.findByText('精确主机：无');
  if (completion === 'after policy recovery') await act(async () => completeRead());
  expect((screen.getByLabelText('选择采集文件') as HTMLInputElement).files?.[0]).toBe(file);
  expect(api.collectionKeys.size).toBe(0);
  expect(uuid).not.toHaveBeenCalled();
  expect(fetcher.mock.calls.map(([, init]) => init.method)).toEqual(['GET', 'GET']);

  fireEvent.click(button('提交采集资料'));
  await screen.findByRole('heading', { name: '采集排队中' });
  expect(uuid).toHaveBeenCalledTimes(1);
  expect(fetcher.mock.calls.map(([, init]) => init.method)).toEqual(['GET', 'GET', 'POST']);
});

test('URL authorization requires explicit hosts, duration and unchecked consent; URL POST preserves user IDs and query', async () => {
  const { fetcher } = await mount((path, init) => {
    if (path.endsWith('/collection-policy') && init.method === 'POST') return response({ policy: progressive() });
    if (path.endsWith('/collections') && init.method === 'POST') return response({ job: { ...queued, source_ids: ['guide-one', 'guide-two'] } }, 202);
  });
  fireEvent.click(screen.getByText('网页采集授权（默认仅本地）'));
  fireEvent.change(screen.getByLabelText('采集模式'), { target: { value: 'progressive' } });
  const checkbox = screen.getByRole('checkbox') as HTMLInputElement;
  expect(checkbox.checked).toBe(false);
  expect((screen.getByLabelText(/授权有效秒数/) as HTMLInputElement).value).toBe('');
  fireEvent.change(screen.getByLabelText(/精确主机（每行/), { target: { value: 'DOCS.example.org\ncdn.example.org' } });
  fireEvent.change(screen.getByLabelText(/授权有效秒数/), { target: { value: '600' } });
  expect(button('保存明确的网页采集授权').disabled).toBe(true);
  fireEvent.click(checkbox); fireEvent.click(button('保存明确的网页采集授权'));
  await screen.findByText(/当前渐进式网页授权有效/);
  const policyPost = fetcher.mock.calls.find(([path, init]) => String(path).endsWith('/collection-policy') && init.method === 'POST')!;
  expect(JSON.parse(String(policyPost[1].body))).toEqual({ mode: 'progressive', allowed_hosts: ['docs.example.org', 'cdn.example.org'], ttl_seconds: 600 });
  fireEvent.click(button('指定 HTTPS 网址'));
  fireEvent.change(screen.getByLabelText(/指定网址（每行/), { target: { value: 'guide-one https://docs.example.org/page?q=user-specified\nguide-two https://cdn.example.org/file.pdf' } });
  expect(button('提交采集资料').disabled).toBe(false); fireEvent.click(button('提交采集资料'));
  await screen.findByRole('heading', { name: '采集排队中' });
  const post = fetcher.mock.calls.find(([path, init]) => String(path).endsWith('/collections') && init.method === 'POST')!;
  expect(JSON.parse(String(post[1].body))).toEqual({ key: expect.stringMatching(/^source-/), sources: [
    { source_id: 'guide-one', url: 'https://docs.example.org/page?q=user-specified' },
    { source_id: 'guide-two', url: 'https://cdn.example.org/file.pdf' },
  ] });
  expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(2);
});

test('completed first shallow collection offers a user-triggered overview handoff in the synthetic trial', async () => {
  const banner = document.createElement('div'); banner.className = 'vka-trial-banner'; banner.dataset.vkaDiscovery = 'trial_catalog_v1'; document.body.append(banner);
  const prepareOverview = vi.fn();
  const { api, fetcher, changed, rerender } = await mount((path, init) => {
    if (path.endsWith('/collections') && init.method === 'POST') return response({ job: completedOverviewJob }, 202);
  }, progressive());
  expect(isCollectionJob(completedOverviewJob)).toBe(true);
  rerender(<SourcePanel api={api} topicId="topic-a" onFactsChanged={changed} initialKind="urls"
    initialUrls="overview-01 https://docs.example.org/guide" onPrepareOverview={prepareOverview} />);
  await screen.findByText(/首次浅采集目标已预填/);
  fireEvent.click(button('开始首次浅采集'));
  const prepare = await screen.findByRole('button', { name: '准备主题概览问题' });
  expect(prepareOverview).not.toHaveBeenCalled();
  expect(fetcher.mock.calls.some(([path]) => String(path).includes('/responses'))).toBe(false);
  fireEvent.click(prepare);
  expect(prepareOverview).toHaveBeenCalledTimes(1);
  expect(fetcher.mock.calls.some(([path]) => String(path).startsWith('https://'))).toBe(false);
  banner.remove();
});

test('overview handoff follows only the indexed initial collection, not a later collection', async () => {
  const banner = document.createElement('div'); banner.className = 'vka-trial-banner'; banner.dataset.vkaDiscovery = 'trial_catalog_v1'; document.body.append(banner);
  const otherComplete = { ...completedOverviewJob, task_id: otherId };
  let submissions = 0;
  const { api, fetcher, changed, rerender } = await mount((path, init) => {
    if (path.endsWith('/collections') && init.method === 'POST') return response({ job: ++submissions === 1 ? completedOverviewJob : otherComplete }, 202);
  }, progressive());
  const prepareOverview = vi.fn();
  rerender(<SourcePanel api={api} topicId="topic-a" onFactsChanged={changed} initialKind="urls"
    initialUrls="overview-01 https://docs.example.org/guide" onPrepareOverview={prepareOverview} onOpenChat={vi.fn()} />);
  fireEvent.click(button('开始首次浅采集'));
  await screen.findByRole('button', { name: '准备主题概览问题' });
  fireEvent.click(button('提交采集资料'));
  await screen.findByRole('heading', { name: '索引已完成，可检索本次资料' });
  expect(screen.queryByRole('button', { name: '准备主题概览问题' })).toBeNull();
  expect(screen.getByRole('button', { name: '返回会话，手动重新提问' })).toBeTruthy();
  expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST' && init.body).length).toBe(2);
  expect(prepareOverview).not.toHaveBeenCalled();
});

test('recovery by the initial collection key restores its overview handoff after leaving the panel', async () => {
  const banner = document.createElement('div'); banner.className = 'vka-trial-banner'; banner.dataset.vkaDiscovery = 'trial_catalog_v1'; document.body.append(banner);
  const fetcher = installFetch((path, init) => {
    if (path.endsWith('/collection-policy')) return response({ policy: progressive() });
    if (path.endsWith('/collections') && init.method === 'POST') return response({ job: completedOverviewJob }, 202);
    if (path.includes('/collections/by-key/')) return response({ job: completedOverviewJob });
  });
  const api = new Api('synthetic-source-token', vi.fn());
  const submitted = vi.fn();
  const first = render(<SourcePanel api={api} topicId="topic-a" onFactsChanged={vi.fn()} initialKind="urls"
    initialUrls="overview-01 https://docs.example.org/guide" onInitialCollectionSubmitted={submitted} onPrepareOverview={vi.fn()} />);
  fireEvent.click(await screen.findByRole('button', { name: '开始首次浅采集' }));
  await screen.findByRole('button', { name: '准备主题概览问题' });
  const key = submitted.mock.calls[0][0] as string;
  expect(key).toMatch(/^source-[\da-f-]{36}$/);
  first.unmount();
  render(<SourcePanel api={api} topicId="topic-a" onFactsChanged={vi.fn()} initialCollectionTaskKey={key} onPrepareOverview={vi.fn()} />);
  await screen.findByRole('button', { name: '准备主题概览问题' });
  expect(fetcher.mock.calls.filter(([path, init]) => String(path).includes(`/collections/by-key/${key}`) && init.method === 'GET')).toHaveLength(1);
});

test('initial collection key restores after a lost submit receipt without a locally known task id', async () => {
  const banner = document.createElement('div'); banner.className = 'vka-trial-banner'; banner.dataset.vkaDiscovery = 'trial_catalog_v1'; document.body.append(banner);
  const fetcher = installFetch((path, init) => {
    if (path.endsWith('/collection-policy')) return response({ policy: progressive() });
    if (path.endsWith('/collections') && init.method === 'POST') return Promise.reject(new TypeError('synthetic lost receipt'));
    if (path.includes('/collections/by-key/')) return response({ job: completedOverviewJob });
  });
  const api = new Api('synthetic-source-token', vi.fn());
  const submitted = vi.fn();
  const first = render(<SourcePanel api={api} topicId="topic-a" onFactsChanged={vi.fn()} initialKind="urls"
    initialUrls="overview-01 https://docs.example.org/guide" onInitialCollectionSubmitted={submitted} onPrepareOverview={vi.fn()} />);
  fireEvent.click(await screen.findByRole('button', { name: '开始首次浅采集' }));
  await screen.findByText(/提交未确认，未自动重发/);
  const key = submitted.mock.calls[0][0] as string;
  expect(api.collectionTask('topic-a', key)).toBeUndefined();
  first.unmount();
  render(<SourcePanel api={api} topicId="topic-a" onFactsChanged={vi.fn()} initialCollectionTaskKey={key} onPrepareOverview={vi.fn()} />);
  await screen.findByRole('button', { name: '准备主题概览问题' });
  expect(fetcher.mock.calls.filter(([path, init]) => String(path).includes(`/collections/by-key/${key}`) && init.method === 'GET')).toHaveLength(1);
  expect(fetcher.mock.calls.filter(([path, init]) => String(path).endsWith('/collections') && init.method === 'POST')).toHaveLength(1);
});

test('initially hidden initial-task recovery waits for the explicit by-key query', async () => {
  const key = 'source-00000000-0000-4000-8000-000000000001';
  const banner = document.createElement('div'); banner.className = 'vka-trial-banner'; banner.dataset.vkaDiscovery = 'trial_catalog_v1'; document.body.append(banner);
  policyPageVisibility(true);
  const fetcher = installFetch(path => {
    if (path.endsWith('/collection-policy')) return response({ policy: progressive() });
    if (path.includes('/collections/by-key/')) return response({ job: completedOverviewJob });
  });
  const api = new Api('synthetic-source-token', vi.fn());
  render(<SourcePanel api={api} topicId="topic-a" onFactsChanged={vi.fn()} initialCollectionTaskKey={key} onPrepareOverview={vi.fn()} />);
  await act(async () => {});
  expect(fetcher.mock.calls.filter(([path, init]) => String(path).includes(`/collections/by-key/${key}`) && init.method === 'GET')).toHaveLength(0);

  policyPageVisibility(false);
  await screen.findByText(/首次采集状态尚未确认/);
  expect((screen.getByLabelText('采集恢复 key') as HTMLInputElement).value).toBe(key);
  expect(fetcher.mock.calls.filter(([path, init]) => String(path).includes(`/collections/by-key/${key}`) && init.method === 'GET')).toHaveLength(0);
  fireEvent.click(button('仅查询原采集任务'));
  await screen.findByRole('heading', { name: '索引已完成，可检索本次资料' });
  expect(fetcher.mock.calls.filter(([path, init]) => String(path).includes(`/collections/by-key/${key}`) && init.method === 'GET')).toHaveLength(1);
  expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(0);
});

test('initially hidden recovery preserves a different unresolved collection key', async () => {
  const key = 'source-00000000-0000-4000-8000-000000000001';
  const pending = 'source-00000000-0000-4000-8000-000000000002';
  const banner = document.createElement('div'); banner.className = 'vka-trial-banner'; banner.dataset.vkaDiscovery = 'trial_catalog_v1'; document.body.append(banner);
  policyPageVisibility(true);
  const fetcher = installFetch(path => {
    if (path.endsWith('/collection-policy')) return response({ policy: progressive() });
    if (path.includes('/collections/by-key/')) return response({ job: completedOverviewJob });
  });
  const api = new Api('synthetic-source-token', vi.fn());
  api.collectionKeys.set('topic-a', pending);
  render(<SourcePanel api={api} topicId="topic-a" onFactsChanged={vi.fn()} initialCollectionTaskKey={key} onPrepareOverview={vi.fn()} />);
  await act(async () => {});
  expect(api.collectionKeys.get('topic-a')).toBe(pending);
  expect(fetcher.mock.calls.filter(([path, init]) => String(path).includes('/collections/by-key/') && init.method === 'GET')).toHaveLength(0);

  policyPageVisibility(false);
  await screen.findByText(/当前主题另有待确认任务/);
  expect(api.collectionKeys.get('topic-a')).toBe(pending);
  expect((screen.getByLabelText('采集恢复 key') as HTMLInputElement).value).toBe(pending);
  expect(fetcher.mock.calls.filter(([path, init]) => String(path).includes('/collections/by-key/') && init.method === 'GET')).toHaveLength(0);

  fireEvent.click(button('仅查询原采集任务'));
  await screen.findByRole('heading', { name: '索引已完成，可检索本次资料' });
  expect(api.collectionKeys.has('topic-a')).toBe(false);
  expect((screen.getByLabelText('采集恢复 key') as HTMLInputElement).value).toBe(key);
  await screen.findByText(/首次采集状态尚未确认/);
  fireEvent.click(button('仅查询原采集任务'));
  await screen.findByRole('heading', { name: '索引已完成，可检索本次资料' });
  expect(fetcher.mock.calls.filter(([path, init]) => String(path).includes(`/collections/by-key/${pending}`) && init.method === 'GET')).toHaveLength(1);
  expect(fetcher.mock.calls.filter(([path, init]) => String(path).includes(`/collections/by-key/${key}`) && init.method === 'GET')).toHaveLength(1);
  expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(0);
});

test('initial recovery rejects a wrong known task id without locking and keeps the fallback retry', async () => {
  const key = 'source-00000000-0000-4000-8000-000000000001';
  const banner = document.createElement('div'); banner.className = 'vka-trial-banner'; banner.dataset.vkaDiscovery = 'trial_catalog_v1'; document.body.append(banner);
  policyPageVisibility(true);
  let recoveryTaskId = otherId;
  const fetcher = installFetch(path => {
    if (path.endsWith('/collection-policy')) return response({ policy: progressive() });
    if (path.includes('/collections/by-key/')) return response({ job: { ...queued, task_id: recoveryTaskId, source_ids: ['overview-01'] } });
  });
  const changed = vi.fn();
  const api = new Api('synthetic-source-token', vi.fn());
  api.rememberCollectionTask('topic-a', key, taskId);
  render(<SourcePanel api={api} topicId="topic-a" onFactsChanged={changed} initialCollectionTaskKey={key} onPrepareOverview={vi.fn()} />);
  await act(async () => {});
  expect(fetcher.mock.calls.filter(([path, init]) => String(path).includes(`/collections/by-key/${key}`) && init.method === 'GET')).toHaveLength(0);

  policyPageVisibility(false);
  await screen.findByText(/首次采集状态尚未确认/);
  fireEvent.click(button('仅查询原采集任务'));
  await screen.findByText(/当前没有该 key 的待确认锁/);
  expect(api.collectionTask('topic-a', key)?.id).toBe(taskId);
  expect(api.collectionKeys.has('topic-a')).toBe(false);
  expect(screen.queryByRole('heading', { name: '索引已完成，可检索本次资料' })).toBeNull();
  expect(screen.getByText(/首次采集状态尚未确认/)).toBeTruthy();
  expect(changed).not.toHaveBeenCalled();
  expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(0);

  recoveryTaskId = taskId;
  fireEvent.click(button('仅查询原采集任务'));
  await screen.findByRole('heading', { name: '采集排队中' });
  expect(api.collectionKeys.get('topic-a')).toBe(key);
  expect(screen.queryByText(/首次采集状态尚未确认/)).toBeNull();
});

test.each(['late success', 'late failure'] as const)('hiding initial-task recovery aborts and ignores %s before explicit retry', async outcome => {
  const key = 'source-00000000-0000-4000-8000-000000000001';
  let resolveLate!: (value: Response) => void; let rejectLate!: (reason: unknown) => void;
  const late = new Promise<Response>((resolve, reject) => { resolveLate = resolve; rejectLate = reject; });
  let signal!: AbortSignal; let reads = 0;
  const changed = vi.fn();
  const fetcher = installFetch((path, init) => {
    if (path.endsWith('/collection-policy')) return response({ policy: progressive() });
    if (path.includes('/collections/by-key/')) {
      reads++;
      if (reads === 1) { signal = init.signal!; return late; }
      return response({ job: completedOverviewJob });
    }
  });
  const api = new Api('synthetic-source-token', vi.fn());
  render(<SourcePanel api={api} topicId="topic-a" onFactsChanged={changed} initialCollectionTaskKey={key} onPrepareOverview={vi.fn()} />);
  await waitFor(() => expect(reads).toBe(1));
  expect(signal.aborted).toBe(false);

  policyPageVisibility(true);
  expect(api.collectionKeys.get('topic-a')).toBe(key);
  expect(signal.aborted).toBe(true);
  expect(screen.queryByRole('heading', { name: '索引已完成，可检索本次资料' })).toBeNull();
  policyPageVisibility(false);
  await screen.findByText(/首次采集状态尚未确认/);
  expect((screen.getByLabelText('采集恢复 key') as HTMLInputElement).value).toBe(key);
  expect(reads).toBe(1);

  await act(async () => {
    if (outcome === 'late success') resolveLate(response({ job: completedOverviewJob }));
    else rejectLate(new TypeError('synthetic late failure'));
  });
  expect(screen.queryByRole('heading', { name: '索引已完成，可检索本次资料' })).toBeNull();
  expect(changed).not.toHaveBeenCalled();
  expect(reads).toBe(1);

  fireEvent.click(button('仅查询原采集任务'));
  await screen.findByRole('heading', { name: '索引已完成，可检索本次资料' });
  expect(reads).toBe(2);
  expect(changed).toHaveBeenCalledTimes(1);
  expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(0);
});

test('unmounting initial-task recovery ignores its late terminal result', async () => {
  const key = 'source-00000000-0000-4000-8000-000000000001';
  const delayed = deferred<Response>();
  let signal!: AbortSignal;
  const changed = vi.fn();
  const fetcher = installFetch(path => {
    if (path.endsWith('/collection-policy')) return response({ policy: progressive() });
    if (path.includes('/collections/by-key/')) return delayed.promise;
  });
  const api = new Api('synthetic-source-token', vi.fn());
  api.collectionKeys.set('topic-a', key);
  api.rememberCollectionTask('topic-a', key, taskId);
  const view = render(<SourcePanel api={api} topicId="topic-a" onFactsChanged={changed} initialCollectionTaskKey={key} onPrepareOverview={vi.fn()} />);
  await waitFor(() => expect(fetcher.mock.calls.some(([path]) => String(path).includes(`/collections/by-key/${key}`))).toBe(true));
  signal = fetcher.mock.calls.find(([path]) => String(path).includes(`/collections/by-key/${key}`))?.[1].signal!;
  expect(signal.aborted).toBe(false);

  view.unmount();
  expect(signal.aborted).toBe(true);
  await act(async () => delayed.resolve(response({ job: { ...completedOverviewJob, task_id: taskId } })));
  expect(api.collectionKeys.get('topic-a')).toBe(key);
  expect(api.collectionTask('topic-a', key)?.id).toBe(taskId);
  expect(changed).not.toHaveBeenCalled();
});

test('background initial-task recovery cancellation does not cancel a new collection submit', async () => {
  const key = 'source-00000000-0000-4000-8000-000000000001';
  const delayedRecovery = deferred<Response>();
  const delayedPost = deferred<Response>();
  const newQueued = { ...queued, task_id: otherId, source_ids: ['new-one'] };
  let postSignal!: AbortSignal;
  const fetcher = installFetch((path, init) => {
    if (path.endsWith('/collection-policy')) return response({ policy: progressive() });
    if (path.includes('/collections/by-key/')) return delayedRecovery.promise;
    if (path.endsWith('/collections') && init.method === 'POST') { postSignal = init.signal!; return delayedPost.promise; }
  });
  const api = new Api('synthetic-source-token', vi.fn());
  api.rememberCollectionTask('topic-a', key, completedOverviewJob.task_id);
  api.finishCollectionTask('topic-a', key, completedOverviewJob.task_id);
  const view = render(<SourcePanel api={api} topicId="topic-a" onFactsChanged={vi.fn()} initialKind="urls"
    initialCollectionTaskKey={key} onPrepareOverview={vi.fn()} />);
  await screen.findByText(/当前渐进式网页授权有效/);
  await waitFor(() => expect(fetcher.mock.calls.some(([path]) => String(path).includes(`/collections/by-key/${key}`))).toBe(true));
  fireEvent.click(button('指定 HTTPS 网址'));
  fireEvent.change(screen.getByLabelText(/指定网址（每行/), { target: { value: 'new-one https://docs.example.org/new' } });
  fireEvent.click(button('提交采集资料'));
  await waitFor(() => expect(fetcher.mock.calls.filter(([path, init]) => String(path).endsWith('/collections') && init.method === 'POST')).toHaveLength(1));
  const submittedKey = api.collectionKeys.get('topic-a');
  expect(submittedKey).toMatch(/^source-/);
  expect(postSignal.aborted).toBe(false);
  policyPageVisibility(true);
  expect(postSignal.aborted).toBe(false);
  expect(api.collectionKeys.get('topic-a')).toBe(submittedKey);
  await act(async () => delayedPost.resolve(response({ job: newQueued }, 202)));
  await screen.findByRole('heading', { name: '采集排队中' });
  expect(api.collectionKeys.get('topic-a')).toBe(submittedKey);
  expect(fetcher.mock.calls.filter(([path, init]) => String(path).endsWith('/collections') && init.method === 'POST')).toHaveLength(1);
  view.unmount();
  delayedRecovery.resolve(response({ job: completedOverviewJob }));
  policyPageVisibility(false);
});

test('ordinary progressive mode offers a manual overview draft after the initial collection', async () => {
  const fetcher = installFetch((path, init) => {
    if (path.endsWith('/collection-policy')) return response({ policy: progressive() });
    if (path.endsWith('/collections') && init.method === 'POST') return response({ job: completedOverviewJob }, 202);
  });
  const prepareOverview = vi.fn();
  render(<SourcePanel api={new Api('synthetic-source-token', vi.fn())} topicId="topic-a" onFactsChanged={vi.fn()}
    initialKind="urls" initialUrls="overview-01 https://docs.example.org/guide" onPrepareOverview={prepareOverview} onOpenChat={vi.fn()} />);
  fireEvent.click(await screen.findByRole('button', { name: '开始首次浅采集' }));
  fireEvent.click(await screen.findByRole('button', { name: '准备主题概览问题' }));
  expect(prepareOverview).toHaveBeenCalledTimes(1);
  expect(fetcher.mock.calls.filter(([path, init]) => String(path).endsWith('/responses') && init.method === 'POST')).toHaveLength(0);
  expect(fetcher.mock.calls.some(([path]) => String(path).startsWith('https://'))).toBe(false);
});

test('ordinary indexed upload in a topic with initial URLs does not offer the initial overview', async () => {
  const banner = document.createElement('div'); banner.className = 'vka-trial-banner'; banner.dataset.vkaDiscovery = 'trial_catalog_v1'; document.body.append(banner);
  const uploaded = { ...complete, task_id: otherId };
  const fetcher = installFetch((path, init) => {
    if (path.endsWith('/collection-policy')) return response({ policy: progressive() });
    if (path.includes('/source-uploads/') && init.method === 'POST') return response({ job: uploaded }, 202);
  });
  render(<SourcePanel api={new Api('synthetic-source-token', vi.fn())} topicId="topic-a" onFactsChanged={vi.fn()}
    initialKind="urls" initialUrls="overview-01 https://docs.example.org/guide" onPrepareOverview={vi.fn()} />);
  await screen.findByText(/当前渐进式网页授权有效/);
  fireEvent.click(button('本地文件')); uploadFile('ordinary.txt'); fireEvent.click(button('提交采集资料'));
  await screen.findByRole('heading', { name: '索引已完成，可检索本次资料' });
  expect(screen.queryByRole('button', { name: '准备主题概览问题' })).toBeNull();
  expect(fetcher.mock.calls.some(([path]) => String(path).includes('/collections'))).toBe(false);
});

test('unknown first shallow collection consumes its draft and recovery never resubmits it', async () => {
  const onInitialCollectionSubmitted = vi.fn();
  const failed = { task_id: taskId, state: 'failed', phase: 'failed', request_count: 0, error_code: 'fetch_failed', source_ids: ['guide-one'], index: null };
  const fetcher = installFetch((path, init) => {
    if (path.endsWith('/collection-policy')) return response({ policy: progressive() });
    if (path.endsWith('/collections') && init.method === 'POST') return Promise.reject(new TypeError('synthetic lost receipt'));
    if (path.includes('/collections/by-key/')) return response({ job: failed });
  });
  render(<SourcePanel api={new Api('synthetic-source-token', vi.fn())} topicId="topic-a" initialKind="urls" initialUrls="guide-one https://docs.example.org/page" onInitialCollectionSubmitted={onInitialCollectionSubmitted} onFactsChanged={vi.fn()} />);
  await screen.findByText(/当前渐进式网页授权有效/);
  fireEvent.click(button('开始首次浅采集'));
  await screen.findByText(/提交未确认，未自动重发/);
  expect(onInitialCollectionSubmitted).toHaveBeenCalledTimes(1);
  expect(screen.queryByText(/首次浅采集目标已预填/)).toBeNull();
  fireEvent.click(button('仅查询原采集任务'));
  await screen.findByText('已按原 key 找回采集任务。');
  await screen.findByRole('heading', { name: '采集失败' });
  expect(screen.queryByText(/首次浅采集目标已预填/)).toBeNull();
  expect(fetcher.mock.calls.filter(([path, init]) => String(path).endsWith('/collections') && init.method === 'POST')).toHaveLength(1);
});

test('local policy save sends [] and zero; expired authorization and unauthorized subdomains block URLs', async () => {
  let current: CollectionPolicy = { ...progressive(), expires_at: new Date(Date.now() - 1).toISOString() };
  const { fetcher } = await mount((path, init) => {
    if (path.endsWith('/collection-policy')) {
      if (init.method === 'POST') current = { ...local, revision: 3 };
      return response({ policy: current });
    }
  });
  fireEvent.click(screen.getByText('网页采集授权（默认仅本地）'));
  fireEvent.click(button('指定 HTTPS 网址'));
  fireEvent.change(screen.getByLabelText(/指定网址（每行/), { target: { value: 'one https://docs.example.org/file' } });
  expect(button('提交采集资料').disabled).toBe(true);
  fireEvent.click(button('保存仅本地（撤销网页授权）'));
  await screen.findByText('精确主机：无');
  const post = fetcher.mock.calls.find(([, init]) => init.method === 'POST')!;
  expect(JSON.parse(String(post[1].body))).toEqual({ mode: 'local_only', allowed_hosts: [], ttl_seconds: 0 });
});

test.each(['docs', '0xface', 'docs.0xface', 'xn--lsa.example'])('reads a legacy host %s and keeps its revoke control available', async host => {
  const legacy: CollectionPolicy = { ...progressive(), allowed_hosts: [host] };
  const { fetcher } = await mount((path, init) => path.endsWith('/collection-policy') && init.method === 'POST'
    ? response({ policy: { ...local, revision: 3 } })
    : undefined, legacy);
  expect(await screen.findByText(new RegExp(`精确主机：${host}`))).toBeTruthy();
  fireEvent.click(screen.getByText('网页采集授权（默认仅本地）'));
  fireEvent.click(button('保存仅本地（撤销网页授权）'));
  await screen.findByText('精确主机：无');
  const policyPost = fetcher.mock.calls.find(([path, init]) => String(path).endsWith('/collection-policy') && init.method === 'POST')!;
  expect(JSON.parse(String(policyPost[1].body))).toEqual({ mode: 'local_only', allowed_hosts: [], ttl_seconds: 0 });
});

test('same-topic policy refresh ignores a superseded read that completes late', async () => {
  const oldRead = deferred<Response>();
  let reads = 0;
  const fetcher = installFetch(path => {
    if (!path.endsWith('/collection-policy')) return undefined;
    reads++;
    return reads === 1 ? oldRead.promise : response({ policy: { ...local, revision: 3 } });
  });
  const api = new Api('synthetic-source-token', vi.fn());
  const props = { api, topicId: 'topic-a', onFactsChanged: vi.fn() };
  const view = render(<SourcePanel {...props} policyRefreshVersion={0} />);
  view.rerender(<SourcePanel {...props} policyRefreshVersion={1} />);
  await screen.findByText('精确主机：无');
  expect(reads).toBe(2);
  await act(async () => oldRead.resolve(response({ policy: progressive() })));
  expect(screen.getByRole('status', { name: '当前采集授权' }).textContent).toContain('授权版本 3');
  expect(screen.getByRole('status', { name: '当前采集授权' }).textContent).not.toContain('docs.example.org');
  expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(0);
});

test('same-topic policy refresh ignores a superseded read that rejects after the new policy succeeds', async () => {
  const lateError = deferred<ApiError>();
  const fetcher = installFetch(path => path.endsWith('/collection-policy') ? response({ policy: { ...local, revision: 4 } }) : undefined);
  const api = new Api('synthetic-source-token', vi.fn());
  // Keep the late error intact so transport abort handling does not mask the panel's generation check.
  const request = vi.spyOn(api, 'request').mockImplementationOnce(() => lateError.promise.then(cause => { throw cause; }));
  const props = { api, topicId: 'topic-a', onFactsChanged: vi.fn() };
  const view = render(<SourcePanel {...props} policyRefreshVersion={0} />);
  view.rerender(<SourcePanel {...props} policyRefreshVersion={1} />);
  await screen.findByText(/授权版本 4/);
  expect(request.mock.calls[0][1].aborted).toBe(true);

  await act(async () => lateError.resolve(new ApiError(503, 'storage_unavailable')));
  expect(screen.queryByRole('alert')).toBeNull();
  expect(screen.getByRole('status', { name: '当前采集授权' }).textContent).toContain('授权版本 4');
  uploadFile();
  expect(button('提交采集资料').disabled).toBe(false);
  expect(request).toHaveBeenCalledTimes(2);
  expect(fetcher.mock.calls.map(([, init]) => init.method)).toEqual(['GET']);
});

test('policy refresh during an explicit write waits and then performs one read without replaying the write', async () => {
  const pendingWrite = deferred<Response>();
  let latest: CollectionPolicy = local;
  let reads = 0;
  const fetcher = installFetch((path, init) => {
    if (!path.endsWith('/collection-policy')) return undefined;
    if (init.method === 'POST') return pendingWrite.promise;
    reads++;
    return response({ policy: latest });
  });
  const api = new Api('synthetic-source-token', vi.fn());
  const props = { api, topicId: 'topic-a', onFactsChanged: vi.fn() };
  const view = render(<SourcePanel {...props} policyRefreshVersion={0} />);
  await screen.findByText('精确主机：无');
  fireEvent.click(screen.getByText('网页采集授权（默认仅本地）'));
  fireEvent.change(screen.getByLabelText('采集模式'), { target: { value: 'progressive' } });
  fireEvent.change(screen.getByLabelText(/精确主机（每行/), { target: { value: 'docs.example.org' } });
  fireEvent.change(screen.getByLabelText(/授权有效秒数/), { target: { value: '600' } });
  fireEvent.click(screen.getByRole('checkbox'));
  fireEvent.click(button('保存明确的网页采集授权'));
  expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(1);

  view.rerender(<SourcePanel {...props} policyRefreshVersion={1} />);
  await act(async () => {});
  expect(reads).toBe(1);
  expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(1);

  latest = { ...progressive(), revision: 4 };
  await act(async () => pendingWrite.resolve(response({ policy: { ...progressive(), revision: 3 } })));
  await screen.findByText(/授权版本 4/);
  expect(reads).toBe(2);
  expect(screen.getByRole('status', { name: '当前采集授权' }).textContent).toContain('授权版本 4');
  expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(1);
});

test('hidden policy mount waits for an explicit successful GET before enabling collection or save', async () => {
  policyPageVisibility(true);
  const fetcher = installFetch(path => path.endsWith('/collection-policy') ? response({ policy: local }) : undefined);
  const props = { api: new Api('synthetic', vi.fn()), topicId: 'topic-a', onFactsChanged: vi.fn() };
  const view = render(<SourcePanel {...props} policyRefreshVersion={0} />);
  view.rerender(<SourcePanel {...props} policyRefreshVersion={1} />);
  expect(fetcher).not.toHaveBeenCalled();
  policyPageVisibility(false);
  view.rerender(<SourcePanel {...props} policyRefreshVersion={2} />);
  expect(fetcher).not.toHaveBeenCalled();

  fireEvent.click(screen.getByText('网页采集授权（默认仅本地）'));
  uploadFile();
  expect(button('提交采集资料').disabled).toBe(true);
  expect(button('保存仅本地（撤销网页授权）').disabled).toBe(true);
  fireEvent.click(button('读取当前采集授权'));
  await screen.findByText('精确主机：无');
  expect(button('提交采集资料').disabled).toBe(false);
  expect(button('保存仅本地（撤销网页授权）').disabled).toBe(false);
  expect(fetcher.mock.calls.map(([, init]) => init.method)).toEqual(['GET']);
});

test('hiding clears the policy snapshot and cancels its GET, so late and failed reads cannot recover it', async () => {
  const late = deferred<Response>();
  let reads = 0;
  const fetcher = installFetch(path => {
    if (!path.endsWith('/collection-policy')) return undefined;
    switch (++reads) {
      case 1: return response({ policy: progressive() });
      case 2: return late.promise;
      case 3: return response({ error: { code: 'storage_unavailable' } }, 503);
      default: return response({ policy: { ...progressive(), revision: 5, allowed_hosts: ['docs.example.org'] } });
    }
  });
  const props = { api: new Api('synthetic', vi.fn()), topicId: 'topic-a', onFactsChanged: vi.fn() };
  const view = render(<SourcePanel {...props} policyRefreshVersion={0} />);
  await screen.findByText('精确主机：docs.example.org、cdn.example.org');
  fireEvent.click(button('指定 HTTPS 网址'));
  fireEvent.change(screen.getByLabelText(/指定网址（每行/), { target: { value: 'one https://docs.example.org/file' } });
  expect(button('提交采集资料').disabled).toBe(false);
  policyPageVisibility(true);
  expect(screen.queryByRole('status', { name: '当前采集授权' })).toBeNull();
  expect(button('提交采集资料').disabled).toBe(true);

  policyPageVisibility(false);
  expect(reads).toBe(1);
  fireEvent.click(screen.getByText('网页采集授权（默认仅本地）'));
  fireEvent.click(button('读取当前采集授权'));
  expect(reads).toBe(2);
  const signal = fetcher.mock.calls[1][1].signal!;
  expect(signal.aborted).toBe(false);
  policyPageVisibility(true);
  expect(signal.aborted).toBe(true);
  policyPageVisibility(false);
  await act(async () => late.resolve(response({ policy: { ...progressive(), revision: 3 } })));
  expect(reads).toBe(2);
  expect(screen.queryByRole('status', { name: '当前采集授权' })).toBeNull();
  expect(button('提交采集资料').disabled).toBe(true);

  fireEvent.click(button('读取当前采集授权'));
  await screen.findByText(/存储或本机检索暂不可用/);
  view.rerender(<SourcePanel {...props} policyRefreshVersion={1} />);
  expect(reads).toBe(3);
  expect(button('保存仅本地（撤销网页授权）').disabled).toBe(true);
  fireEvent.click(button('读取当前采集授权'));
  await screen.findByText(/授权版本 5/);
  expect(screen.getByText('精确主机：docs.example.org')).toBeTruthy();
  expect(button('提交采集资料').disabled).toBe(false);
  expect(fetcher.mock.calls.map(([, init]) => init.method)).toEqual(['GET', 'GET', 'GET', 'GET']);
});

test('pending policy POST survives hiding, but its receipt and queued refresh cannot restore authorization', async () => {
  const write = deferred<Response>();
  let current = progressive();
  const fetcher = installFetch((path, init) => path.endsWith('/collection-policy')
    ? init.method === 'POST' ? write.promise : response({ policy: current })
    : undefined);
  const props = { api: new Api('synthetic', vi.fn()), topicId: 'topic-a', onFactsChanged: vi.fn() };
  const view = render(<SourcePanel {...props} policyRefreshVersion={0} />);
  await screen.findByText(/授权版本 2/);
  fireEvent.click(screen.getByText('网页采集授权（默认仅本地）'));
  uploadFile();
  fireEvent.click(button('保存仅本地（撤销网页授权）'));
  expect(fetcher.mock.calls.map(([, init]) => init.method)).toEqual(['GET', 'POST']);
  const signal = fetcher.mock.calls[1][1].signal!;
  view.rerender(<SourcePanel {...props} policyRefreshVersion={1} />);
  policyPageVisibility(true);
  expect(signal.aborted).toBe(false);
  view.rerender(<SourcePanel {...props} policyRefreshVersion={2} />);
  policyPageVisibility(false);
  expect(button('读取当前采集授权').disabled).toBe(true);

  current = { ...local, revision: 4 };
  await act(async () => write.resolve(response({ policy: { ...local, revision: 3 } })));
  expect(signal.aborted).toBe(false);
  expect(fetcher.mock.calls.map(([, init]) => init.method)).toEqual(['GET', 'POST']);
  expect(screen.queryByRole('status', { name: '当前采集授权' })).toBeNull();
  expect(button('提交采集资料').disabled).toBe(true);
  expect(button('保存仅本地（撤销网页授权）').disabled).toBe(true);
  fireEvent.click(button('读取当前采集授权'));
  await screen.findByText(/授权版本 4/);
  expect(button('提交采集资料').disabled).toBe(false);
  expect(button('保存仅本地（撤销网页授权）').disabled).toBe(false);
  expect(fetcher.mock.calls.map(([, init]) => init.method)).toEqual(['GET', 'POST', 'GET']);
});

test('switching topics aborts a pending upload, retains its original key, ignores late success, and GET404 cannot unlock it', async () => {
  const late = deferred<Response>(); let original = ''; let signal!: AbortSignal;
  const fetcher = installFetch((path, init) => {
    if (path.endsWith('/collection-policy')) return response({ policy: local });
    if (path.includes('/source-uploads/')) { original = path.split('/').pop()!; signal = init.signal!; return late.promise; }
    if (path.includes('/collections/by-key/')) return response({ error: { code: 'not_found' } }, 404);
  });
  render(<App />); connect(); await chooseTopic(); await screen.findByText('精确主机：无');
  uploadFile(); fireEvent.click(button('提交采集资料'));
  await act(async () => {});
  expect(original).toMatch(/^source-/);
  await chooseTopic('主题乙'); expect(signal.aborted).toBe(true);
  await act(async () => late.resolve(response({ job: complete }, 202)));
  expect(screen.queryByText('索引已完成，可检索本次资料')).toBe(null);
  await chooseTopic('主题甲');
  expect((screen.getByLabelText('采集恢复 key') as HTMLInputElement).value).toBe(original);
  fireEvent.click(button('仅查询原采集任务'));
  await screen.findByText(/404 也不能证明原提交未发生/);
  expect(button('提交采集资料').disabled).toBe(true);
  expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(1);
  expect(fetcher.mock.calls.some(([path, init]) => path === `/v1/topics/topic-a/collections/by-key/${original}` && init.method === 'GET' && init.body === undefined)).toBe(true);
});

test.each(['late success', 'late failure'] as const)('hiding manual by-key recovery cancels and ignores %s until explicit retry', async outcome => {
  const key = 'manual-recovery-key';
  let resolveLate!: (value: Response) => void; let rejectLate!: (reason: unknown) => void;
  const late = new Promise<Response>((resolve, reject) => { resolveLate = resolve; rejectLate = reject; });
  const retry = deferred<Response>();
  let signal!: AbortSignal; let retrySignal!: AbortSignal; let reads = 0;
  const changed = vi.fn();
  const fetcher = installFetch((path, init) => {
    if (path.endsWith('/collection-policy')) return response({ policy: local });
    if (path.endsWith(`/collections/by-key/${key}`)) {
      reads++;
      if (reads === 1) { signal = init.signal!; return late; }
      retrySignal = init.signal!; return retry.promise;
    }
  });
  const api = new Api('synthetic-source-token', vi.fn());
  render(<SourcePanel api={api} topicId="topic-a" onFactsChanged={changed} />);
  await screen.findByText('精确主机：无');
  recover(key);
  await waitFor(() => expect(reads).toBe(1));
  expect(api.collectionKeys.get('topic-a')).toBe(key);
  expect(signal.aborted).toBe(false);

  policyPageVisibility(true);
  expect(signal.aborted).toBe(true);
  expect(api.collectionKeys.get('topic-a')).toBe(key);
  expect(button('仅查询原采集任务').disabled).toBe(true);
  policyPageVisibility(false);
  await screen.findByText(/页面切到后台时已暂停本次恢复查询/);
  expect((screen.getByLabelText('采集恢复 key') as HTMLInputElement).value).toBe(key);
  expect(button('仅查询原采集任务').disabled).toBe(false);
  expect(reads).toBe(1);

  fireEvent.click(button('仅查询原采集任务'));
  await waitFor(() => expect(reads).toBe(2));
  expect(retrySignal.aborted).toBe(false);
  expect(button('仅查询原采集任务').disabled).toBe(true);
  await act(async () => {
    if (outcome === 'late success') resolveLate(response({ job: complete }));
    else rejectLate(new TypeError('synthetic late failure'));
  });
  expect(screen.queryByRole('heading', { name: '索引已完成，可检索本次资料' })).toBeNull();
  expect(screen.getByText(/页面切到后台时已暂停本次恢复查询/)).toBeTruthy();
  expect(api.collectionKeys.get('topic-a')).toBe(key);
  expect(button('仅查询原采集任务').disabled).toBe(true);
  expect(screen.queryByRole('alert')).toBeNull();
  expect(changed).not.toHaveBeenCalled();
  expect(reads).toBe(2);

  await act(async () => retry.resolve(response({ job: complete })));
  await screen.findByRole('heading', { name: '索引已完成，可检索本次资料' });
  expect(reads).toBe(2);
  expect(api.collectionKeys.has('topic-a')).toBe(false);
  expect(changed).toHaveBeenCalledTimes(1);
  expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(0);
});

test('a historical successful task cannot unlock a newer unknown key or change its GET target', async () => {
  let posts = 0; let newer = '';
  const { fetcher, api, changed } = await mount(path => {
    if (path.includes('/collections/by-key/old-success')) return response({ job: complete });
    if (path.includes('/source-uploads/')) { posts++; newer = path.split('/').pop()!; return Promise.reject(new TypeError('offline')); }
    if (path.includes('/collections/by-key/')) return response({ error: { code: 'not_found' } }, 404);
  });
  recover('old-success'); await screen.findByRole('heading', { name: '索引已完成，可检索本次资料' });
  expect(changed).toHaveBeenCalledTimes(1);
  uploadFile(); fireEvent.click(button('提交采集资料'));
  await screen.findByText(/提交未确认，未自动重发/);
  fireEvent.change(screen.getByLabelText('采集恢复 key'), { target: { value: 'old-success' } });
  fireEvent.click(button('仅查询原采集任务'));
  await screen.findByText(/404 也不能证明原提交未发生/);
  expect(api.collectionKeys.get('topic-a')).toBe(newer);
  expect((screen.getByLabelText('采集恢复 key') as HTMLInputElement).value).toBe(newer);
  expect(fetcher.mock.calls.filter(([path]) => String(path).endsWith('/old-success'))).toHaveLength(1);
  expect(posts).toBe(1); expect(changed).toHaveBeenCalledTimes(1); expect(button('提交采集资料').disabled).toBe(true);
});

test('collection polling is serial; collection success waits for index complete before facts notification', async () => {
  const first = deferred<Response>(); let reads = 0;
  const { changed, fetcher } = await mount(path => {
    if (path.includes('/source-uploads/')) return response({ job: indexing }, 202);
    if (path.endsWith(`/collections/${taskId}`)) { reads++; return reads === 1 ? first.promise : response({ job: complete }); }
  });
  vi.useFakeTimers();
  uploadFile(); fireEvent.click(button('提交采集资料'));
  await act(async () => {});
  expect(screen.getByRole('heading', { name: /采集完成，索引排队中/ })).toBeTruthy(); expect(changed).not.toHaveBeenCalled();
  await act(async () => { await vi.advanceTimersByTimeAsync(20_000); });
  expect(reads).toBe(1); expect(changed).not.toHaveBeenCalled();
  await act(async () => first.resolve(response({ job: { ...indexing, phase: 'index_running', index: { ...importJob, state: 'running' } } })));
  expect(changed).not.toHaveBeenCalled();
  await act(async () => { await vi.advanceTimersByTimeAsync(2000); });
  expect(reads).toBe(2); expect(changed).toHaveBeenCalledTimes(1);
  expect(screen.getByRole('heading', { name: '索引已完成，可检索本次资料' })).toBeTruthy();
  await act(async () => { await vi.advanceTimersByTimeAsync(100_000); });
  expect(reads).toBe(2); expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(1);
});

test('poll failures use bounded backoff and stop; no repeated POST', async () => {
  let reads = 0;
  const { fetcher } = await mount(path => {
    if (path.includes('/source-uploads/')) return response({ job: queued }, 202);
    if (path.endsWith(`/collections/${taskId}`)) { reads++; return Promise.reject(new TypeError('offline')); }
  });
  vi.useFakeTimers();
  uploadFile(); fireEvent.click(button('提交采集资料')); await act(async () => {});
  await act(async () => { await vi.advanceTimersByTimeAsync(100_000); });
  expect(reads).toBe(5); expect(screen.getByRole('alert').textContent).toContain('自动查询已停止');
  await act(async () => { await vi.advanceTimersByTimeAsync(300_000); }); expect(reads).toBe(5);
  expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(1);
});

test.each([
  ['index_failed', { ...importJob, state: 'failed', error_code: 'input_invalid' }, '索引失败，资料尚不可检索'],
  ['index_stale', { ...complete.index!, result_current: false }, '索引结果已过期，请刷新当前资料'],
] as const)('terminal %s is clear and never notifies success', async (phase, index, heading) => {
  const { changed } = await mount(path => path.includes('/source-uploads/') ? response({ job: { ...indexing, phase, index } }, 202) : undefined);
  uploadFile(); fireEvent.click(button('提交采集资料')); await screen.findByRole('heading', { name: heading });
  expect(changed).not.toHaveBeenCalled();
  if (phase === 'index_failed') expect(screen.getByRole('alert').textContent).toContain('64 KiB / 64 块');
});

test('cancel sends one empty POST for the collection, keeps the lock until child index is terminal', async () => {
  let cancelled = false;
  const { fetcher, changed, api } = await mount((path, init) => {
    if (path.includes('/source-uploads/')) return response({ job: indexing }, 202);
    if (path.endsWith('/cancel') && init.method === 'POST') { cancelled = true; return response({ cancelled: true }); }
    if (path.endsWith(`/collections/${taskId}`)) return response({ job: cancelled ? { ...indexing, phase: 'index_cancelled', index: { ...importJob, state: 'cancelled', error_code: 'cancelled' } } : indexing });
  });
  vi.useFakeTimers();
  uploadFile(); fireEvent.click(button('提交采集资料')); await act(async () => {});
  fireEvent.click(button('取消采集及未完成索引'));
  await act(async () => {});
  expect(screen.getByText(/已请求取消采集及未完成的子索引/)).toBeTruthy();
  const cancel = fetcher.mock.calls.find(([path]) => String(path).endsWith('/cancel'))!;
  expect(cancel[0]).toBe(`/v1/topics/topic-a/collections/${taskId}/cancel`);
  expect(cancel[1].body).toBeUndefined(); expect(cancel[1].headers).toEqual({ Authorization: 'Bearer synthetic-source-token' });
  expect(api.collectionKeys.has('topic-a')).toBe(true);
  await act(async () => { await vi.advanceTimersByTimeAsync(2000); });
  expect(screen.getByRole('heading', { name: '索引已取消，未发布本次结果' })).toBeTruthy();
  expect(api.collectionKeys.has('topic-a')).toBe(false); expect(changed).not.toHaveBeenCalled();
  expect(fetcher.mock.calls.filter(([path]) => String(path).endsWith('/cancel'))).toHaveLength(1);
});

test('switching provenance aborts previous read; title is plain text and an old-version 404 clears displayed metadata', async () => {
  const old = deferred<Response>(); let first = true; let stale = false; let oldSignal!: AbortSignal;
  const index = { ...complete.index!, inputs: [...importJob.inputs, { ...importJob.inputs[0], source_id: 'source-two' }] };
  const { fetcher } = await mount((path, init) => {
    if (path.includes('/collections/by-key/')) return response({ job: { ...complete, index } });
    if (path.includes('/provenance?')) {
      if (first) { first = false; oldSignal = init.signal!; return old.promise; }
      if (stale) return response({ error: { code: 'not_found' } }, 404);
      return response({ provenance });
    }
  });
  recover('complete-key'); await screen.findByRole('heading', { name: '索引已完成，可检索本次资料' });
  fireEvent.click(button('查看原始来源 · source-one'));
  fireEvent.click(button('查看原始来源 · source-two')); expect(oldSignal.aborted).toBe(true);
  await screen.findByText(provenance.title);
  expect(document.querySelector('.source-provenance img, .source-provenance script, .source-provenance a')).toBe(null);
  await act(async () => old.resolve(response({ provenance: { ...provenance, title: 'LATE_PRIVATE_TITLE' } })));
  expect(document.body.textContent).not.toContain('LATE_PRIVATE_TITLE');
  stale = true; fireEvent.click(button('查看原始来源 · source-two'));
  expect(screen.queryByText(provenance.title)).toBe(null);
  await screen.findByText(/旧溯源信息已清除/);
  expect(screen.queryByText(provenance.original_uri)).toBe(null);
  const calls = fetcher.mock.calls.filter(([path]) => String(path).includes('/provenance?'));
  expect(calls[1][0]).toBe(`/v1/topics/topic-a/sources/source-two/provenance?version_sha256=${digest}`);
});

test('initially hidden provenance waits for a manual click after returning to the page', async () => {
  policyPageVisibility(true);
  const fetcher = installFetch(path => {
    if (path.includes('/collections/by-key/')) return response({ job: complete });
    if (path.includes('/provenance?')) return response({ provenance });
  });
  const api = new Api('synthetic', vi.fn());
  render(<SourcePanel api={api} topicId="topic-a" onFactsChanged={vi.fn()} />);
  recover('complete-key');
  await screen.findByRole('heading', { name: '索引已完成，可检索本次资料' });
  expect(fetcher.mock.calls.filter(([path]) => String(path).includes('/provenance?'))).toHaveLength(0);

  policyPageVisibility(false);
  expect(fetcher.mock.calls.filter(([path]) => String(path).includes('/provenance?'))).toHaveLength(0);
  expect(screen.getByText(/页面已恢复，来源信息已清除/)).toBeTruthy();
  fireEvent.click(button('查看原始来源 · source-one'));
  await screen.findByText(provenance.title);
  expect(fetcher.mock.calls.filter(([path]) => String(path).includes('/provenance?'))).toHaveLength(1);
});

test('initially hidden provenance syncs a pre-subscription return without auto-reading', async () => {
  policyPageVisibility(true);
  const fetcher = installFetch(path => {
    if (path.includes('/collections/by-key/')) return response({ job: complete });
    if (path.includes('/provenance?')) return response({ provenance });
  });
  render(<RestorePageInLayout api={new Api('synthetic', vi.fn())} />);
  recover('complete-key');
  await screen.findByRole('heading', { name: '索引已完成，可检索本次资料' });

  expect(screen.getByText(/页面已恢复，来源信息已清除/)).toBeTruthy();
  expect(fetcher.mock.calls.filter(([path]) => String(path).includes('/provenance?'))).toHaveLength(0);
  fireEvent.click(button('查看原始来源 · source-one'));
  await screen.findByText(provenance.title);
  expect(fetcher.mock.calls.filter(([path]) => String(path).includes('/provenance?'))).toHaveLength(1);
});

test.each(['late success', 'late failure'] as const)('hiding cancels provenance GET and rejects its %s after return', async outcome => {
  let reads = 0;
  let resolveLate!: (value: Response) => void;
  let rejectLate!: (reason: unknown) => void;
  let lateSignal!: AbortSignal;
  const { fetcher } = await mount((path, init) => {
    if (path.includes('/collections/by-key/')) return response({ job: complete });
    if (path.includes('/provenance?')) {
      reads++;
      if (reads === 1) return response({ provenance });
      if (reads === 2) {
        lateSignal = init.signal!;
        return new Promise<Response>((resolve, reject) => { resolveLate = resolve; rejectLate = reject; });
      }
      return response({ provenance: { ...provenance, title: 'CURRENT_TITLE' } });
    }
  });
  recover('complete-key');
  await screen.findByRole('heading', { name: '索引已完成，可检索本次资料' });
  fireEvent.click(button('查看原始来源 · source-one'));
  await screen.findByText(provenance.title);

  policyPageVisibility(true);
  expect(screen.queryByText(provenance.title)).toBeNull();
  expect(screen.queryByText(provenance.original_uri)).toBeNull();
  expect(screen.queryByText(/正在核对 source-one 的来源版本/)).toBeNull();
  policyPageVisibility(false);
  expect(screen.getByText(/页面已恢复，来源信息已清除/)).toBeTruthy();
  expect(reads).toBe(1);

  fireEvent.click(button('查看原始来源 · source-one'));
  await screen.findByText(/正在核对 source-one 的来源版本/);
  policyPageVisibility(true);
  expect(lateSignal.aborted).toBe(true);
  expect(screen.queryByText(/正在核对 source-one 的来源版本/)).toBeNull();
  policyPageVisibility(false);
  expect(reads).toBe(2);
  if (outcome === 'late success') {
    await act(async () => resolveLate(response({ provenance: { ...provenance, title: 'LATE_PRIVATE_TITLE' } })));
  } else {
    await act(async () => rejectLate(new Error('synthetic late failure')));
  }
  expect(screen.queryByText('LATE_PRIVATE_TITLE')).toBeNull();
  expect(screen.queryByText(provenance.title)).toBeNull();
  expect(screen.queryByRole('alert')).toBeNull();
  expect(screen.getByText(/页面已恢复，来源信息已清除/)).toBeTruthy();
  expect(reads).toBe(2);

  fireEvent.click(button('查看原始来源 · source-one'));
  await screen.findByText('CURRENT_TITLE');
  expect(reads).toBe(3);
  expect(fetcher.mock.calls.filter(([path]) => String(path).includes('/provenance?'))).toHaveLength(3);
});

test('hiding clears a provenance error and unmount still aborts an active read', async () => {
  const late = deferred<Response>();
  let signal!: AbortSignal;
  let reads = 0;
  const { unmount } = await mount((path, init) => {
    if (path.includes('/collections/by-key/')) return response({ job: complete });
    if (path.includes('/provenance?')) {
      if (++reads === 1) return response({ error: { code: 'storage_unavailable' } }, 503);
      signal = init.signal!;
      return late.promise;
    }
  });
  recover('complete-key');
  await screen.findByRole('heading', { name: '索引已完成，可检索本次资料' });
  fireEvent.click(button('查看原始来源 · source-one'));
  await screen.findByRole('alert');
  policyPageVisibility(true);
  expect(screen.queryByRole('alert')).toBeNull();
  policyPageVisibility(false);
  expect(screen.getByText(/页面已恢复，来源信息已清除/)).toBeTruthy();

  fireEvent.click(button('查看原始来源 · source-one'));
  await screen.findByText(/正在核对 source-one 的来源版本/);
  unmount();
  expect(signal.aborted).toBe(true);
  await act(async () => late.resolve(response({ provenance })));
});

test('unknown policy write disables collection until explicit GET verifies authorization; no replay', async () => {
  const { fetcher } = await mount((path, init) => path.endsWith('/collection-policy') && init.method === 'POST' ? Promise.reject(new TypeError('offline')) : undefined);
  fireEvent.click(screen.getByText('网页采集授权（默认仅本地）'));
  fireEvent.click(button('保存仅本地（撤销网页授权）'));
  await screen.findByText(/授权结果尚未确认/);
  uploadFile(); expect(button('提交采集资料').disabled).toBe(true);
  fireEvent.click(button('读取当前采集授权')); await screen.findByText('精确主机：无');
  expect(button('提交采集资料').disabled).toBe(false);
  expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(1);
});

test.each(['content_limit', 'no_text', 'encrypted_pdf', 'host_denied', 'authorization_required'])('source failure %s provides understandable feedback and retains its key', async code => {
  const { api } = await mount(path => path.includes('/source-uploads/') ? response({ error: { code } }, code === 'content_limit' ? 413 : 422) : undefined);
  uploadFile(); fireEvent.click(button('提交采集资料')); await screen.findByText(/提交未确认，未自动重发/);
  expect(screen.getByRole('alert').textContent).not.toContain(code);
  expect(api.collectionKeys.has('topic-a')).toBe(true);
});

test('malformed collection receipt cannot release unknown lock or show success', async () => {
  const { changed, api } = await mount(path => path.includes('/source-uploads/') ? response({ job: { ...complete, index: { ...complete.index!, result_current: 'yes' } } }, 202) : undefined);
  uploadFile(); fireEvent.click(button('提交采集资料')); await screen.findByText(/提交未确认，未自动重发/);
  expect(api.collectionKeys.has('topic-a')).toBe(true); expect(changed).not.toHaveBeenCalled();
  expect(screen.queryByRole('heading', { name: '索引已完成，可检索本次资料' })).toBe(null);
});

test('unmount aborts poll and suppresses late completion, and logout clears collection keys without storage writes', async () => {
  const late = deferred<Response>(); let signal!: AbortSignal;
  const storage = vi.spyOn(Storage.prototype, 'setItem');
  const { api, changed, unmount } = await mount((path, init) => {
    if (path.includes('/source-uploads/')) return response({ job: queued }, 202);
    if (path.endsWith(`/collections/${taskId}`)) { signal = init.signal!; return late.promise; }
  });
  vi.useFakeTimers();
  uploadFile(); fireEvent.click(button('提交采集资料')); await act(async () => {});
  await act(async () => { await vi.advanceTimersByTimeAsync(2000); });
  unmount(); expect(signal.aborted).toBe(true); expect(api.collectionKeys.has('topic-a')).toBe(true);
  api.dispose(); expect(api.collectionKeys.size).toBe(0);
  await act(async () => late.resolve(response({ job: complete })));
  expect(changed).not.toHaveBeenCalled(); expect(storage).not.toHaveBeenCalled();
});

test('strict runtime contracts reject malformed policies, indexes, phases, provenance and envelopes', () => {
  expect(isPolicy(local)).toBe(true); expect(isPolicy(progressive())).toBe(true);
  expect(isPolicy({ ...progressive(), allowed_hosts: ['0xface'] })).toBe(true);
  expect(isPolicy({ ...progressive(), allowed_hosts: ['xn--bcher-kva.example.org'] })).toBe(true);
  expect(isPolicy({ ...progressive(), allowed_hosts: ['xn--lsa.example'] })).toBe(true);
  for (const value of [{ ...local, revision: '1' }, { ...local, max_sources: 6 }, { ...local, network_authorized: true }, { ...progressive(), allowed_hosts: ['*.example.org'] }, { ...progressive(), allowed_hosts: ['localhost'] }, { ...progressive(), allowed_hosts: ['xn--a.example'] }, { ...progressive(), allowed_hosts: ['xn--fa-hia.example'] }, { ...local, extra: true }, { ...progressive(), expires_at: 'yesterday' }]) expect(isPolicy(value)).toBe(false);
  expect(isImportJob(importJob)).toBe(true); expect(isCollectionJob(queued)).toBe(true); expect(isCollectionJob(complete)).toBe(true);
  for (const value of [{ ...queued, request_count: 21 }, { ...queued, error_code: 'invented_failure' }, { ...queued, source_ids: ['source-one', 'source-one'] }, { ...queued, phase: 'complete' }, { ...complete, index: null }, { ...complete, index: { ...complete.index!, error_code: 'invented_failure' } }, { ...complete, index: { ...complete.index!, inputs: [{ ...importJob.inputs[0], raw_size: '12' }] } }, { ...queued, task_id: 'not-uuid' }]) expect(isCollectionJob(value)).toBe(false);
  expect(isProvenance(provenance)).toBe(true);
  for (const value of [{ ...provenance, raw_size: -1 }, { ...provenance, media_type: 'application/javascript' }, { ...provenance, original_uri: 'javascript:alert(1)' }, { ...provenance, fetched_at: 'invalid' }, { ...provenance, parser_version: 'not\nprintable' }, { ...provenance, title: 'x'.repeat(201) }, { ...provenance, page_count: 201 }, { ...provenance, raw_sha256: 'bad' }, { ...provenance, raw: 'private-body' }]) expect(isProvenance(value)).toBe(false);
  expect(() => envelope({ job: queued, extra: true }, 'job', isCollectionJob)).toThrow('invalid_response');
  expect(() => cancelledResponse({ cancelled: 'true' })).toThrow('invalid_response');
});

test('URL and exact-host validation rejects implicit authorization, malformed targets and duplicate IDs', () => {
  expect(canonicalHost('DOCS.example.org')).toBe('docs.example.org');
  for (const host of ['*.example.org', 'https://example.org', 'example.org:443', 'localhost', 'app.localhost', '127.0.0.1', '[::1]', 'user@example.org', 'docs%2Eexample.org']) expect(canonicalHost(host)).toBe(null);
  for (const url of ['http://example.org', 'https://example.org:443/a', 'https://user:pw@example.org', 'https://example.org/#x', 'https://127.0.0.1/', 'https://example.org/\\bad']) expect(specifiedUrl(url)).toBe(null);
  expect(parseTargets('one https://example.org/a?chosen=1')).toEqual([{ source_id: 'one', url: 'https://example.org/a?chosen=1' }]);
  for (const input of ['', 'https://example.org', 'one https://example.org\none https://example.org/other', Array.from({ length: 6 }, (_, i) => `id${i} https://example.org/${i}`).join('\n')]) expect(parseTargets(input)).toBe(null);
});

test('authorization naturally expires and does not authorize a subdomain or automatically extend itself', async () => {
  vi.useFakeTimers();
  const policy = { ...progressive(), expires_at: new Date(Date.now() + 5000).toISOString() };
  const { fetcher } = await mount(undefined, policy);
  fireEvent.click(button('指定 HTTPS 网址'));
  fireEvent.change(screen.getByLabelText(/指定网址（每行/), { target: { value: 'one https://sub.docs.example.org/file' } });
  expect(button('提交采集资料').disabled).toBe(true);
  fireEvent.change(screen.getByLabelText(/指定网址（每行/), { target: { value: 'one https://docs.example.org/file' } });
  expect(button('提交采集资料').disabled).toBe(false);
  await act(async () => { await vi.advanceTimersByTimeAsync(5001); });
  expect(button('提交采集资料').disabled).toBe(true);
  expect(fetcher.mock.calls).toHaveLength(1); expect(fetcher.mock.calls[0][1].method).toBe('GET');
});

test('malformed or unconfirmed policy never enables collection, and invalid hosts or TTL never save', async () => {
  const fetcher = installFetch(path => path.endsWith('/collection-policy') ? response({ policy: { ...local, network_authorized: 'true' } }) : undefined);
  const view = render(<SourcePanel api={new Api('synthetic', vi.fn())} topicId="topic-a" onFactsChanged={vi.fn()} />);
  await act(async () => {}); uploadFile(); expect(button('提交采集资料').disabled).toBe(true);
  expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(0); view.unmount();
  await mount(); fireEvent.click(screen.getByText('网页采集授权（默认仅本地）'));
  fireEvent.change(screen.getByLabelText('采集模式'), { target: { value: 'progressive' } });
  for (const [hosts, ttl] of [['*.example.org', '600'], ['docs.example.org\ndocs.example.org', '600'], ['docs.example.org', '0'], ['docs.example.org', '86401'], ['docs.example.org', '1e3']]) {
    fireEvent.change(screen.getByLabelText(/精确主机（每行/), { target: { value: hosts } });
    fireEvent.change(screen.getByLabelText(/授权有效秒数/), { target: { value: ttl } });
    fireEvent.click(screen.getByRole('checkbox'));
    expect(button('保存明确的网页采集授权').disabled).toBe(true);
  }
});

test('late successful policy from an abandoned topic cannot enable its replacement', async () => {
  const late = deferred<Response>(); let signal!: AbortSignal;
  installFetch((path, init) => {
    if (path === '/v1/topics/topic-a/collection-policy') { signal = init.signal!; return late.promise; }
    if (path.endsWith('/collection-policy')) return response({ policy: local });
  });
  const api = new Api('synthetic', vi.fn()); const changed = vi.fn();
  const view = render(<SourcePanel api={api} topicId="topic-a" onFactsChanged={changed} />);
  view.rerender(<SourcePanel api={api} topicId="topic-b" onFactsChanged={changed} />);
  await screen.findByText('精确主机：无'); expect(signal.aborted).toBe(true);
  await act(async () => late.resolve(response({ policy: progressive() })));
  fireEvent.click(button('指定 HTTPS 网址'));
  fireEvent.change(screen.getByLabelText(/指定网址（每行/), { target: { value: 'one https://docs.example.org/file' } });
  expect(button('提交采集资料').disabled).toBe(true); expect(screen.queryByText(/当前渐进式网页授权有效/)).toBe(null);
  expect(screen.getByRole('status', { name: '当前采集授权' }).textContent).toContain('当前仅使用本机资料');
});

test('unrelated task returned by a poll cannot release the pending key', async () => {
  const { api, changed } = await mount(path => {
    if (path.includes('/source-uploads/')) return response({ job: queued }, 202);
    if (path.endsWith(`/collections/${taskId}`)) return response({ job: { ...complete, task_id: otherId } });
  });
  vi.useFakeTimers(); uploadFile(); fireEvent.click(button('提交采集资料')); await act(async () => {});
  await act(async () => { await vi.advanceTimersByTimeAsync(2000); });
  expect(api.collectionKeys.has('topic-a')).toBe(true); expect(changed).not.toHaveBeenCalled();
  expect(screen.getByRole('alert').textContent).toContain('自动查询已停止');
});

test('unknown cancellation keeps its key, stops polling, and is never automatically retried', async () => {
  const { api, fetcher } = await mount(path => {
    if (path.includes('/source-uploads/')) return response({ job: indexing }, 202);
    if (path.endsWith('/cancel')) return Promise.reject(new TypeError('offline'));
  });
  vi.useFakeTimers(); uploadFile(); fireEvent.click(button('提交采集资料')); await act(async () => {});
  fireEvent.click(button('取消采集及未完成索引')); await act(async () => {});
  expect(screen.getByRole('alert').textContent).toContain('取消结果未知');
  await act(async () => { await vi.advanceTimersByTimeAsync(300_000); });
  expect(api.collectionKeys.has('topic-a')).toBe(true);
  expect(fetcher.mock.calls.filter(([path]) => String(path).endsWith('/cancel'))).toHaveLength(1);
  expect(fetcher.mock.calls.filter(([path]) => String(path).endsWith(`/collections/${taskId}`))).toHaveLength(0);
});

test('upload 401 exits and erases authenticated source UI and key before a new session', async () => {
  let unauthorized = true;
  installFetch(path => {
    if (path.endsWith('/collection-policy')) return response({ policy: local });
    if (path.includes('/source-uploads/')) return unauthorized ? response({ error: { code: 'unauthorized' } }, 401) : response({ job: queued }, 202);
  });
  render(<App />); connect(); await chooseTopic(); await screen.findByText('精确主机：无');
  uploadFile('PRIVATE_FILENAME.pdf'); fireEvent.click(button('提交采集资料'));
  await screen.findByText('凭据无效或已过期，连接已退出，页面状态已清空。');
  expect(document.body.textContent).not.toContain('PRIVATE_FILENAME');
  unauthorized = false; connect('second-synthetic'); await chooseTopic(); await screen.findByText('精确主机：无');
  expect((screen.getByLabelText('采集恢复 key') as HTMLInputElement).value).toBe('');
  uploadFile(); expect(button('提交采集资料').disabled).toBe(false);
});

test('a provenance response with the wrong version is rejected and cannot display metadata', async () => {
  await mount(path => {
    if (path.includes('/collections/by-key/')) return response({ job: complete });
    if (path.includes('/provenance?')) return response({ provenance: { ...provenance, version_sha256: 'b'.repeat(64) } });
  });
  recover('complete-key'); await screen.findByRole('heading', { name: '索引已完成，可检索本次资料' });
  fireEvent.click(button('查看原始来源 · source-one')); await screen.findByRole('alert');
  expect(screen.queryByText(provenance.title)).toBe(null);
});

test.each([
  ['cancelled', 'cancelled', '采集已取消', '任务已取消'],
  ['lease_expired', 'failed', '采集失败', '任务运行中断或执行期限已过'],
] as const)('original-key recovery accepts SQL terminal %s, explains it and releases only that pending key', async (code, state, heading, feedback) => {
  const terminal: CollectionJob = { ...queued, state, phase: state, error_code: code };
  expect(isCollectionJob(terminal)).toBe(true);
  let key = '';
  const { api, changed, fetcher } = await mount(path => {
    if (path.includes('/source-uploads/')) { key = path.split('/').pop()!; return Promise.reject(new TypeError('disconnected after write')); }
    if (path.includes('/collections/by-key/')) return response({ job: terminal });
  });
  uploadFile(); fireEvent.click(button('提交采集资料')); await screen.findByText(/提交未确认，未自动重发/);
  expect(api.collectionKeys.get('topic-a')).toBe(key);
  fireEvent.click(button('仅查询原采集任务'));
  await screen.findByRole('heading', { name: heading });
  expect(screen.getByRole('alert').textContent).toContain(feedback);
  expect(screen.getByRole('alert').textContent).not.toContain('响应格式不可用');
  expect(api.collectionKeys.has('topic-a')).toBe(false); expect(changed).not.toHaveBeenCalled();
  uploadFile(); expect(button('提交采集资料').disabled).toBe(false);
  expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(1);
  expect(fetcher.mock.calls.some(([path, init]) => path === `/v1/topics/topic-a/collections/by-key/${key}` && init.method === 'GET')).toBe(true);
});

test.each(['true', 'false', 'unknown'] as const)('cancel %s stays query-only through recovery, topic switches and remount until the matching terminal', async outcome => {
  let terminal = false;
  const cancelled: CollectionJob = { ...queued, state: 'cancelled', phase: 'cancelled', error_code: 'cancelled' };
  const { api, fetcher, changed, rerender, unmount } = await mount(path => {
    if (path.endsWith('/cancel')) return outcome === 'unknown' ? Promise.reject(new TypeError('lost cancellation reply')) : response({ cancelled: outcome === 'true' });
    if (path.includes('/source-uploads/')) return response({ job: queued }, 202);
    if (path.includes('/by-key/')) return response({ job: terminal ? cancelled : queued });
  });
  vi.useFakeTimers();
  uploadFile(); fireEvent.click(button('提交采集资料')); await act(async () => {});
  const original = api.collectionKeys.get('topic-a')!;
  fireEvent.click(button('取消采集及未完成索引')); await act(async () => {});
  if (outcome === 'unknown') expect(screen.getByRole('alert').textContent).toContain('取消结果未知');
  else expect(screen.getByText(outcome === 'true' ? /已请求取消采集及未完成的子索引/ : /取消未生效/)).toBeTruthy();
  const assertQueryOnly = () => {
    expect(button('取消采集及未完成索引').disabled).toBe(true);
    fireEvent.click(button('取消采集及未完成索引'));
    expect(api.collectionKeys.get('topic-a')).toBe(original);
    expect(button('提交采集资料').disabled).toBe(true);
    expect(fetcher.mock.calls.filter(([path]) => path === `/v1/topics/topic-a/collections/${taskId}/cancel`)).toHaveLength(1);
  };
  assertQueryOnly();
  fireEvent.click(button('仅查询原采集任务')); await act(async () => {}); assertQueryOnly();
  // The same UUID in another topic is independent; cancelling it must still work.
  rerender(<SourcePanel api={api} topicId="topic-b" onFactsChanged={changed} />); await act(async () => {});
  uploadFile(); fireEvent.click(button('提交采集资料')); await act(async () => {});
  expect(button('取消采集及未完成索引').disabled).toBe(false);
  fireEvent.click(button('取消采集及未完成索引')); await act(async () => {});
  const otherKey = api.collectionKeys.get('topic-b')!;
  expect(fetcher.mock.calls.filter(([path]) => path === `/v1/topics/topic-b/collections/${taskId}/cancel`)).toHaveLength(1);
  rerender(<SourcePanel api={api} topicId="topic-a" onFactsChanged={changed} />); await act(async () => {});
  expect(screen.queryByRole('button', { name: '取消采集及未完成索引' })).toBe(null);
  fireEvent.click(button('仅查询原采集任务')); await act(async () => {}); assertQueryOnly();
  unmount();
  render(<SourcePanel api={api} topicId="topic-a" onFactsChanged={changed} />); await act(async () => {});
  fireEvent.click(button('仅查询原采集任务')); await act(async () => {}); assertQueryOnly();
  expect(fetcher.mock.calls.filter(([path]) => path === `/v1/topics/topic-a/collections/by-key/${original}`)).toHaveLength(3);
  terminal = true;
  fireEvent.click(button('仅查询原采集任务')); await act(async () => {});
  expect(screen.getByRole('heading', { name: '采集已取消' })).toBeTruthy();
  expect(api.collectionKeys.has('topic-a')).toBe(false);
  expect(api.collectionTask('topic-a', original)).toEqual({ id: taskId, cancelRequested: false });
  expect(api.collectionKeys.get('topic-b')).toBe(otherKey);
  expect(api.collectionTask('topic-b', otherKey)?.cancelRequested).toBe(true);
  expect(changed).not.toHaveBeenCalled();
  uploadFile(); expect(button('提交采集资料').disabled).toBe(false);
  fireEvent.click(button('提交采集资料')); await act(async () => {});
  expect(button('取消采集及未完成索引').disabled).toBe(false);
  fireEvent.click(button('取消采集及未完成索引')); await act(async () => {});
  expect(fetcher.mock.calls.filter(([path]) => path === `/v1/topics/topic-a/collections/${taskId}/cancel`)).toHaveLength(2);
  api.dispose();
});

test('an in-flight cancellation retains its marker across unmount and rejects a late reply', async () => {
  const late = deferred<Response>(); let signal!: AbortSignal;
  const { api, fetcher, changed, unmount } = await mount((path, init) => {
    if (path.includes('/source-uploads/') || path.includes('/by-key/')) return response({ job: queued });
    if (path.endsWith('/cancel')) { signal = init.signal!; return late.promise; }
  });
  uploadFile(); fireEvent.click(button('提交采集资料')); await act(async () => {});
  const key = api.collectionKeys.get('topic-a')!;
  fireEvent.click(button('取消采集及未完成索引')); unmount();
  expect(signal.aborted).toBe(true);
  render(<SourcePanel api={api} topicId="topic-a" onFactsChanged={changed} />); await act(async () => {});
  fireEvent.click(button('仅查询原采集任务')); await act(async () => {});
  await act(async () => late.resolve(response({ cancelled: false })));
  expect(button('取消采集及未完成索引').disabled).toBe(true);
  fireEvent.click(button('取消采集及未完成索引'));
  expect(fetcher.mock.calls.filter(([path]) => String(path).endsWith('/cancel'))).toHaveLength(1);
  expect(api.collectionKeys.get('topic-a')).toBe(key); expect(changed).not.toHaveBeenCalled();
  api.dispose();
});

test.each(['mounted', 'topic-switch', 'remount'] as const)('known UUID rejects repeated wrong historical terminals after %s, then accepts its own terminal', async lifetime => {
  let recovery: CollectionJob = { ...complete, task_id: otherId };
  const { api, changed, fetcher, rerender, unmount } = await mount(path => {
    if (path.includes('/source-uploads/')) return response({ job: queued }, 202);
    if (path.includes('/by-key/')) return response({ job: recovery });
    if (path.endsWith('/cancel')) return response({ cancelled: true });
  });
  uploadFile(); fireEvent.click(button('提交采集资料')); await act(async () => {});
  const original = api.collectionKeys.get('topic-a')!;
  fireEvent.click(button('取消采集及未完成索引')); await act(async () => {});
  if (lifetime === 'topic-switch') {
    rerender(<SourcePanel api={api} topicId="topic-b" onFactsChanged={changed} />); await act(async () => {});
    rerender(<SourcePanel api={api} topicId="topic-a" onFactsChanged={changed} />); await act(async () => {});
  } else if (lifetime === 'remount') {
    unmount(); render(<SourcePanel api={api} topicId="topic-a" onFactsChanged={changed} />); await act(async () => {});
  }
  for (let attempt = 0; attempt < 2; attempt++) {
    fireEvent.click(button('仅查询原采集任务')); await act(async () => {});
    expect(screen.getByRole('alert').textContent).toContain('响应格式不可用');
    expect(screen.queryByRole('heading', { name: '索引已完成，可检索本次资料' })).toBe(null);
    expect(api.collectionKeys.get('topic-a')).toBe(original);
    expect(api.collectionTask('topic-a', original)).toEqual({ id: taskId, cancelRequested: true });
    expect(changed).not.toHaveBeenCalled();
    uploadFile(); expect(button('提交采集资料').disabled).toBe(true);
  }
  recovery = complete;
  fireEvent.click(button('仅查询原采集任务')); await act(async () => {});
  expect(screen.getByRole('heading', { name: '索引已完成，可检索本次资料' })).toBeTruthy();
  expect(api.collectionKeys.has('topic-a')).toBe(false); expect(changed).toHaveBeenCalledTimes(1);
  expect(api.collectionTask('topic-a', original)).toEqual({ id: taskId, cancelRequested: false });
  // A finished key still has a known identity even though its pending lock was released.
  recovery = { ...complete, task_id: otherId };
  recover(original); await act(async () => {});
  expect(screen.getByRole('alert').textContent).toContain('响应格式不可用');
  expect(api.collectionKeys.get('topic-a')).toBe(original); expect(changed).toHaveBeenCalledTimes(1);
  expect(fetcher.mock.calls.filter(([path]) => String(path).includes('/source-uploads/'))).toHaveLength(1);
  api.dispose();
});

test('unknown initial submission learns its UUID from the original key and rejects a later mismatched poll', async () => {
  const { api, changed, fetcher } = await mount(path => {
    if (path.includes('/source-uploads/')) return Promise.reject(new TypeError('lost initial reply'));
    if (path.includes('/by-key/')) return response({ job: queued });
    if (path.endsWith(`/collections/${taskId}`)) return response({ job: { ...complete, task_id: otherId } });
  });
  vi.useFakeTimers(); uploadFile(); fireEvent.click(button('提交采集资料')); await act(async () => {});
  const original = api.collectionKeys.get('topic-a')!;
  expect(api.collectionTask('topic-a', original)).toBeUndefined();
  fireEvent.click(button('仅查询原采集任务')); await act(async () => {});
  expect(screen.getByRole('heading', { name: '采集排队中' })).toBeTruthy();
  expect(api.collectionTask('topic-a', original)?.id).toBe(taskId);
  await act(async () => { await vi.advanceTimersByTimeAsync(2000); });
  expect(screen.getByRole('alert').textContent).toContain('自动查询已停止');
  expect(api.collectionKeys.get('topic-a')).toBe(original); expect(changed).not.toHaveBeenCalled();
  expect(fetcher.mock.calls.filter(([path]) => String(path).includes('/source-uploads/'))).toHaveLength(1);
  api.dispose();
});

test('联网发现只加入草稿，未授权主机不能采集', async () => {
  const target = { source_id: 'web-one', url: 'https://forum.example.org/news' };
  const { fetcher } = await mount(path => path.endsWith('/discovery/search') ? response({
    provider: 'tavily', candidates: [{ ...target, title: '玩家看法', kind: 'community', status: 'keep', reasons: ['主题匹配'], excerpt: '评价' }],
  }) : undefined, progressive());
  fireEvent.click(button('指定 HTTPS 网址'));
  fireEvent.change(screen.getByLabelText('搜索主题'), {target: {value: '星海'}});
  fireEvent.click(screen.getByLabelText(/仅授权本次向 Tavily/));
  fireEvent.click(button('搜索一次'));
  fireEvent.click(await screen.findByRole('button', {name: /添加到网址草稿/}));
  expect((screen.getByLabelText(/指定网址（每行/) as HTMLTextAreaElement).value).toBe('web-one ' + target.url);
  expect(button('提交采集资料').disabled).toBe(true);
  expect(fetcher.mock.calls).toHaveLength(2);
});
