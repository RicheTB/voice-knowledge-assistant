import { act, fireEvent, render, screen } from '@testing-library/react';
import { expect, test, vi } from 'vitest';
import { Api } from './api';
import { deferred, installFetch, response } from './test-utils';
import { WebDiscovery } from './WebDiscovery';

const target = { source_id: 'web-one', url: 'https://example.org/news' };
const item = { ...target, status: 'keep', title: '更新公告', kind: 'official', excerpt: '更新内容', reasons: ['官方'] };
const reply = { provider: 'tavily', candidates: [item,
  { ...item, title: '论坛', status: 'review', reasons: ['来源待核实'] },
  { ...item, title: '推广', status: 'ad', reasons: ['商业推广'] },
] };
function mount(handler = (): Response | Promise<Response> => response(reply)) {
  const fetcher = installFetch(handler);
  const props = { api: new Api('', vi.fn()), disabled: false, urls: '', topicId: 'private', onAdd: vi.fn() };
  const view = render(<WebDiscovery {...props} />);
  change('搜索主题', '星海');
  return { ...view, fetcher, props };
}
function change(label: string, value: string) {
  fireEvent.change(screen.getByLabelText(label), { target: { value } });
}
const consent = () => screen.getByRole('checkbox') as HTMLInputElement;
const submit = () => screen.getByRole('button', { name: '搜索一次' }) as HTMLButtonElement;
function search() {
  fireEvent.click(consent());
  fireEvent.click(submit());
}

test('可编辑建议，授权仅用一次，只手动加入 keep 并检查最新草稿', async () => {
  const { props, fetcher, rerender } = mount();
  const query = screen.getByLabelText('搜索词') as HTMLInputElement;
  change('搜索意图', 'facts');
  expect(query.value).toContain('公告');
  change('搜索意图', 'experience');
  expect(query.value).toContain('口碑');
  change('搜索语言', 'en');
  expect(query.value).toContain('reviews');
  fireEvent.click(consent());
  change('搜索词', ' 星海 reviews ');
  expect(consent().checked).toBe(false);
  expect(submit().disabled).toBe(true);
  expect(fetcher).not.toHaveBeenCalled();
  search();
  const add = await screen.findByRole('button', { name: /添加到网址草稿/ });
  const [path, init] = fetcher.mock.calls[0];
  expect([path, init.method, JSON.parse(String(init.body))]).toEqual(['/v1/discovery/search', 'POST',
    { scope: 'private', topic: '星海', query: '星海 reviews', language: 'en', intent: 'experience', consent: true }]);
  expect(submit().disabled).toBe(true);
  expect(screen.getByText('来源待核实')).toBeTruthy();
  expect(screen.getByText('商业推广')).toBeTruthy();
  expect(screen.queryByRole('link')).toBeNull();
  expect(screen.getAllByRole('button', { name: /加入草稿|添加到网址草稿/ })).toHaveLength(1);
  expect(props.onAdd).not.toHaveBeenCalled();
  fireEvent.click(add);
  expect(props.onAdd).toHaveBeenCalledWith(target);
  rerender(<WebDiscovery {...props} urls="other https://EXAMPLE.ORG/news" />);
  expect((add as HTMLButtonElement).disabled).toBe(true);
  expect(fetcher).toHaveBeenCalledTimes(1);
});

test('主题和搜索词长度及包含关系限制授权', () => {
  const { fetcher } = mount();
  change('搜索主题', '星'.repeat(81));
  expect(consent().disabled).toBe(true);
  change('搜索主题', '星海');
  change('搜索词', '其他');
  expect(consent().disabled).toBe(true);
  change('搜索词', '星海' + 'a'.repeat(119));
  expect(consent().disabled).toBe(true);
  expect(fetcher).not.toHaveBeenCalled();
});

test('503 明确提示，失败后不自动重试', async () => {
  const { fetcher } = mount(() => response({}, 503));
  search();
  expect(await screen.findByText(/未配置或供应商/)).toBeTruthy();
  expect(submit().disabled).toBe(true);
  expect(fetcher).toHaveBeenCalledTimes(1);
});

test.each(['编辑', '换主题', '禁用'])('%s 后忽略迟到结果', async action => {
  const pending = deferred<Response>();
  const { props, rerender, fetcher } = mount(() => pending.promise);
  search();
  expect(fetcher).toHaveBeenCalledTimes(1);
  if (action === '编辑') change('搜索词', '星海 新');
  else rerender(<WebDiscovery {...props} topicId={action === '换主题' ? 'next' : props.topicId} disabled={action === '禁用'} />);
  expect(fetcher.mock.calls[0][1].signal?.aborted).toBe(true);
  await act(async () => pending.resolve(response(reply)));
  expect(screen.queryByText('更新公告')).toBeNull();
  expect(consent().checked).toBe(false);
});

test('英文别名替换原主题，429 不提示再次授权', async () => {
  const { fetcher } = mount(() => response({}, 429));
  change('搜索语言', 'en');
  change('英文别名（选填，替代原主题检索）', 'Star Sea');
  search();
  expect(await screen.findByText(/额度已用完/)).toBeTruthy();
  expect(JSON.parse(String(fetcher.mock.calls[0][1].body)).query).toBe('Star Sea overview');
});

test('非游戏方向带入意图和搜索词，编辑及换方向均需重新授权', async () => {
  const { fetcher } = mount();
  change('搜索主题', '无线耳机');
  expect(screen.getAllByRole('group', { name: '搜索计划' })).toHaveLength(1);
  fireEvent.click(consent());
  fireEvent.click(screen.getByRole('button', { name: /使用口碑/ }));
  expect(consent().checked).toBe(false);
  expect((screen.getByLabelText('搜索意图') as HTMLSelectElement).value).toBe('experience');
  expect((screen.getByLabelText('搜索词') as HTMLInputElement).value).toBe('无线耳机 用户口碑 长期使用 评测');
  fireEvent.click(consent());
  change('搜索词', '无线耳机 佩戴体验');
  expect(submit().disabled).toBe(true);
  expect(fetcher).not.toHaveBeenCalled();
  search();
  await screen.findByText('更新公告');
  expect(JSON.parse(String(fetcher.mock.calls[0][1].body))).toMatchObject({
    query: '无线耳机 佩戴体验', intent: 'experience',
  });
  fireEvent.click(screen.getByRole('button', { name: /独立实测/ }));
  expect(screen.queryByText('更新公告')).toBeNull();
  expect(submit().disabled).toBe(true);
  expect(fetcher).toHaveBeenCalledTimes(1);
});

test('外层预填仅生成草稿，同主题更换预填也撤销授权', () => {
  const { props, rerender, fetcher } = mount();
  rerender(<WebDiscovery {...props} initialTopic="原神" initialQuery="原神 新角色" />);
  const query = screen.getByLabelText('搜索词') as HTMLInputElement;
  expect(query.value).toBe('原神 新角色');
  expect(submit().disabled).toBe(true);
  fireEvent.click(consent());
  rerender(<WebDiscovery {...props} initialTopic="原神" initialQuery="原神 活动" />);
  expect(consent().checked).toBe(false);
  expect((screen.getByLabelText('搜索词') as HTMLInputElement).value).toBe('原神 活动');
  change('搜索语言', 'en');
  fireEvent.click(screen.getByRole('button', { name: /版本变动/ }));
  expect((screen.getByLabelText('搜索词') as HTMLInputElement).value).toBe('原神 official patch notes');
  expect(fetcher).not.toHaveBeenCalled();
});

test('不限语言按主题生成方向，可手动纠正领域', () => {
  const { fetcher } = mount();
  change('搜索主题', 'Python');
  change('搜索语言', 'auto');
  change('搜索意图', 'facts');
  const query = screen.getByLabelText('搜索词') as HTMLInputElement;
  expect(query.value).toBe('Python official documentation compatibility');
  fireEvent.click(consent());
  change('主题领域', 'research');
  expect(query.value).toBe('Python original paper methods dataset');
  expect(consent().checked).toBe(false);
  expect(fetcher).not.toHaveBeenCalled();
});
