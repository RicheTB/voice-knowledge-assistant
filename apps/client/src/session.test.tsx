import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { describe, expect, test, vi } from 'vitest';
import { App } from './App';
import { config as enabledChatConfig, conversation as sampleConversation } from './chat-test-utils';
import { chooseTopic, connect, deferred, installFetch, job, response, syntheticFile, topicA, topicB } from './test-utils';
import type { CollectionJob, CollectionPolicy } from './source-contracts';

const { createHash, webcrypto } = await vi.importActual<{
  createHash: (algorithm: string) => { update: (input: string, encoding: string) => { digest: (encoding: 'hex') => string } };
  webcrypto: Crypto;
}>('node:crypto');

describe('session boundary', () => {
  test('topic directory announces an empty state only after the directory read succeeds', async () => {
    const directory = deferred<Response>();
    installFetch(path => path === '/v1/topics' ? directory.promise : undefined);
    render(<App />); connect();

    expect(screen.queryByText('还没有主题。先为你的资料建立一个空间。')).toBe(null);
    await act(async () => directory.resolve(response({ topics: [], next_after: null })));
    const empty = await screen.findByText('还没有主题。先为你的资料建立一个空间。');
    expect(empty.closest('[role="status"]')).toBeTruthy();
  });
  test('prototype-named topic IDs still perform the initial source-policy read', async () => {
    let policyReads = 0;
    const topic = { ...topicA, topic_id: 'constructor' };
    const fetcher = installFetch(path => {
      if (path === '/v1/topics') return response({ topics: [topic], next_after: null });
      if (path.endsWith('/collection-policy')) {
        policyReads++;
        return response({ policy: { mode: 'local_only', allowed_hosts: [], revision: 1, expires_at: null, network_authorized: false, max_sources: 5, max_requests: 20, run_seconds: 600, search_provider: 'not_configured' } });
      }
      if (path.endsWith('/research-policy')) return response({ enabled: false, live: false, revision: 0, urls: [], max_runs: 0, per_run_request_limit: 0, total_request_limit: 0, run_seconds: 0, expires_at: null, started_runs: 0, allocated_requests: 0, trigger: 'no_candidates', discovery: 'registered_urls', max_rounds: 1, model_calls: 0 });
      if (path.endsWith('/research-runs')) return response({ runs: [], has_more: false });
    });
    render(<App />); connect();
    fireEvent.click(await screen.findByRole('button', { name: /主题甲/ }));
    await screen.findByText(/精确主机：无/);
    fireEvent.click(screen.getByRole('button', { name: '自动补采' }));
    await screen.findByText(/当前授权版本 0 · 未启用/);
    expect(policyReads).toBeGreaterThanOrEqual(2);
    expect(fetcher.mock.calls.some(([path]) => String(path).includes('/topics/constructor/collection-policy'))).toBe(true);
    expect(fetcher.mock.calls.some(([path]) => String(path).includes('/collections/by-key/'))).toBe(false);
  });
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
  test('formal first shallow collection recovery survives topic switches and opens an overview draft', async () => {
    const storageWrite = vi.spyOn(Storage.prototype, 'setItem');
    const storageRead = vi.spyOn(Storage.prototype, 'getItem');
    let createdTopic: typeof topicA | null = null;
    let firstCollectionKey = '';
    const policy: CollectionPolicy = {
      mode: 'progressive', allowed_hosts: ['docs.example.org'], revision: 2,
      expires_at: new Date(Date.now() + 600_000).toISOString(), network_authorized: true,
      max_sources: 5, max_requests: 20, run_seconds: 600, search_provider: 'not_configured',
    };
    const fetcher = installFetch((path, init) => {
      if (path === '/v1/topics' && init.method === 'POST') {
        const { topic_id, name } = JSON.parse(String(init.body));
        createdTopic = { ...topicA, topic_id, name };
        return response({ topic: createdTopic });
      }
      if (path === '/v1/topics') return response({ topics: [topicA, topicB, ...(createdTopic ? [createdTopic] : [])], next_after: null });
      if (path.endsWith('/collection-policy')) return response({ policy });
      if (path.endsWith('/collections') && init.method === 'POST') {
        firstCollectionKey = JSON.parse(String(init.body)).key;
        return Promise.reject(new TypeError('synthetic lost collection receipt'));
      }
      if (path.includes('/collections/by-key/')) {
        if (path !== `/v1/topics/${createdTopic?.topic_id}/collections/by-key/${firstCollectionKey}` || init.method !== 'GET') return response({ error: { code: 'not_found' } }, 404);
        const currentTopicId = String(path).split('/')[3];
        const index = {
          ...job, scope_id: currentTopicId, state: 'succeeded' as const, result_generation_id: '22222222-2222-2222-2222-222222222222',
          result_index_revision: 1, result_current: true,
          inputs: job.inputs.map(input => ({ ...input, source_id: 'overview-01' })),
        };
        const completed: CollectionJob = {
          task_id: '11111111-1111-1111-1111-111111111111', state: 'succeeded', phase: 'complete',
          request_count: 1, error_code: null, source_ids: ['overview-01'], index,
        };
        return response({ job: completed });
      }
      if (path === '/v1/chat/config') return response(enabledChatConfig);
      if (path.endsWith('/history')) {
        const currentTopicId = String(path).split('/')[3];
        return response({ conversation: { ...sampleConversation, topic_id: currentTopicId }, messages: [], next_after: null });
      }
      if (path.endsWith('/conversations')) {
        const currentTopicId = String(path).split('/')[3];
        return response({ conversations: [{ ...sampleConversation, topic_id: currentTopicId }], next_after: null });
      }
    });
    const recoveryRequests = () => fetcher.mock.calls
      .filter(([path]) => String(path).includes('/collections/by-key/'))
      .map(([path, init]) => ({ path: String(path), method: init.method }));
    try {
      render(<App />); connect();
      await screen.findByRole('button', { name: /主题甲/ });
      fireEvent.click(screen.getByRole('button', { name: /创建主题/ }));
      fireEvent.change(screen.getByLabelText('主题名称'), { target: { value: '跨主题首采' } });
      fireEvent.change(screen.getByLabelText('资料采集模式'), { target: { value: 'progressive' } });
      fireEvent.change(screen.getByLabelText(/允许连接的精确主机/), { target: { value: 'docs.example.org' } });
      fireEvent.change(screen.getByLabelText(/授权有效秒数/), { target: { value: '600' } });
      fireEvent.change(screen.getByLabelText(/首次浅采集网址/), { target: { value: 'overview-01 https://docs.example.org/overview' } });
      fireEvent.click(screen.getByRole('checkbox'));
      fireEvent.click(screen.getByRole('button', { name: '创建主题并准备首次浅采集' }));
      await screen.findByText(/首次浅采集目标已预填/);
      await screen.findByText(/当前渐进式网页授权有效/);
      expect((screen.getByRole('button', { name: '开始首次浅采集' }) as HTMLButtonElement).disabled).toBe(false);
      fireEvent.click(screen.getByRole('button', { name: '开始首次浅采集' }));
      await waitFor(() => expect(firstCollectionKey).toMatch(/^source-[0-9a-f-]{36}$/));
      await screen.findByText(/提交未确认/);
      expect(firstCollectionKey).toMatch(/^source-[0-9a-f-]{36}$/);
      expect(fetcher.mock.calls.filter(([path, init]) => String(path).endsWith('/collections') && init.method === 'POST')).toHaveLength(1);

      fireEvent.click(screen.getByRole('button', { name: /主题乙/ }));
      await screen.findByRole('heading', { name: '主题乙', level: 1 });
      expect(fetcher.mock.calls.filter(([path]) => String(path).includes('/collections/by-key/'))).toHaveLength(0);
      expect(screen.queryByRole('button', { name: '准备主题概览问题' })).toBe(null);

      fireEvent.click(screen.getByRole('button', { name: /跨主题首采/ }));
      await screen.findByRole('button', { name: '准备主题概览问题' });
      const topicId = createdTopic!.topic_id;
      const expectedRecovery = [{ path: `/v1/topics/${topicId}/collections/by-key/${firstCollectionKey}`, method: 'GET' }];
      expect(recoveryRequests()).toEqual(expectedRecovery);
      fireEvent.click(screen.getByRole('button', { name: '准备主题概览问题' }));
      fireEvent.click(await screen.findByRole('button', { name: sampleConversation.title }));
      const overviewDraft = await screen.findByLabelText('你的问题') as HTMLTextAreaElement;
      await waitFor(() => expect(overviewDraft.value).toContain('请概览当前主题已索引的资料'));
      expect(overviewDraft.readOnly).toBe(false);
      expect(fetcher.mock.calls.filter(([path, init]) => String(path).endsWith('/responses') && init.method === 'POST')).toHaveLength(0);
      expect(fetcher.mock.calls.filter(([path, init]) => String(path).endsWith('/collections') && init.method === 'POST')).toHaveLength(1);
      expect(storageRead).not.toHaveBeenCalled(); expect(storageWrite).not.toHaveBeenCalled();

      fireEvent.click(screen.getByRole('button', { name: '退出登录' }));
      connect();
      fireEvent.click(await screen.findByRole('button', { name: /跨主题首采/ }));
      await screen.findByRole('heading', { name: '跨主题首采', level: 1 });
      expect(recoveryRequests()).toEqual(expectedRecovery);
      expect(storageRead).not.toHaveBeenCalled(); expect(storageWrite).not.toHaveBeenCalled();
    } finally {
      storageRead.mockRestore(); storageWrite.mockRestore();
    }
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
  test('recovers an uncertain create by generated ID and NFC-normalized name', async () => {
    let createdId = '';
    let confirmed = false;
    let postedName = '';
    const decomposedName = 'Cafe\u0301';
    const fetcher = installFetch((path, init) => {
      if (path === '/v1/topics' && init.method === 'POST') {
        const body = JSON.parse(String(init.body));
        createdId = body.topic_id;
        postedName = body.name;
        return Promise.reject(new TypeError('synthetic disconnect'));
      }
      if (path.endsWith('/collection-policy')) return response({ policy: {
        mode: 'progressive', allowed_hosts: ['docs.example.org'], revision: 2,
        expires_at: new Date(Date.now() + 600_000).toISOString(), network_authorized: true,
        max_sources: 5, max_requests: 20, run_seconds: 600, search_provider: 'not_configured',
      } });
      if (path === '/v1/topics') return response({ topics: confirmed ? [{ ...topicA, topic_id: createdId, name: 'Café' }] : [], next_after: null });
    });
    render(<App />); connect();
    await screen.findByText('还没有主题。先为你的资料建立一个空间。');
    fireEvent.click(screen.getByRole('button', { name: /创建主题/ }));
    fireEvent.change(screen.getByLabelText('主题名称'), { target: { value: ` ${decomposedName} ` } });
    fireEvent.click(screen.getByRole('button', { name: '创建并打开' }));
    await screen.findByRole('button', { name: '请先刷新目录确认结果' });
    expect(createdId).toMatch(/^topic-[0-9a-f-]{36}$/);
    expect(postedName).toBe('Café');
    expect((screen.getByLabelText('主题 ID（可选编辑）') as HTMLInputElement).value).toBe(createdId);
    expect((screen.getByLabelText('主题 ID（可选编辑）') as HTMLInputElement).disabled).toBe(true);
    expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(1);
    confirmed = true;
    fireEvent.click(screen.getByRole('button', { name: '刷新' }));
    await screen.findByRole('heading', { name: 'Café', level: 1 });
    expect(fetcher.mock.calls.some(([path]) => String(path).endsWith('/collection-policy'))).toBe(true);
    expect(await screen.findByText(/精确主机：docs\.example\.org/)).toBeTruthy();
    expect(screen.getByRole('status', { name: '当前采集授权' }).textContent).toContain('当前渐进式网页授权有效');
    expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(1);
  });
  test('ordinary directory reselection does not replay the saved policy request', async () => {
    let policyReads = 0;
    const fetcher = installFetch(path => {
      if (path.endsWith('/collection-policy')) {
        policyReads++;
        return response({ policy: {
          mode: 'progressive', allowed_hosts: ['docs.example.org'], revision: 2,
          expires_at: new Date(Date.now() + 600_000).toISOString(), network_authorized: true,
          max_sources: 5, max_requests: 20, run_seconds: 600, search_provider: 'not_configured',
        } });
      }
      if (path === '/v1/topics') return response({ topics: [topicA], next_after: null });
    });
    render(<App />); connect();
    const topicButton = await screen.findByRole('button', { name: /主题甲/ });
    fireEvent.click(topicButton);
    await screen.findByText(/精确主机：docs\.example\.org/);
    expect(policyReads).toBe(1);
    fireEvent.click(topicButton);
    await act(async () => {});
    expect(policyReads).toBe(1);
    expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(0);
  });
  test('policy replay retries after leaving the view and ignores the abandoned response', async () => {
    const abandoned = deferred<Response>();
    let policyReads = 0;
    let currentPolicy: CollectionPolicy = {
      mode: 'progressive', allowed_hosts: ['docs.example.org'], revision: 2,
      expires_at: new Date(Date.now() + 600_000).toISOString(), network_authorized: true,
      max_sources: 5, max_requests: 20, run_seconds: 600, search_provider: 'not_configured',
    };
    const fetcher = installFetch((path, init) => {
      if (path === '/v1/topics' && init.method === 'POST') return response({ topic: topicA });
      if (path.endsWith('/collection-policy')) {
        policyReads++;
        if (policyReads === 2) return abandoned.promise;
        return response({ policy: currentPolicy });
      }
      if (path === '/v1/topics') return response({ topics: [topicA], next_after: null });
      if (path === '/v1/memories?topic_id=topic-a') return response({ memories: [] });
    });
    render(<App />); connect(); await chooseTopic();
    fireEvent.click(screen.getByRole('button', { name: '会话与聊天' }));
    fireEvent.click(screen.getByRole('button', { name: /创建主题/ }));
    fireEvent.change(screen.getByLabelText('主题名称'), { target: { value: topicA.name } });
    fireEvent.click(screen.getByText('高级选项 · 主题 ID'));
    fireEvent.change(screen.getByLabelText('主题 ID（可选编辑）'), { target: { value: topicA.topic_id } });
    fireEvent.click(screen.getByRole('button', { name: '创建并打开' }));
    await screen.findByText(/正在重新核对当前主题的采集授权/);
    expect(policyReads).toBe(2);

    currentPolicy = { mode: 'local_only', allowed_hosts: [], revision: 4, expires_at: null,
      network_authorized: false, max_sources: 5, max_requests: 20, run_seconds: 600,
      search_provider: 'not_configured' };
    fireEvent.click(screen.getByRole('button', { name: '资料与检索' }));
    await screen.findByText(/当前仅使用本机资料/);
    fireEvent.click(screen.getByRole('button', { name: '会话与聊天' }));
    await waitFor(() => expect(screen.getByRole('status', { name: '当前采集授权' }).textContent).toContain('授权版本 4'));
    expect(policyReads).toBe(4);
    await act(async () => abandoned.resolve(response({ policy: {
      mode: 'progressive', allowed_hosts: ['docs.example.org'], revision: 3,
      expires_at: new Date(Date.now() + 600_000).toISOString(), network_authorized: true,
      max_sources: 5, max_requests: 20, run_seconds: 600, search_provider: 'not_configured',
    } })));
    expect(screen.getByRole('status', { name: '当前采集授权' }).textContent).toContain('授权版本 4');
    expect(screen.getByRole('status', { name: '当前采集授权' }).textContent).toContain('当前仅使用本机资料');
    expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(1);
  });
  test('replayed source authorization changes to expired when its TTL passes without another action', async () => {
    let policyReads = 0;
    const fetcher = installFetch((path, init) => {
      if (path === '/v1/topics' && init.method === 'POST') return response({ topic: topicA });
      if (path.endsWith('/collection-policy')) {
        policyReads++;
        return response({ policy: {
          mode: 'progressive', allowed_hosts: ['docs.example.org'], revision: policyReads + 1,
          expires_at: new Date(Date.now() + (policyReads === 2 ? 700 : 600_000)).toISOString(), network_authorized: true,
          max_sources: 5, max_requests: 20, run_seconds: 600, search_provider: 'not_configured',
        } });
      }
      if (path === '/v1/topics') return response({ topics: [topicA], next_after: null });
    });
    render(<App />); connect(); await chooseTopic();
    fireEvent.click(screen.getByRole('button', { name: '会话与聊天' }));
    fireEvent.click(screen.getByRole('button', { name: /创建主题/ }));
    fireEvent.change(screen.getByLabelText('主题名称'), { target: { value: topicA.name } });
    fireEvent.click(screen.getByText('高级选项 · 主题 ID'));
    fireEvent.change(screen.getByLabelText('主题 ID（可选编辑）'), { target: { value: topicA.topic_id } });
    fireEvent.click(screen.getByRole('button', { name: '创建并打开' }));
    await screen.findByText(/当前渐进式网页授权有效/);
    await screen.findByText(/网页授权已到期或已撤销/, {}, { timeout: 3000 });
    expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(1);
  });
  test('same-topic replay revokes a mounted research form without discarding its draft', async () => {
    let currentPolicy: CollectionPolicy = {
      mode: 'progressive', allowed_hosts: ['docs.example.org'], revision: 2,
      expires_at: new Date(Date.now() + 600_000).toISOString(), network_authorized: true,
      max_sources: 5, max_requests: 20, run_seconds: 600, search_provider: 'not_configured',
    };
    const disabledResearch = { enabled: false, live: false, revision: 0, urls: [], max_runs: 0, per_run_request_limit: 0,
      total_request_limit: 0, run_seconds: 0, expires_at: null, started_runs: 0, allocated_requests: 0,
      trigger: 'no_candidates', discovery: 'registered_urls', max_rounds: 1, model_calls: 0 };
    const fetcher = installFetch((path, init) => {
      if (path === '/v1/topics' && init.method === 'POST') return response({ topic: topicA });
      if (path.endsWith('/collection-policy')) return response({ policy: currentPolicy });
      if (path.endsWith('/research-policy')) return response(disabledResearch);
      if (path.endsWith('/research-runs')) return response({ runs: [], has_more: false });
      if (path.endsWith('/sources')) return response({ sources: [], has_more: false });
      if (path === '/v1/topics') return response({ topics: [topicA], next_after: null });
    });
    render(<App />); connect(); await chooseTopic();
    fireEvent.click(screen.getByRole('button', { name: '自动补采' }));
    await screen.findByText(/当前授权版本 0 · 未启用/);
    fireEvent.click(screen.getByLabelText('启用已登记网址的自动补采'));
    fireEvent.change(screen.getByLabelText('精确 HTTPS 网址（每行一个，1–5 个）'), { target: { value: 'HTTPS://DOCS.example.org/chosen?version=1' } });
    expect((screen.getByRole('button', { name: '确认保存新的补采授权' }) as HTMLButtonElement).disabled).toBe(false);

    currentPolicy = { mode: 'local_only', allowed_hosts: [], revision: 3, expires_at: null,
      network_authorized: false, max_sources: 5, max_requests: 20, run_seconds: 600,
      search_provider: 'not_configured' };
    fireEvent.click(screen.getByRole('button', { name: /创建主题/ }));
    fireEvent.change(screen.getByLabelText('主题名称'), { target: { value: topicA.name } });
    fireEvent.click(screen.getByText('高级选项 · 主题 ID'));
    fireEvent.change(screen.getByLabelText('主题 ID（可选编辑）'), { target: { value: topicA.topic_id } });
    fireEvent.click(screen.getByRole('button', { name: '创建并打开' }));
    await screen.findByText(/授权版本 3/);
    expect((screen.getByLabelText('启用已登记网址的自动补采') as HTMLInputElement).checked).toBe(true);
    expect((screen.getByLabelText('精确 HTTPS 网址（每行一个，1–5 个）') as HTMLTextAreaElement).value).toBe('HTTPS://DOCS.example.org/chosen?version=1');
    expect((screen.getByRole('button', { name: '确认保存新的补采授权' }) as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getByText(/来源网络授权未开放或已到期/)).toBeTruthy();
    expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(1);
  });
  test('refreshing one topic does not suppress the first source-policy read in another topic', async () => {
    let policyReadsA = 0;
    let policyReadsB = 0;
    const policy = (revision: number): CollectionPolicy => ({
      mode: 'progressive', allowed_hosts: ['docs.example.org'], revision,
      expires_at: new Date(Date.now() + 600_000).toISOString(), network_authorized: true,
      max_sources: 5, max_requests: 20, run_seconds: 600, search_provider: 'not_configured',
    });
    const disabledResearch = { enabled: false, live: false, revision: 0, urls: [], max_runs: 0, per_run_request_limit: 0,
      total_request_limit: 0, run_seconds: 0, expires_at: null, started_runs: 0, allocated_requests: 0,
      trigger: 'no_candidates', discovery: 'registered_urls', max_rounds: 1, model_calls: 0 };
    installFetch((path, init) => {
      if (path === '/v1/topics' && init.method === 'POST') return response({ topic: topicA });
      if (path.endsWith('/collection-policy')) {
        if (path.includes('/topic-a/')) { policyReadsA++; return response({ policy: policy(2 + policyReadsA) }); }
        if (path.includes('/topic-b/')) { policyReadsB++; return response({ policy: policy(7) }); }
      }
      if (path.endsWith('/research-policy')) return response(disabledResearch);
      if (path.endsWith('/research-runs')) return response({ runs: [], has_more: false });
      if (path.endsWith('/sources')) return response({ sources: [], has_more: false });
      if (path === '/v1/topics') return response({ topics: [topicA, topicB], next_after: null });
    });
    render(<App />); connect(); await chooseTopic('主题甲');
    fireEvent.click(screen.getByRole('button', { name: /创建主题/ }));
    fireEvent.change(screen.getByLabelText('主题名称'), { target: { value: topicA.name } });
    fireEvent.click(screen.getByText('高级选项 · 主题 ID'));
    fireEvent.change(screen.getByLabelText('主题 ID（可选编辑）'), { target: { value: topicA.topic_id } });
    fireEvent.click(screen.getByRole('button', { name: '创建并打开' }));
    await waitFor(() => expect(policyReadsA).toBe(2));

    fireEvent.click(screen.getByRole('button', { name: /主题乙/ }));
    await screen.findByRole('heading', { name: '主题乙', level: 1 });
    fireEvent.click(screen.getByRole('button', { name: '自动补采' }));
    await screen.findByText(/当前授权版本 0 · 未启用/);
    fireEvent.click(screen.getByLabelText('启用已登记网址的自动补采'));
    fireEvent.change(screen.getByLabelText('精确 HTTPS 网址（每行一个，1–5 个）'), { target: { value: 'https://docs.example.org/chosen' } });
    expect((screen.getByRole('button', { name: '确认保存新的补采授权' }) as HTMLButtonElement).disabled).toBe(false);
    expect(policyReadsB).toBeGreaterThanOrEqual(2);
  });
  test('re-reading policy after replaying the currently open topic shows a server-side revoke', async () => {
    let policyReads = 0;
    let currentPolicy: CollectionPolicy = {
      mode: 'progressive', allowed_hosts: ['docs.example.org'], revision: 2,
      expires_at: new Date(Date.now() + 600_000).toISOString(), network_authorized: true,
      max_sources: 5, max_requests: 20, run_seconds: 600, search_provider: 'not_configured',
    };
    const fetcher = installFetch((path, init) => {
      if (path === '/v1/topics' && init.method === 'POST') return response({ topic: topicA });
      if (path.endsWith('/collection-policy')) {
        policyReads++;
        return response({ policy: currentPolicy });
      }
      if (path === '/v1/topics') return response({ topics: [topicA], next_after: null });
    });
    render(<App />); connect();
    await chooseTopic();
    expect(await screen.findByText(/精确主机：docs\.example\.org/)).toBeTruthy();
    expect(policyReads).toBe(1);
    fireEvent.click(screen.getByRole('button', { name: '会话与聊天' }));
    expect(screen.getByRole('button', { name: '会话与聊天' }).getAttribute('aria-pressed')).toBe('true');

    currentPolicy = { mode: 'local_only', allowed_hosts: [], revision: 3, expires_at: null,
      network_authorized: false, max_sources: 5, max_requests: 20, run_seconds: 600,
      search_provider: 'not_configured' };
    fireEvent.click(screen.getByRole('button', { name: /创建主题/ }));
    fireEvent.change(screen.getByLabelText('主题名称'), { target: { value: topicA.name } });
    fireEvent.click(screen.getByText('高级选项 · 主题 ID'));
    fireEvent.change(screen.getByLabelText('主题 ID（可选编辑）'), { target: { value: topicA.topic_id } });
    fireEvent.click(screen.getByRole('button', { name: '创建并打开' }));

    await waitFor(() => expect(policyReads).toBe(2));
    await waitFor(() => expect(screen.getByRole('status', { name: '当前采集授权' }).textContent).toContain('当前仅使用本机资料'));
    expect(screen.getByRole('status', { name: '当前采集授权' }).textContent).toContain('授权版本 3');
    expect(screen.getByRole('button', { name: '会话与聊天' }).getAttribute('aria-pressed')).toBe('true');
    expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(1);
  });
  test('same-topic replay in supplement view keeps a pending revoke alive before the fresh policy read', async () => {
    const pendingWrite = deferred<Response>();
    let currentPolicy: CollectionPolicy = {
      mode: 'progressive', allowed_hosts: ['docs.example.org'], revision: 2,
      expires_at: new Date(Date.now() + 600_000).toISOString(), network_authorized: true,
      max_sources: 5, max_requests: 20, run_seconds: 600, search_provider: 'not_configured',
    };
    let policyReads = 0;
    const policyWriteSignals: AbortSignal[] = [];
    const fetcher = installFetch((path, init) => {
      if (path === '/v1/topics' && init.method === 'POST') return response({ topic: topicA });
      if (path.endsWith('/collection-policy')) {
        if (init.method === 'POST') { policyWriteSignals.push(init.signal!); return pendingWrite.promise; }
        policyReads++;
        return response({ policy: currentPolicy });
      }
      if (path === '/v1/topics') return response({ topics: [topicA], next_after: null });
    });
    render(<App />); connect();
    await chooseTopic();
    fireEvent.click(screen.getByRole('button', { name: '问题补采' }));
    expect(await screen.findByText(/精确主机：docs\.example\.org/)).toBeTruthy();
    expect(policyReads).toBe(2);

    fireEvent.click(screen.getByText('网页采集授权（默认仅本地）'));
    fireEvent.change(screen.getByLabelText('采集模式'), { target: { value: 'local_only' } });
    fireEvent.click(screen.getByRole('button', { name: '保存仅本地（撤销网页授权）' }));
    expect(fetcher.mock.calls.filter(([path, init]) => String(path).endsWith('/collection-policy') && init.method === 'POST')).toHaveLength(1);
    expect(policyWriteSignals[0].aborted).toBe(false);

    fireEvent.click(screen.getByRole('button', { name: /创建主题/ }));
    fireEvent.change(screen.getByLabelText('主题名称'), { target: { value: topicA.name } });
    fireEvent.click(screen.getByText('高级选项 · 主题 ID'));
    fireEvent.change(screen.getByLabelText('主题 ID（可选编辑）'), { target: { value: topicA.topic_id } });
    fireEvent.click(screen.getByRole('button', { name: '创建并打开' }));
    expect(screen.getByRole('button', { name: '问题补采' }).getAttribute('aria-pressed')).toBe('true');
    await act(async () => {});
    expect(policyReads).toBe(2);
    expect(policyWriteSignals[0].aborted).toBe(false);
    expect(fetcher.mock.calls.filter(([path, init]) => String(path).endsWith('/collection-policy') && init.method === 'POST')).toHaveLength(1);

    currentPolicy = { ...currentPolicy, mode: 'local_only', allowed_hosts: [], revision: 4,
      expires_at: null, network_authorized: false };
    await act(async () => pendingWrite.resolve(response({ policy: { ...currentPolicy, revision: 3 } })));
    await screen.findByText(/授权版本 4/);
    expect(policyReads).toBe(3);
    expect(screen.getByRole('status', { name: '当前采集授权' }).textContent).toContain('授权版本 4');
    expect(fetcher.mock.calls.filter(([path, init]) => String(path).endsWith('/collection-policy') && init.method === 'POST')).toHaveLength(1);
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

test('an asynchronously completed import refreshes topic counts and index status in the directory', async () => {
  vi.stubGlobal('crypto', webcrypto);
  const importText = '合成笔记';
  const contentHash = createHash('sha256').update(importText, 'utf8').digest('hex');
  let directoryReads = 0;
  let sourceReads = 0;
  let currentJob: typeof job | null = null;
  let indexed = false;
  const fetcher = installFetch((path, init) => {
    if (path === '/v1/topics') {
      directoryReads++;
      return response({ topics: [{ ...topicA, source_count: indexed ? 1 : 0, indexed }], next_after: null });
    }
    if (path === '/v1/topics/topic-a/imports' && init.method === 'POST') {
      const body = JSON.parse(String(init.body));
      const input = body.documents[0];
      const raw = Uint8Array.from(atob(input.content_base64), character => character.charCodeAt(0));
      expect(input.filename).toBe('notes.md');
      expect(new TextDecoder().decode(raw)).toBe(importText);
      currentJob = { ...job, inputs: [{ source_id: input.source_id, raw_sha256: contentHash, raw_size: raw.byteLength, version_sha256: contentHash }] };
      return response({ job: currentJob }, 202);
    }
    if (path === '/v1/topics/topic-a/jobs') {
      if (!currentJob) return response({ jobs: [], has_more: false });
      if (!indexed) return response({ jobs: [currentJob], has_more: false });
      return response({ jobs: [{ ...currentJob, state: 'succeeded', attempts: 1, result_generation_id: currentJob.task_id, result_index_revision: 1, result_current: true }], has_more: false });
    }
    if (path === '/v1/topics/topic-a/sources') { sourceReads++; return response({ sources: [], has_more: false }); }
  });
  render(<App />); connect();
  fireEvent.click(await screen.findByRole('button', { name: /主题甲/ }));
  await screen.findByText('暂无来源，可以开始第一批导入。');
  fireEvent.click(screen.getByText('高级操作：完整 TXT / Markdown 快照导入'));
  fireEvent.change(screen.getByLabelText(/选择 TXT \/ Markdown 文件批次/), { target: { files: [syntheticFile('notes.md', importText)] } });
  await screen.findByText('notes.md');
  const submit = screen.getByRole('button', { name: '提交完整批次' }) as HTMLButtonElement;
  await waitFor(() => expect(submit.disabled).toBe(false));
  fireEvent.click(submit);
  await screen.findByText(/批次已受理/);
  await screen.findByText('排队中');
  const jobRow = screen.getByText(job.task_id).closest('li');
  expect(jobRow?.textContent).toContain('排队中');
  expect(screen.getByText('0 个来源 · 待建索引')).toBeTruthy();
  await waitFor(() => expect(sourceReads).toBe(2));
  const sourceReadsBeforeCompletion = sourceReads;
  indexed = true;
  await waitFor(() => expect(screen.getByText(job.task_id).closest('li')?.textContent).toContain('已成功'), { timeout: 4000 });
  await screen.findByText('1 个来源 · 已有索引');
  await waitFor(() => expect(sourceReads).toBeGreaterThan(sourceReadsBeforeCompletion));
  expect(directoryReads).toBeGreaterThanOrEqual(2);
  expect(fetcher.mock.calls.filter(([path, init]) => path === '/v1/topics/topic-a/imports' && init.method === 'POST')).toHaveLength(1);
});
