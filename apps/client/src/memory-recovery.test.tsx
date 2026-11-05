import { fireEvent, render, screen } from '@testing-library/react';
import { expect, test, vi } from 'vitest';
import { Api } from './api';
import { MemoryPanel } from './MemoryPanel';
import { installFetch, response } from './test-utils';

const memory = { scope: 'topic', topic_id: 'topic-a', key: 'language', value: '中文', version: 1 };
const open = () => render(<MemoryPanel api={new Api('synthetic', vi.fn())} topicId="topic-a" onChanged={vi.fn()} />);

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
