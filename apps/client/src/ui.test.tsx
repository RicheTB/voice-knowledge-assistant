import { render, screen } from '@testing-library/react';
import { expect, test } from 'vitest';
import { Empty } from './ui';

test('only confirmed empty states opt into status announcements', () => {
  render(<><Empty status>还没有主题。</Empty><Empty>检索使用说明。</Empty></>);

  const status = screen.getByRole('status');
  expect(status.textContent).toBe('还没有主题。');
  expect(screen.getByText('检索使用说明。').closest('[role="status"]')).toBe(null);
});
