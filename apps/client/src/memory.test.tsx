import { act, fireEvent, screen, waitFor, within } from '@testing-library/react';
import { expect, test } from 'vitest';
import { chatFetch, workspace } from './chat-test-utils';
import { deferred, response } from './test-utils';

const memory = { scope: 'topic', topic_id: 'topic-a', key: 'answer-language', value: '请用中文回答', version: 3 };
async function openMemory() { await workspace(); fireEvent.click(screen.getByRole('button', { name: '记忆管理' })); }
test('memory correction uses CAS and forgetting requires confirmation with current version', async () => {
  let current = memory;
  const fetcher = chatFetch((path, init) => {
    if (path.startsWith('/v1/memories') && init.method === 'GET') return response({ memories: [current] });
    if (path === '/v1/memories' && init.method === 'POST') { current = { ...memory, version: 4, value: '请用简体中文回答' }; return response({ memory: current }); }
    if (String(path).endsWith('/memories/delete')) return response({ deleted: true });
  });
  await openMemory(); fireEvent.click(await screen.findByRole('button', { name: '更正 answer-language' }));
  fireEvent.change(screen.getByLabelText('记忆内容'), { target: { value: '请用简体中文回答' } });
  fireEvent.click(screen.getByRole('button', { name: '保存更正' }));
  await screen.findByText('请用简体中文回答');
  expect(screen.queryByText('此范围暂无记忆。')).toBeNull();
  expect(JSON.parse(String(fetcher.mock.calls.find(([path, init]) => path === '/v1/memories' && init.method === 'POST')![1].body))).toEqual({ topic_id: 'topic-a', key: memory.key, value: '请用简体中文回答', expected_version: 3 });
  fireEvent.click(screen.getByRole('button', { name: '忘记 answer-language' }));
  expect(fetcher.mock.calls.some(([path]) => String(path).endsWith('/memories/delete'))).toBe(false);
  fireEvent.click(screen.getByRole('button', { name: '确认忘记' }));
  await waitFor(() => expect(fetcher.mock.calls.some(([path]) => String(path).endsWith('/memories/delete'))).toBe(true));
  expect(JSON.parse(String(fetcher.mock.calls.find(([path]) => String(path).endsWith('/memories/delete'))![1].body))).toEqual({ topic_id: 'topic-a', key: memory.key, expected_version: 4 });
});

test('personal scope has no topic query and rejects late topic private memory', async () => {
  const old = deferred<Response>();
  const fetcher = chatFetch(path => {
    if (path === '/v1/memories?topic_id=topic-a') return old.promise;
    if (path === '/v1/memories') return response({ memories: [] });
  });
  await openMemory();
  expect(screen.getByText('个人记忆可跨你的主题和会话使用；主题记忆仅属于当前主题。记忆是否随问题发送，取决于“模型与授权”的数据类别设置；未授权所需类别时，本次请求会被拒绝。')).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: '个人记忆' }));
  const memoryScope = within(screen.getByRole('heading', { name: '记忆管理' }).closest('section')!);
  const empty = await memoryScope.findByText('此范围暂无记忆。');
  expect(empty.closest('[role="status"]')).toBeTruthy();
  await act(async () => old.resolve(response({ memories: [{ ...memory, value: 'OLD_TOPIC_PRIVATE_MEMORY' }] })));
  expect(screen.queryByText('OLD_TOPIC_PRIVATE_MEMORY')).toBe(null);
  expect(memoryScope.getAllByRole('status')).toHaveLength(1);
  expect(fetcher.mock.calls.some(([path]) => path === '/v1/memories')).toBe(true);
  fireEvent.change(screen.getByLabelText('记忆键'), { target: { value: 'language' } });
  fireEvent.change(screen.getByLabelText('记忆内容'), { target: { value: '中文' } });
  fireEvent.click(screen.getByRole('button', { name: '明确保存记忆' }));
  await waitFor(() => expect(fetcher.mock.calls.some(([, init]) => init.method === 'POST')).toBe(true));
  expect(JSON.parse(String(fetcher.mock.calls.find(([, init]) => init.method === 'POST')![1].body)).topic_id).toBe(null);
});

test('memory CAS conflict locks mutation until explicit refresh, without replay', async () => {
  const fetcher = chatFetch((path, init) => {
    if (path.startsWith('/v1/memories') && init.method === 'GET') return response({ memories: [memory] });
    if (path === '/v1/memories' && init.method === 'POST') return response({ error: { code: 'version_conflict' } }, 409);
  });
  await openMemory(); fireEvent.click(await screen.findByRole('button', { name: '更正 answer-language' }));
  fireEvent.change(screen.getByLabelText('记忆内容'), { target: { value: '修改内容' } });
  fireEvent.click(screen.getByRole('button', { name: '保存更正' }));
  await screen.findByText(/请刷新当前记忆核对结果/);
  expect((screen.getByRole('button', { name: '保存更正' }) as HTMLButtonElement).disabled).toBe(true);
  expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(1);
});
