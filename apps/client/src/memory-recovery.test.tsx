import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { StrictMode } from 'react';
import { expect, test, vi } from 'vitest';
import { Api } from './api';
import { MemoryPanel } from './MemoryPanel';
import { deferred, installFetch, response } from './test-utils';

const memory = { scope: 'topic', topic_id: 'topic-a', key: 'language', value: '中文', version: 1 };
const open = () => {
  Object.defineProperty(document, 'hidden', { configurable: true, value: false });
  return render(<MemoryPanel api={new Api('synthetic', vi.fn())} topicId="topic-a" onChanged={vi.fn()} />);
};
function visibility(hidden: boolean) {
  Object.defineProperty(document, 'hidden', { configurable: true, value: hidden });
  act(() => document.dispatchEvent(new Event('visibilitychange')));
}

test('announces an empty memory scope only after its current read succeeds', async () => {
  const pending = deferred<Response>();
  installFetch(() => pending.promise);
  open();
  const memoryScope = within(screen.getByRole('heading', { name: '记忆管理' }).closest('section')!);
  expect(memoryScope.queryByText('此范围暂无记忆。')).toBeNull();
  const status = memoryScope.getByRole('status');
  expect(status.textContent).toContain('正在读取记忆…');

  await act(async () => { pending.resolve(response({ memories: [] })); await pending.promise; });
  const empty = await memoryScope.findByText('此范围暂无记忆。');
  expect(empty.closest('[role="status"]')).toBeTruthy();
  expect(memoryScope.getByRole('status')).toBe(status);
  expect(memoryScope.getAllByRole('status')).toHaveLength(1);
});

test('announces the confirmed empty scope once after forgetting its last memory', async () => {
  let hasMemory = true;
  let reads = 0;
  let writes = 0;
  const readback = deferred<Response>();
  installFetch((_path, init) => {
    if (init.method === 'POST') { writes++; hasMemory = false; return response({ deleted: true }); }
    reads++;
    return reads === 1 ? response({ memories: [memory] }) : readback.promise;
  });
  open();
  const memoryScope = within(screen.getByRole('heading', { name: '记忆管理' }).closest('section')!);
  await screen.findByRole('button', { name: '忘记 language' });
  expect(memoryScope.queryByText('此范围暂无记忆。')).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: '忘记 language' }));
  fireEvent.click(screen.getByRole('button', { name: '确认忘记' }));

  await waitFor(() => expect(reads).toBe(2));
  const status = memoryScope.getByRole('status');
  expect(status.textContent).toContain('正在读取记忆…');
  expect(memoryScope.queryByText('此范围暂无记忆。')).toBeNull();
  expect(memoryScope.getAllByRole('status')).toHaveLength(1);

  await act(async () => { readback.resolve(response({ memories: hasMemory ? [memory] : [] })); await readback.promise; });
  const empty = await memoryScope.findByText('此范围暂无记忆。');
  expect(empty.closest('[role="status"]')).toBeTruthy();
  expect(memoryScope.getByRole('status')).toBe(status);
  expect(memoryScope.getAllByRole('status')).toHaveLength(1);
  expect({ reads, writes }).toEqual({ reads: 2, writes: 1 });
});

test('background cancels a pending memory read, ignores its late response and requires manual refresh', async () => {
  const late = deferred<Response>();
  let signal!: AbortSignal;
  let reads = 0;
  installFetch((_path, init) => {
    reads++;
    if (reads === 1) { signal = init.signal!; return late.promise; }
    return response({ memories: [memory] });
  });
  open();
  expect(reads).toBe(1);
  expect(screen.queryByText('此范围暂无记忆。')).toBeNull();
  visibility(true);
  expect(signal.aborted).toBe(true);
  expect(screen.getByText(/页面进入后台后已暂停记忆读取/)).toBeTruthy();
  await act(async () => late.resolve(response({ memories: [{ ...memory, value: '迟到的记忆' }] })));
  expect(screen.queryByText('迟到的记忆')).toBe(null);
  expect(screen.queryByText('此范围暂无记忆。')).toBeNull();
  visibility(false);
  await act(async () => {});
  expect(reads).toBe(1);
  fireEvent.click(screen.getByRole('button', { name: '刷新记忆' }));
  await screen.findByText('中文');
  expect(reads).toBe(2);
});

test('a memory panel opened in the background waits for an explicit refresh', async () => {
  let reads = 0;
  installFetch(() => { reads++; return response({ memories: [memory] }); });
  Object.defineProperty(document, 'hidden', { configurable: true, value: true });
  render(<MemoryPanel api={new Api('synthetic', vi.fn())} topicId="topic-a" onChanged={vi.fn()} />);
  expect(reads).toBe(0);
  expect(screen.queryByText('此范围暂无记忆。')).toBeNull();
  visibility(false);
  await act(async () => {});
  expect(reads).toBe(0);
  fireEvent.click(screen.getByRole('button', { name: '刷新记忆' }));
  await screen.findByText('中文');
  expect(reads).toBe(1);
});

test('strict effect replay still accepts the active memory read', async () => {
  installFetch(() => response({ memories: [memory] }));
  render(<StrictMode><MemoryPanel api={new Api('synthetic', vi.fn())} topicId="topic-a" onChanged={vi.fn()} /></StrictMode>);
  await screen.findByText('中文');
  expect((screen.getByRole('button', { name: '更正 language' }) as HTMLButtonElement).disabled).toBe(false);
});

test('a hidden read requirement survives leaving and reopening the entire memory panel', async () => {
  const api = new Api('synthetic', vi.fn());
  let reads = 0;
  installFetch(() => { reads++; return response({ memories: [memory] }); });
  const first = render(<MemoryPanel api={api} topicId="topic-a" onChanged={vi.fn()} />);
  await screen.findByText('中文');
  visibility(true); visibility(false);
  first.unmount();
  render(<MemoryPanel api={api} topicId="topic-a" onChanged={vi.fn()} />);
  expect(reads).toBe(1);
  expect(screen.getByText(/请手动刷新以核对当前记忆/)).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: '刷新记忆' }));
  await screen.findByText('中文');
  expect(reads).toBe(2);
});

test('manual refresh failure preserves an unsubmitted memory draft', async () => {
  let reads = 0;
  installFetch(() => ++reads === 1 ? response({ memories: [memory] }) : response({ error: { code: 'network_unavailable' } }, 503));
  open();
  await screen.findByText('中文');
  fireEvent.change(screen.getByLabelText('记忆键'), { target: { value: 'preferred-style' } });
  fireEvent.change(screen.getByLabelText('记忆内容'), { target: { value: '简洁但完整' } });
  visibility(true); visibility(false);
  fireEvent.click(screen.getByRole('button', { name: '刷新记忆' }));
  await screen.findByRole('alert');
  expect(screen.queryByText('此范围暂无记忆。')).toBeNull();
  expect((screen.getByLabelText('记忆键') as HTMLInputElement).value).toBe('preferred-style');
  expect((screen.getByLabelText('记忆内容') as HTMLTextAreaElement).value).toBe('简洁但完整');
  expect(reads).toBe(2);
});

test('manual refresh preserves but locks a draft based on an older memory version', async () => {
  let reads = 0;
  let writes = 0;
  installFetch(() => {
    reads++;
    return response({ memories: [{ ...memory, value: reads === 1 ? '中文' : '服务端新版本', version: reads }] });
  });
  open();
  await screen.findByText('中文');
  fireEvent.click(screen.getByRole('button', { name: '更正 language' }));
  fireEvent.change(screen.getByLabelText('记忆内容'), { target: { value: '我的未提交草稿' } });
  visibility(true); visibility(false);
  fireEvent.click(screen.getByRole('button', { name: '刷新记忆' }));
  await screen.findByText(/此记忆已在其他位置更新/);
  expect(screen.queryByText('此范围暂无记忆。')).toBeNull();
  expect((screen.getByLabelText('记忆内容') as HTMLTextAreaElement).value).toBe('我的未提交草稿');
  expect((screen.getByRole('button', { name: '保存更正' }) as HTMLButtonElement).disabled).toBe(true);
  expect(reads).toBe(2);
  expect(writes).toBe(0);
});

test('canceling an edit during refresh does not restore the canceled draft from the late response', async () => {
  const refreshed = deferred<Response>();
  let reads = 0;
  installFetch((_path, init) => {
    reads++;
    if (reads === 1) return response({ memories: [memory] });
    expect(init.signal).toBeTruthy();
    return refreshed.promise;
  });
  open();
  await screen.findByText('中文');
  fireEvent.click(screen.getByRole('button', { name: '更正 language' }));
  fireEvent.change(screen.getByLabelText('记忆内容'), { target: { value: '暂存更正' } });
  fireEvent.click(screen.getByRole('button', { name: '刷新记忆' }));
  fireEvent.click(screen.getByRole('button', { name: '取消更正' }));
  expect((screen.getByLabelText('记忆键') as HTMLInputElement).value).toBe('');
  await act(async () => refreshed.resolve(response({ memories: [memory] })));
  expect((screen.getByLabelText('记忆键') as HTMLInputElement).value).toBe('');
  expect((screen.getByLabelText('记忆内容') as HTMLTextAreaElement).value).toBe('');
  expect(screen.queryByRole('button', { name: '取消更正' })).toBe(null);
  expect(reads).toBe(2);
});

test('background keeps a memory write alive and verification remains scoped to the changed memory', async () => {
  const pendingWrite = deferred<Response>();
  let writeSignal!: AbortSignal;
  let reads = 0;
  let writes = 0;
  const fetcher = installFetch((_path, init) => {
    if (init.method === 'POST') { writes++; writeSignal = init.signal!; return pendingWrite.promise; }
    reads++;
    return response({ memories: reads === 1 ? [memory] : [] });
  });
  open();
  await screen.findByText('中文');
  fireEvent.click(screen.getByRole('button', { name: '忘记 language' }));
  fireEvent.click(screen.getByRole('button', { name: '确认忘记' }));
  expect(writes).toBe(1);
  expect((screen.getByRole('button', { name: '个人记忆' }) as HTMLButtonElement).disabled).toBe(true);
  visibility(true);
  expect(writeSignal.aborted).toBe(false);
  visibility(false);
  await act(async () => {});
  expect(reads).toBe(1);
  await act(async () => pendingWrite.resolve(response({ deleted: true })));
  expect(reads).toBe(1);
  expect(screen.getByText(/页面进入后台后已暂停记忆读取/)).toBeTruthy();
  expect(screen.queryByRole('button', { name: '忘记 language' })).toBe(null);
  expect((screen.getByLabelText('记忆内容') as HTMLTextAreaElement).disabled).toBe(true);
  expect((screen.getByRole('button', { name: '个人记忆' }) as HTMLButtonElement).disabled).toBe(false);
  fireEvent.click(screen.getByRole('button', { name: '个人记忆' }));
  await screen.findByText('此范围暂无记忆。');
  expect(reads).toBe(2);
  fireEvent.click(screen.getByRole('button', { name: '刷新记忆' }));
  await screen.findByText('此范围暂无记忆。');
  expect(reads).toBe(3);
  fireEvent.click(screen.getByRole('button', { name: '主题记忆' }));
  expect(reads).toBe(3);
  expect(screen.getByText(/请手动刷新以核对当前记忆/)).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: '刷新记忆' }));
  await screen.findByText('此范围暂无记忆。');
  expect(reads).toBe(4);
  expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(1);
});

test('a write survives leaving the panel; background while waiting still requires manual verification', async () => {
  const pendingWrite = deferred<Response>();
  const api = new Api('synthetic', vi.fn());
  let writeSignal!: AbortSignal;
  let reads = 0;
  let writes = 0;
  installFetch((_path, init) => {
    if (init.method === 'POST') { writes++; writeSignal = init.signal!; return pendingWrite.promise; }
    reads++;
    return response({ memories: reads === 1 ? [memory] : [] });
  });
  const first = render(<MemoryPanel api={api} topicId="topic-a" onChanged={vi.fn()} />);
  await screen.findByText('中文');
  fireEvent.click(screen.getByRole('button', { name: '忘记 language' }));
  fireEvent.click(screen.getByRole('button', { name: '确认忘记' }));
  expect(writes).toBe(1);
  first.unmount();
  expect(writeSignal.aborted).toBe(false);
  // The visibility change happens while no MemoryPanel is mounted.
  visibility(true); visibility(false);
  await act(async () => pendingWrite.resolve(response({ deleted: true })));
  expect(reads).toBe(1);
  render(<MemoryPanel api={api} topicId="topic-a" onChanged={vi.fn()} />);
  expect(reads).toBe(1);
  expect(screen.getByText(/请手动刷新以核对当前记忆/)).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: '刷新记忆' }));
  await screen.findByText('此范围暂无记忆。');
  expect(reads).toBe(2);
  expect(writes).toBe(1);
});

test('manual verification accepts the version returned by this panel’s successful correction', async () => {
  const pendingWrite = deferred<Response>();
  let reads = 0;
  installFetch((_path, init) => {
    if (init.method === 'POST') return pendingWrite.promise;
    reads++;
    return response({ memories: [reads === 1 ? memory : { ...memory, value: '简体中文', version: 2 }] });
  });
  open();
  await screen.findByText('中文');
  fireEvent.click(screen.getByRole('button', { name: '更正 language' }));
  fireEvent.change(screen.getByLabelText('记忆内容'), { target: { value: '简体中文' } });
  fireEvent.click(screen.getByRole('button', { name: '保存更正' }));
  visibility(true);
  await act(async () => pendingWrite.resolve(response({ memory: { ...memory, value: '简体中文', version: 2 } })));
  expect(reads).toBe(1);
  visibility(false);
  fireEvent.click(screen.getByRole('button', { name: '刷新记忆' }));
  await screen.findByText('简体中文');
  expect(screen.queryByText(/此记忆已在其他位置更新/)).toBe(null);
  expect((screen.getByRole('button', { name: '保存更正' }) as HTMLButtonElement).disabled).toBe(false);
  expect((screen.getByLabelText('记忆内容') as HTMLTextAreaElement).value).toBe('简体中文');
  expect(reads).toBe(2);
});

test('a mismatched correction receipt cannot advance an unsaved draft CAS version', async () => {
  const pendingWrite = deferred<Response>();
  let reads = 0;
  let writes = 0;
  installFetch((_path, init) => {
    if (init.method === 'POST') { writes++; return pendingWrite.promise; }
    reads++;
    return response({ memories: [reads === 1 ? memory : { ...memory, value: '另一处已保存的内容', version: 3 }] });
  });
  open();
  await screen.findByText('中文');
  fireEvent.click(screen.getByRole('button', { name: '更正 language' }));
  fireEvent.change(screen.getByLabelText('记忆内容'), { target: { value: '我的未提交更正' } });
  fireEvent.click(screen.getByRole('button', { name: '保存更正' }));
  visibility(true);
  await act(async () => pendingWrite.resolve(response({ memory: { ...memory, value: '另一处已保存的内容', version: 3 } })));
  visibility(false);
  fireEvent.click(screen.getByRole('button', { name: '刷新记忆' }));
  await screen.findByText(/此记忆已在其他位置更新/);
  expect((screen.getByLabelText('记忆内容') as HTMLTextAreaElement).value).toBe('我的未提交更正');
  expect((screen.getByRole('button', { name: '保存更正' }) as HTMLButtonElement).disabled).toBe(true);
  expect(reads).toBe(2);
  expect(writes).toBe(1);
});

test('strict effect replay while waiting for a shared memory write performs one verification read', async () => {
  const pendingWrite = deferred<Response>();
  const api = new Api('synthetic', vi.fn());
  let reads = 0;
  let writes = 0;
  installFetch((_path, init) => {
    if (init.method === 'POST') { writes++; return pendingWrite.promise; }
    reads++;
    return response({ memories: reads === 1 ? [memory] : [] });
  });
  const first = render(<MemoryPanel api={api} topicId="topic-a" onChanged={vi.fn()} />);
  await screen.findByText('中文');
  fireEvent.click(screen.getByRole('button', { name: '忘记 language' }));
  fireEvent.click(screen.getByRole('button', { name: '确认忘记' }));
  first.unmount();
  render(<StrictMode><MemoryPanel api={api} topicId="topic-a" onChanged={vi.fn()} /></StrictMode>);
  expect(reads).toBe(1);
  await act(async () => pendingWrite.resolve(response({ deleted: true })));
  await screen.findByText('此范围暂无记忆。');
  expect(reads).toBe(2);
  expect(writes).toBe(1);
});

test.each(['correct', 'forget'])('successful %s with failed readback permits explicit read recovery without another write', async action => {
  let reads = 0;
  const fetcher = installFetch((path, init) => {
    if (path.startsWith('/v1/memories') && init.method === 'GET') {
      reads++;
      if (reads === 2) return response({ error: { code: 'network_unavailable' } }, 503);
      return response({ memories: reads === 1 ? [memory] : action === 'forget' ? [] : [{ ...memory, value: '简体中文', version: 2 }] });
    }
    if (init.method === 'POST') return response(action === 'forget' ? { deleted: true } : { memory: { ...memory, value: '简体中文', version: 2 } });
  });
  open();
  if (action === 'correct') {
    fireEvent.click(await screen.findByRole('button', { name: '更正 language' }));
    fireEvent.change(screen.getByLabelText('记忆内容'), { target: { value: '简体中文' } });
    fireEvent.click(screen.getByRole('button', { name: '保存更正' }));
  } else {
    fireEvent.click(await screen.findByRole('button', { name: '忘记 language' }));
    fireEvent.click(screen.getByRole('button', { name: '确认忘记' }));
  }
  await screen.findByRole('alert');
  expect((screen.getByRole('button', { name: '刷新记忆' }) as HTMLButtonElement).disabled).toBe(false);
  expect((screen.getByRole('button', { name: '明确保存记忆' }) as HTMLButtonElement).disabled).toBe(true);
  fireEvent.click(screen.getByRole('button', { name: '刷新记忆' }));
  await screen.findByText(action === 'forget' ? '此范围暂无记忆。' : '简体中文');
  expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(1);
  expect(reads).toBe(3);
});

test('a memory receipt for another topic is rejected before showing its content', async () => {
  installFetch(() => response({ memories: [{ ...memory, topic_id: 'topic-b', value: 'OTHER_SCOPE_PRIVATE' }] }));
  open();
  await screen.findByRole('alert');
  expect(screen.queryByText('此范围暂无记忆。')).toBeNull();
  expect(screen.queryByText('OTHER_SCOPE_PRIVATE')).toBe(null);
  expect((screen.getByLabelText('记忆内容') as HTMLTextAreaElement).disabled).toBe(true);
});

test.each([
  ['null list', { memories: null }],
  ['duplicate identity', { memories: [memory, memory] }],
  ['unsafe CAS version', { memories: [{ ...memory, version: Number.MAX_SAFE_INTEGER + 1 }] }],
  ['wrong scope kind', { memories: [{ ...memory, scope: 'profile' }] }],
  ['missing value', { memories: [{ scope: 'topic', topic_id: 'topic-a', key: 'x', version: 1 }] }],
])('invalid %s does not crash or enable writes; refresh can recover', async (_, bad) => {
  let reads = 0;
  const fetcher = installFetch(() => response(++reads === 1 ? bad : { memories: [memory] }));
  open(); await screen.findByRole('alert');
  expect((screen.getByRole('button', { name: '刷新记忆' }) as HTMLButtonElement).disabled).toBe(false);
  expect((screen.getByLabelText('记忆键') as HTMLInputElement).disabled).toBe(true);
  fireEvent.click(screen.getByRole('button', { name: '刷新记忆' }));
  await screen.findByText('中文');
  expect(fetcher.mock.calls.every(([, init]) => init.method === 'GET')).toBe(true);
});

test('personal memories require profile scope with a null topic and preserve CAS when corrected', async () => {
  let personal = { ...memory, scope: 'profile', topic_id: null, value: '个人偏好', version: 4 };
  const fetcher = installFetch((path, init) => {
    if (init.method === 'POST') { personal = { ...personal, value: '新的个人偏好', version: 5 }; return response({ memory: personal }); }
    return response({ memories: path.includes('?') ? [] : [personal] });
  });
  open(); await screen.findByText('此范围暂无记忆。');
  fireEvent.click(screen.getByRole('button', { name: '个人记忆' }));
  fireEvent.click(await screen.findByRole('button', { name: '更正 language' }));
  fireEvent.change(screen.getByLabelText('记忆内容'), { target: { value: '新的个人偏好' } });
  fireEvent.click(screen.getByRole('button', { name: '保存更正' }));
  await screen.findByText('新的个人偏好');
  const post = fetcher.mock.calls.find(([, init]) => init.method === 'POST')!;
  expect(JSON.parse(String(post[1].body))).toEqual({ topic_id: null, key: 'language', expected_version: 4, value: '新的个人偏好' });
});

test('a topic named personal cannot carry its forget confirmation into profile memory', async () => {
  const fetcher = installFetch((path, init) => {
    if (init.method === 'POST') return response({ deleted: true });
    return response({ memories: path.includes('?') ? [{ ...memory, topic_id: 'personal', version: 7, value: '仅主题内容' }] : [{ ...memory, scope: 'profile', topic_id: null, version: 9, value: '仅个人内容' }] });
  });
  render(<MemoryPanel api={new Api('synthetic', vi.fn())} topicId="personal" onChanged={vi.fn()} />);
  fireEvent.click(await screen.findByRole('button', { name: '忘记 language' }));
  expect(screen.getByRole('button', { name: '确认忘记' })).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: '个人记忆' }));
  await screen.findByText('仅个人内容');
  expect(screen.queryByText('仅主题内容')).toBe(null);
  expect(screen.queryByRole('button', { name: '确认忘记' })).toBe(null);
  expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(0);
  fireEvent.click(screen.getByRole('button', { name: '忘记 language' }));
  fireEvent.click(screen.getByRole('button', { name: '确认忘记' }));
  await screen.findByText('仅个人内容');
  const posts = fetcher.mock.calls.filter(([, init]) => init.method === 'POST');
  expect(posts).toHaveLength(1);
  expect(JSON.parse(String(posts[0][1].body))).toEqual({ topic_id: null, key: 'language', expected_version: 9 });
});
