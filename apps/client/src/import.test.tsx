import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { useState } from 'react';
import { expect, test, vi } from 'vitest';
import { App } from './App';
import { Api } from './api';
import { filterObsidianVaultFiles, sourceId, vaultSourceId, prepareFiles, validateBatch } from './files';
import { ImportPanel } from './ImportPanel';
import { chooseTopic, connect, installFetch, job, response, syntheticFile } from './test-utils';

const { webcrypto } = await vi.importActual<{ webcrypto: Crypto }>('node:crypto');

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

function vaultFile(path: string, name: string, text = 'vault note') {
  const file = syntheticFile(name, text);
  Object.defineProperty(file, 'webkitRelativePath', { configurable: true, value: path });
  return file;
}

test('Obsidian selection imports bounded Markdown only and derives stable IDs from vault-relative paths', async () => {
  vi.stubGlobal('crypto', webcrypto);
  const selected = [
    vaultFile('Vault/Notes/Idea.md', 'Idea.md'),
    vaultFile('Vault/Archive/Idea.md', 'Idea.md'),
    vaultFile('Vault/.obsidian/plugins/settings.md', 'settings.md'),
    vaultFile('Vault/.trash/deleted.md', 'deleted.md'),
    vaultFile('.trash/deleted.md', 'deleted.md'),
    vaultFile('.obsidian/settings.md', 'settings.md'),
    vaultFile('Vault/Notes\u0085/hidden.md', 'hidden.md'),
    vaultFile('Vault/Attachments/diagram.png', 'diagram.png'),
    vaultFile('Vault/Notes/renamed.md', 'actual.md'),
  ];
  const filtered = filterObsidianVaultFiles(selected);
  expect(filtered.files).toHaveLength(2);
  expect(filtered.ignoredCount).toBe(7);
  const prepared = await prepareFiles(filtered.files, { vaultRelativePaths: true });
  expect(prepared.map(file => file.displayPath)).toEqual(['Notes/Idea.md', 'Archive/Idea.md']);
  expect(prepared[0].filename).toBe('Idea.md');
  expect(prepared[0].source_id).not.toContain('Vault');
  expect(prepared[0].source_id).not.toContain('Notes');
  expect(prepared[0].source_id).not.toContain('Idea');
  expect(prepared[0].source_id).not.toBe(prepared[1].source_id);
  expect(prepared[0].source_id).toBe(await vaultSourceId('Notes/Idea.md'));
  expect((await prepareFiles([vaultFile('Renamed/Notes/Idea.md', 'Idea.md')], { vaultRelativePaths: true }))[0].source_id).toBe(prepared[0].source_id);
});

test('Obsidian folder batch posts only note basenames and the relative-path-derived source identity', async () => {
  vi.stubGlobal('crypto', webcrypto);
  let request: { key: string; documents: { filename: string; source_id: string; content_base64: string }[] } | undefined;
  const fetcher = installFetch((path, init) => {
    if (path === '/v1/topics/topic-a/imports' && init.method === 'POST') {
      request = JSON.parse(String(init.body));
      return response({ job });
    }
  });
  render(<App />); connect(); await chooseTopic();
  const picker = screen.getByLabelText(/选择 Obsidian vault 文件夹/) as HTMLInputElement;
  expect(picker.hasAttribute('webkitdirectory')).toBe(true);
  fireEvent.change(picker, { target: { files: [
    vaultFile('PersonalVault/Notes/Idea.md', 'Idea.md', '私有合成笔记'),
    vaultFile('PersonalVault/.obsidian/settings.md', 'settings.md', '配置不可导入'),
    vaultFile('PersonalVault/assets/image.png', 'image.png', '附件不可导入'),
  ] } });
  await screen.findByText('Notes/Idea.md');
  expect(screen.getByText(/已忽略 2 个/)).toBeTruthy();
  const submit = screen.getByRole('button', { name: '提交完整批次' }) as HTMLButtonElement;
  await waitFor(() => expect(submit.disabled).toBe(false));
  fireEvent.click(submit);
  await screen.findByText(/批次已受理/);
  expect(screen.queryByText(/已忽略 2 个/)).toBeNull();
  expect(request?.documents).toHaveLength(1);
  expect(request?.documents[0].filename).toBe('Idea.md');
  expect(request?.documents[0].source_id).toBe(await vaultSourceId('Notes/Idea.md'));
  expect(JSON.stringify(request)).not.toContain('PersonalVault');
  expect(JSON.stringify(request)).not.toContain('/Users/');
  expect(fetcher.mock.calls.filter(([path, init]) => path === '/v1/topics/topic-a/imports' && init.method === 'POST')).toHaveLength(1);
});

test('successful key recovery clears the previous vault selection ignored count', async () => {
  vi.stubGlobal('crypto', webcrypto);
  const actualDigest = webcrypto.subtle.digest.bind(webcrypto.subtle);
  const digestBytes = await actualDigest('SHA-256', new TextEncoder().encode('Notes/Idea.md'));
  const digestReceipt = deferred<ArrayBuffer>();
  const digestCall = vi.spyOn(webcrypto.subtle, 'digest').mockImplementation(() => digestReceipt.promise);
  installFetch(path => path.startsWith('/v1/topics/topic-a/imports?key=') ? response({ job }) : undefined);
  render(<ImportRecoveryHarness onJob={vi.fn()} />);
  let finish!: (bytes: ArrayBuffer) => void;
  const pendingFile = new File(['vault note'], 'Idea.md', { type: 'text/markdown' });
  Object.defineProperty(pendingFile, 'webkitRelativePath', { configurable: true, value: 'Vault/Notes/Idea.md' });
  Object.defineProperty(pendingFile, 'arrayBuffer', { value: () => new Promise<ArrayBuffer>(resolve => { finish = resolve; }) });
  fireEvent.change(screen.getByLabelText(/选择 Obsidian vault 文件夹/), { target: { files: [
    pendingFile,
    vaultFile('Vault/assets/diagram.png', 'diagram.png'),
  ] } });
  await screen.findByText(/已忽略 1 个/);
  fireEvent.click(screen.getByText('按 key 找回提交'));
  fireEvent.change(screen.getByLabelText('原提交 key'), { target: { value: 'import-recover' } });
  fireEvent.click(screen.getByRole('button', { name: '仅查询原任务' }));
  await screen.findByText(/已按原 key 找回任务/);
  expect(screen.queryByText(/已忽略 1 个/)).toBeNull();
  await act(async () => finish(new TextEncoder().encode('late private selection').buffer));
  await waitFor(() => expect(digestCall).toHaveBeenCalledTimes(1));
  await act(async () => { digestReceipt.resolve(digestBytes); await digestReceipt.promise; });
  await new Promise<void>(resolve => setTimeout(resolve, 0));
  expect(screen.queryByText('Notes/Idea.md')).toBeNull();
});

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
  fireEvent.change(screen.getByLabelText(/选择 TXT \/ Markdown 文件批次/), { target: { files: [syntheticFile()] } });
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
  fireEvent.change(screen.getByLabelText(/选择 TXT \/ Markdown 文件批次/), { target: { files: [file] } });
  fireEvent.click(screen.getByRole('button', { name: '退出登录' }));
  connect('second-token'); await chooseTopic();
  await act(async () => finish(new TextEncoder().encode('abc').buffer));
  expect(document.body.textContent).not.toContain('PRIVATE_FILE_SENTINEL');
});
test('UTF8 batch validation enforces existing sources, duplicate IDs and total/chunk limits', async () => {
  const prepared = await prepareFiles([syntheticFile('中文.txt', '正文'), syntheticFile('second.txt', '资料')]);
  await expect(prepareFiles([syntheticFile('bad\nname.md')])).rejects.toThrow('控制字符');
  expect(sourceId('中文.txt')).toBe('text-76bb3a9306c23ec3');
  await expect(prepareFiles([syntheticFile('bad\u0085name.md')])).rejects.toThrow('控制字符');
  await expect(prepareFiles([syntheticFile('bad\u009fname.md')])).rejects.toThrow('控制字符');
  expect(prepared[0].source_id).toMatch(/^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$/);
  expect(validateBatch(prepared, ['existing'])).toContain('缺少当前来源');
  expect(validateBatch([{ ...prepared[0], source_id: 'existing' }], ['existing'])).toBe('');
  expect(validateBatch([prepared[0], prepared[0]], [])).toContain('不能重复');
  await expect(prepareFiles(Array.from({ length: 17 }, () => syntheticFile()))).rejects.toThrow('不能拆成多个增量批次');
  await expect(prepareFiles([syntheticFile('large.txt', 'a'.repeat(65537))])).rejects.toThrow('64 KiB');
  await expect(prepareFiles([syntheticFile('blocks.txt', 'a'.repeat(16000))])).rejects.toThrow('64 块');
  await expect(prepareFiles([syntheticFile('blank.txt', '   ')])).rejects.toThrow('空正文');
});
