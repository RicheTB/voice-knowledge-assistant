import { act, fireEvent, render, screen } from '@testing-library/react';
import { expect, test, vi } from 'vitest';
import { Api } from './api';
import { App } from './App';
import { SourcePanel } from './SourcePanel';
import type { CollectionJob, CollectionPolicy } from './source-contracts';
import * as upload from './upload-file';
import { chooseTopic, connect, deferred, installFetch, response } from './test-utils';

const local: CollectionPolicy = { mode: 'local_only', allowed_hosts: [], revision: 1, expires_at: null, network_authorized: false, max_sources: 5, max_requests: 20, run_seconds: 600, search_provider: 'not_configured' };
const queued: CollectionJob = { task_id: '11111111-1111-1111-1111-111111111111', state: 'queued', phase: 'queued', request_count: 0, error_code: null, source_ids: ['source-one'], index: null };
const bytes = new Uint8Array([0, 255, 128, 37, 80, 68, 70, 13, 10, 0]);
const button = (name: string) => screen.getByRole('button', { name }) as HTMLButtonElement;
const posts = (fetcher: ReturnType<typeof installFetch>) => fetcher.mock.calls.filter(([, init]) => init.method === 'POST');
function selectFile(name = 'PRIVATE_FILE.pdf') {
  const file = new File([bytes], name, { type: 'application/octet-stream', lastModified: 123 });
  fireEvent.change(screen.getByLabelText('选择采集文件'), { target: { files: [file] } });
  fireEvent.change(screen.getByLabelText('文件来源 ID'), { target: { value: 'source-one' } });
  return file;
}
function readBytes(blob: Blob): Promise<ArrayBuffer> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result as ArrayBuffer);
    reader.onerror = reject;
    reader.readAsArrayBuffer(blob);
  });
}
async function mount(extra?: (path: string, init: RequestInit) => Response | Promise<Response> | undefined) {
  const fetcher = installFetch((path, init) => extra?.(path, init) ?? (path.endsWith('/collection-policy') ? response({ policy: local }) : undefined));
  const api = new Api('synthetic-readiness-token', vi.fn());
  const changed = vi.fn();
  const view = render(<SourcePanel api={api} topicId="topic-a" onFactsChanged={changed} />);
  await screen.findByText('精确主机：无');
  return { api, fetcher, changed, ...view };
}
function controlledReader() {
  let reader!: FileReader;
  let loaded: FileReader['onload'];
  const read = vi.spyOn(FileReader.prototype, 'readAsArrayBuffer').mockImplementation(function (this: FileReader) {
    reader = this; loaded = this.onload;
    Object.defineProperty(this, 'readyState', { configurable: true, value: FileReader.LOADING });
  });
  // Deliberately ignore abort: even a stale captured callback must never send.
  const abort = vi.spyOn(FileReader.prototype, 'abort').mockImplementation(() => {});
  return {
    read, abort,
    complete() {
      Object.defineProperty(reader, 'result', { configurable: true, value: bytes.buffer.slice(0) });
      Object.defineProperty(reader, 'readyState', { configurable: true, value: FileReader.DONE });
      loaded?.call(reader, new ProgressEvent('load') as ProgressEvent<FileReader>);
    },
    fail() { reader.onerror?.call(reader, new ProgressEvent('error') as ProgressEvent<FileReader>); },
  };
}

test.each([['pdf', 'application/pdf'], ['txt', 'text/plain'], ['md', 'text/markdown'], ['html', 'text/html']])('real jsdom read prepares exact binary %s bytes and media, then sends once', async (extension, media) => {
  let pendingAtPost = '';
  const { api, fetcher, changed } = await mount((path, init) => {
    if (path.includes('/source-uploads/')) {
      pendingAtPost = api.collectionKeys.get('topic-a') ?? '';
      expect(path).toBe(`/v1/topics/topic-a/source-uploads/source-one/${pendingAtPost}`);
      expect(init.headers).toMatchObject({ 'Content-Type': media });
      return response({ job: queued }, 202);
    }
  });
  const read = vi.spyOn(FileReader.prototype, 'readAsArrayBuffer');
  const uuid = vi.spyOn(crypto, 'randomUUID');
  const file = selectFile(`PRIVATE_FILE.${extension}`);
  expect(read).not.toHaveBeenCalled(); expect(api.collectionKeys.size).toBe(0);
  fireEvent.click(button('提交采集资料'));
  expect(screen.getByText(/正在读取本机文件，尚未发送/)).toBeTruthy();
  expect(api.collectionKeys.size).toBe(0); expect(posts(fetcher)).toHaveLength(0); expect(uuid).not.toHaveBeenCalled();
  expect(read).toHaveBeenCalledExactlyOnceWith(file);
  await screen.findByRole('heading', { name: '采集排队中' });
  expect(posts(fetcher)).toHaveLength(1); expect(pendingAtPost).toMatch(/^source-/); expect(uuid).toHaveBeenCalledTimes(1);
  const body = posts(fetcher)[0][1].body as Blob;
  expect(body).toBeInstanceOf(Blob); expect(body).not.toBeInstanceOf(File); expect(body).not.toBe(file);
  expect(body.type).toBe(media); expect(body.size).toBe(bytes.byteLength);
  expect(new Uint8Array(await readBytes(body))).toEqual(bytes);
  expect(new Uint8Array(await readBytes(file))).toEqual(bytes);
  expect(file.name).toBe(`PRIVATE_FILE.${extension}`); expect(file.type).toBe('application/octet-stream'); expect(file.lastModified).toBe(123);
  expect(posts(fetcher)[0][0]).not.toContain('PRIVATE_FILE'); expect(button('提交采集资料').disabled).toBe(true);
  expect(changed).not.toHaveBeenCalled();
});

test('accepted upload clears the native file selection and keeps the task receipt', async () => {
  const { fetcher } = await mount(path => path.includes('/source-uploads/') ? response({ job: queued }, 202) : undefined);
  const reader = controlledReader();
  selectFile();
  const input = screen.getByLabelText('选择采集文件') as HTMLInputElement;
  // jsdom's synthetic change event does not model a native file input's value.
  let resetValue: string | undefined;
  Object.defineProperty(input, 'value', { configurable: true, get: () => '', set: (value: string) => { resetValue = value; } });
  fireEvent.click(button('提交采集资料'));
  await act(async () => reader.complete());
  await screen.findByRole('heading', { name: '采集排队中' });
  expect(resetValue).toBe('');
  expect(screen.queryByText(/PRIVATE_FILE\.pdf/)).toBe(null);
  expect(screen.getByText(/任务已受理/)).toBeTruthy();
  expect(posts(fetcher)).toHaveLength(1);
});

test('preparation keeps the last known job and source inputs; a read failure creates no phantom key and allows retry', async () => {
  const terminal: CollectionJob = { ...queued, state: 'cancelled', phase: 'cancelled', error_code: 'cancelled' };
  const { api, fetcher } = await mount(path => {
    if (path.includes('/by-key/')) return response({ job: terminal });
    if (path.includes('/source-uploads/')) return response({ job: queued }, 202);
  });
  fireEvent.change(screen.getByLabelText('采集恢复 key'), { target: { value: 'previous-key' } });
  fireEvent.click(button('仅查询原采集任务'));
  await screen.findByRole('heading', { name: '采集已取消' });
  const reader = controlledReader(); const uuid = vi.spyOn(crypto, 'randomUUID');
  const file = selectFile(); const input = screen.getByLabelText('选择采集文件') as HTMLInputElement;
  const source = screen.getByLabelText('文件来源 ID') as HTMLInputElement;
  fireEvent.click(button('提交采集资料'));
  expect(screen.getByRole('heading', { name: '采集已取消' })).toBeTruthy();
  expect(input.files?.[0]).toBe(file); expect(source.value).toBe('source-one');
  expect(api.collectionKeys.size).toBe(0); expect(posts(fetcher)).toHaveLength(0);
  await act(async () => reader.fail());
  const failure = screen.getByText(/无法读取本机文件，尚未发送/);
  expect(failure.getAttribute('role')).toBe('alert');
  expect(failure.textContent).not.toContain('PRIVATE_FILE');
  expect(screen.getByRole('heading', { name: '采集已取消' })).toBeTruthy();
  expect(screen.getByText(/最近采集恢复 key/).textContent).toContain('previous-key');
  expect(api.collectionKeys.size).toBe(0); expect(uuid).not.toHaveBeenCalled();
  expect(button('提交采集资料').disabled).toBe(false); expect(input.disabled).toBe(false);
  expect(input.files?.[0]).toBe(file); expect(source.value).toBe('source-one');
  fireEvent.click(button('提交采集资料'));
  expect(reader.read).toHaveBeenNthCalledWith(2, file);
  await act(async () => reader.complete());
  expect(posts(fetcher)).toHaveLength(1); expect(uuid).toHaveBeenCalledTimes(1);
  expect(screen.getByRole('heading', { name: '采集排队中' })).toBeTruthy();
});

test('a hung read reaches the 15-second bound with no POST or key and ignores late completion', async () => {
  const { api, fetcher } = await mount();
  const reader = controlledReader(); const uuid = vi.spyOn(crypto, 'randomUUID');
  vi.useFakeTimers(); selectFile(); fireEvent.click(button('提交采集资料'));
  await act(async () => { await vi.advanceTimersByTimeAsync(upload.UPLOAD_READ_TIMEOUT_MS - 1); });
  expect(api.collectionKeys.size).toBe(0); expect(posts(fetcher)).toHaveLength(0); expect(uuid).not.toHaveBeenCalled();
  expect(button('正在读取文件…').disabled).toBe(true);
  await act(async () => { await vi.advanceTimersByTimeAsync(1); });
  expect(reader.abort).toHaveBeenCalledTimes(1);
  expect(screen.getByRole('alert').textContent).toContain('读取本机文件超时，尚未发送');
  expect(button('提交采集资料').disabled).toBe(false);
  await act(async () => reader.complete());
  expect(api.collectionKeys.size).toBe(0); expect(posts(fetcher)).toHaveLength(0); expect(uuid).not.toHaveBeenCalled();
  expect(screen.queryByText(/此主题有待确认任务/)).toBe(null);
});

test('repeated form submission while preparing reads once and sends once', async () => {
  const { api, fetcher } = await mount(path => path.includes('/source-uploads/') ? response({ job: queued }, 202) : undefined);
  const reader = controlledReader(); selectFile();
  const form = button('提交采集资料').closest('form')!;
  act(() => { fireEvent.submit(form); fireEvent.submit(form); fireEvent.submit(form); });
  expect(reader.read).toHaveBeenCalledTimes(1); expect(api.collectionKeys.size).toBe(0); expect(posts(fetcher)).toHaveLength(0);
  await act(async () => reader.complete());
  fireEvent.submit(form);
  expect(reader.read).toHaveBeenCalledTimes(1); expect(posts(fetcher)).toHaveLength(1);
});

test('expired read completion cannot POST even when the timeout callback has not run', async () => {
  const { api, fetcher } = await mount();
  const reader = controlledReader(); const uuid = vi.spyOn(crypto, 'randomUUID');
  vi.useFakeTimers();
  const clock = vi.spyOn(performance, 'now').mockReturnValue(1000);
  selectFile(); fireEvent.click(button('提交采集资料'));
  clock.mockReturnValue(1000 + upload.UPLOAD_READ_TIMEOUT_MS);
  await act(async () => reader.complete());
  expect(screen.getByRole('alert').textContent).toContain('读取本机文件超时，尚未发送');
  expect(api.collectionKeys.size).toBe(0); expect(posts(fetcher)).toHaveLength(0); expect(uuid).not.toHaveBeenCalled();
  expect(button('提交采集资料').disabled).toBe(false);
});

test.each(['unmount', 'topic-change', 'logout'] as const)('%s aborts a reader and rejects its late callback without a key or POST', async lifetime => {
  let api: Api | undefined;
  const fetcher = installFetch(path => path.endsWith('/collection-policy') ? response({ policy: local }) : undefined);
  const changed = vi.fn();
  let view: ReturnType<typeof render>;
  if (lifetime === 'logout') {
    view = render(<App />); connect(); await chooseTopic();
  } else {
    api = new Api('synthetic', vi.fn());
    view = render(<SourcePanel api={api} topicId="topic-a" onFactsChanged={changed} />);
  }
  await screen.findByText('精确主机：无');
  const reader = controlledReader(); const uuid = vi.spyOn(crypto, 'randomUUID');
  selectFile(); fireEvent.click(button('提交采集资料'));
  if (lifetime === 'unmount') view.unmount();
  else if (lifetime === 'topic-change') {
    view.rerender(<SourcePanel api={api!} topicId="topic-b" onFactsChanged={changed} />);
    await screen.findByText('精确主机：无');
  } else fireEvent.click(button('退出登录'));
  expect(reader.abort).toHaveBeenCalledTimes(1);
  await act(async () => reader.complete());
  expect(posts(fetcher)).toHaveLength(0); expect(uuid).not.toHaveBeenCalled(); expect(changed).not.toHaveBeenCalled();
  if (api) expect(api.collectionKeys.size).toBe(0);
  if (lifetime === 'topic-change') expect(screen.queryByText(/此主题有待确认任务|尚未发送/)).toBe(null);
  if (lifetime === 'logout') {
    expect(screen.getByLabelText('访问令牌')).toBeTruthy(); expect(document.body.textContent).not.toContain('PRIVATE_FILE');
  }
});

test.each(['unmount', 'topic-change'] as const)('component rejects a late preparation promise even when the helper ignores abort after %s', async lifetime => {
  const late = deferred<Blob>(); let signal!: AbortSignal;
  const prepare = vi.spyOn(upload, 'prepareSourceUpload').mockImplementation((_file, _media, live) => { signal = live; return late.promise; });
  const { api, fetcher, changed, unmount, rerender } = await mount();
  const uuid = vi.spyOn(crypto, 'randomUUID'); selectFile(); fireEvent.click(button('提交采集资料'));
  if (lifetime === 'unmount') unmount();
  else { rerender(<SourcePanel api={api} topicId="topic-b" onFactsChanged={changed} />); await screen.findByText('精确主机：无'); }
  expect(signal.aborted).toBe(true);
  await act(async () => late.resolve(new Blob([bytes], { type: 'application/pdf' })));
  expect(prepare).toHaveBeenCalledTimes(1); expect(posts(fetcher)).toHaveLength(0); expect(api.collectionKeys.size).toBe(0); expect(uuid).not.toHaveBeenCalled();
});

test('after POST, transport timeout and recovery 404 retain the original key and keep new submission locked', async () => {
  const { api, fetcher } = await mount((path, init) => {
    if (path.includes('/source-uploads/')) return new Promise((_resolve, reject) => init.signal!.addEventListener('abort', () => reject(new DOMException('Timed out', 'AbortError')), { once: true }));
    if (path.includes('/by-key/')) return response({ error: { code: 'not_found' } }, 404);
  });
  const reader = controlledReader(); vi.useFakeTimers();
  selectFile(); fireEvent.click(button('提交采集资料'));
  await act(async () => reader.complete());
  const key = api.collectionKeys.get('topic-a')!; expect(key).toMatch(/^source-/); expect(posts(fetcher)).toHaveLength(1);
  await act(async () => { await vi.advanceTimersByTimeAsync(35_000); });
  expect(screen.getByRole('alert').textContent).toContain('提交未确认'); expect(screen.getByRole('alert').textContent).not.toContain('尚未发送');
  expect(button('提交采集资料').disabled).toBe(true); expect(api.collectionKeys.get('topic-a')).toBe(key);
  fireEvent.click(button('仅查询原采集任务')); await act(async () => {});
  expect(screen.getByRole('alert').textContent).toContain('404 也不能证明原提交未发生');
  expect(api.collectionKeys.get('topic-a')).toBe(key); expect(button('提交采集资料').disabled).toBe(true); expect(posts(fetcher)).toHaveLength(1);
  expect(fetcher.mock.calls.some(([path, init]) => String(path).endsWith(`/by-key/${key}`) && init.method === 'GET')).toBe(true);
});

test.each(['file_unreadable', 'file_read_timeout', 'invalid_source'])('server-forged %s after POST cannot claim unsent or clear its pending key', async code => {
  const { api, fetcher } = await mount(path => path.includes('/source-uploads/') ? response({ error: { code } }, 422) : undefined);
  const reader = controlledReader(); selectFile(); fireEvent.click(button('提交采集资料'));
  await act(async () => reader.complete());
  expect(posts(fetcher)).toHaveLength(1); expect(api.collectionKeys.get('topic-a')).toMatch(/^source-/);
  expect(screen.getByRole('alert').textContent).toContain('提交未确认');
  expect(screen.getByRole('alert').textContent).not.toContain('尚未发送');
  expect(button('提交采集资料').disabled).toBe(true);
});
