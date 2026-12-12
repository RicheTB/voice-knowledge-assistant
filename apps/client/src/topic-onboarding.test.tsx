import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { expect, test, vi } from 'vitest';
import { Api } from './api';
import { App } from './App';
import { Topics } from './Topics';
import { appendTrialTarget } from './TrialDiscovery';
import { connect, installFetch, response, topicA } from './test-utils';

function mount(extra?: Parameters<typeof installFetch>[0]) {
  const fetcher = installFetch(extra);
  const onSelect = vi.fn();
  render(<Topics api={new Api('synthetic-test-token', () => {})} refreshVersion={0} onSelect={onSelect} />);
  return { fetcher, onSelect };
}

test('defaults to local materials and creates no collection request', async () => {
  const { fetcher, onSelect } = mount((path, init) => {
    if (path === '/v1/topics' && init.method === 'POST') {
      const { topic_id, name } = JSON.parse(String(init.body));
      return response({ topic: { ...topicA, topic_id, name } });
    }
    return undefined;
  });
  await screen.findByRole('button', { name: /主题甲/ });
  fireEvent.click(screen.getByRole('button', { name: /创建主题/ }));
  expect((screen.getByLabelText('资料采集模式') as HTMLSelectElement).value).toBe('local_only');
  expect(screen.getByText(/创建主题不会访问网站或启动采集/)).toBeTruthy();
  fireEvent.change(screen.getByLabelText('主题名称'), { target: { value: '本机资料' } });
  fireEvent.click(screen.getByRole('button', { name: '创建并打开' }));
  await waitFor(() => expect(onSelect).toHaveBeenCalledTimes(1));

  const writes = fetcher.mock.calls.filter(([, init]) => init.method === 'POST');
  expect(writes).toHaveLength(1);
  expect(JSON.parse(String(writes[0][1].body))).toEqual({
    name: '本机资料', topic_id: expect.stringMatching(/^topic-[a-f\d-]{36}$/),
  });
  expect(fetcher.mock.calls.every(([path]) => path === '/v1/topics')).toBe(true);
});

test('progressive mode requires exact hosts, a bounded TTL, and fresh explicit consent', async () => {
  const { fetcher, onSelect } = mount((path, init) => {
    if (path === '/v1/topics' && init.method === 'POST') {
      const { topic_id, name } = JSON.parse(String(init.body));
      return response({ topic: { ...topicA, topic_id, name } });
    }
    return undefined;
  });
  await screen.findByRole('button', { name: /主题甲/ });
  fireEvent.click(screen.getByRole('button', { name: /创建主题/ }));
  fireEvent.change(screen.getByLabelText('主题名称'), { target: { value: '渐进研究' } });
  fireEvent.change(screen.getByLabelText('资料采集模式'), { target: { value: 'progressive' } });
  const create = screen.getByRole('button', { name: '创建并打开' }) as HTMLButtonElement;
  fireEvent.change(screen.getByLabelText('允许连接的精确主机（每行一个，1–20 个）'), { target: { value: 'DOCS.Example.org\ncdn.example.org' } });
  fireEvent.change(screen.getByLabelText('授权有效秒数（1–86400）'), { target: { value: '600' } });
  expect(create.disabled).toBe(true);
  const consent = screen.getByRole('checkbox', {name: /我明确同意在上述期限/});
  fireEvent.click(consent);
  expect(create.disabled).toBe(false);
  fireEvent.change(screen.getByLabelText('允许连接的精确主机（每行一个，1–20 个）'), { target: { value: 'docs.example.org\ncdn.example.org' } });
  expect((consent as HTMLInputElement).checked).toBe(false);
  expect(create.disabled).toBe(true);
  fireEvent.click(consent);
  fireEvent.click(create);
  await waitFor(() => expect(onSelect).toHaveBeenCalledTimes(1));

  const writes = fetcher.mock.calls.filter(([, init]) => init.method === 'POST');
  expect(writes).toHaveLength(1);
  expect(JSON.parse(String(writes[0][1].body))).toEqual({
    name: '渐进研究', topic_id: expect.stringMatching(/^topic-[a-f\d-]{36}$/),
    collection_mode: 'progressive', allowed_hosts: ['docs.example.org', 'cdn.example.org'],
    ttl_seconds: 600, consent: true,
  });
  expect(fetcher.mock.calls.every(([path]) => path === '/v1/topics')).toBe(true);
});

test('trial catalog fills the first-collection draft, resets consent, and never collects during topic creation', async () => {
  const banner = document.createElement('div'); banner.className = 'vka-trial-banner'; banner.dataset.vkaDiscovery = 'trial_catalog_v1'; document.body.append(banner);
  const item = { source_id: 'trial-hours', title: '开放时间', url: 'https://example.org/hours', excerpt: '合成开放时间' };
  const { fetcher, onSelect } = mount((path, init) => {
    if (path === '/v1/trial/discovery-preview') return response({ provider: 'trial_catalog_v1', query: '开放', candidates: [item] });
    if (path === '/v1/topics' && init.method === 'POST') {
      const { topic_id, name } = JSON.parse(String(init.body));
      return response({ topic: { ...topicA, topic_id, name } });
    }
  });
  await screen.findByRole('button', { name: /主题甲/ });
  fireEvent.click(screen.getByRole('button', { name: /创建主题/ }));
  fireEvent.change(screen.getByLabelText('主题名称'), { target: { value: '首轮概览试用' } });
  fireEvent.change(screen.getByLabelText('资料采集模式'), { target: { value: 'progressive' } });
  fireEvent.change(screen.getByLabelText(/允许连接的精确主机/), { target: { value: 'example.org' } });
  fireEvent.change(screen.getByLabelText(/授权有效秒数/), { target: { value: '600' } });
  fireEvent.click(screen.getByRole('checkbox', {name: /我明确同意在上述期限/}));
  fireEvent.change(screen.getByLabelText('模拟目录查询'), { target: { value: '开放' } });
  fireEvent.click(screen.getByRole('button', { name: '预览模拟候选' }));
  fireEvent.click(await screen.findByRole('button', { name: '添加到首次浅采集草稿 · 开放时间' }));
  expect((screen.getByLabelText('首次浅采集网址（可选；每行：来源 ID 空格 HTTPS URL，最多 3 行）') as HTMLTextAreaElement).value)
    .toBe('trial-hours https://example.org/hours');
  expect(screen.getByRole('button', { name: '已在草稿中 · 开放时间' })).toBeTruthy();
  expect(screen.getByText(/请重新确认授权并由你显式创建主题/)).toBeTruthy();
  expect((screen.getByRole('checkbox', {name: /我明确同意在上述期限/}) as HTMLInputElement).checked).toBe(false);
  expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST').map(([path]) => path)).toEqual(['/v1/trial/discovery-preview']);
  fireEvent.click(screen.getByRole('checkbox', {name: /我明确同意在上述期限/}));
  fireEvent.click(screen.getByRole('button', { name: '创建主题并准备首次浅采集' }));
  await waitFor(() => expect(onSelect).toHaveBeenCalledWith(expect.objectContaining({ name: '首轮概览试用' }), 'create', 'trial-hours https://example.org/hours'));
  const create = fetcher.mock.calls.find(([path, init]) => path === '/v1/topics' && init.method === 'POST')!;
  expect(JSON.parse(String(create[1].body))).toMatchObject({ collection_mode: 'progressive', allowed_hosts: ['example.org'], consent: true });
  expect(JSON.parse(String(create[1].body))).not.toHaveProperty('initial_urls');
  expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(2);
  expect(appendTrialTarget('a https://example.org/hours\nb https://example.org/fees\nc https://example.org/rules',
    { source_id: 'trial-new', url: 'https://example.org/new' }, 3)).toBeNull();
  banner.remove();
});

test('over-limit initial draft explains repair instead of inviting topic creation', async () => {
  const banner = document.createElement('div'); banner.className = 'vka-trial-banner'; banner.dataset.vkaDiscovery = 'trial_catalog_v1'; document.body.append(banner);
  const item = { source_id: 'trial-hours', title: '开放时间', url: 'https://example.org/hours', excerpt: '合成开放时间' };
  mount(path => path === '/v1/trial/discovery-preview' ? response({ provider: 'trial_catalog_v1', query: '开放', candidates: [item] }) : undefined);
  await screen.findByRole('button', { name: /主题甲/ });
  fireEvent.click(screen.getByRole('button', { name: /创建主题/ }));
  fireEvent.change(screen.getByLabelText('主题名称'), { target: { value: '超限草稿' } });
  fireEvent.change(screen.getByLabelText('资料采集模式'), { target: { value: 'progressive' } });
  fireEvent.change(screen.getByLabelText(/允许连接的精确主机/), { target: { value: 'example.org' } });
  fireEvent.change(screen.getByLabelText(/授权有效秒数/), { target: { value: '600' } });
  fireEvent.change(screen.getByLabelText(/首次浅采集网址/), { target: { value: [
    'one https://example.org/one', 'two https://example.org/two', 'three https://example.org/three', 'four https://example.org/four',
  ].join('\n') } });
  fireEvent.change(screen.getByLabelText('模拟目录查询'), { target: { value: '开放' } });
  fireEvent.click(screen.getByRole('button', { name: '预览模拟候选' }));
  await screen.findByRole('button', { name: /无法加入草稿.*开放时间/ });
  expect(screen.getByText(/当前首次浅采集草稿格式无效或已超过上限/)).toBeTruthy();
  expect(screen.queryByText(/重新确认授权并由你显式创建主题；/)).toBeNull();
  banner.remove();
});

test('first shallow collection stays explicit and uses the existing bounded URL collection flow', async () => {
  const policy = { mode: 'progressive', allowed_hosts: ['docs.example.org'], revision: 2, expires_at: new Date(Date.now() + 600_000).toISOString(), network_authorized: true, max_sources: 5, max_requests: 20, run_seconds: 600, search_provider: 'not_configured' };
  const collection = { task_id: '11111111-1111-1111-1111-111111111111', state: 'queued', phase: 'queued', request_count: 0, error_code: null, source_ids: ['overview-01'], index: null };
  let createdTopic: { topic_id: string; name: string; source_count: number; indexed: boolean } | null = null;
  const fetcher = installFetch((path, init) => {
    if (path === '/v1/topics' && init.method === 'POST') {
      const { topic_id, name } = JSON.parse(String(init.body));
      createdTopic = { topic_id, name, source_count: 0, indexed: false };
      return response({ topic: createdTopic });
    }
    if (path === '/v1/topics') return response({ topics: [topicA, ...(createdTopic ? [createdTopic] : [])], next_after: null });
    if (path.endsWith('/collection-policy')) return response({ policy });
    if (path.endsWith('/collections') && init.method === 'POST') return response({ job: collection }, 202);
    if (path.endsWith(`/collections/${collection.task_id}`)) return response({ job: collection });
    return undefined;
  });
  render(<App />); connect();
  await screen.findByRole('button', { name: /主题甲/ });
  fireEvent.click(screen.getByRole('button', { name: /创建主题/ }));
  fireEvent.change(screen.getByLabelText('主题名称'), { target: { value: '首轮合成评测' } });
  fireEvent.change(screen.getByLabelText('资料采集模式'), { target: { value: 'progressive' } });
  fireEvent.change(screen.getByLabelText(/允许连接的精确主机/), { target: { value: 'docs.example.org' } });
  fireEvent.change(screen.getByLabelText(/授权有效秒数/), { target: { value: '600' } });
  const seed = 'overview-01 https://docs.example.org/overview';
  fireEvent.change(screen.getByLabelText(/首次浅采集网址/), { target: { value: seed } });
  fireEvent.click(screen.getByRole('checkbox', {name: /我明确同意在上述期限/}));
  fireEvent.click(screen.getByRole('button', { name: '创建主题并准备首次浅采集' }));
  await screen.findByText(/首次浅采集目标已预填，尚未访问网址/);
  await screen.findByText(/当前渐进式网页授权有效/);
  expect((screen.getByLabelText(/指定网址/) as HTMLTextAreaElement).value).toBe(seed);
  let writes = fetcher.mock.calls.filter(([, init]) => init.method === 'POST');
  expect(writes).toHaveLength(1);
  expect(JSON.parse(String(writes[0][1].body))).not.toHaveProperty('initial_urls');
  fireEvent.click(screen.getByRole('button', { name: '开始首次浅采集' }));
  await screen.findByRole('heading', { name: '采集排队中' });
  writes = fetcher.mock.calls.filter(([, init]) => init.method === 'POST');
  expect(writes).toHaveLength(2);
  expect(JSON.parse(String(writes[1][1].body))).toMatchObject({ sources: [{ source_id: 'overview-01', url: 'https://docs.example.org/overview' }] });
  expect(fetcher.mock.calls.filter(([path]) => String(path).startsWith('https://'))).toHaveLength(0);
  fireEvent.click(screen.getByRole('button', { name: /主题甲/ }));
  fireEvent.click(screen.getByRole('button', { name: /首轮合成评测/ }));
  await screen.findByRole('status', { name: '当前采集授权' });
  expect(screen.queryByText(/首次浅采集目标已预填/)).toBeNull();
  expect(screen.queryByLabelText(/指定网址/)).toBeNull();
});

test('first shallow URLs must stay within the exact authorized hosts and three-page limit', async () => {
  const { fetcher } = mount();
  await screen.findByRole('button', { name: /主题甲/ });
  fireEvent.click(screen.getByRole('button', { name: /创建主题/ }));
  fireEvent.change(screen.getByLabelText('主题名称'), { target: { value: '首采边界' } });
  fireEvent.change(screen.getByLabelText('资料采集模式'), { target: { value: 'progressive' } });
  fireEvent.change(screen.getByLabelText(/允许连接的精确主机/), { target: { value: 'docs.example.org' } });
  fireEvent.change(screen.getByLabelText(/授权有效秒数/), { target: { value: '600' } });
  const urls = screen.getByLabelText(/首次浅采集网址/);
  const create = () => screen.getByRole('button', { name: '创建主题并准备首次浅采集' }) as HTMLButtonElement;
  fireEvent.change(urls, { target: { value: 'outside-01 https://other.example.org/page' } });
  fireEvent.click(screen.getByRole('checkbox', {name: /我明确同意在上述期限/}));
  expect(create().disabled).toBe(true);
  fireEvent.change(urls, { target: { value: [1, 2, 3, 4].map(n => `overview-${n} https://docs.example.org/${n}`).join('\n') } });
  fireEvent.click(screen.getByRole('checkbox', {name: /我明确同意在上述期限/}));
  expect(create().disabled).toBe(true);
  expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(0);
});

test('changing the topic ID clears consent and requires confirmation for that topic', async () => {
  const { fetcher, onSelect } = mount((path, init) => {
    if (path === '/v1/topics' && init.method === 'POST') {
      const { topic_id, name } = JSON.parse(String(init.body));
      return response({ topic: { ...topicA, topic_id, name } });
    }
    return undefined;
  });
  await screen.findByRole('button', { name: /主题甲/ });
  fireEvent.click(screen.getByRole('button', { name: /创建主题/ }));
  fireEvent.change(screen.getByLabelText('主题名称'), { target: { value: '绑定主题的授权' } });
  fireEvent.change(screen.getByLabelText('资料采集模式'), { target: { value: 'progressive' } });
  fireEvent.change(screen.getByLabelText('允许连接的精确主机（每行一个，1–20 个）'), { target: { value: 'docs.example.org' } });
  fireEvent.change(screen.getByLabelText('授权有效秒数（1–86400）'), { target: { value: '600' } });
  fireEvent.click(screen.getByRole('checkbox', {name: /我明确同意在上述期限/}));
  const create = screen.getByRole('button', { name: '创建并打开' }) as HTMLButtonElement;
  expect(create.disabled).toBe(false);
  fireEvent.click(screen.getByText('高级选项 · 主题 ID'));
  fireEvent.change(screen.getByLabelText('主题 ID（可选编辑）'), { target: { value: 'different-topic' } });
  expect((screen.getByRole('checkbox', {name: /我明确同意在上述期限/}) as HTMLInputElement).checked).toBe(false);
  expect(create.disabled).toBe(true);
  fireEvent.click(screen.getByRole('checkbox', {name: /我明确同意在上述期限/}));
  fireEvent.click(create);
  await waitFor(() => expect(onSelect).toHaveBeenCalledTimes(1));
  const post = fetcher.mock.calls.find(([, init]) => init.method === 'POST')!;
  expect(JSON.parse(String(post[1].body))).toMatchObject({ topic_id: 'different-topic', consent: true });
});

test('uncertain creation with a reused ID and different name preserves the draft', async () => {
  const { fetcher, onSelect } = mount((path, init) => path === '/v1/topics' && init.method === 'POST'
    ? Promise.reject(new TypeError('synthetic lost receipt'))
    : undefined);
  await screen.findByRole('button', { name: /主题甲/ });
  fireEvent.click(screen.getByRole('button', { name: /创建主题/ }));
  fireEvent.change(screen.getByLabelText('主题名称'), { target: { value: '另一主题名称' } });
  fireEvent.click(screen.getByText('高级选项 · 主题 ID'));
  fireEvent.change(screen.getByLabelText('主题 ID（可选编辑）'), { target: { value: 'topic-a' } });
  fireEvent.click(screen.getByRole('button', { name: '创建并打开' }));
  await screen.findByRole('button', { name: '请先刷新目录确认结果' });
  fireEvent.click(screen.getByRole('button', { name: '刷新' }));
  expect(await screen.findByText(/此主题 ID 已用于其他名称/)).toBeTruthy();
  expect((screen.getByLabelText('主题名称') as HTMLInputElement).value).toBe('另一主题名称');
  expect((screen.getByLabelText('主题 ID（可选编辑）') as HTMLInputElement).value).toBe('topic-a');
  expect((screen.getByLabelText('主题 ID（可选编辑）') as HTMLInputElement).disabled).toBe(false);
  expect(onSelect).not.toHaveBeenCalled();
  expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(1);
});

test.each([
  ['网址', 'https://docs.example.org'],
  ['通配符', '*.example.org'],
  ['重复主机（规范化后）', 'docs.example.org\nDOCS.example.org'],
])('progressive mode rejects %s without sending a request', async (_label, value) => {
  const { fetcher } = mount();
  await screen.findByRole('button', { name: /主题甲/ });
  fireEvent.click(screen.getByRole('button', { name: /创建主题/ }));
  fireEvent.change(screen.getByLabelText('资料采集模式'), { target: { value: 'progressive' } });
  fireEvent.change(screen.getByLabelText('主题名称'), { target: { value: '无效授权' } });
  fireEvent.change(screen.getByLabelText('允许连接的精确主机（每行一个，1–20 个）'), { target: { value } });
  fireEvent.change(screen.getByLabelText('授权有效秒数（1–86400）'), { target: { value: '600' } });
  fireEvent.click(screen.getByRole('checkbox', {name: /我明确同意在上述期限/}));
  expect((screen.getByRole('button', { name: '创建并打开' }) as HTMLButtonElement).disabled).toBe(true);
  expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(0);
});

test('explains when the API has no web-collection routes and confirms no topic was created', async () => {
  const { fetcher, onSelect } = mount((path, init) => path === '/v1/topics' && init.method === 'POST'
    ? response({ error: { code: 'not_found' } }, 404)
    : undefined);
  await screen.findByRole('button', { name: /主题甲/ });
  fireEvent.click(screen.getByRole('button', { name: /创建主题/ }));
  fireEvent.change(screen.getByLabelText('主题名称'), { target: { value: '网页未启用' } });
  fireEvent.change(screen.getByLabelText('资料采集模式'), { target: { value: 'progressive' } });
  fireEvent.change(screen.getByLabelText('允许连接的精确主机（每行一个，1–20 个）'), { target: { value: 'docs.example.org' } });
  fireEvent.change(screen.getByLabelText('授权有效秒数（1–86400）'), { target: { value: '600' } });
  fireEvent.click(screen.getByRole('checkbox', {name: /我明确同意在上述期限/}));
  fireEvent.click(screen.getByRole('button', { name: '创建并打开' }));

  expect(await screen.findByText(/当前服务未启用网页采集；没有创建主题或保存网页授权/)).toBeTruthy();
  expect(onSelect).not.toHaveBeenCalled();
  expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(1);
});

test('主题方向发现只预填网址和精确主机，创建与采集仍需确认', async () => {
  const { fetcher, onSelect } = mount(path => path.endsWith('/discovery/search') ? response({
    provider: 'tavily', candidates: [{ source_id: 'web-result', url: 'https://forum.example.org/news',
      title: '星海游戏', kind: 'community', status: 'keep', reasons: ['主题匹配'], excerpt: '评价' }],
  }) : undefined);
  await screen.findByRole('button', { name: /主题甲/ });
  fireEvent.click(screen.getByRole('button', { name: /创建主题/ }));
  fireEvent.change(screen.getByLabelText('主题名称'), { target: { value: '星海游戏' } });
  fireEvent.change(screen.getByLabelText('资料采集模式'), { target: { value: 'progressive' } });
  fireEvent.click(screen.getByText('按主题查找首次采集网址'));
  fireEvent.click(screen.getByRole('button', {name: /玩家评价 ·/}));
  fireEvent.click(screen.getByLabelText(/仅授权本次向 Tavily/));
  fireEvent.click(screen.getByRole('button', {name: '搜索一次'}));
  fireEvent.click(await screen.findByRole('button', {name: /添加到网址草稿/}));
  expect((screen.getByLabelText(/允许连接的精确主机/) as HTMLTextAreaElement).value).toBe('forum.example.org');
  expect((screen.getByLabelText(/首次浅采集网址（可选/) as HTMLTextAreaElement).value).toBe('web-result https://forum.example.org/news');
  expect((screen.getByLabelText(/我明确同意在上述期限/) as HTMLInputElement).checked).toBe(false);
  expect(onSelect).not.toHaveBeenCalled();
  expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(1);
});
