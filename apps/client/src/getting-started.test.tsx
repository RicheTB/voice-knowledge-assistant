import { fireEvent, render, screen, within } from '@testing-library/react';
import { expect, test, vi } from 'vitest';
import { App } from './App';
import { GettingStarted } from './GettingStarted';
import { chatFetch } from './chat-test-utils';
import { connect, installFetch, response, topicA } from './test-utils';

test('shows one instruction at a time, supports collapse, and links each control to its region', () => {
  render(<GettingStarted />);
  const guide = screen.getByRole('region', { name: '从一个主题开始' });
  const controls = within(guide).getAllByRole('button');
  expect(controls).toHaveLength(7);
  expect(controls.map(button => button.getAttribute('aria-expanded'))).toEqual(['true', 'false', 'false', 'false', 'false', 'false', 'false']);
  expect(within(guide).getAllByRole('region')).toHaveLength(1);
  for (const button of controls) {
    const content = document.getElementById(button.getAttribute('aria-controls')!);
    expect(content?.getAttribute('aria-labelledby')).toBe(button.id);
  }

  fireEvent.click(controls[3]);
  expect(controls[0].getAttribute('aria-expanded')).toBe('false');
  expect(controls[3].getAttribute('aria-expanded')).toBe('true');
  expect(within(guide).getAllByRole('region')).toHaveLength(1);
  expect(within(guide).getByRole('region', { name: '检索并核验原文' }).hidden).toBe(false);
  fireEvent.click(controls[3]);
  expect(within(guide).queryByRole('region')).toBe(null);
  fireEvent.click(controls[1]);
  expect(within(guide).getByRole('region', { name: '上传文件或采集指定网页' })).toBeTruthy();
  const obsidianHelp = within(guide).getByText(/导入 Obsidian 时/).textContent ?? '';
  expect(obsidianHelp).toMatch(/\.obsidian、\.trash 和附件会忽略/);
  expect(obsidianHelp).toMatch(/目录路径.*不会发送/);
  expect(obsidianHelp).toMatch(/笔记文件名和正文会发送至本机 API/);
  expect(obsidianHelp).toMatch(/正文中的路径文字也会保留/);
  expect(obsidianHelp).toMatch(/最多16篇、原文和归一化文本各64 KiB、64块/);
  expect(obsidianHelp).toMatch(/完整快照/);
  expect(obsidianHelp).toMatch(/包含所有尚未移除的来源/);
  fireEvent.click(controls[0]);
  expect(within(guide).getByRole('region', { name: '建立或选择主题' })).toBeTruthy();
});

test('reading every step makes no requests or persistent writes and reopening resets only the guide', () => {
  const fetcher = vi.fn();
  vi.stubGlobal('fetch', fetcher);
  const read = vi.spyOn(Storage.prototype, 'getItem');
  const write = vi.spyOn(Storage.prototype, 'setItem');
  const { unmount } = render(<GettingStarted />);
  for (const button of screen.getAllByRole('button')) fireEvent.click(button);
  expect(screen.getAllByRole('button', { expanded: true })).toHaveLength(1);
  unmount();
  render(<GettingStarted />);
  expect(screen.getByRole('button', { expanded: true }).textContent).toContain('建立或选择主题');
  expect(screen.queryByRole('checkbox')).toBe(null);
  expect(fetcher).not.toHaveBeenCalled();
  expect(read).not.toHaveBeenCalled();
  expect(write).not.toHaveBeenCalled();
});

test('guide appears only after connecting with no selected topic, and yields to the existing workspace', async () => {
  const fetcher = installFetch();
  render(<App />);
  expect(screen.queryByRole('region', { name: '从一个主题开始' })).toBe(null);
  connect();
  await screen.findByRole('button', { name: /主题甲/ });
  const guide = screen.getByRole('region', { name: '从一个主题开始' });
  for (const button of within(guide).getAllByRole('button')) fireEvent.click(button);
  expect(fetcher.mock.calls.map(([path]) => path)).toEqual(['/v1/topics']);
  fireEvent.click(screen.getByRole('button', { name: /主题甲/ }));
  await screen.findByRole('heading', { name: '主题甲', level: 1 });
  expect(screen.queryByRole('region', { name: '从一个主题开始' })).toBe(null);
  expect(screen.getByRole('button', { name: '资料与检索' })).toBeTruthy();
  expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(0);
});

test('new users create a topic through the existing directory form, without a second creation path', async () => {
  const fetcher = installFetch((path, init) => {
    if (path !== '/v1/topics') return;
    if (init.method === 'POST') {
      const { topic_id, name } = JSON.parse(String(init.body));
      return response({ topic: { ...topicA, topic_id, name } });
    }
    return response({ topics: [], next_after: null });
  });
  render(<App />); connect();
  await screen.findByText('还没有主题。先为你的资料建立一个空间。');
  expect(screen.getByRole('region', { name: '从一个主题开始' })).toBeTruthy();
  expect(fetcher.mock.calls).toHaveLength(1);
  fireEvent.click(screen.getByRole('button', { name: /创建主题/ }));
  fireEvent.change(screen.getByLabelText('主题名称'), { target: { value: '首次资料' } });
  expect(fetcher.mock.calls).toHaveLength(1);
  fireEvent.click(screen.getByRole('button', { name: '创建并打开' }));
  await screen.findByRole('heading', { name: '首次资料', level: 1 });
  expect(screen.queryByRole('region', { name: '从一个主题开始' })).toBe(null);
  const writes = fetcher.mock.calls.filter(([, init]) => init.method === 'POST');
  expect(writes).toHaveLength(1);
  expect(writes[0][0]).toBe('/v1/topics');
  expect(JSON.parse(String(writes[0][1].body))).toEqual({ name: '首次资料', topic_id: expect.stringMatching(/^topic-[a-f\d-]{36}$/) });
});

test('opening configuration help preserves empty budgets and individual consent with no key input or writes', async () => {
  const fetcher = chatFetch();
  render(<App />); connect();
  fireEvent.click(await screen.findByRole('button', { name: /主题甲/ }));
  fireEvent.click(screen.getByRole('button', { name: '模型与授权' }));
  await screen.findByText(/尚未授权/);
  const help = screen.getByText(/使用本机 launcher 时/);
  expect(help.textContent).toContain('text-model.json');
  expect(help.textContent).toContain('手工启动服务才使用服务端 .env');
  expect(screen.queryByLabelText(/密钥|api.?key/i)).toBe(null);
  expect((screen.getByLabelText('跨主题月度预算 USD') as HTMLInputElement).value).toBe('');
  for (const checkbox of screen.getAllByRole('checkbox')) expect((checkbox as HTMLInputElement).checked).toBe(false);
  expect((screen.getByRole('button', { name: '保存明确授权' }) as HTMLButtonElement).disabled).toBe(true);
  expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(0);
});
