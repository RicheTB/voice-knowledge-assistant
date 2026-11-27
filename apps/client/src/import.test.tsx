import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { useState } from 'react';
import { expect, test, vi } from 'vitest';
import { App } from './App';
import { Api } from './api';
import { sourceId, prepareFiles, validateBatch } from './files';
import { ImportPanel } from './ImportPanel';
import { chooseTopic, connect, installFetch, job, response, syntheticFile } from './test-utils';

function ImportRecoveryHarness({ onJob }: { onJob: () => void }) {
  const [api] = useState(() => new Api('synthetic-import-token', vi.fn()));
  const [recoveryKey, rememberKey] = useState('');
  return <ImportPanel api={api} topicId="topic-a" sources={[]} sourcesReady hasMore={false} recoveryKey={recoveryKey} rememberKey={rememberKey} onJob={onJob} />;
}

function visibility(hidden: boolean) {
  act(() => {
    Object.defineProperty(document, 'hidden', { configurable: true, value: hidden });
    document.dispatchEvent(new Event('visibilitychange'));
  });
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason: unknown) => void;
  const promise = new Promise<T>((done, fail) => { resolve = done; reject = fail; });
  return { promise, resolve, reject };
}

test('unknown upload keeps original key across topic switches and recovers by GET without POST retry', async () => {
  let key = '';
  const fetcher = installFetch((path, init) => {
    if (path === '/v1/topics/topic-a/imports' && init.method === 'POST') {
      const body = JSON.parse(String(init.body)); key = body.key;
      expect(Object.keys(body.documents[0]).sort()).toEqual(['content_base64', 'filename', 'source_id']);
      return Promise.reject(new TypeError('synthetic disconnected write'));
    }
    if (path.startsWith('/v1/topics/topic-a/imports?key=')) return response({ job });
  });
  render(<App />); connect(); await chooseTopic();
  fireEvent.change(screen.getByLabelText(/选择 TXT 完整批次/), { target: { files: [syntheticFile()] } });
  const submit = screen.getByRole('button', { name: '提交完整批次' }) as HTMLButtonElement;
  await waitFor(() => expect(submit.disabled).toBe(false));
  fireEvent.click(submit);
  await screen.findByText(/提交结果未知，未自动重发/);
  expect(key).toMatch(/^import-/);
  expect((screen.getByLabelText('原提交 key') as HTMLInputElement).value).toBe(key);
  expect((screen.getByRole('button', { name: '提交完整批次' }) as HTMLButtonElement).disabled).toBe(true);
  await chooseTopic('主题乙'); await chooseTopic('主题甲');
  expect((screen.getByLabelText('原提交 key') as HTMLInputElement).value).toBe(key);
  fireEvent.click(screen.getByRole('button', { name: '仅查询原任务' }));
  await screen.findByText(/已按原 key 找回任务/);
  expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(1);
  const recovery = fetcher.mock.calls.find(([path]) => String(path).includes('/imports?key='))!;
  expect(recovery[0]).toBe(`/v1/topics/topic-a/imports?key=${key}`);
  expect(recovery[1].body).toBeUndefined();
});
test('404 recovery preserves the original key and does not enable a new batch', async () => {
  const fetcher = installFetch(path => path.includes('/imports?key=') ? response({ error: { code: 'not_found' } }, 404) : undefined);
  render(<App />); connect(); await chooseTopic();
  fireEvent.click(screen.getByText('按 key 找回提交'));
  fireEvent.change(screen.getByLabelText('原提交 key'), { target: { value: 'original-key' } });
  fireEvent.click(screen.getByRole('button', { name: '仅查询原任务' }));
  await screen.findByText(/恢复键已保留/);
  expect((screen.getByLabelText('原提交 key') as HTMLInputElement).value).toBe('original-key');
  expect((screen.getByRole('button', { name: '提交完整批次' }) as HTMLButtonElement).disabled).toBe(true);
  expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(0);
});

test.each(['late success', 'late failure'] as const)('background TXT recovery ignores %s while explicit retry stays locked', async outcome => {
  const late = deferred<Response>();
  const retry = deferred<Response>();
  let lateSignal!: AbortSignal; let retrySignal!: AbortSignal; let reads = 0;
  const onJob = vi.fn();
  const fetcher = installFetch((path, init) => {
    if (!String(path).includes('/imports?key=')) return undefined;
    reads++;
    if (reads === 1) { lateSignal = init.signal!; return late.promise; }
    retrySignal = init.signal!; return retry.promise;
  });
  render(<ImportRecoveryHarness onJob={onJob} />);
  fireEvent.click(screen.getByText('按 key 找回提交'));
  fireEvent.change(screen.getByLabelText('原提交 key'), { target: { value: 'import-original' } });
  fireEvent.click(screen.getByRole('button', { name: '仅查询原任务' }));
  await waitFor(() => expect(reads).toBe(1));
  expect((screen.getByLabelText('原提交 key') as HTMLInputElement).value).toBe('import-original');

  visibility(true);
  expect(lateSignal.aborted).toBe(true);
  expect((screen.getByLabelText('原提交 key') as HTMLInputElement).value).toBe('import-original');
  expect((screen.getByRole('button', { name: '提交完整批次' }) as HTMLButtonElement).disabled).toBe(true);
  visibility(false);
  await screen.findByText(/页面切到后台时已暂停本次导入任务核对/);
  expect(reads).toBe(1);

  fireEvent.click(screen.getByRole('button', { name: '仅查询原任务' }));
  await waitFor(() => expect(reads).toBe(2));
  expect(retrySignal.aborted).toBe(false);
  expect((screen.getByRole('button', { name: '查询中…' }) as HTMLButtonElement).disabled).toBe(true);
  await act(async () => {
    if (outcome === 'late success') late.resolve(response({ job }));
    else late.reject(new TypeError('synthetic late failure'));
  });
  expect((screen.getByLabelText('原提交 key') as HTMLInputElement).value).toBe('import-original');
  expect((screen.getByRole('button', { name: '查询中…' }) as HTMLButtonElement).disabled).toBe(true);
  expect(screen.getByText(/页面切到后台时已暂停本次导入任务核对/)).toBeTruthy();
  expect(screen.queryByRole('alert')).toBeNull();
  expect(onJob).not.toHaveBeenCalled();
  expect(reads).toBe(2);

  await act(async () => retry.resolve(response({ job })));
  await screen.findByText(/已按原 key 找回任务/);
  expect(onJob).toHaveBeenCalledTimes(1);
  expect(fetcher.mock.calls.filter(([path, init]) => String(path).includes('/imports?key=') && init.method === 'GET').map(([path]) => path)).toEqual([
    '/v1/topics/topic-a/imports?key=import-original',
    '/v1/topics/topic-a/imports?key=import-original',
  ]);
  expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(0);
});

test('a file read finishing after logout cannot reveal the filename or batch in the next session', async () => {
  let finish!: (bytes: ArrayBuffer) => void;
  const file = new File(['abc'], 'PRIVATE_FILE_SENTINEL.txt');
  Object.defineProperty(file, 'arrayBuffer', { value: () => new Promise<ArrayBuffer>(done => { finish = done; }) });
  installFetch(); render(<App />); connect(); await chooseTopic();
  fireEvent.change(screen.getByLabelText(/选择 TXT 完整批次/), { target: { files: [file] } });
  fireEvent.click(screen.getByRole('button', { name: '退出登录' }));
  connect('second-token'); await chooseTopic();
  await act(async () => finish(new TextEncoder().encode('abc').buffer));
  expect(document.body.textContent).not.toContain('PRIVATE_FILE_SENTINEL');
});
test('UTF8 batch validation enforces existing sources, duplicate IDs and total/chunk limits', async () => {
  const prepared = await prepareFiles([syntheticFile('中文.txt', '正文'), syntheticFile('second.txt', '资料')]);
  expect(sourceId('中文.txt')).toBe(sourceId('中文.txt'));
  expect(prepared[0].source_id).toMatch(/^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$/);
  expect(validateBatch(prepared, ['existing'])).toContain('缺少当前来源');
  expect(validateBatch([{ ...prepared[0], source_id: 'existing' }], ['existing'])).toBe('');
  expect(validateBatch([prepared[0], prepared[0]], [])).toContain('不能重复');
  await expect(prepareFiles(Array.from({ length: 17 }, () => syntheticFile()))).rejects.toThrow('1–16');
  await expect(prepareFiles([syntheticFile('large.txt', 'a'.repeat(65537))])).rejects.toThrow('64 KiB');
  await expect(prepareFiles([syntheticFile('blocks.txt', 'a'.repeat(16000))])).rejects.toThrow('64 块');
  await expect(prepareFiles([syntheticFile('blank.txt', '   ')])).rejects.toThrow('空正文');
});
