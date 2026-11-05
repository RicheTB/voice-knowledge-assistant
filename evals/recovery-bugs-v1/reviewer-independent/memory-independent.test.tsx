import { act, fireEvent, render, screen } from '@testing-library/react';
import { expect, test, vi } from 'vitest';
import { Api } from '../../../apps/client/src/api';
import { MemoryPanel } from '../../../apps/client/src/MemoryPanel';
import { deferred, response } from '../../../apps/client/src/test-utils';

const base = { scope: 'topic', topic_id: 'topic-a', key: 'review-key', value: '合成内容', version: 7 };
const isDisabled = (element: HTMLElement) => (element as HTMLButtonElement).disabled;
const badJSON = () => new Response('{', { headers: { 'Content-Type': 'application/json' } });
const mount = (topicId = 'topic-a') => {
  const api = new Api('reviewer-synthetic', vi.fn());
  const onChanged = vi.fn();
  return { api, onChanged, ...render(<MemoryPanel api={api} topicId={topicId} onChanged={onChanged} />) };
};
async function create() {
  await screen.findByText('此范围暂无记忆。');
  fireEvent.change(screen.getByLabelText('记忆键'), { target: { value: base.key } });
  fireEvent.change(screen.getByLabelText('记忆内容'), { target: { value: base.value } });
  fireEvent.click(screen.getByRole('button', { name: '明确保存记忆' }));
}

test.each(['network', 'json', 'shape'])('create readback %s failure permits only GET recovery', async kind => {
  let reads = 0;
  const fetcher = vi.fn((_path, init) => {
    if (init.method === 'POST') return Promise.resolve(response({ memory: { ...base, version: 1 } }));
    reads++;
    if (reads === 2) return kind === 'network' ? Promise.reject(new TypeError('synthetic disconnect')) : Promise.resolve(kind === 'json' ? badJSON() : response({ memories: [{ ...base, value: [] }] }));
    return Promise.resolve(response({ memories: reads === 1 ? [] : [{ ...base, version: 1 }] }));
  });
  vi.stubGlobal('fetch', fetcher); mount(); await create();
  await screen.findByRole('alert');
  expect(isDisabled(screen.getByRole('button', { name: '刷新记忆' }))).toBe(false);
  expect(isDisabled(screen.getByLabelText('记忆内容'))).toBe(true);
  fireEvent.submit(screen.getByLabelText('记忆内容').closest('form')!);
  fireEvent.click(screen.getByRole('button', { name: '刷新记忆' }));
  await screen.findByText(base.value);
  expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(1);
  expect(reads).toBe(3);
});

test('unknown POST stays locked through network and malformed GETs, then uses newly read CAS', async () => {
  let reads = 0; let writes = 0;
  const fetcher = vi.fn((_path, init) => {
    if (init.method === 'POST') {
      writes++;
      return writes === 1 ? Promise.reject(new TypeError('lost receipt')) : Promise.resolve(response({ memory: { ...base, version: 10 } }));
    }
    reads++;
    if (reads === 2) return Promise.reject(new TypeError('read unavailable'));
    if (reads === 3) return Promise.resolve(badJSON());
    return Promise.resolve(response({ memories: reads === 1 ? [] : [{ ...base, version: 9 }] }));
  });
  vi.stubGlobal('fetch', fetcher); const view = mount(); await create();
  await screen.findByRole('alert');
  expect(reads).toBe(1);
  for (let i = 0; i < 2; i++) {
    fireEvent.submit(screen.getByLabelText('记忆内容').closest('form')!);
    fireEvent.click(screen.getByRole('button', { name: '刷新记忆' }));
    await screen.findByRole('alert');
    expect(isDisabled(screen.getByLabelText('记忆内容'))).toBe(true);
    expect(writes).toBe(1);
  }
  fireEvent.click(screen.getByRole('button', { name: '刷新记忆' }));
  fireEvent.click(await screen.findByRole('button', { name: `更正 ${base.key}` }));
  fireEvent.change(screen.getByLabelText('记忆内容'), { target: { value: '明确更正' } });
  fireEvent.click(screen.getByRole('button', { name: '保存更正' }));
  await screen.findByText(base.value);
  const posts = fetcher.mock.calls.filter(([, init]) => init.method === 'POST');
  expect(posts).toHaveLength(2);
  expect(JSON.parse(posts[1][1].body)).toMatchObject({ expected_version: 9, value: '明确更正' });
  expect(view.onChanged).toHaveBeenCalledTimes(2);
});

test.each(['switch', 'unmount'])('late write receipt after %s does not trigger readback', async mode => {
  const receipt = deferred<Response>();
  const fetcher = vi.fn((_path, init) => init.method === 'POST' ? receipt.promise : Promise.resolve(response({ memories: [] })));
  vi.stubGlobal('fetch', fetcher); const view = mount(); await create();
  const signal = fetcher.mock.calls.find(([, init]) => init.method === 'POST')![1].signal;
  if (mode === 'switch') { fireEvent.click(screen.getByRole('button', { name: '个人记忆' })); await screen.findByText('此范围暂无记忆。'); }
  else view.unmount();
  expect(signal.aborted).toBe(true);
  const count = fetcher.mock.calls.length;
  await act(async () => receipt.resolve(response({ memory: base })));
  expect(fetcher).toHaveBeenCalledTimes(count);
  expect(view.onChanged).toHaveBeenCalledTimes(1);
});

test('legal profile projection accepts a 128-char key, 2000 astral chars and tab/newline text', async () => {
  const values = [{ ...base, scope: 'profile', topic_id: null, key: 'k'.repeat(128), value: '😀'.repeat(2000) }, { ...base, scope: 'profile', topic_id: null, key: ' spaced key ', value: '行一\n\t行二' }];
  vi.stubGlobal('fetch', vi.fn(path => Promise.resolve(response({ memories: String(path).includes('?') ? [] : values }))));
  mount(); await screen.findByText('此范围暂无记忆。');
  fireEvent.click(screen.getByRole('button', { name: '个人记忆' }));
  await screen.findByText(values[0].value);
  expect(screen.queryByRole('alert')).toBeNull();
  expect(isDisabled(screen.getByLabelText('记忆内容'))).toBe(false);
});

test('topic named personal must remount before exposing the profile scope', async () => {
  const topicMemory = { ...base, topic_id: 'personal', value: 'TOPIC_ONLY_SYNTHETIC' };
  const fetcher = vi.fn(path => Promise.resolve(response({ memories: String(path).includes('?') ? [topicMemory] : [] })));
  vi.stubGlobal('fetch', fetcher); mount('personal');
  await screen.findByText(topicMemory.value);
  fireEvent.click(screen.getByRole('button', { name: '个人记忆' }));
  expect(screen.queryByText(topicMemory.value)).toBeNull();
  await screen.findByText('此范围暂无记忆。');
  expect(fetcher.mock.calls.map(([path]) => path)).toEqual(['/v1/memories?topic_id=personal', '/v1/memories']);
});

test('pending delete from topic personal must not carry into profile scope', async () => {
  const topicMemory = { ...base, topic_id: 'personal' };
  const fetcher = vi.fn((_path, init) => Promise.resolve(response(init.method === 'POST' ? { deleted: true } : { memories: [topicMemory] })));
  vi.stubGlobal('fetch', fetcher); mount('personal');
  fireEvent.click(await screen.findByRole('button', { name: `忘记 ${base.key}` }));
  fireEvent.click(screen.getByRole('button', { name: '个人记忆' }));
  const staleConfirm = screen.queryByRole('button', { name: '确认忘记' });
  if (staleConfirm) fireEvent.click(staleConfirm);
  await act(async () => { await Promise.resolve(); });
  expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST').map(([, init]) => JSON.parse(init.body))).toEqual([]);
});
