import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { describe, expect, test, vi } from 'vitest';
import { App } from './App';
import { chooseTopic, connect, deferred, installFetch, job, response, topicA, topicB } from './test-utils';

describe('session boundary', () => {
  test('uses masked memory credential in Authorization only; logout aborts and clears it', async () => {
    const storageWrite = vi.spyOn(Storage.prototype, 'setItem');
    const storageRead = vi.spyOn(Storage.prototype, 'getItem');
    const cookieWrite = vi.spyOn(Document.prototype, 'cookie', 'set');
    const old = deferred<Response>();
    const fetcher = installFetch(path => path === '/v1/topics' ? old.promise : undefined);
    render(<App />);
    expect((screen.getByLabelText('访问令牌') as HTMLInputElement).type).toBe('password');
    connect('synthetic-private-token');
    const [path, options] = fetcher.mock.calls[0];
    expect(path).toBe('/v1/topics');
    expect(options.credentials).toBe('omit');
    expect(options.headers).toEqual({ Authorization: 'Bearer synthetic-private-token' });
    expect(document.body.textContent).not.toContain('synthetic-private-token');
    fireEvent.click(screen.getByRole('button', { name: '退出登录' }));
    expect(options.signal?.aborted).toBe(true);
    expect((screen.getByLabelText('访问令牌') as HTMLInputElement).value).toBe('');
    expect(storageRead).not.toHaveBeenCalled(); expect(storageWrite).not.toHaveBeenCalled(); expect(cookieWrite).not.toHaveBeenCalled();
    await act(async () => old.resolve(response({ topics: [topicA], next_after: null })));
    expect(screen.queryByRole('button', { name: /主题甲/ })).toBe(null);
  });
  test('does not let old topic source reads overwrite the selected topic', async () => {
    const old = deferred<Response>();
    installFetch(path => path === '/v1/topics/topic-a/sources' ? old.promise : undefined);
    render(<App />); connect();
    fireEvent.click(await screen.findByRole('button', { name: /主题甲/ }));
    await chooseTopic('主题乙');
    await act(async () => old.resolve(response({ sources: [{ source_id: 'OLD_SOURCE_SENTINEL', version_sha256: 'a'.repeat(64), char_count: 5 }], has_more: false })));
    expect(screen.getByRole('heading', { level: 1 }).textContent).toBe('主题乙');
    expect(document.body.textContent).not.toContain('OLD_SOURCE_SENTINEL');
  });
  test('401 exits the session and drops all authenticated content', async () => {
    installFetch(path => path === '/v1/topics' ? response({ error: { code: 'unauthorized' } }, 401) : undefined);
    render(<App />); connect();
    await screen.findByText('凭据无效或已过期，连接已退出，页面状态已清空。');
    expect(screen.queryByRole('button', { name: '退出登录' })).toBe(null);
  });
});

describe('topic creation and pagination', () => {
  test('creates from Chinese name with generated ID and keeps uncertain ID until directory confirms', async () => {
    let createdId = '';
    let confirmed = false;
    const fetcher = installFetch((path, init) => {
      if (path === '/v1/topics' && init.method === 'POST') {
        createdId = JSON.parse(String(init.body)).topic_id;
        return Promise.reject(new TypeError('synthetic disconnect'));
      }
      if (path === '/v1/topics') return response({ topics: confirmed ? [{ ...topicA, topic_id: createdId, name: '中文研究' }] : [], next_after: null });
    });
    render(<App />); connect();
    await screen.findByText('还没有主题。先为你的资料建立一个空间。');
    fireEvent.click(screen.getByRole('button', { name: /创建主题/ }));
    fireEvent.change(screen.getByLabelText('主题名称'), { target: { value: ' 中文研究 ' } });
    fireEvent.click(screen.getByRole('button', { name: '创建并打开' }));
    await screen.findByRole('button', { name: '请先刷新目录确认结果' });
    expect(createdId).toMatch(/^topic-[0-9a-f-]{36}$/);
    expect((screen.getByLabelText('主题 ID（可选编辑）') as HTMLInputElement).value).toBe(createdId);
    expect((screen.getByLabelText('主题 ID（可选编辑）') as HTMLInputElement).disabled).toBe(true);
    expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(1);
    confirmed = true;
    fireEvent.click(screen.getByRole('button', { name: '刷新' }));
    await screen.findByRole('heading', { name: '中文研究', level: 1 });
    expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(1);
  });
  test.each(['\u200b', '\ue000', '\u0000'])('rejects category C name suffix %j', async suffix => {
    installFetch(); render(<App />); connect();
    await screen.findByRole('button', { name: /主题甲/ });
    fireEvent.click(screen.getByRole('button', { name: /创建主题/ }));
    fireEvent.change(screen.getByLabelText('主题名称'), { target: { value: `主题${suffix}` } });
    expect((screen.getByRole('button', { name: '创建并打开' }) as HTMLButtonElement).disabled).toBe(true);
  });
  test('loads another directory page using only the server cursor', async () => {
    const fetcher = installFetch(path => {
      if (path === '/v1/topics') return response({ topics: [topicA], next_after: 'topic-a' });
      if (path === '/v1/topics?after=topic-a') return response({ topics: [topicB], next_after: null });
    });
    render(<App />); connect();
    fireEvent.click(await screen.findByRole('button', { name: /加载下一页/ }));
    await screen.findByRole('button', { name: /主题乙/ });
    expect(screen.getByRole('button', { name: /主题甲/ })).toBeTruthy();
    expect(fetcher.mock.calls.some(([path]) => path === '/v1/topics?after=topic-a')).toBe(true);
    await waitFor(() => expect(screen.queryByRole('button', { name: /加载下一页/ })).toBe(null));
  });
});

test('a successful import refreshes topic counts and index status in the directory', async () => {
  let directoryReads = 0;
  installFetch(path => {
    if (path === '/v1/topics') {
      directoryReads++;
      return response({ topics: [{ ...topicA, source_count: directoryReads > 1 ? 3 : 0, indexed: directoryReads > 1 }], next_after: null });
    }
    if (path.endsWith('/jobs')) return response({ jobs: [{
      task_id: '12345678-1234-1234-1234-123456789012', state: 'succeeded', attempts: 1,
      scope_id: 'topic-a', owner_id: 'local', profile_id: 'test', base_data_revision: 0,
      base_index_revision: 0, result_generation_id: '12345678-1234-1234-1234-123456789012',
      result_index_revision: 1, result_current: true, error_code: null, inputs: job.inputs,
    }], has_more: false });
  });
  render(<App />); connect();
  fireEvent.click(await screen.findByRole('button', { name: /主题甲/ }));
  await screen.findByText('3 个来源 · 已有索引');
  expect(directoryReads).toBe(2);
});
