import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { expect, test, vi } from 'vitest';
import { Api } from './api';
import { Workspace } from './Workspace';
import { deferred, installFetch, response, searchResult, topicA } from './test-utils';

vi.mock('./SourcePanel', () => ({ SourcePanel: ({ onFactsChanged }: { onFactsChanged: () => void }) => <button onClick={onFactsChanged}>合成索引完成通知</button> }));
const props = () => ({ api: new Api('synthetic', () => {}), topic: topicA, recoveryKey: '', rememberKey: vi.fn(), onFactsChanged: vi.fn() });

test('complete-snapshot import is opt-in, remains mounted, and pending recovery opens it', async () => {
  installFetch(); const p = props(); const view = render(<Workspace {...p} />);
  await screen.findByText('暂无来源，可以开始第一批导入。');
  const details = screen.getByText('高级操作：完整 TXT 快照导入').closest('details')!;
  expect(details.open).toBe(false);
  expect(screen.getByLabelText(/选择 TXT 完整批次/)).toBeTruthy();
  view.rerender(<Workspace {...p} recoveryKey="import-unknown" />);
  await waitFor(() => expect(details.open).toBe(true));
  expect((screen.getByLabelText('原提交 key') as HTMLInputElement).value).toBe('import-unknown');
  expect((screen.getByRole('button', { name: '提交完整批次' }) as HTMLButtonElement).disabled).toBe(true);
});

test.each(['visible', 'late'] as const)('completed source publication clears %s old evidence and refreshes jobs', async kind => {
  const late = deferred<Response>();
  const fetcher = installFetch(path => String(path).endsWith('/search') ? (kind === 'late' ? late.promise : response(searchResult)) : undefined);
  const p = props(); render(<Workspace {...p} />);
  await screen.findByText('暂无来源，可以开始第一批导入。');
  fireEvent.change(screen.getByLabelText('检索内容'), { target: { value: '合成问题' } });
  fireEvent.click(screen.getByRole('button', { name: /检索候选/ }));
  if (kind === 'visible') await screen.findByText('合成原文');
  const jobsBefore = fetcher.mock.calls.filter(([path]) => String(path).endsWith('/jobs')).length;
  fireEvent.click(screen.getByRole('button', { name: '合成索引完成通知' }));
  if (kind === 'late') await act(async () => late.resolve(response(searchResult)));
  expect(screen.queryByText('合成原文')).toBeNull();
  expect(p.onFactsChanged).toHaveBeenCalledOnce();
  await waitFor(() => expect(fetcher.mock.calls.filter(([path]) => String(path).endsWith('/jobs')).length).toBeGreaterThan(jobsBefore));
  expect(fetcher.mock.calls.filter(([path]) => String(path).endsWith('/search'))).toHaveLength(1);
});
