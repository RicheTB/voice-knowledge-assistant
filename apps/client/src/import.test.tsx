import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { useState } from 'react';
import { expect, test, vi } from 'vitest';
import { App } from './App';
import { Api } from './api';
import type { Source } from './contracts';
import { filterObsidianVaultFiles, sourceId, vaultSourceId, prepareFiles, validateBatch } from './files';
import { ImportPanel } from './ImportPanel';
import { chooseTopic, connect, installFetch, job, response, syntheticFile } from './test-utils';

const { webcrypto } = await vi.importActual<{ webcrypto: Crypto }>('node:crypto');

function ImportRecoveryHarness({ onJob, sources = [] }: { onJob: () => void; sources?: Source[] }) {
  const [api] = useState(() => new Api('synthetic-import-token', vi.fn()));
  const [recoveryKey, rememberKey] = useState('');
  return <ImportPanel api={api} topicId="topic-a" sources={sources} sourcesReady hasMore={false} recoveryKey={recoveryKey} rememberKey={rememberKey} onJob={onJob} />;
}

function ImportSourceUpdateHarness({ snapshots, readinessSnapshots }: { snapshots: Source[][]; readinessSnapshots?: { sourcesReady: boolean; hasMore: boolean }[] }) {
  const [api] = useState(() => new Api('synthetic-import-token', vi.fn()));
  const [snapshotIndex, setSnapshotIndex] = useState(0);
  const [recoveryKey, rememberKey] = useState('');
  const readiness = readinessSnapshots?.[snapshotIndex] ?? { sourcesReady: true, hasMore: false };
  return <>
    <button type="button" onClick={() => setSnapshotIndex(index => Math.min(index + 1, snapshots.length - 1))}>刷新来源快照</button>
    <ImportPanel api={api} topicId="topic-a" sources={snapshots[snapshotIndex]} {...readiness} recoveryKey={recoveryKey} rememberKey={rememberKey} onJob={vi.fn()} />
  </>;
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

function trackedVaultFile(path: string, name: string, text: string) {
  const bytes = new TextEncoder().encode(text);
  const file = new File([bytes], name, { type: 'text/markdown' });
  Object.defineProperty(file, 'webkitRelativePath', { configurable: true, value: path });
  const read = vi.fn(async () => new TextEncoder().encode(text).buffer);
  Object.defineProperty(file, 'arrayBuffer', { value: read });
  return { file, read };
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

test('vault subset selection reads and submits only checked notes from an oversized folder', async () => {
  vi.stubGlobal('crypto', webcrypto);
  let request: { documents: { filename: string; source_id: string; content_base64: string }[] } | undefined;
  const fetcher = installFetch((path, init) => {
    if (path === '/v1/topics/topic-a/imports' && init.method === 'POST') {
      request = JSON.parse(String(init.body));
      return response({ job });
    }
  });
  const first = trackedVaultFile('Vault/Notes/Idea.md', 'Idea.md', '笔记一');
  const second = trackedVaultFile('Vault/Archive/Idea.md', 'Idea.md', '笔记二');
  const other = Array.from({ length: 15 }, (_, index) => trackedVaultFile(`Vault/Notes/other-${index}.md`, `other-${index}.md`, `其他笔记${index}`));
  render(<ImportRecoveryHarness onJob={vi.fn()} />);
  fireEvent.change(screen.getByLabelText(/选择 Obsidian vault 文件夹/), { target: { files: [first.file, second.file, ...other.map(item => item.file)] } });
  await screen.findByText(/已筛出 17 篇笔记/);
  expect([...first.read.mock.calls, ...second.read.mock.calls, ...other.flatMap(item => item.read.mock.calls)]).toHaveLength(0);

  const firstCheckbox = screen.getByRole('checkbox', { name: /Notes\/Idea\.md/ }) as HTMLInputElement;
  const secondCheckbox = screen.getByRole('checkbox', { name: /Archive\/Idea\.md/ }) as HTMLInputElement;
  fireEvent.click(firstCheckbox);
  fireEvent.click(secondCheckbox);
  expect(firstCheckbox.checked).toBe(true);
  expect(secondCheckbox.checked).toBe(true);
  expect(screen.getByText(/已选 2 篇/)).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: '预览选中笔记' }));
  await screen.findByText('Notes/Idea.md');
  await waitFor(() => expect(screen.queryByRole('heading', { name: '选择本次要导入的 Markdown 笔记' })).toBeNull());
  expect(document.activeElement).toBe(screen.getByRole('heading', { name: '已选资料预览' }));
  expect(screen.getByText('Archive/Idea.md')).toBeTruthy();
  expect(first.read).toHaveBeenCalledTimes(1);
  expect(second.read).toHaveBeenCalledTimes(1);
  expect(other.every(item => item.read.mock.calls.length === 0)).toBe(true);

  fireEvent.click(screen.getByRole('button', { name: '提交完整批次' }));
  await waitFor(() => expect(fetcher.mock.calls.filter(([path, init]) => path === '/v1/topics/topic-a/imports' && init.method === 'POST')).toHaveLength(1));
  await screen.findByText(/批次已受理/);
  expect(request?.documents).toHaveLength(2);
  expect(request?.documents.map(document => document.filename)).toEqual(['Idea.md', 'Idea.md']);
  expect(request?.documents[0].source_id).not.toBe(request?.documents[1].source_id);
  expect(JSON.stringify(request)).not.toContain('Vault');
  expect(fetcher.mock.calls.filter(([path, init]) => path === '/v1/topics/topic-a/imports' && init.method === 'POST')).toHaveLength(1);
});

test('vault subset preselects and locks existing topic sources from the same relative paths', async () => {
  vi.stubGlobal('crypto', webcrypto);
  const sourceId = await vaultSourceId('Notes/Keep.md');
  const sources: Source[] = [{ source_id: sourceId, version_sha256: 'a'.repeat(64), char_count: 9 }];
  const files = [trackedVaultFile('Vault/Notes/Keep.md', 'Keep.md', '已存在'), ...Array.from({ length: 16 }, (_, index) => trackedVaultFile(`Vault/Notes/extra-${index}.md`, `extra-${index}.md`, '新笔记'))];
  render(<ImportRecoveryHarness onJob={vi.fn()} sources={sources} />);
  fireEvent.change(screen.getByLabelText(/选择 Obsidian vault 文件夹/), { target: { files: files.map(item => item.file) } });
  await screen.findByText(/已筛出 17 篇笔记/);
  await screen.findByText(/已选 1 篇/);
  const existing = screen.getByRole('checkbox', { name: /Notes\/Keep\.md/ }) as HTMLInputElement;
  expect(existing.checked).toBe(true);
  expect(existing.disabled).toBe(true);
  expect(screen.getByText(/当前主题已有来源，必须包含/)).toBeTruthy();
  expect(screen.getByText(/已选 1 篇/)).toBeTruthy();
  expect(files.slice(1).every(item => item.read.mock.calls.length === 0)).toBe(true);
});

test('vault subset can reduce a batch that exceeds only the chunk limit', async () => {
  vi.stubGlobal('crypto', webcrypto);
  const large = [
    trackedVaultFile('Vault/Notes/first.md', 'first.md', 'a'.repeat(8000)),
    trackedVaultFile('Vault/Notes/second.md', 'second.md', 'b'.repeat(8000)),
  ];
  render(<ImportRecoveryHarness onJob={vi.fn()} />);
  fireEvent.change(screen.getByLabelText(/选择 Obsidian vault 文件夹/), { target: { files: large.map(item => item.file) } });
  await screen.findByText(/已筛出 2 篇笔记/);
  fireEvent.click(screen.getByRole('checkbox', { name: /first\.md/ }));
  fireEvent.click(screen.getByRole('button', { name: '预览选中笔记' }));
  await screen.findByText(/36 块/);
  expect(large[0].read).toHaveBeenCalledTimes(1);
  expect(large[1].read).not.toHaveBeenCalled();
  expect(screen.queryByRole('alert')).toBeNull();
});

test('vault subset recomputes required notes when the source snapshot changes', async () => {
  vi.stubGlobal('crypto', webcrypto);
  const idA = await vaultSourceId('Notes/a.md');
  const idB = await vaultSourceId('Notes/b.md');
  const sourceA: Source = { source_id: idA, version_sha256: 'a'.repeat(64), char_count: 1 };
  const sourceB: Source = { source_id: idB, version_sha256: 'b'.repeat(64), char_count: 1 };
  const files = [trackedVaultFile('Vault/Notes/a.md', 'a.md', '笔记A'), trackedVaultFile('Vault/Notes/b.md', 'b.md', '笔记B')];
  render(<ImportSourceUpdateHarness snapshots={[[sourceA], [sourceA, sourceB], [sourceB]]} />);
  fireEvent.change(screen.getByLabelText(/选择 Obsidian vault 文件夹/), { target: { files: files.map(item => item.file) } });
  await screen.findByText(/已选 1 篇/);
  const checkboxA = screen.getByRole('checkbox', { name: /Notes\/a\.md/ }) as HTMLInputElement;
  const checkboxB = screen.getByRole('checkbox', { name: /Notes\/b\.md/ }) as HTMLInputElement;
  expect(checkboxA.checked).toBe(true);
  expect(checkboxA.disabled).toBe(true);

  fireEvent.click(screen.getByRole('button', { name: '刷新来源快照' }));
  expect((screen.getByRole('button', { name: '预览选中笔记' }) as HTMLButtonElement).disabled).toBe(true);
  await screen.findByText(/已选 2 篇/);
  expect(checkboxB.checked).toBe(true);
  expect(checkboxB.disabled).toBe(true);

  fireEvent.click(screen.getByRole('button', { name: '刷新来源快照' }));
  expect((screen.getByRole('button', { name: '预览选中笔记' }) as HTMLButtonElement).disabled).toBe(true);
  await screen.findByText(/已选 1 篇/);
  expect(checkboxA.checked).toBe(false);
  expect(checkboxA.disabled).toBe(false);
  expect(checkboxB.checked).toBe(true);
  expect(checkboxB.disabled).toBe(true);
  fireEvent.click(screen.getByRole('button', { name: '预览选中笔记' }));
  await screen.findByRole('heading', { name: '已选资料预览' });
  expect(files[0].read).not.toHaveBeenCalled();
  expect(files[1].read).toHaveBeenCalledTimes(1);
});

test('source changes during file reading discard stale preview and preserve the manual choice', async () => {
  vi.stubGlobal('crypto', webcrypto);
  const idA = await vaultSourceId('Notes/a.md');
  const sourceA: Source = { source_id: idA, version_sha256: 'a'.repeat(64), char_count: 1 };
  const fileA = trackedVaultFile('Vault/Notes/a.md', 'a.md', '笔记A');
  const bytesB = new TextEncoder().encode('笔记B');
  const fileB = new File([bytesB], 'b.md', { type: 'text/markdown' });
  Object.defineProperty(fileB, 'webkitRelativePath', { configurable: true, value: 'Vault/Notes/b.md' });
  const pendingRead = deferred<ArrayBuffer>();
  const readB = vi.fn(() => pendingRead.promise);
  Object.defineProperty(fileB, 'arrayBuffer', { value: readB });

  render(<ImportSourceUpdateHarness snapshots={[[sourceA], []]} />);
  fireEvent.change(screen.getByLabelText(/选择 Obsidian vault 文件夹/), { target: { files: [fileA.file, fileB] } });
  await screen.findByText(/已选 1 篇/);
  fireEvent.click(screen.getByRole('checkbox', { name: /Notes\/b\.md/ }));
  fireEvent.click(screen.getByRole('button', { name: '预览选中笔记' }));
  await waitFor(() => expect(readB).toHaveBeenCalledTimes(1));

  fireEvent.click(screen.getByRole('button', { name: '刷新来源快照' }));
  await screen.findByText(/已选 1 篇/);
  expect((screen.getByRole('button', { name: '正在校验选中笔记…' }) as HTMLButtonElement).disabled).toBe(true);
  await act(async () => { pendingRead.resolve(bytesB.buffer); await pendingRead.promise; });
  await screen.findByText(/来源列表在预览期间发生变化/);
  expect(screen.queryByRole('heading', { name: '已选资料预览' })).toBeNull();
  expect(screen.getByRole('heading', { name: '选择本次要导入的 Markdown 笔记' })).toBeTruthy();
  expect((screen.getByRole('checkbox', { name: /Notes\/a\.md/ }) as HTMLInputElement).checked).toBe(false);
  const manualChoice = screen.getByRole('checkbox', { name: /Notes\/b\.md/ }) as HTMLInputElement;
  expect(manualChoice.checked).toBe(true);
  expect(manualChoice.disabled).toBe(false);
});

test('a source snapshot change after preview blocks stale submission until re-preview', async () => {
  vi.stubGlobal('crypto', webcrypto);
  let request: { documents: { filename: string; source_id: string; content_base64: string }[] } | undefined;
  const fetcher = installFetch((path, init) => {
    if (path === '/v1/topics/topic-a/imports' && init.method === 'POST') {
      request = JSON.parse(String(init.body));
      return response({ job });
    }
  });
  const idA = await vaultSourceId('Notes/a.md');
  const sourceA: Source = { source_id: idA, version_sha256: 'a'.repeat(64), char_count: 1 };
  const fileA = trackedVaultFile('Vault/Notes/a.md', 'a.md', '笔记A');
  const fileB = trackedVaultFile('Vault/Notes/b.md', 'b.md', '笔记B');

  render(<ImportSourceUpdateHarness snapshots={[[sourceA], []]} />);
  fireEvent.change(screen.getByLabelText(/选择 Obsidian vault 文件夹/), { target: { files: [fileA.file, fileB.file] } });
  await screen.findByText(/已选 1 篇/);
  fireEvent.click(screen.getByRole('checkbox', { name: /Notes\/b\.md/ }));
  fireEvent.click(screen.getByRole('button', { name: '预览选中笔记' }));
  await screen.findByRole('heading', { name: '已选资料预览' });
  expect(screen.getByText('Notes/a.md')).toBeTruthy();
  expect(screen.getByText('Notes/b.md')).toBeTruthy();

  fireEvent.click(screen.getByRole('button', { name: '刷新来源快照' }));
  await waitFor(() => expect((screen.getByRole('button', { name: '提交完整批次' }) as HTMLButtonElement).disabled).toBe(true));
  fireEvent.submit(screen.getByRole('button', { name: '提交完整批次' }).closest('form')!);
  expect(fetcher.mock.calls.filter(([path, init]) => path === '/v1/topics/topic-a/imports' && init.method === 'POST')).toHaveLength(0);
  expect(screen.getByText(/来源列表已变化；请重新预览/)).toBeTruthy();
  await waitFor(() => expect((screen.getByRole('checkbox', { name: /Notes\/a\.md/ }) as HTMLInputElement).checked).toBe(false));
  const manualChoice = screen.getByRole('checkbox', { name: /Notes\/b\.md/ }) as HTMLInputElement;
  expect(manualChoice.checked).toBe(true);
  expect(manualChoice.disabled).toBe(false);

  fireEvent.click(screen.getByRole('button', { name: '预览选中笔记' }));
  await screen.findByRole('heading', { name: '已选资料预览' });
  expect(screen.queryByText('Notes/a.md')).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: '提交完整批次' }));
  await screen.findByText(/批次已受理/);
  expect(fetcher.mock.calls.filter(([path, init]) => path === '/v1/topics/topic-a/imports' && init.method === 'POST')).toHaveLength(1);
  expect(request?.documents.map(document => document.filename)).toEqual(['b.md']);
  expect(request?.documents[0].source_id).toBe(await vaultSourceId('Notes/b.md'));
});

test('a source version change after preview blocks submission until re-preview', async () => {
  vi.stubGlobal('crypto', webcrypto);
  let request: { documents: { filename: string; source_id: string; content_base64: string }[] } | undefined;
  const fetcher = installFetch((path, init) => {
    if (path === '/v1/topics/topic-a/imports' && init.method === 'POST') {
      request = JSON.parse(String(init.body));
      return response({ job });
    }
  });
  const idA = await vaultSourceId('Notes/a.md');
  const before: Source = { source_id: idA, version_sha256: 'a'.repeat(64), char_count: 1 };
  const after: Source = { ...before, version_sha256: 'b'.repeat(64) };
  const fileA = trackedVaultFile('Vault/Notes/a.md', 'a.md', '笔记A');
  const fileB = trackedVaultFile('Vault/Notes/b.md', 'b.md', '笔记B');

  render(<ImportSourceUpdateHarness snapshots={[[before], [after]]} />);
  fireEvent.change(screen.getByLabelText(/选择 Obsidian vault 文件夹/), { target: { files: [fileA.file, fileB.file] } });
  await screen.findByText(/已选 1 篇/);
  fireEvent.click(screen.getByRole('checkbox', { name: /Notes\/b\.md/ }));
  fireEvent.click(screen.getByRole('button', { name: '预览选中笔记' }));
  await screen.findByRole('heading', { name: '已选资料预览' });

  fireEvent.click(screen.getByRole('button', { name: '刷新来源快照' }));
  await waitFor(() => expect((screen.getByRole('button', { name: '提交完整批次' }) as HTMLButtonElement).disabled).toBe(true));
  expect(screen.queryByRole('heading', { name: '已选资料预览' })).toBeNull();
  expect(screen.getByText(/来源列表已变化；请重新预览/)).toBeTruthy();
  expect((screen.getByRole('checkbox', { name: /Notes\/a\.md/ }) as HTMLInputElement).checked).toBe(true);
  const manualChoice = screen.getByRole('checkbox', { name: /Notes\/b\.md/ }) as HTMLInputElement;
  expect(manualChoice.checked).toBe(true);
  expect(manualChoice.disabled).toBe(false);

  fireEvent.submit(screen.getByRole('button', { name: '提交完整批次' }).closest('form')!);
  expect(fetcher.mock.calls.filter(([path, init]) => path === '/v1/topics/topic-a/imports' && init.method === 'POST')).toHaveLength(0);
  fireEvent.click(screen.getByRole('button', { name: '预览选中笔记' }));
  await screen.findByRole('heading', { name: '已选资料预览' });
  fireEvent.click(screen.getByRole('button', { name: '提交完整批次' }));
  await screen.findByText(/批次已受理/);
  expect(fetcher.mock.calls.filter(([path, init]) => path === '/v1/topics/topic-a/imports' && init.method === 'POST')).toHaveLength(1);
  expect(request?.documents.map(document => document.filename)).toEqual(['a.md', 'b.md']);
});

test('a source version change during vault preview preparation discards the stale preview', async () => {
  const idA = await vaultSourceId('Notes/a.md');
  const before: Source = { source_id: idA, version_sha256: 'a'.repeat(64), char_count: 1 };
  const after: Source = { ...before, version_sha256: 'b'.repeat(64) };
  const fileA = trackedVaultFile('Vault/Notes/a.md', 'a.md', '笔记A');
  const bytesB = new TextEncoder().encode('笔记B');
  const fileB = new File([bytesB], 'b.md', { type: 'text/markdown' });
  Object.defineProperty(fileB, 'webkitRelativePath', { configurable: true, value: 'Vault/Notes/b.md' });
  const pendingRead = deferred<ArrayBuffer>();
  const readB = vi.fn(() => pendingRead.promise);
  Object.defineProperty(fileB, 'arrayBuffer', { value: readB });

  render(<ImportSourceUpdateHarness snapshots={[[before], [after]]} />);
  fireEvent.change(screen.getByLabelText(/选择 Obsidian vault 文件夹/), { target: { files: [fileA.file, fileB] } });
  await screen.findByText(/已选 1 篇/);
  fireEvent.click(screen.getByRole('checkbox', { name: /Notes\/b\.md/ }));
  fireEvent.click(screen.getByRole('button', { name: '预览选中笔记' }));
  await waitFor(() => expect(readB).toHaveBeenCalledTimes(1));

  fireEvent.click(screen.getByRole('button', { name: '刷新来源快照' }));
  await screen.findByText(/已选 2 篇/);
  await act(async () => { pendingRead.resolve(bytesB.buffer); await pendingRead.promise; });
  await screen.findByText(/来源列表在预览期间发生变化/);
  expect(screen.queryByRole('heading', { name: '已选资料预览' })).toBeNull();
  expect(screen.getByRole('heading', { name: '选择本次要导入的 Markdown 笔记' })).toBeTruthy();
  expect((screen.getByRole('checkbox', { name: /Notes\/a\.md/ }) as HTMLInputElement).checked).toBe(true);
  expect((screen.getByRole('checkbox', { name: /Notes\/b\.md/ }) as HTMLInputElement).checked).toBe(true);
});

test('reordering the same sources does not invalidate a vault preview', async () => {
  vi.stubGlobal('crypto', webcrypto);
  let request: { documents: { filename: string; source_id: string; content_base64: string }[] } | undefined;
  const fetcher = installFetch((path, init) => {
    if (path === '/v1/topics/topic-a/imports' && init.method === 'POST') {
      request = JSON.parse(String(init.body));
      return response({ job });
    }
  });
  const sourceA: Source = { source_id: await vaultSourceId('Notes/a.md'), version_sha256: 'a'.repeat(64), char_count: 1 };
  const sourceB: Source = { source_id: await vaultSourceId('Notes/b.md'), version_sha256: 'b'.repeat(64), char_count: 1 };
  const fileA = trackedVaultFile('Vault/Notes/a.md', 'a.md', '笔记A');
  const fileB = trackedVaultFile('Vault/Notes/b.md', 'b.md', '笔记B');

  render(<ImportSourceUpdateHarness snapshots={[[sourceA, sourceB], [sourceB, sourceA]]} />);
  fireEvent.change(screen.getByLabelText(/选择 Obsidian vault 文件夹/), { target: { files: [fileA.file, fileB.file] } });
  await screen.findByText(/已选 2 篇/);
  fireEvent.click(screen.getByRole('button', { name: '预览选中笔记' }));
  await screen.findByRole('heading', { name: '已选资料预览' });

  fireEvent.click(screen.getByRole('button', { name: '刷新来源快照' }));
  expect(screen.getByRole('heading', { name: '已选资料预览' })).toBeTruthy();
  expect(screen.queryByText(/来源列表已变化；请重新预览/)).toBeNull();
  expect((screen.getByRole('button', { name: '提交完整批次' }) as HTMLButtonElement).disabled).toBe(false);
  fireEvent.click(screen.getByRole('button', { name: '提交完整批次' }));
  await screen.findByText(/批次已受理/);
  expect(fetcher.mock.calls.filter(([path, init]) => path === '/v1/topics/topic-a/imports' && init.method === 'POST')).toHaveLength(1);
  expect(request?.documents.map(document => document.filename)).toEqual(['a.md', 'b.md']);
});

const sourceStateTransitions: { name: string; states: { sourcesReady: boolean; hasMore: boolean }[] }[] = [
  { name: 'readiness', states: [{ sourcesReady: true, hasMore: false }, { sourcesReady: false, hasMore: false }, { sourcesReady: true, hasMore: false }] },
  { name: 'completeness', states: [{ sourcesReady: true, hasMore: false }, { sourcesReady: true, hasMore: true }, { sourcesReady: true, hasMore: false }] },
];

test.each(sourceStateTransitions)('$name changes invalidate a preview even after the original state returns', async ({ states }) => {
  vi.stubGlobal('crypto', webcrypto);
  const fetcher = installFetch((path, init) => path === '/v1/topics/topic-a/imports' && init.method === 'POST' ? response({ job }) : undefined);
  const sourceA: Source = { source_id: await vaultSourceId('Notes/a.md'), version_sha256: 'a'.repeat(64), char_count: 1 };
  const fileA = trackedVaultFile('Vault/Notes/a.md', 'a.md', '笔记A');
  const fileB = trackedVaultFile('Vault/Notes/b.md', 'b.md', '笔记B');

  render(<ImportSourceUpdateHarness
    snapshots={states.map(() => [sourceA])}
    readinessSnapshots={states}
  />);
  fireEvent.change(screen.getByLabelText(/选择 Obsidian vault 文件夹/), { target: { files: [fileA.file, fileB.file] } });
  await screen.findByText(/已选 1 篇/);
  fireEvent.click(screen.getByRole('checkbox', { name: /Notes\/b\.md/ }));
  fireEvent.click(screen.getByRole('button', { name: '预览选中笔记' }));
  await screen.findByRole('heading', { name: '已选资料预览' });

  fireEvent.click(screen.getByRole('button', { name: '刷新来源快照' }));
  await waitFor(() => expect((screen.getByRole('button', { name: '提交完整批次' }) as HTMLButtonElement).disabled).toBe(true));
  fireEvent.click(screen.getByRole('button', { name: '刷新来源快照' }));
  await waitFor(() => expect((screen.getByRole('button', { name: '预览选中笔记' }) as HTMLButtonElement).disabled).toBe(false));
  expect(screen.queryByRole('heading', { name: '已选资料预览' })).toBeNull();
  expect((screen.getByRole('button', { name: '提交完整批次' }) as HTMLButtonElement).disabled).toBe(true);
  expect((screen.getByRole('checkbox', { name: /Notes\/b\.md/ }) as HTMLInputElement).checked).toBe(true);
  fireEvent.submit(screen.getByRole('button', { name: '提交完整批次' }).closest('form')!);
  expect(fetcher.mock.calls.filter(([path, init]) => path === '/v1/topics/topic-a/imports' && init.method === 'POST')).toHaveLength(0);

  fireEvent.click(screen.getByRole('button', { name: '预览选中笔记' }));
  await screen.findByRole('heading', { name: '已选资料预览' });
  fireEvent.click(screen.getByRole('button', { name: '提交完整批次' }));
  await screen.findByText(/批次已受理/);
  expect(fetcher.mock.calls.filter(([path, init]) => path === '/v1/topics/topic-a/imports' && init.method === 'POST')).toHaveLength(1);
});

test('a preview stays invalid if the source set changes and later returns to its original IDs', async () => {
  vi.stubGlobal('crypto', webcrypto);
  let request: { documents: { filename: string; source_id: string; content_base64: string }[] } | undefined;
  const fetcher = installFetch((path, init) => {
    if (path === '/v1/topics/topic-a/imports' && init.method === 'POST') {
      request = JSON.parse(String(init.body));
      return response({ job });
    }
  });
  const idA = await vaultSourceId('Notes/a.md');
  const sourceA: Source = { source_id: idA, version_sha256: 'a'.repeat(64), char_count: 1 };
  const fileA = trackedVaultFile('Vault/Notes/a.md', 'a.md', '笔记A');
  const fileB = trackedVaultFile('Vault/Notes/b.md', 'b.md', '笔记B');

  render(<ImportSourceUpdateHarness snapshots={[[sourceA], [], [sourceA]]} />);
  fireEvent.change(screen.getByLabelText(/选择 Obsidian vault 文件夹/), { target: { files: [fileA.file, fileB.file] } });
  await screen.findByText(/已选 1 篇/);
  fireEvent.click(screen.getByRole('checkbox', { name: /Notes\/b\.md/ }));
  fireEvent.click(screen.getByRole('button', { name: '预览选中笔记' }));
  await screen.findByRole('heading', { name: '已选资料预览' });

  fireEvent.click(screen.getByRole('button', { name: '刷新来源快照' }));
  await waitFor(() => expect((screen.getByRole('checkbox', { name: /Notes\/b\.md/ }) as HTMLInputElement).checked).toBe(true));
  fireEvent.click(screen.getByRole('checkbox', { name: /Notes\/b\.md/ }));
  fireEvent.click(screen.getByRole('button', { name: '刷新来源快照' }));
  await waitFor(() => {
    const checkboxA = screen.getByRole('checkbox', { name: /Notes\/a\.md/ }) as HTMLInputElement;
    const checkboxB = screen.getByRole('checkbox', { name: /Notes\/b\.md/ }) as HTMLInputElement;
    expect(checkboxA.checked).toBe(true);
    expect(checkboxA.disabled).toBe(true);
    expect(checkboxB.checked).toBe(false);
  });
  expect(screen.queryByText('2 篇笔记已完成本地预览，请核对来源 ID 和完整批次后再提交。')).toBeNull();
  expect((screen.getByRole('button', { name: '提交完整批次' }) as HTMLButtonElement).disabled).toBe(true);
  fireEvent.submit(screen.getByRole('button', { name: '提交完整批次' }).closest('form')!);
  expect(fetcher.mock.calls.filter(([path, init]) => path === '/v1/topics/topic-a/imports' && init.method === 'POST')).toHaveLength(0);

  fireEvent.click(screen.getByRole('button', { name: '预览选中笔记' }));
  await screen.findByRole('heading', { name: '已选资料预览' });
  expect(screen.getByText('Notes/a.md')).toBeTruthy();
  expect(screen.queryByText('Notes/b.md')).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: '提交完整批次' }));
  await screen.findByText(/批次已受理/);
  expect(request?.documents.map(document => document.filename)).toEqual(['a.md']);
  expect(request?.documents[0].source_id).toBe(idA);
});

test('a failed vault preview clears its error after the selection is corrected', async () => {
  vi.stubGlobal('crypto', webcrypto);
  const empty = trackedVaultFile('Vault/Notes/empty.md', 'empty.md', '');
  const valid = trackedVaultFile('Vault/Notes/valid.md', 'valid.md', '有效笔记');
  render(<ImportRecoveryHarness onJob={vi.fn()} />);
  fireEvent.change(screen.getByLabelText(/选择 Obsidian vault 文件夹/), { target: { files: [empty.file, valid.file] } });
  await screen.findByText(/已筛出 2 篇笔记/);
  fireEvent.click(screen.getByRole('checkbox', { name: /empty\.md/ }));
  fireEvent.click(screen.getByRole('checkbox', { name: /valid\.md/ }));
  fireEvent.click(screen.getByRole('button', { name: '预览选中笔记' }));
  await screen.findByRole('alert');
  fireEvent.click(screen.getByRole('checkbox', { name: /empty\.md/ }));
  fireEvent.click(screen.getByRole('button', { name: '预览选中笔记' }));
  await screen.findByRole('heading', { name: '已选资料预览' });
  expect(screen.queryByRole('alert')).toBeNull();
  expect(valid.read).toHaveBeenCalledTimes(1);
});

test('choosing another vault folder clears the prior subset before any note is read', async () => {
  vi.stubGlobal('crypto', webcrypto);
  const firstFolder = Array.from({ length: 17 }, (_, index) => trackedVaultFile(`FirstVault/Notes/old-${index}.md`, `old-${index}.md`, '旧笔记'));
  const secondFolder = Array.from({ length: 17 }, (_, index) => trackedVaultFile(`SecondVault/Notes/new-${index}.md`, `new-${index}.md`, '新笔记'));
  render(<ImportRecoveryHarness onJob={vi.fn()} />);
  const picker = screen.getByLabelText(/选择 Obsidian vault 文件夹/);
  fireEvent.change(picker, { target: { files: firstFolder.map(item => item.file) } });
  await screen.findByText(/已筛出 17 篇笔记/);
  expect(screen.getByText('Notes/old-0.md')).toBeTruthy();

  fireEvent.change(picker, { target: { files: secondFolder.map(item => item.file) } });
  await screen.findByText('Notes/new-0.md');
  expect(screen.queryByText('Notes/old-0.md')).toBeNull();
  expect(firstFolder.every(item => item.read.mock.calls.length === 0)).toBe(true);
  expect(secondFolder.every(item => item.read.mock.calls.length === 0)).toBe(true);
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
  fireEvent.click(screen.getByRole('checkbox', { name: /Notes\/Idea\.md/ }));
  fireEvent.click(screen.getByRole('button', { name: '预览选中笔记' }));
  await screen.findByRole('heading', { name: '已选资料预览' });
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
  fireEvent.click(screen.getByRole('checkbox', { name: /Notes\/Idea\.md/ }));
  fireEvent.click(screen.getByRole('button', { name: '预览选中笔记' }));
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
