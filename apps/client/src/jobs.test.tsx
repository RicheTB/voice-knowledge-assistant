import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { expect, test, vi } from 'vitest';
import { Api } from './api';
import { Jobs } from './Jobs';
import { importJobErrorGuidance, importJobErrorHelp } from './source-contracts';
import { deferred, installFetch, job, response } from './test-utils';

test.each(Object.entries(importJobErrorGuidance))('failed task %s shows safe, actionable guidance without a write request', async (code, guidance) => {
  const fetcher = installFetch(path => path.endsWith('/jobs')
    ? response({ jobs: [{ ...job, state: 'failed', error_code: code }], has_more: false })
    : response({}));
  render(<Jobs api={new Api('synthetic', () => {})} topicId="topic-a" refreshVersion={0} onSuccess={() => {}} />);
  expect(await screen.findByText(guidance.summary)).toBeTruthy();
  expect(screen.getByText(guidance.nextStep)).toBeTruthy();
  expect(screen.getByText(code, { selector: 'code' })).toBeTruthy();
  expect(fetcher.mock.calls.every(([, init]) => !init?.method || init.method === 'GET')).toBe(true);
  expect(fetcher).toHaveBeenCalledTimes(1);
});

test('unknown task error codes use generic guidance without echoing server text', () => {
  const unknown = importJobErrorHelp('<server detail>');
  expect(unknown.summary).toBe('任务未能完成。');
  expect(unknown.nextStep).not.toContain('<server detail>');
  expect(unknown.nextStep).toContain('不会自动重试、重发或切换供应商');
  expect(importJobErrorHelp('toString').summary).toBe('任务未能完成。');
});

test('topic switch does not announce an empty task list until the new topic read succeeds', async () => {
  const nextTopic = deferred<Response>();
  installFetch(path => path.includes('/topics/topic-a/jobs')
    ? response({ jobs: [job], has_more: false })
    : path.includes('/topics/topic-b/jobs') ? nextTopic.promise : undefined);
  const props = { api: new Api('synthetic', () => {}), refreshVersion: 0, onSuccess: () => {} };
  const view = render(<Jobs {...props} topicId="topic-a" />);
  await screen.findByText(job.task_id);

  view.rerender(<Jobs {...props} topicId="topic-b" />);
  expect(screen.queryByText('还没有导入任务。提交资料后，任务会出现在这里。')).toBe(null);
  await act(async () => nextTopic.resolve(response({ jobs: [], has_more: false })));
  const empty = await screen.findByText('还没有导入任务。提交资料后，任务会出现在这里。');
  expect(empty.closest('[role="status"]')).toBeTruthy();
});

test('hidden initial mount does not announce an empty task list before foreground readback', async () => {
  const wasHidden = document.hidden;
  Object.defineProperty(document, 'hidden', { configurable: true, value: true });
  const fetcher = installFetch(path => path.endsWith('/jobs') ? response({ jobs: [], has_more: false }) : undefined);
  const view = render(<Jobs api={new Api('synthetic', () => {})} topicId="topic-a" refreshVersion={0} onSuccess={() => {}} />);
  try {
    expect(screen.queryByText('还没有导入任务。提交资料后，任务会出现在这里。')).toBe(null);
    expect(fetcher).not.toHaveBeenCalled();
    await act(async () => {
      Object.defineProperty(document, 'hidden', { configurable: true, value: false });
      document.dispatchEvent(new Event('visibilitychange'));
    });
    const empty = await screen.findByText('还没有导入任务。提交资料后，任务会出现在这里。');
    expect(empty.closest('[role="status"]')).toBeTruthy();
    expect(fetcher).toHaveBeenCalledTimes(1);
  } finally {
    view.unmount();
    Object.defineProperty(document, 'hidden', { configurable: true, value: wasHidden });
  }
});

test('a bounded unknown error code keeps the task list readable and uses generic guidance', async () => {
  const fetcher = installFetch(path => path.endsWith('/jobs')
    ? response({ jobs: [{ ...job, state: 'failed', error_code: 'future_code' }], has_more: false })
    : response({}));
  render(<Jobs api={new Api('synthetic', () => {})} topicId="topic-a" refreshVersion={0} onSuccess={() => {}} />);
  expect(await screen.findByText('任务未能完成。')).toBeTruthy();
  expect(screen.getByText('future_code', { selector: 'code' })).toBeTruthy();
  expect(fetcher).toHaveBeenCalledTimes(1);
  expect(fetcher.mock.calls.every(([, init]) => !init?.method || init.method === 'GET')).toBe(true);
});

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
