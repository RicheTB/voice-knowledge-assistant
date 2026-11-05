import { act, fireEvent, render, screen } from '@testing-library/react';
import { expect, test, vi } from 'vitest';
import { Api } from '../../../apps/client/src/api';
import { Jobs } from '../../../apps/client/src/Jobs';
import { deferred, job, response } from '../../../apps/client/src/test-utils';

const succeeded = { ...job, state: 'succeeded', result_generation_id: job.task_id, result_index_revision: 2, result_current: true };
const visible = (value: boolean) => {
  Object.defineProperty(document, 'hidden', { configurable: true, value: !value });
  document.dispatchEvent(new Event('visibilitychange'));
};
const settle = async () => { await act(async () => { await Promise.resolve(); }); };

test('several effect replacements and visibility changes wait for aborted JSON rejection', async () => {
  const body = deferred<unknown>();
  const stale = body.promise.then(() => { throw new SyntaxError('synthetic late bad JSON'); });
  const fetcher = vi.fn().mockResolvedValueOnce({ ok: true, status: 200, json: () => stale })
    .mockResolvedValue(response({ jobs: [], has_more: false }));
  vi.stubGlobal('fetch', fetcher);
  const api = new Api('synthetic', vi.fn()); const callback = vi.fn();
  const view = render(<Jobs api={api} topicId="topic-a" refreshVersion={0} onSuccess={callback} />);
  await settle();
  view.rerender(<Jobs api={api} topicId="topic-a" refreshVersion={1} onSuccess={callback} />);
  view.rerender(<Jobs api={api} topicId="topic-b" refreshVersion={2} onSuccess={callback} />);
  await act(async () => { visible(false); visible(true); visible(false); visible(true); });
  expect(fetcher).toHaveBeenCalledTimes(1);
  await act(async () => body.resolve(null));
  await screen.findByText(/还没有导入任务/);
  expect(fetcher.mock.calls.map(([path]) => path)).toEqual(['/v1/topics/topic-a/jobs', '/v1/topics/topic-b/jobs']);
  expect(callback).not.toHaveBeenCalled();
  expect(screen.queryByRole('alert')).toBeNull();
});

test.each(['success', 'malformed'])('late %s cancellation from previous topic cannot disturb current poll', async result => {
  const cancel = deferred<Response>(); const current = deferred<Response>();
  const fetcher = vi.fn((path, init) => {
    if (init.method === 'POST') return cancel.promise;
    return String(path).includes('topic-b') ? current.promise : Promise.resolve(response({ jobs: [job], has_more: false }));
  });
  vi.stubGlobal('fetch', fetcher);
  const api = new Api('synthetic', vi.fn()); const oldCallback = vi.fn(); const newCallback = vi.fn();
  const view = render(<Jobs api={api} topicId="topic-a" refreshVersion={0} onSuccess={oldCallback} />);
  fireEvent.click(await screen.findByRole('button', { name: '取消任务' }));
  view.rerender(<Jobs api={api} topicId="topic-b" refreshVersion={0} onSuccess={newCallback} />);
  expect(fetcher.mock.calls[1][1].signal.aborted).toBe(true);
  await act(async () => cancel.resolve(response(result === 'success' ? { cancelled: true } : { wrong: true })));
  expect(fetcher).toHaveBeenCalledTimes(3);
  expect(fetcher.mock.calls[2][1].signal.aborted).toBe(false);
  expect(screen.queryByRole('alert')).toBeNull();
  await act(async () => current.resolve(response({ jobs: [{ ...succeeded, scope_id: 'topic-b' }], has_more: false })));
  await screen.findByText('已成功');
  expect(oldCallback).not.toHaveBeenCalled(); expect(newCallback).toHaveBeenCalledTimes(1);
});

test('cancel false while hidden resumes only on foreground without another POST', async () => {
  const cancellation = deferred<Response>();
  const fetcher = vi.fn((_path, init) => init.method === 'POST' ? cancellation.promise : Promise.resolve(response({ jobs: [job], has_more: false })));
  vi.stubGlobal('fetch', fetcher);
  render(<Jobs api={new Api('synthetic', vi.fn())} topicId="topic-a" refreshVersion={0} onSuccess={vi.fn()} />);
  fireEvent.click(await screen.findByRole('button', { name: '取消任务' }));
  await act(async () => visible(false));
  await act(async () => cancellation.resolve(response({ cancelled: false })));
  expect(fetcher).toHaveBeenCalledTimes(2);
  expect(screen.getByText(/任务未被取消/)).toBeTruthy();
  await act(async () => visible(true));
  expect(fetcher.mock.calls.map(([, init]) => init.method)).toEqual(['GET', 'POST', 'GET']);
});

test('invalid nested input on succeeded job never invokes success and refresh recovers', async () => {
  const fetcher = vi.fn().mockResolvedValueOnce(response({ jobs: [{ ...succeeded, inputs: [{ ...job.inputs[0], raw_size: 0 }] }], has_more: false }))
    .mockResolvedValue(response({ jobs: [succeeded], has_more: false }));
  vi.stubGlobal('fetch', fetcher); const callback = vi.fn();
  render(<Jobs api={new Api('synthetic', vi.fn())} topicId="topic-a" refreshVersion={0} onSuccess={callback} />);
  await screen.findByRole('alert');
  expect(callback).not.toHaveBeenCalled(); expect(screen.queryByText(job.task_id)).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: '刷新任务' }));
  await screen.findByText('已成功'); expect(callback).toHaveBeenCalledTimes(1);
});

test('legal mixed terminal API projection accepts stale success, all import error codes and 16 inputs', async () => {
  const codes = ['encoding_failed', 'resource_limit', 'monitor_failed', 'snapshot_stale', 'input_invalid', 'index_failed', 'cancelled', 'retry_exhausted'];
  const inputs = Array.from({ length: 16 }, (_, i) => ({ ...job.inputs[0], source_id: `s-${i}`, raw_size: 4096 }));
  const jobs = [{ ...succeeded, result_current: false, inputs }, ...codes.map((code, i) => ({ ...job, task_id: `12345678-1234-1234-1234-${String(i).padStart(12, '0')}`, state: code === 'cancelled' ? 'cancelled' : 'failed', error_code: code, attempts: 3 }))];
  const fetcher = vi.fn().mockResolvedValue(response({ jobs, has_more: false }));
  vi.stubGlobal('fetch', fetcher); const first = vi.fn(); const latest = vi.fn(); const api = new Api('synthetic', vi.fn());
  const view = render(<Jobs api={api} topicId="topic-a" refreshVersion={0} onSuccess={first} />);
  view.rerender(<Jobs api={api} topicId="topic-a" refreshVersion={0} onSuccess={latest} />);
  await screen.findByText('历史结果已失效，请以当前索引为准');
  expect(screen.queryByRole('alert')).toBeNull(); expect(screen.getAllByRole('listitem')).toHaveLength(9);
  expect(first).not.toHaveBeenCalled(); expect(latest).toHaveBeenCalledTimes(1);
});

test('unmount while response JSON is pending fences success and further polling', async () => {
  const body = deferred<unknown>();
  const fetcher = vi.fn().mockResolvedValue({ ok: true, status: 200, json: () => body.promise });
  vi.stubGlobal('fetch', fetcher); const callback = vi.fn();
  const view = render(<Jobs api={new Api('synthetic', vi.fn())} topicId="topic-a" refreshVersion={0} onSuccess={callback} />);
  await settle(); view.unmount();
  await act(async () => body.resolve({ jobs: [succeeded], has_more: false }));
  expect(fetcher).toHaveBeenCalledTimes(1); expect(callback).not.toHaveBeenCalled();
});
