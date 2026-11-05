import { afterEach, expect, test, vi } from 'vitest';
import { cleanup, render, screen, waitFor, act } from '@testing-library/react';
import { Jobs } from './Jobs';
import { Api } from './api';

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });
test('polling failure requires explicit refresh even after returning to foreground', async () => {
  Object.defineProperty(document, 'hidden', { configurable: true, value: false });
  const fetcher = vi.fn().mockRejectedValue(new TypeError('synthetic offline'));
  vi.stubGlobal('fetch', fetcher);
  const api = new Api('synthetic-review-token', () => {});
  render(<Jobs api={api} topicId="t" refreshVersion={0} onSuccess={() => {}} />);
  await waitFor(() => expect(screen.getByRole('alert').textContent).toContain('自动轮询已停止'));
  expect(fetcher).toHaveBeenCalledTimes(1);
  await act(async () => {
    Object.defineProperty(document, 'hidden', { configurable: true, value: true });
    document.dispatchEvent(new Event('visibilitychange'));
  });
  await act(async () => {
    Object.defineProperty(document, 'hidden', { configurable: true, value: false });
    document.dispatchEvent(new Event('visibilitychange'));
  });
  expect(fetcher).toHaveBeenCalledTimes(1);
  await act(async () => { screen.getByRole('button', { name: '刷新任务' }).click(); });
  await waitFor(() => expect(fetcher).toHaveBeenCalledTimes(2));
  api.dispose();
});
