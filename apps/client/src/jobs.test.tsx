import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { expect, test, vi } from 'vitest';
import { Api } from './api';
import { Jobs } from './Jobs';
import { deferred, installFetch, job, response } from './test-utils';

test('polling has one in-flight request, pauses while hidden, then resumes after visibility pause', async () => {
  vi.useFakeTimers();
  const initial = deferred<Response>();
  const second = deferred<Response>();
  const fetcher = vi.fn().mockImplementationOnce(() => initial.promise).mockImplementationOnce(() => second.promise).mockResolvedValue(response({ jobs: [], has_more: false }));
  vi.stubGlobal('fetch', fetcher);
  render(<Jobs api={new Api('synthetic', () => {})} topicId="topic-a" refreshVersion={0} onSuccess={() => {}} />);
  await act(async () => { await vi.advanceTimersByTimeAsync(5000); });
  expect(fetcher).toHaveBeenCalledTimes(1);
  await act(async () => initial.resolve(response({ jobs: [job], has_more: false })));
  await act(async () => { await vi.advanceTimersByTimeAsync(2000); });
  expect(fetcher).toHaveBeenCalledTimes(2);
  await act(async () => { await vi.advanceTimersByTimeAsync(5000); });
  expect(fetcher).toHaveBeenCalledTimes(2);
  await act(async () => { Object.defineProperty(document, 'hidden', { configurable: true, value: true }); document.dispatchEvent(new Event('visibilitychange')); });
  expect(fetcher.mock.calls[1][1].signal.aborted).toBe(true);
  await act(async () => second.resolve(response({ jobs: [job], has_more: false })));
  await act(async () => { await vi.advanceTimersByTimeAsync(10000); });
  expect(fetcher).toHaveBeenCalledTimes(2);
  await act(async () => { Object.defineProperty(document, 'hidden', { configurable: true, value: false }); document.dispatchEvent(new Event('visibilitychange')); });
  expect(fetcher).toHaveBeenCalledTimes(3);
});
test('uncertain cancellation uses the existing empty POST route, then requires a state read', async () => {
  const fetcher = installFetch(path => {
    if (path.endsWith('/jobs')) return response({ jobs: [job], has_more: false });
    if (path.endsWith('/cancel')) return Promise.reject(new TypeError('synthetic disconnect'));
  });
  render(<Jobs api={new Api('synthetic', () => {})} topicId="topic-a" refreshVersion={0} onSuccess={() => {}} />);
  fireEvent.click(await screen.findByRole('button', { name: '取消任务' }));
  await screen.findByText(/取消结果尚未确认/);
  const cancellation = fetcher.mock.calls.find(([path]) => String(path).endsWith('/cancel'))!;
  expect(cancellation[0]).toBe(`/v1/topics/topic-a/imports/${job.task_id}/cancel`);
  expect(cancellation[1].method).toBe('POST'); expect(cancellation[1].body).toBeUndefined();
  fireEvent.click(screen.getByRole('button', { name: '刷新任务' }));
  await waitFor(() => expect(fetcher.mock.calls.filter(([path]) => String(path).endsWith('/jobs'))).toHaveLength(2));
  expect(fetcher.mock.calls.filter(([path]) => String(path).endsWith('/cancel'))).toHaveLength(1);
});
