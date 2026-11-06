import { act, fireEvent, render, screen } from '@testing-library/react';
import { expect, test } from 'vitest';
import { Api } from '../../apps/client/src/api';
import { Workspace } from '../../apps/client/src/Workspace';
import { SearchPanel } from '../../apps/client/src/SearchPanel';
import { deferred, installFetch, job, response, topicA } from '../../apps/client/src/test-utils';
import wire from './reviewer-wire.json';

const setEntity = (value: string) => fireEvent.change(screen.getByLabelText('实体名称'), { target: { value } });
const setDirection = (value: string) => fireEvent.change(screen.getByLabelText('关系方向'), { target: { value } });
const submit = () => fireEvent.click(screen.getByRole('button', { name: '查询实体关系' }));
const graph = () => screen.queryByRole('region', { name: '实体原文声明的关系' });

test('old query and old topic cannot replace the latest wire receipt, even after ABA', async () => {
  const oldQuery = deferred<unknown>(), oldTopic = deferred<Response>();
  const reading = deferred<void>();
  let calls = 0;
  installFetch((path, init) => {
    expect(path).toMatch(/\/relations\/explore$/);
    const { entity, direction } = JSON.parse(String(init.body));
    expect(entity).toBe('根');
    calls++;
    if (calls === 1) return Object.assign(response({}), { json: () => { reading.resolve(); return oldQuery.promise; } });
    if (calls === 3) return oldTopic.promise;
    expect(direction).toBe('incoming');
    return response({ ...wire.incoming, topic_id: path.includes('/topic-b/') ? 'topic-b' : 'topic-a' });
  });
  const api = new Api('synthetic', () => {});
  const view = render(<SearchPanel api={api} topicId="topic-a" />);
  setEntity('根'); submit(); await reading.promise;
  setEntity('另'); setEntity('根'); setDirection('incoming'); submit();
  await screen.findByText('源 → 至 → 前 → 至 → 根');
  await act(async () => oldQuery.resolve(wire.outgoing));
  expect(screen.getByText('源 → 至 → 前 → 至 → 根')).toBeTruthy();
  submit();
  view.rerender(<SearchPanel api={api} topicId="topic-b" />);
  expect(graph()).toBeNull();
  setEntity('根'); setDirection('incoming'); submit();
  await screen.findByText('源 → 至 → 前 → 至 → 根');
  await act(async () => oldTopic.resolve(response({error: {code: 'topic_purged'}}, 410)));
  expect(screen.queryByRole('alert')).toBeNull();
  expect(graph()).toBeTruthy();
});

test('known newly published current generation clears the visible old graph', async () => {
  const jobs = deferred<Response>();
  const next = { ...job, state: 'succeeded', result_current: true,
    result_generation_id: 'a10c0ca1-abcd-1234-abcd-123456789abc',
    result_index_revision: wire.outgoing.snapshot.index_revision + 1 };
  installFetch(path => path.endsWith('/jobs') ? jobs.promise :
    path.endsWith('/explore') ? response(wire.outgoing) : undefined);
  render(<Workspace api={new Api('synthetic', () => {})} topic={topicA}
    recoveryKey="" rememberKey={() => {}} onFactsChanged={() => {}} />);
  setEntity('根'); submit(); await screen.findByText('根 → 至 → 桥 → 至 → 终');
  await act(async () => jobs.resolve(response({jobs: [next], has_more: false})));
  await screen.findByText('结果仍是当前有效索引');
  expect(graph()).toBeNull();
});

test('prohibited format character at entity boundary cannot submit a different entity', async () => {
  const sent: unknown[] = [];
  installFetch((_path, init) => { sent.push(JSON.parse(String(init.body))); return response(wire.outgoing); });
  render(<SearchPanel api={new Api('synthetic', () => {})} topicId="topic-a" />);
  setEntity('\uFEFF根');
  await act(async () => submit());
  expect(sent).toEqual([]);
});
