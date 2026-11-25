import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { expect, test, vi } from 'vitest';
import { Api } from './api';
import { Topics } from './Topics';
import { installFetch, response, topicA } from './test-utils';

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
  const consent = screen.getByRole('checkbox');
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
  fireEvent.click(screen.getByRole('checkbox'));
  const create = screen.getByRole('button', { name: '创建并打开' }) as HTMLButtonElement;
  expect(create.disabled).toBe(false);
  fireEvent.click(screen.getByText('高级选项 · 主题 ID'));
  fireEvent.change(screen.getByLabelText('主题 ID（可选编辑）'), { target: { value: 'different-topic' } });
  expect((screen.getByRole('checkbox') as HTMLInputElement).checked).toBe(false);
  expect(create.disabled).toBe(true);
  fireEvent.click(screen.getByRole('checkbox'));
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
  fireEvent.click(screen.getByRole('checkbox'));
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
  fireEvent.click(screen.getByRole('checkbox'));
  fireEvent.click(screen.getByRole('button', { name: '创建并打开' }));

  expect(await screen.findByText(/当前服务未启用网页采集；没有创建主题或保存网页授权/)).toBeTruthy();
  expect(onSelect).not.toHaveBeenCalled();
  expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(1);
});
