import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, test } from 'vitest';
import { App } from './App';
import { connect, installFetch } from './test-utils';

test('skip and brand links move keyboard focus to main and preserve the next Tab stop', async () => {
  const user = userEvent.setup();
  installFetch();
  render(<App />);

  const skip = screen.getByRole('link', { name: '跳至工作区' });
  let main = screen.getByRole('main');
  expect(skip.getAttribute('href')).toBe('#main');
  expect(main.id).toBe('main');
  expect(main.tabIndex).toBe(-1);

  await user.tab();
  expect(document.activeElement).toBe(skip);
  await user.keyboard('{Enter}');
  await waitFor(() => expect(document.activeElement).toBe(main));
  expect(window.location.hash).toBe('#main');
  await user.tab();
  expect(document.activeElement).toBe(screen.getByLabelText('访问令牌'));

  connect();
  await screen.findByRole('button', { name: /主题甲/ });
  await user.tab();
  expect(document.activeElement).toBe(skip);
  const brand = screen.getByRole('link', { name: '知序工作区' });
  await user.tab();
  expect(document.activeElement).toBe(brand);
  await user.keyboard('{Enter}');
  main = screen.getByRole('main');
  await waitFor(() => expect(document.activeElement).toBe(main));
  await user.tab();
  expect(document.activeElement).toBe(screen.getByRole('button', { name: '刷新' }));
});
