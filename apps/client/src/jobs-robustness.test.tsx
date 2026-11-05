import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { expect, test, vi } from 'vitest';
import { Api } from './api';
import { Jobs } from './Jobs';
import { deferred, job, response } from './test-utils';

const succeeded = { ...job, state: 'succeeded' as const, result_generation_id: job.task_id, result_index_revision: 1, result_current: true };
const visible = (value: boolean) => { Object.defineProperty(document, 'hidden', { configurable: true, value: !value }); document.dispatchEvent(new Event('visibilitychange')); };

test.each(['fetch', 'json', 'refresh'] as const)('waits for the aborted %s request to settle before resuming', async stage => {
  const pendingFetch = deferred<Response>();
  const pendingJson = deferred<unknown>();
  const fetcher = vi.fn().mockImplementationOnce(() => stage === 'json' ? Promise.resolve({ ok: true, status: 200, json: () => pendingJson.promise }) : pendingFetch.promise).mockResolvedValue(response({ jobs: [], has_more: false }));
  vi.stubGlobal('fetch', fetcher);
  const onSuccess = vi.fn();
  const api = new Api('synthetic', () => {});
  const view = render(<Jobs api={api} topicId="topic-a" refreshVersion={0} onSuccess={onSuccess} />);
  if (stage === 'json') await act(async () => { await Promise.resolve(); });
  if (stage === 'refresh') view.rerender(<Jobs api={api} topicId="topic-a" refreshVersion={1} onSuccess={onSuccess} />);
  else await act(async () => { visible(false); visible(true); });
  expect(fetcher).toHaveBeenCalledTimes(1);
  await act(async () => { if (stage === 'json') pendingJson.resolve({ jobs: [succeeded], has_more: false }); else pendingFetch.resolve(response({ jobs: [succeeded], has_more: false })); });
  await waitFor(() => expect(fetcher).toHaveBeenCalledTimes(2));
  expect(onSuccess).not.toHaveBeenCalled();
});

test.each([
  { jobs: null, has_more: false },
  { jobs: [null], has_more: false },
  { jobs: [{ ...job, scope_id: 'topic-b' }], has_more: false },
  { jobs: [job, job], has_more: false },
  { jobs: Array(21).fill(job), has_more: false },
  { jobs: [], has_more: 'false' },
  { jobs: [], has_more: true },
  { jobs: [], has_more: false, extra: 1 },
])('invalid list is rejected before rendering and can be explicitly refreshed: %#', async invalid => {
  const fetcher = vi.fn().mockResolvedValueOnce(response(invalid)).mockResolvedValue(response({ jobs: [], has_more: false }));
  vi.stubGlobal('fetch', fetcher);
  render(<Jobs api={new Api('synthetic', () => {})} topicId="topic-a" refreshVersion={0} onSuccess={vi.fn()} />);
  expect((await screen.findByRole('alert')).textContent).toContain('自动轮询已停止');
  await act(async () => { visible(false); visible(true); });
  expect(fetcher).toHaveBeenCalledTimes(1);
  fireEvent.click(screen.getByRole('button', { name: '刷新任务' }));
  await screen.findByText(/还没有导入任务/);
  expect(fetcher).toHaveBeenCalledTimes(2);
});

test.each([true, false])('cancel %s waits for the old poll, and an uncertain result requires explicit refresh', async confirmed => {
  vi.useFakeTimers();
  const oldPoll = deferred<Response>();
  const cancellation = deferred<Response>();
  const fetcher = vi.fn().mockResolvedValueOnce(response({ jobs: [job], has_more: false }))
    .mockImplementationOnce(() => oldPoll.promise)
    .mockImplementationOnce(() => cancellation.promise)
    .mockResolvedValue(response({ jobs: [], has_more: false }));
  vi.stubGlobal('fetch', fetcher);
  const api = new Api('synthetic', () => {});
  const view = render(<Jobs api={api} topicId="topic-a" refreshVersion={0} onSuccess={vi.fn()} />);
  await act(async () => { await vi.advanceTimersByTimeAsync(2000); });
  expect(fetcher).toHaveBeenCalledTimes(2);
  fireEvent.click(screen.getByRole('button', { name: '取消任务' }));
  view.rerender(<Jobs api={api} topicId="topic-a" refreshVersion={1} onSuccess={vi.fn()} />);
  await act(async () => { visible(false); visible(true); });
  expect(fetcher).toHaveBeenCalledTimes(3);
  await act(async () => cancellation.resolve(confirmed ? response({ cancelled: true }) : response({ invalid: true })));
  if (!confirmed) {
    expect(screen.getByRole('alert').textContent).toContain('取消结果尚未确认');
    await act(async () => { visible(false); visible(true); });
    expect(fetcher).toHaveBeenCalledTimes(3);
    fireEvent.click(screen.getByRole('button', { name: '刷新任务' }));
  }
  expect(fetcher).toHaveBeenCalledTimes(3);
  await act(async () => oldPoll.resolve(response({ jobs: [succeeded], has_more: false })));
  expect(fetcher).toHaveBeenCalledTimes(4);
  expect(fetcher.mock.calls.filter(([path]) => String(path).endsWith('/cancel'))).toHaveLength(1);
});

test('topic change hides old jobs and ignores an old success while waiting for its request', async () => {
  vi.useFakeTimers();
  const oldPoll = deferred<Response>();
  const fetcher = vi.fn().mockResolvedValueOnce(response({ jobs: [job], has_more: false }))
    .mockImplementationOnce(() => oldPoll.promise)
    .mockResolvedValue(response({ jobs: [], has_more: false }));
  vi.stubGlobal('fetch', fetcher);
  const onSuccess = vi.fn();
  const api = new Api('synthetic', () => {});
  const view = render(<Jobs api={api} topicId="topic-a" refreshVersion={0} onSuccess={onSuccess} />);
  await act(async () => { await vi.advanceTimersByTimeAsync(2000); });
  view.rerender(<Jobs api={api} topicId="topic-b" refreshVersion={0} onSuccess={onSuccess} />);
  expect(screen.queryByText(job.task_id)).toBeNull();
  expect(fetcher).toHaveBeenCalledTimes(2);
  await act(async () => oldPoll.resolve(response({ jobs: [succeeded], has_more: false })));
  expect(fetcher).toHaveBeenCalledTimes(3);
  expect(onSuccess).not.toHaveBeenCalled();
});

test('accepts a full page with has_more and calls success once', async () => {
  const full = Array.from({ length: 20 }, (_, index) => ({ ...succeeded, task_id: `12345678-1234-1234-1234-${String(index).padStart(12, '0')}` }));
  const fetcher = vi.fn().mockResolvedValue(response({ jobs: full, has_more: true }));
  vi.stubGlobal('fetch', fetcher);
  const onSuccess = vi.fn();
  render(<Jobs api={new Api('synthetic', () => {})} topicId="topic-a" refreshVersion={0} onSuccess={onSuccess} />);
  await screen.findByText(/仅展示最近 20 个任务/);
  expect(onSuccess).toHaveBeenCalledTimes(1);
  fireEvent.click(screen.getByRole('button', { name: '刷新任务' }));
  await waitFor(() => expect(fetcher).toHaveBeenCalledTimes(2));
  expect(onSuccess).toHaveBeenCalledTimes(1);
});
