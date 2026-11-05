import React from 'react';
import { afterEach, expect, test, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { Api } from '../../../apps/client/src/api';
import { MaterialRemoval } from '../../../apps/client/src/MaterialRemoval';
import { removalReceipt } from '../../../apps/client/src/removal-contracts';
import { job } from '../../../apps/client/src/test-utils';

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });
const source = {source_id:'a', version_sha256:'a'.repeat(64), char_count:3};
const props = {sources:[source], sourcesReady:true, hasMore:false, onStart:vi.fn(), onChanged:vi.fn()};
const receipt = {source_id:'a', version_sha256:source.version_sha256, removed:true, retention:'audit_retained', index_state:'empty', index:null};

test('in-flight unknown survives topic remount, but disposed account does not leak state', async () => {
  let resolve!: (response: Response) => void;
  const pending = new Promise<Response>(r => { resolve = r; });
  const fetcher = vi.fn(() => pending);
  vi.stubGlobal('fetch', fetcher);
  const api = new Api('first', () => {});
  const first = render(<MaterialRemoval api={api} topicId="topic-a" {...props} />);
  fireEvent.click(screen.getByRole('button', {name:'移除来源 a'}));
  fireEvent.click(screen.getByRole('button', {name:'确认移除此来源'}));
  first.unmount();
  const other = render(<MaterialRemoval api={api} topicId="topic-b" {...props} />);
  await act(async () => { resolve(new Response(JSON.stringify(receipt), {status:200})); await Promise.resolve(); });
  expect(screen.queryByText(/来源移除核对/)).toBeNull();
  other.unmount();
  const back = render(<MaterialRemoval api={api} topicId="topic-a" {...props} />);
  expect((screen.getByRole('button', {name:'移除来源 a'}) as HTMLButtonElement).disabled).toBe(true);
  expect(fetcher).toHaveBeenCalledTimes(1);
  back.unmount(); api.dispose();
  const api2 = new Api('second', () => {});
  render(<MaterialRemoval api={api2} topicId="topic-a" {...props} />);
  expect(screen.queryByText(/来源移除核对/)).toBeNull();
  expect((screen.getByRole('button', {name:'移除来源 a'}) as HTMLButtonElement).disabled).toBe(false);
});

test('empty receipt accepts original terminal index but rejects substituted task', () => {
  const old = {...job, inputs: job.inputs.map(input => ({...input, source_id:'b'})), state:'cancelled', result_generation_id:null, result_index_revision:null, result_current:false};
  const first = {...receipt, index_state:'cancelled', index:old};
  const parsed = removalReceipt(first, 'topic-a', source);
  expect(removalReceipt({...receipt, index:old}, 'topic-a', source, parsed).index?.task_id).toBe(old.task_id);
  expect(() => removalReceipt({...receipt, index:{...old, task_id:'00000000-0000-4000-8000-000000000001'}}, 'topic-a', source, parsed)).toThrow();
});

test('conversation delete unknown and 404 require GET, clear only original recovery and warn of fees', async () => {
  const { ChatPanel } = await import('../../../apps/client/src/ChatPanel');
  const { chatFetch, conversation, conversationPath } = await import('../../../apps/client/src/chat-test-utils');
  const { response } = await import('../../../apps/client/src/test-utils');
  let attempted = false;
  const fetcher = chatFetch(path => {
    if (path === `${conversationPath}/delete`) { attempted = true; return response({deleted:false}); }
    if (attempted && path === `${conversationPath}/history`) return response({error:{code:'not_found'}}, 404);
  });
  const forget = vi.fn();
  render(<ChatPanel api={new Api('synthetic', () => {})} topicId="topic-a" recovery={{}} remember={() => {}} forgetConversation={forget} />);
  fireEvent.click(await screen.findByRole('button', {name: conversation.title}));
  fireEvent.click(screen.getByRole('button', {name:'移除此会话'}));
  expect(screen.getByRole('group', {name:'确认移除会话'}).textContent).toContain('仍可能收费');
  fireEvent.click(screen.getByRole('button', {name:'确认移除此会话'}));
  await screen.findByText(/未收到移除成功确认/);
  fireEvent.click(screen.getByRole('button', {name:'按原会话 ID 核对移除状态'}));
  expect((await screen.findByText(/原会话当前不可访问/)).textContent).toContain('不表示');
  expect(forget).toHaveBeenCalledExactlyOnceWith(conversation.conversation_id);
  const deletes = fetcher.mock.calls.filter(([path]) => path === `${conversationPath}/delete`);
  expect(deletes).toHaveLength(1);
  const last = fetcher.mock.calls.filter(([path]) => path === `${conversationPath}/history`).at(-1)!;
  expect(last[1].method).toBe('GET');
});
