import { useState } from 'react';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, test, vi } from 'vitest';
import { Api } from './api';
import { ChatResult } from './ChatResult';
import { ChatPanel } from './ChatPanel';
import { answer, ask, chatFetch, config, conversation, conversationPath, inProgress, openChat, responsePath, workspace } from './chat-test-utils';
import { deferred, installFetch, job, response } from './test-utils';

const sendButton = () => screen.getByRole('button', { name: '发送问题' }) as HTMLButtonElement;
const sendBlocked = () => sendButton().disabled || sendButton().getAttribute('aria-disabled') === 'true';
const sendAvailable = () => !sendBlocked();
function pageVisibility(hidden: boolean) {
  act(() => {
    Object.defineProperty(document, 'hidden', { configurable: true, value: hidden });
    document.dispatchEvent(new Event('visibilitychange'));
  });
}
function deferredResponse() {
  let resolve!: (value: Response) => void; let reject!: (reason: unknown) => void;
  const promise = new Promise<Response>((done, fail) => { resolve = done; reject = fail; });
  return { promise, resolve, reject };
}
function completedSupplementRun(question: string) {
  const sourceId = `web-${'a'.repeat(64)}`;
  return {
    run_id: '52345678-1234-4234-8234-123456789012',
    response_id: answer.response_id,
    policy_revision: 1,
    decision: 'queued',
    reason: null,
    created_at: '2026-11-23T00:00:00Z',
    collection: {
      task_id: '62345678-1234-4234-8234-123456789012',
      state: 'succeeded', phase: 'complete', request_count: 1, error_code: null,
      source_ids: [sourceId],
      index: {
        ...job,
        task_id: '72345678-1234-4234-8234-123456789012',
        state: 'succeeded', result_generation_id: '82345678-1234-4234-8234-123456789012',
        result_index_revision: 2, result_current: true,
        inputs: [{ ...job.inputs[0], source_id: sourceId }],
      },
      supplement: { question, gap_kind: 'missing_evidence', request_limit: 3, run_seconds: 120 },
    },
  };
}

test('initial topic overview is an editable draft and creates no response until the user sends it', async () => {
  const overview = '请概览当前主题已索引的资料，列出1–3条有来源支持的要点，每条附引用；再简要列出资料尚未说明的问题。只依据当前资料，不要推断。';
  const applied = vi.fn();
  const fetcher = chatFetch();
  render(<ChatPanel api={new Api('synthetic', vi.fn())} topicId="topic-a" recovery={{}} remember={() => {}}
    initialQuestion={overview} onInitialQuestionApplied={applied} />);
  fireEvent.click(await screen.findByRole('button', { name: conversation.title }));
  await screen.findByText('还没有历史消息。');
  await waitFor(() => expect(applied).toHaveBeenCalledTimes(1));
  const input = screen.getByLabelText('你的问题') as HTMLTextAreaElement;
  expect(input.value).toBe(overview);
  expect(document.activeElement).toBe(input);
  expect(fetcher.mock.calls.filter(([path, init]) => String(path).endsWith('/responses') && init.method === 'POST')).toHaveLength(0);
});

test('ChatPanel exposes the conversation directory as a named group', async () => {
  chatFetch();
  render(<ChatPanel api={new Api('synthetic', vi.fn())} topicId="topic-a" recovery={{}} remember={() => {}} />);

  const directory = await screen.findByRole('group', { name: '会话列表' });
  expect(within(directory).getByRole('button', { name: conversation.title })).toBeTruthy();
});

test('ChatPanel shows an empty directory only after a successful read and recovery', async () => {
  const firstRead = deferredResponse(); const failedRefresh = deferredResponse(); let directoryReads = 0;
  const fetcher = chatFetch((path, init) => {
    if (path !== '/v1/topics/topic-a/conversations' || init.method !== 'GET') return;
    directoryReads++;
    if (directoryReads === 1) return firstRead.promise;
    if (directoryReads === 2) return failedRefresh.promise;
    return response({ conversations: [], next_after: null });
  });
  render(<ChatPanel api={new Api('synthetic', vi.fn())} topicId="topic-a" recovery={{}} remember={() => {}} />);

  const loading = screen.getByText('正在读取会话目录…');
  expect(loading.getAttribute('role')).toBe('status');
  expect(screen.queryByText(/当前主题还没有会话/)).toBeNull();
  await act(async () => firstRead.resolve(response({ conversations: [], next_after: null })));
  expect(await screen.findByText('当前主题还没有会话。创建会话开始多轮提问。')).toBeTruthy();

  fireEvent.click(screen.getByRole('button', { name: '刷新会话' }));
  expect(screen.getByText('正在读取会话目录…').getAttribute('role')).toBe('status');
  expect(screen.queryByText(/当前主题还没有会话/)).toBeNull();
  await act(async () => failedRefresh.resolve(response({ detail: 'Unavailable' }, 503)));
  await screen.findByText(/会话目录尚未完成核对/);
  expect(screen.queryByText(/当前主题还没有会话/)).toBeNull();

  fireEvent.click(screen.getByRole('button', { name: '刷新会话' }));
  expect(screen.getByText('正在读取会话目录…').getAttribute('role')).toBe('status');
  await screen.findByText('当前主题还没有会话。创建会话开始多轮提问。');
  expect(directoryReads).toBe(3);
  expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(0);
});

test('ChatPanel hides the verified empty prompt while a conversation create receipt is unknown', async () => {
  const empty = { conversations: [], next_after: null };
  const fetcher = chatFetch((path, init) => {
    if (path === '/v1/topics/topic-a/conversations' && init.method === 'GET') return response(empty);
    if (path === '/v1/topics/topic-a/conversations' && init.method === 'POST') return Promise.reject(new TypeError('synthetic lost create receipt'));
  });
  render(<ChatPanel api={new Api('synthetic', vi.fn())} topicId="topic-a" recovery={{}} remember={() => {}} />);
  await screen.findByText('当前主题还没有会话。创建会话开始多轮提问。');

  fireEvent.change(screen.getByLabelText('新会话标题'), { target: { value: '新会话' } });
  fireEvent.click(screen.getByRole('button', { name: '创建会话' }));
  await screen.findByText(/待核对的会话 ID/);
  await screen.findByText(/请刷新会话目录核对原 ID/);
  expect(screen.queryByText(/当前主题还没有会话/)).toBeNull();
  expect((screen.getByRole('button', { name: '创建会话' }) as HTMLButtonElement).disabled).toBe(true);
  expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(1);
});

test('ChatPanel announces a directory refresh with a selected conversation', async () => {
  const refresh = deferredResponse(); let directoryReads = 0;
  const fetcher = chatFetch((path, init) => {
    if (path !== '/v1/topics/topic-a/conversations' || init.method !== 'GET') return;
    directoryReads++;
    if (directoryReads === 1) return response({ conversations: [conversation], next_after: null });
    return refresh.promise;
  });
  render(<ChatPanel api={new Api('synthetic', vi.fn())} topicId="topic-a" recovery={{}} remember={() => {}} />);
  fireEvent.click(await screen.findByRole('button', { name: conversation.title }));
  await screen.findByText('还没有历史消息。');

  fireEvent.click(screen.getByRole('button', { name: '刷新会话' }));
  expect(screen.getByText('正在读取会话目录…').getAttribute('role')).toBe('status');
  await act(async () => refresh.resolve(response({ conversations: [conversation], next_after: null })));
  expect(screen.queryByText('正在读取会话目录…')).toBeNull();
  expect(directoryReads).toBe(2);
  expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(0);
});

test('ChatPanel hides the chooser after a next-page directory read fails', async () => {
  const page = [conversation, ...Array.from({ length: 49 }, (_, index) => ({
    ...conversation,
    conversation_id: `${(0x12345679 + index).toString(16).padStart(8, '0')}-1234-4234-8234-123456789012`,
    title: `测试会话${index + 2}`,
  }))];
  const cursor = page[page.length - 1].conversation_id; let directoryReads = 0;
  const fetcher = chatFetch((path, init) => {
    if (!path.startsWith('/v1/topics/topic-a/conversations') || init.method !== 'GET') return;
    directoryReads++;
    if (directoryReads === 1) return response({ conversations: page, next_after: cursor });
    return response({ detail: 'Unavailable' }, 503);
  });
  render(<ChatPanel api={new Api('synthetic', vi.fn())} topicId="topic-a" recovery={{}} remember={() => {}} />);
  await screen.findByRole('button', { name: conversation.title });
  expect(screen.getByText(/选择已有会话或创建会话开始。/)).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: '加载更多会话' }));
  expect(screen.getByText('正在读取会话目录…').getAttribute('role')).toBe('status');
  await screen.findByText(/会话目录尚未完成核对/);
  expect(screen.queryByText(/选择已有会话或创建会话开始。/)).toBeNull();
  expect(directoryReads).toBe(2);
  expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(0);
});

test('explicitly sending the overview uses the normal response path and reads its saved history', async () => {
  const overview = '请概览当前主题已索引的资料，列出1–3条有来源支持的要点，每条附引用；再简要列出资料尚未说明的问题。只依据当前资料，不要推断。';
  const overviewResponse = { ...answer, question: overview, result: { ...answer.result!, answer: '【模拟概览】当前主题包含一条有来源支持的合成要点。', citations: [{ ...answer.result!.citations[0], quote: '合成原文' }] } };
  let saved = false;
  const fetcher = chatFetch((path, init) => {
    if (path === `${conversationPath}/responses` && init.method === 'POST') { saved = true; return response({ response: overviewResponse }); }
    if (path === `${conversationPath}/history`) return response({ conversation, messages: saved ? [
      { seq: 1, role: 'user', text: overview, response_id: answer.response_id },
      { seq: 2, role: 'assistant', text: overviewResponse.result.answer, response_id: answer.response_id },
    ] : [], next_after: null });
  });
  const first = render(<ChatPanel api={new Api('synthetic', vi.fn())} topicId="topic-a" recovery={{}} remember={() => {}}
    initialQuestion={overview} onInitialQuestionApplied={() => {}} />);
  fireEvent.click(await screen.findByRole('button', { name: conversation.title }));
  const input = await screen.findByLabelText('你的问题') as HTMLTextAreaElement;
  await waitFor(() => expect(input.value).toBe(overview));
  fireEvent.click(sendButton());
  expect(await screen.findAllByText('【模拟概览】当前主题包含一条有来源支持的合成要点。')).not.toHaveLength(0);
  expect(fetcher.mock.calls.filter(([path, init]) => path === `${conversationPath}/responses` && init.method === 'POST')).toHaveLength(1);
  expect(JSON.parse(String(fetcher.mock.calls.find(([path, init]) => path === `${conversationPath}/responses` && init.method === 'POST')![1].body)).question).toBe(overview);
  expect(screen.getByText('引用 1 · 合成资料')).toBeTruthy();
  first.unmount();
  render(<ChatPanel api={new Api('synthetic', vi.fn())} topicId="topic-a" recovery={{}} remember={() => {}} />);
  fireEvent.click(await screen.findByRole('button', { name: conversation.title }));
  await screen.findByText(/助手 · #2/);
  fireEvent.click(screen.getByText('会话历史（审计记录，引用未作当前核验）'));
  expect(await screen.findAllByText(overview)).toHaveLength(1);
  expect(await screen.findAllByText('【模拟概览】当前主题包含一条有来源支持的合成要点。')).toHaveLength(1);
  expect(fetcher.mock.calls.filter(([path, init]) => path === `${conversationPath}/responses` && init.method === 'POST')).toHaveLength(1);
});

test('overview waits for an empty conversation and unsent drafts survive conversation switches', async () => {
  const overview = '请概览当前主题已索引的资料，列出1–3条有来源支持的要点，每条附引用；再简要列出资料尚未说明的问题。只依据当前资料，不要推断。';
  const existingDraft = '已有的未发送草稿';
  const editedOverview = '已编辑的概览草稿';
  const second = { ...conversation, conversation_id: '32345678-1234-4234-8234-123456789012', title: '新会话' };
  const applied = vi.fn();
  const api = new Api('synthetic', vi.fn());
  let createdConversation = second;
  const fetcher = chatFetch((path, init) => {
    if (path.endsWith('/conversations') && init.method === 'POST') {
      const body = JSON.parse(String(init.body)) as { conversation_id: string; title: string };
      createdConversation = { ...second, conversation_id: body.conversation_id, title: body.title };
      return response({ conversation: createdConversation });
    }
    if (path.endsWith('/conversations')) return response({ conversations: [conversation], next_after: null });
    if (path.endsWith('/history')) {
      const selected = path.includes(createdConversation.conversation_id) ? createdConversation : conversation;
      return response({ conversation: selected, messages: [], next_after: null });
    }
  });
  function Harness() {
    const [pendingOverview, setPendingOverview] = useState(overview);
    const [drafts, setDrafts] = useState<Record<string, string>>({ [conversation.conversation_id]: existingDraft });
    return <ChatPanel api={api} topicId="topic-a" recovery={{}} remember={() => {}}
      drafts={drafts} onDraftChange={(id, value) => setDrafts(previous => ({ ...previous, [id]: value }))}
      initialQuestion={pendingOverview} onInitialQuestionApplied={() => { applied(); setPendingOverview(''); }} />;
  }
  render(<Harness />);
  fireEvent.click(await screen.findByRole('button', { name: conversation.title }));
  const input = await screen.findByLabelText('你的问题') as HTMLTextAreaElement;
  await waitFor(() => expect(input.value).toBe(existingDraft));
  await screen.findByText(/当前会话已有未发送草稿/);
  expect(applied).not.toHaveBeenCalled();

  fireEvent.change(screen.getByLabelText('新会话标题'), { target: { value: second.title } });
  fireEvent.click(screen.getByRole('button', { name: '创建会话' }));
  await waitFor(() => expect((screen.getByLabelText('你的问题') as HTMLTextAreaElement).value).toBe(overview));
  await waitFor(() => expect(applied).toHaveBeenCalledTimes(1));
  fireEvent.change(screen.getByLabelText('你的问题'), { target: { value: editedOverview } });
  fireEvent.click(screen.getByRole('button', { name: conversation.title }));
  await waitFor(() => expect((screen.getByLabelText('你的问题') as HTMLTextAreaElement).value).toBe(existingDraft));
  fireEvent.click(screen.getByRole('button', { name: second.title }));
  await waitFor(() => expect((screen.getByLabelText('你的问题') as HTMLTextAreaElement).value).toBe(editedOverview));
  expect(fetcher.mock.calls.filter(([path, init]) => String(path).endsWith('/responses') && init.method === 'POST')).toHaveLength(0);
});

test('supplement restore draft collision keeps and replaces a current-response draft without posting', async () => {
  const secondConversation = { ...conversation, conversation_id: '32345678-1234-4234-8234-123456789012', title: '另一个会话' };
  const secondDraft = '乙会话原有草稿';
  let submitted = false;
  const fetcher = chatFetch((path, init) => {
    if (path === '/v1/topics/topic-a/conversations') return response({ conversations: [conversation, secondConversation], next_after: null });
    if (path === `${conversationPath}/responses` && init.method === 'POST') {
      submitted = true;
      return response({ response: answer });
    }
    if (path.includes('/history')) {
      const isSecond = path.includes(secondConversation.conversation_id);
      return response({ conversation: isSecond ? secondConversation : conversation, messages: isSecond || !submitted ? [] : [
        { seq: 1, role: 'user', text: answer.question, response_id: answer.response_id },
        { seq: 2, role: 'assistant', text: answer.result!.answer, response_id: answer.response_id },
      ], next_after: null });
    }
    if (path === responsePath) return response({ response: answer });
    if (path.endsWith('/research')) return response({ run: completedSupplementRun('中文问题') });
  });
  const api = new Api('synthetic', vi.fn());
  function Harness() {
    const [drafts, setDrafts] = useState<Record<string, string>>({ [secondConversation.conversation_id]: secondDraft });
    return <ChatPanel api={api} topicId="topic-a" recovery={{}} remember={() => {}} drafts={drafts}
      onDraftChange={(id, value) => setDrafts(previous => ({ ...previous, [id]: value }))} />;
  }
  render(<Harness />);
  fireEvent.click(await screen.findByRole('button', { name: conversation.title }));
  await screen.findByText('还没有历史消息。');
  const initialInput = screen.getByLabelText('你的问题') as HTMLTextAreaElement;
  fireEvent.change(initialInput, { target: { value: '中文问题' } });
  fireEvent.click(sendButton());
  await screen.findByRole('region', { name: '回答与证据' });
  const input = screen.getByLabelText('你的问题') as HTMLTextAreaElement;
  const restore = await screen.findByRole('button', { name: '带入补采问题（不发送）' });
  const postCount = () => fetcher.mock.calls.filter(([, init]) => init.method === 'POST').length;

  fireEvent.change(input, { target: { value: '当前会话保留的草稿' } });
  fireEvent.click(restore);
  const choice = screen.getByRole('group', { name: '补采问题草稿冲突' });
  expect(choice).toBeTruthy();
  expect(document.activeElement).toBe(within(choice).getByRole('button', { name: '保留草稿' }));
  expect(input.value).toBe('当前会话保留的草稿');
  expect(postCount()).toBe(1);
  fireEvent.click(screen.getByRole('button', { name: '保留草稿' }));
  expect(screen.queryByRole('group', { name: '补采问题草稿冲突' })).toBe(null);
  expect(input.value).toBe('当前会话保留的草稿');
  expect(postCount()).toBe(1);

  fireEvent.click(screen.getByRole('button', { name: secondConversation.title }));
  const secondAfterKeep = await screen.findByLabelText('你的问题') as HTMLTextAreaElement;
  await waitFor(() => expect(secondAfterKeep.value).toBe(secondDraft));
  fireEvent.click(screen.getByRole('button', { name: conversation.title }));
  await screen.findByText('中文问题');
  const returnedAfterKeep = screen.getByLabelText('你的问题') as HTMLTextAreaElement;
  await waitFor(() => expect(returnedAfterKeep.value).toBe('当前会话保留的草稿'));
  fireEvent.click(screen.getByText('会话历史（审计记录，引用未作当前核验）'));
  fireEvent.click((await screen.findAllByRole('button', { name: `核验响应 ${answer.response_id}` }))[1]);
  await screen.findByRole('region', { name: '回答与证据' });
  const restoreAfterKeep = await screen.findByRole('button', { name: '带入补采问题（不发送）' });
  const inputAfterKeep = screen.getByLabelText('你的问题') as HTMLTextAreaElement;
  expect(inputAfterKeep.value).toBe('当前会话保留的草稿');

  fireEvent.change(inputAfterKeep, { target: { value: '当前会话将被明确替换的草稿' } });
  fireEvent.click(restoreAfterKeep);
  fireEvent.click(screen.getByRole('button', { name: '替换草稿' }));
  expect(inputAfterKeep.value).toBe('中文问题');
  expect(document.activeElement).toBe(inputAfterKeep);
  expect(screen.queryByRole('group', { name: '补采问题草稿冲突' })).toBe(null);
  expect(postCount()).toBe(1);

  fireEvent.click(screen.getByRole('button', { name: secondConversation.title }));
  const secondInput = await screen.findByLabelText('你的问题') as HTMLTextAreaElement;
  await waitFor(() => expect(secondInput.value).toBe(secondDraft));
  fireEvent.click(screen.getByRole('button', { name: conversation.title }));
  const returnedInput = await screen.findByLabelText('你的问题') as HTMLTextAreaElement;
  await waitFor(() => expect(returnedInput.value).toBe('中文问题'));
  expect(postCount()).toBe(1);
});

test('supplement restore draft collision in history keeps the draft across conversation switches', async () => {
  const secondConversation = { ...conversation, conversation_id: '32345678-1234-4234-8234-123456789012', title: '另一个会话' };
  const existingDraft = '甲会话原有草稿';
  const secondDraft = '乙会话原有草稿';
  const fetcher = chatFetch((path) => {
    if (path === '/v1/topics/topic-a/conversations') return response({ conversations: [conversation, secondConversation], next_after: null });
    if (path.endsWith('/history')) {
      const selectedConversation = path.includes(secondConversation.conversation_id) ? secondConversation : conversation;
      return response({ conversation: selectedConversation, messages: selectedConversation === conversation ? [
        { seq: 1, role: 'user', text: '中文问题', response_id: answer.response_id },
        { seq: 2, role: 'assistant', text: answer.result!.answer, response_id: answer.response_id },
      ] : [], next_after: null });
    }
    if (path === responsePath) return response({ error: { code: 'snapshot_changed' } }, 409);
    if (path.endsWith('/research')) return response({ run: completedSupplementRun('历史补采问题') });
  });
  const api = new Api('synthetic', vi.fn());
  function Harness() {
    const [drafts, setDrafts] = useState<Record<string, string>>({
      [conversation.conversation_id]: existingDraft,
      [secondConversation.conversation_id]: secondDraft,
    });
    return <ChatPanel api={api} topicId="topic-a" recovery={{}} remember={() => {}} drafts={drafts}
      onDraftChange={(id, value) => setDrafts(previous => ({ ...previous, [id]: value }))} />;
  }
  render(<Harness />);
  fireEvent.click(await screen.findByRole('button', { name: conversation.title }));
  await screen.findByText('中文问题');
  fireEvent.click(screen.getByText('会话历史（审计记录，引用未作当前核验）'));
  fireEvent.click((await screen.findAllByRole('button', { name: `核验响应 ${answer.response_id}` }))[1]);
  await screen.findByText(/原回答与引用已因资料、记忆或授权变化而失效/);
  fireEvent.click(await screen.findByRole('button', { name: '带入补采问题（不发送）' }));

  const input = screen.getByLabelText('你的问题') as HTMLTextAreaElement;
  expect(input.value).toBe(existingDraft);
  expect(screen.getByRole('group', { name: '补采问题草稿冲突' })).toBeTruthy();

  fireEvent.click(screen.getByRole('button', { name: secondConversation.title }));
  const secondInput = await screen.findByLabelText('你的问题') as HTMLTextAreaElement;
  await waitFor(() => expect(secondInput.value).toBe(secondDraft));
  expect(screen.queryByRole('group', { name: '补采问题草稿冲突' })).toBe(null);
  fireEvent.click(screen.getByRole('button', { name: conversation.title }));
  const returnedInput = await screen.findByLabelText('你的问题') as HTMLTextAreaElement;
  await waitFor(() => expect(returnedInput.value).toBe(existingDraft));
  expect(screen.queryByRole('group', { name: '补采问题草稿冲突' })).toBe(null);

  fireEvent.click(screen.getByText('会话历史（审计记录，引用未作当前核验）'));
  fireEvent.click((await screen.findAllByRole('button', { name: `核验响应 ${answer.response_id}` }))[1]);
  await screen.findByText(/原回答与引用已因资料、记忆或授权变化而失效/);
  fireEvent.click(await screen.findByRole('button', { name: '带入补采问题（不发送）' }));
  expect(screen.getByRole('group', { name: '补采问题草稿冲突' })).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: '替换草稿' }));
  expect(returnedInput.value).toBe('历史补采问题');

  fireEvent.click(screen.getByRole('button', { name: secondConversation.title }));
  const secondAfterReplace = await screen.findByLabelText('你的问题') as HTMLTextAreaElement;
  await waitFor(() => expect(secondAfterReplace.value).toBe(secondDraft));
  fireEvent.click(screen.getByRole('button', { name: conversation.title }));
  const returnedAfterReplace = await screen.findByLabelText('你的问题') as HTMLTextAreaElement;
  await waitFor(() => expect(returnedAfterReplace.value).toBe('历史补采问题'));
  expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(0);
});

test('supplement restore draft collision restores empty and identical drafts in one click without posting', async () => {
  let submitted = false;
  const fetcher = chatFetch((path, init) => {
    if (path === `${conversationPath}/responses` && init.method === 'POST') {
      submitted = true;
      return response({ response: answer });
    }
    if (path.endsWith('/history')) return response({ conversation, messages: submitted ? [
      { seq: 1, role: 'user', text: answer.question, response_id: answer.response_id },
      { seq: 2, role: 'assistant', text: answer.result!.answer, response_id: answer.response_id },
    ] : [], next_after: null });
    if (path === responsePath) return response({ response: answer });
    if (path.endsWith('/research')) return response({ run: completedSupplementRun('中文问题') });
  });
  await openChat(); ask();
  await screen.findByRole('region', { name: '回答与证据' });
  const input = screen.getByLabelText('你的问题') as HTMLTextAreaElement;
  const restore = await screen.findByRole('button', { name: '带入补采问题（不发送）' });
  const postCount = () => fetcher.mock.calls.filter(([, init]) => init.method === 'POST').length;

  expect(input.value).toBe('中文问题');
  fireEvent.click(restore);
  expect(screen.queryByRole('group', { name: '补采问题草稿冲突' })).toBe(null);
  expect(document.activeElement).toBe(input);
  expect(postCount()).toBe(1);

  fireEvent.change(input, { target: { value: '' } });
  fireEvent.click(restore);
  expect(input.value).toBe('中文问题');
  expect(screen.queryByRole('group', { name: '补采问题草稿冲突' })).toBe(null);
  expect(document.activeElement).toBe(input);
  expect(postCount()).toBe(1);
});

test('supplement restore draft collision expires on receipt refresh and another response lookup', async () => {
  const otherResponseId = '42345678-1234-4234-8234-123456789013';
  const otherResponsePath = `/v1/topics/topic-a/responses/${otherResponseId}`;
  let submitted = false;
  let historyLoads = 0;
  const fetcher = chatFetch((path, init) => {
    if (path === `${conversationPath}/responses` && init.method === 'POST') {
      submitted = true;
      return response({ response: answer });
    }
    if (path.endsWith('/history')) {
      historyLoads += 1;
      return response({ conversation, messages: submitted ? [
        { seq: 1, role: 'user', text: answer.question, response_id: answer.response_id },
        { seq: 2, role: 'assistant', text: answer.result!.answer, response_id: answer.response_id },
        { seq: 3, role: 'user', text: '另一条历史问题', response_id: otherResponseId },
        { seq: 4, role: 'assistant', text: '另一条历史回答', response_id: otherResponseId },
      ] : [], next_after: null });
    }
    if (path === responsePath) return response({ response: answer });
    if (path === otherResponsePath) return response({ error: { code: 'snapshot_changed' } }, 409);
    if (path.endsWith(`/responses/${answer.response_id}/research`)) return response({ run: completedSupplementRun('中文问题') });
    if (path.endsWith('/research')) return response({ run: null });
  });
  await openChat(); ask();
  await screen.findByRole('region', { name: '回答与证据' });
  const input = screen.getByLabelText('你的问题') as HTMLTextAreaElement;
  fireEvent.change(input, { target: { value: '当前保留的草稿' } });
  fireEvent.click(await screen.findByRole('button', { name: '带入补采问题（不发送）' }));
  expect(screen.getByRole('group', { name: '补采问题草稿冲突' })).toBeTruthy();

  fireEvent.click(screen.getByRole('button', { name: '刷新此响应补采' }));
  await screen.findByRole('button', { name: '带入补采问题（不发送）' });
  expect(screen.queryByRole('group', { name: '补采问题草稿冲突' })).toBe(null);
  expect(input.value).toBe('当前保留的草稿');
  expect(historyLoads).toBeGreaterThan(0);

  fireEvent.click(screen.getByRole('button', { name: '带入补采问题（不发送）' }));
  expect(screen.getByRole('group', { name: '补采问题草稿冲突' })).toBeTruthy();
  fireEvent.click(screen.getByText('会话历史（审计记录，引用未作当前核验）'));
  fireEvent.click((await screen.findAllByRole('button', { name: `核验响应 ${otherResponseId}` }))[1]);
  await screen.findByText(/原回答与引用已因资料、记忆或授权变化而失效/);
  expect(screen.queryByRole('group', { name: '补采问题草稿冲突' })).toBe(null);
  expect(input.value).toBe('当前保留的草稿');
  expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(1);
});

test('supplement restore draft collision is dismissed when refresh invalidates receipt', async () => {
  let researchReads = 0;
  let submitted = false;
  const fetcher = chatFetch((path, init) => {
    if (path === `${conversationPath}/responses` && init.method === 'POST') {
      submitted = true;
      return response({ response: answer });
    }
    if (path.endsWith('/history')) return response({ conversation, messages: submitted ? [
      { seq: 1, role: 'user', text: answer.question, response_id: answer.response_id },
      { seq: 2, role: 'assistant', text: answer.result!.answer, response_id: answer.response_id },
    ] : [], next_after: null });
    if (path === responsePath) return response({ response: answer });
    if (path === `${responsePath}/research`) {
      researchReads += 1;
      return researchReads === 1 ? response({ run: completedSupplementRun('中文问题') }) : response({ error: { code: 'snapshot_changed' } }, 409);
    }
  });
  await openChat(); ask();
  await screen.findByRole('region', { name: '回答与证据' });
  const input = screen.getByLabelText('你的问题') as HTMLTextAreaElement;
  fireEvent.change(input, { target: { value: '当前保留的草稿' } });
  fireEvent.click(await screen.findByRole('button', { name: '带入补采问题（不发送）' }));
  expect(screen.getByRole('group', { name: '补采问题草稿冲突' })).toBeTruthy();

  fireEvent.click(screen.getByRole('button', { name: '刷新此响应补采' }));
  await waitFor(() => expect((screen.getByRole('button', { name: '刷新此响应补采' }) as HTMLButtonElement).disabled).toBe(false));
  expect(researchReads).toBe(2);
  expect(screen.getByRole('region', { name: '此响应的自动补采' }).querySelector('[role="alert"]')).toBeTruthy();
  expect(screen.queryByRole('group', { name: '补采问题草稿冲突' })).toBe(null);
  expect(screen.queryByRole('button', { name: '带入补采问题（不发送）' })).toBe(null);
  expect(input.value).toBe('当前保留的草稿');
  expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(1);
});

test('Chinese chat persists one POST, displays current citations as text and clears on 409', async () => {
  const html = '<img src=x onerror=alert(1)> 合成答案';
  let stale = false;
  const fetcher = chatFetch((path, init) => {
    if (path === `${conversationPath}/responses` && init.method === 'POST') return response({ response: { ...answer, result: { ...answer.result!, answer: html } } });
    if (path === responsePath) return stale ? response({ error: { code: 'snapshot_changed' } }, 409) : response({ response: answer });
  });
  await openChat(); ask(); await screen.findByText(html);
  expect(document.querySelector('.chat-response img')).toBe(null);
  expect(screen.getByText('引用 1 · 合成资料')).toBeTruthy();
  expect(screen.getByText(/上下文已受限/)).toBeTruthy();
  const posts = fetcher.mock.calls.filter(([path, init]) => String(path).endsWith('/responses') && init.method === 'POST');
  expect(posts).toHaveLength(1); expect(JSON.parse(String(posts[0][1].body)).question).toBe('中文问题');
  stale = true; fireEvent.click(screen.getByRole('button', { name: '核验当前响应' }));
  await screen.findByText(/当前资料、记忆或授权已变化/);
  expect(screen.queryByText(html)).toBe(null); expect(screen.queryByText('引用 1 · 合成资料')).toBe(null);
});

test('chat result displays token counts and identifies simulated usage values', () => {
  render(<ChatResult response={answer} />);
  expect(screen.getByText(/本次运行回报的 usage：输入 12 \/ 输出 5 token。模拟试用中的数值为模拟值/)).toBeTruthy();
});

test('chat keeps keyboard controls focused while sending and announces the saved result', async () => {
  const user = userEvent.setup();
  const pending = deferred<Response>();
  const fetcher = chatFetch((path, init) => path === `${conversationPath}/responses` && init.method === 'POST' ? pending.promise : undefined);
  await openChat();
  const input = screen.getByLabelText('你的问题') as HTMLTextAreaElement;
  fireEvent.change(input, { target: { value: '中文问题' } });
  input.focus();
  await user.tab();
  const submit = screen.getByRole('button', { name: '发送问题' });
  expect(document.activeElement).toBe(submit);
  await user.keyboard('{Enter}');
  expect(submit.getAttribute('aria-disabled')).toBe('true');
  expect(input.disabled).toBe(false);
  expect(input.readOnly).toBe(true);
  expect(document.activeElement).toBe(submit);
  await user.keyboard(' ');
  expect(fetcher.mock.calls.filter(([path, init]) => String(path).endsWith('/responses') && init.method === 'POST')).toHaveLength(1);
  await act(async () => pending.resolve(response({ response: answer })));
  await screen.findByRole('region', { name: '回答与证据' });
  expect(submit.getAttribute('aria-disabled')).toBe('false');
  expect(document.activeElement).toBe(submit);
  expect(await screen.findByText('响应已持久保存；引用仅在此次查询时点有效。')).toBeTruthy();
  await user.tab();
  expect(document.activeElement).toBe(screen.getByLabelText('原响应恢复 key'));
});

test('completed automatic collection restores the saved question from history as an editable draft without another POST', async () => {
  const sourceId = `web-${'a'.repeat(64)}`;
  const researchRun = {
    run_id: '52345678-1234-4234-8234-123456789012',
    response_id: answer.response_id,
    policy_revision: 1,
    decision: 'queued',
    reason: null,
    created_at: '2026-11-23T00:00:00Z',
    collection: {
      task_id: '62345678-1234-4234-8234-123456789012',
      state: 'succeeded', phase: 'complete', request_count: 1, error_code: null,
      source_ids: [sourceId],
      index: {
        ...job,
        task_id: '72345678-1234-4234-8234-123456789012',
        state: 'succeeded', result_generation_id: '82345678-1234-4234-8234-123456789012',
        result_index_revision: 2, result_current: true,
        inputs: [{ ...job.inputs[0], source_id: sourceId }],
      },
      supplement: { question: '中文问题', gap_kind: 'missing_evidence', request_limit: 3, run_seconds: 120 },
    },
  };
  let submitted = false;
  const fetcher = chatFetch((path, init) => {
    if (path === `${conversationPath}/responses` && init.method === 'POST') {
      submitted = true;
      return response({ response: answer });
    }
    if (path.includes('/history')) return response({
      conversation,
      messages: submitted ? [
        { seq: 1, role: 'user', text: answer.question, response_id: answer.response_id },
        { seq: 2, role: 'assistant', text: answer.result!.answer, response_id: answer.response_id },
      ] : [],
      next_after: null,
    });
    if (path === responsePath) return response({ response: answer });
    if (path.endsWith('/research')) return response({ run: researchRun });
  });
  await openChat(); ask();
  await screen.findByRole('region', { name: '回答与证据' });
  fireEvent.click(screen.getByRole('button', { name: '模型与授权' }));
  await screen.findByRole('heading', { name: '模型、授权与费用' });
  fireEvent.click(screen.getByRole('button', { name: '会话与聊天' }));
  fireEvent.click(await screen.findByRole('button', { name: conversation.title }));
  fireEvent.click(screen.getByText('会话历史（审计记录，引用未作当前核验）'));
  const verifiers = await screen.findAllByRole('button', { name: `核验响应 ${answer.response_id}` });
  fireEvent.click(verifiers[1]);
  const restore = await screen.findByRole('button', { name: '带入补采问题（不发送）' });
  const input = screen.getByLabelText('你的问题') as HTMLTextAreaElement;
  fireEvent.click(restore);
  expect(input.value).toBe('中文问题');
  expect(document.activeElement).toBe(input);
  fireEvent.change(input, { target: { value: '修改后的中文问题' } });
  expect(input.value).toBe('修改后的中文问题');
  expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(1);
});

test('stale historical answer keeps its supplement receipt available without showing old evidence or sending a new question', async () => {
  const originalQuestion = '查阅资料要收费吗？';
  const sourceId = `web-${'c'.repeat(64)}`;
  const researchRun = {
    run_id: 'a2345678-1234-4234-8234-123456789012',
    response_id: answer.response_id,
    policy_revision: 1,
    decision: 'queued',
    reason: null,
    created_at: '2026-11-23T00:00:00Z',
    collection: {
      task_id: 'b2345678-1234-4234-8234-123456789012',
      state: 'succeeded', phase: 'complete', request_count: 1, error_code: null,
      source_ids: [sourceId],
      index: {
        ...job,
        task_id: 'c2345678-1234-4234-8234-123456789012',
        state: 'succeeded', result_generation_id: 'd2345678-1234-4234-8234-123456789012',
        result_index_revision: 2, result_current: true,
        inputs: [{ ...job.inputs[0], source_id: sourceId }],
      },
      supplement: { question: originalQuestion, gap_kind: 'missing_evidence', request_limit: 1, run_seconds: 30 },
    },
  };
  const fetcher = chatFetch((path) => {
    if (path.includes('/history')) return response({ conversation, messages: [
      { seq: 1, role: 'user', text: originalQuestion, response_id: answer.response_id },
      { seq: 2, role: 'assistant', text: answer.result!.answer, response_id: answer.response_id },
    ], next_after: null });
    if (path === responsePath) return response({ error: { code: 'snapshot_changed' } }, 409);
    if (path.endsWith('/research')) return response({ run: researchRun });
  });

  await workspace();
  fireEvent.click(screen.getByRole('button', { name: '会话与聊天' }));
  fireEvent.click(await screen.findByRole('button', { name: conversation.title }));
  await screen.findByText(originalQuestion);
  fireEvent.click(screen.getByText('会话历史（审计记录，引用未作当前核验）'));
  fireEvent.click((await screen.findAllByRole('button', { name: `核验响应 ${answer.response_id}` }))[1]);

  fireEvent.click(await screen.findByRole('button', { name: '带入补采问题（不发送）' }));
  const input = screen.getByLabelText('你的问题') as HTMLTextAreaElement;
  expect(input.value).toBe(originalQuestion);
  expect(document.activeElement).toBe(input);
  expect(screen.queryByRole('region', { name: '回答与证据' })).toBe(null);
  expect(screen.getByText(/原回答与引用已因资料、记忆或授权变化而失效/)).toBeTruthy();
  expect(sendBlocked()).toBe(true);

  fireEvent.click(screen.getByRole('button', { name: '刷新历史' }));
  await screen.findByText(originalQuestion);
  await waitFor(() => expect(sendAvailable()).toBe(true));
  expect(input.value).toBe(originalQuestion);
  expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(0);
});

test('a cancelled reconnect cannot unlock controls while a historical response lookup is still pending', async () => {
  const responseA = '52345678-1234-4234-8234-123456789013';
  const responseB = '62345678-1234-4234-8234-123456789014';
  const pendingA = deferred<Response>();
  let eventsAborted = false;
  const fetcher = chatFetch((path, init) => {
    if (path.includes('/history')) return response({ conversation, messages: [
      { seq: 1, role: 'assistant', text: '过期答案 A', response_id: responseA },
      { seq: 2, role: 'assistant', text: '过期答案 B', response_id: responseB },
    ], next_after: null });
    if (path === `${conversationPath}/responses` && init.method === 'POST') return response({ response: inProgress });
    if (path === `${responsePath}/snapshot`) return response({ response: inProgress, text: '', batch_seq: 0, cursor: `${answer.response_id}:1:0` });
    if (path.includes('/events?after=')) return new Promise((_resolve, reject) => {
      init.signal?.addEventListener('abort', () => { eventsAborted = true; reject(new DOMException('aborted', 'AbortError')); }, { once: true });
    });
    if (path === `/v1/topics/topic-a/responses/${responseA}`) return pendingA.promise;
    if (path === `/v1/topics/topic-a/responses/${responseB}`) return response({ error: { code: 'snapshot_changed' } }, 409);
    if (path.endsWith('/research')) return response({ run: null });
  });

  await workspace();
  fireEvent.click(screen.getByRole('button', { name: '会话与聊天' }));
  fireEvent.click(await screen.findByRole('button', { name: conversation.title }));
  fireEvent.click(screen.getByText('会话历史（审计记录，引用未作当前核验）'));
  await screen.findByRole('button', { name: `核验响应 ${responseA}` });

  ask();
  fireEvent.click(await screen.findByRole('button', { name: '重连 / 重取快照' }));
  await screen.findByText(/已连接持久事件/);
  await waitFor(() => expect(fetcher.mock.calls.some(([path]) => String(path).includes('/events?after='))).toBe(true));

  fireEvent.click(screen.getByRole('button', { name: `核验响应 ${responseA}` }));
  await waitFor(() => expect(fetcher.mock.calls.some(([path]) => path === `/v1/topics/topic-a/responses/${responseA}`)).toBe(true));
  await act(async () => { await new Promise(resolve => setTimeout(resolve, 0)); });
  expect(eventsAborted).toBe(true);
  expect((screen.getByRole('button', { name: `核验响应 ${responseB}` }) as HTMLButtonElement).disabled).toBe(true);

  await act(async () => pendingA.resolve(response({ error: { code: 'snapshot_changed' } }, 409)));
  await screen.findByText(/原回答与引用已因资料、记忆或授权变化而失效/);
});

test('legacy completed collection preserves its exact question and keeps the warning until the draft is valid', async () => {
  const originalQuestion = '中\u200b文问题';
  const legacyAnswer = { ...answer, question: originalQuestion };
  const sourceId = `web-${'b'.repeat(64)}`;
  const researchRun = {
    run_id: '92345678-1234-4234-8234-123456789012',
    response_id: legacyAnswer.response_id,
    policy_revision: 1,
    decision: 'queued',
    reason: null,
    created_at: '2026-11-23T00:00:00Z',
    collection: {
      task_id: '92345678-1234-4234-8234-123456789013',
      state: 'succeeded', phase: 'complete', request_count: 1, error_code: null,
      source_ids: [sourceId],
      index: {
        ...job,
        task_id: '92345678-1234-4234-8234-123456789014',
        state: 'succeeded', result_generation_id: '92345678-1234-4234-8234-123456789015',
        result_index_revision: 2, result_current: true,
        inputs: [{ ...job.inputs[0], source_id: sourceId }],
      },
      supplement: { question: originalQuestion, gap_kind: 'missing_evidence', request_limit: 3, run_seconds: 120 },
    },
  };
  let submitted = false;
  const fetcher = chatFetch((path, init) => {
    if (path === `${conversationPath}/responses` && init.method === 'POST') {
      submitted = true;
      return response({ response: legacyAnswer });
    }
    if (path.includes('/history')) return response({
      conversation,
      messages: submitted ? [
        { seq: 1, role: 'user', text: originalQuestion, response_id: legacyAnswer.response_id },
        { seq: 2, role: 'assistant', text: legacyAnswer.result!.answer, response_id: legacyAnswer.response_id },
      ] : [],
      next_after: null,
    });
    if (path.endsWith(`/responses/${legacyAnswer.response_id}/research`)) return response({ run: researchRun });
    if (path.endsWith(`/responses/${legacyAnswer.response_id}`)) return response({ response: legacyAnswer });
  });
  await openChat(); ask();
  await screen.findByRole('region', { name: '回答与证据' });
  fireEvent.click(screen.getByRole('button', { name: '模型与授权' }));
  await screen.findByRole('heading', { name: '模型、授权与费用' });
  fireEvent.click(screen.getByRole('button', { name: '会话与聊天' }));
  fireEvent.click(await screen.findByRole('button', { name: conversation.title }));
  fireEvent.click(screen.getByText('会话历史（审计记录，引用未作当前核验）'));
  fireEvent.click((await screen.findAllByRole('button', { name: `核验响应 ${legacyAnswer.response_id}` }))[1]);
  fireEvent.click(await screen.findByRole('button', { name: '带入补采问题（不发送）' }));
  const input = screen.getByLabelText('你的问题') as HTMLTextAreaElement;
  expect(input.value).toBe('中文问题');
  expect(screen.getByRole('group', { name: '补采问题草稿冲突' })).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: '替换草稿' }));
  expect(input.value).toBe(originalQuestion);
  expect(await screen.findByText(/已保留原文，请编辑后再手动发送/)).toBeTruthy();
  fireEvent.change(input, { target: { value: '' } });
  expect(screen.getByText(/已保留原文，请编辑后再手动发送/)).toBeTruthy();
  fireEvent.change(input, { target: { value: '修改后的中文问题' } });
  expect(screen.queryByText(/已保留原文，请编辑后再手动发送/)).toBe(null);
  expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(1);
});

test('unknown response keeps original key through 404 and tab changes, without reposting', async () => {
  let found = false;
  const fetcher = chatFetch((path, init) => {
    if (path === `${conversationPath}/responses` && init.method === 'POST') return Promise.reject(new TypeError('synthetic disconnect'));
    if (String(path).includes('/responses/by-key')) return found ? response({ response: answer }) : response({ error: { code: 'not_found' } }, 404);
  });
  await openChat(); ask(); await screen.findByText(/提交结果待核对/);
  const original = (screen.getByLabelText('原响应恢复 key') as HTMLInputElement).value;
  expect(original).toMatch(/^[a-f\d-]{36}$/);
  fireEvent.click(screen.getByRole('button', { name: '按原 key 查询响应' }));
  await screen.findByText(/查询未确认提交结果/);
  expect(sendBlocked()).toBe(true);
  fireEvent.click(screen.getByRole('button', { name: '模型与授权' }));
  await screen.findByRole('heading', { name: '模型、授权与费用' });
  fireEvent.click(screen.getByRole('button', { name: '会话与聊天' }));
  fireEvent.click(await screen.findByRole('button', { name: conversation.title }));
  await screen.findByText('还没有历史消息。');
  expect((screen.getByLabelText('原响应恢复 key') as HTMLInputElement).value).toBe(original);
  found = true; fireEvent.click(screen.getByRole('button', { name: '按原 key 查询响应' }));
  await screen.findByText(answer.result!.answer);
  expect(fetcher.mock.calls.filter(([path, init]) => String(path).endsWith('/responses') && init.method === 'POST')).toHaveLength(1);
  expect(fetcher.mock.calls.filter(([path]) => String(path).includes('/responses/by-key')).every(([path]) => String(path).endsWith(original))).toBe(true);
});

test('original key query runs alongside pending POST; cancellation ignores late answer', async () => {
  const pending = deferred<Response>();
  const fetcher = chatFetch((path, init) => {
    if (path === `${conversationPath}/responses` && init.method === 'POST') return pending.promise;
    if (String(path).includes('/responses/by-key')) return response({ response: inProgress });
    if (String(path).endsWith('/cancel')) return response({ response: { ...inProgress, state: 'cancelled' } });
  });
  await openChat(); ask(); await screen.findByText(/尚无已保存输出。模型完成全文/);
  fireEvent.click(screen.getByRole('button', { name: '按原 key 查询响应' }));
  fireEvent.click(await screen.findByRole('button', { name: '取消响应' }));
  await screen.findByText('响应已取消；取消不代表免收费。');
  await act(async () => pending.resolve(response({ response: answer })));
  expect(screen.queryByText(answer.result!.answer)).toBe(null);
  const post = fetcher.mock.calls.find(([path]) => path === `${conversationPath}/responses`)!;
  expect(post[1].signal?.aborted).toBe(true);
  expect(JSON.parse(String(fetcher.mock.calls.find(([path]) => String(path).endsWith('/cancel'))![1].body))).toEqual({});
});

test('topic change and logout abort pending chat and ignore private late replies', async () => {
  const pending = deferred<Response>();
  const fetcher = chatFetch((path, init) => path === `${conversationPath}/responses` && init.method === 'POST' ? pending.promise : undefined);
  await openChat(); ask();
  fireEvent.click(screen.getByRole('button', { name: /主题乙/ }));
  await screen.findByRole('heading', { level: 1, name: '主题乙' });
  await act(async () => pending.resolve(response({ response: answer })));
  expect(screen.queryByText(answer.result!.answer)).toBe(null);
  expect(fetcher.mock.calls.find(([path]) => path === `${conversationPath}/responses`)![1].signal?.aborted).toBe(true);
  fireEvent.click(screen.getByRole('button', { name: '退出登录' }));
  expect(screen.queryByText('中文问题')).toBe(null);
});

test('not configured models keep history usable and prevent sending with no mock answer', async () => {
  const fetcher = chatFetch(path => path === '/v1/chat/config' ? response({ ...config, configured: false, model_id: null, profile: null }) : undefined);
  await openChat(); fireEvent.change(screen.getByLabelText('你的问题'), { target: { value: '中文问题' } });
  expect(sendBlocked()).toBe(true);
  expect(fetcher.mock.calls.some(([, init]) => init.method === 'POST')).toBe(false);
  expect(screen.queryByText(answer.result!.answer)).toBe(null);
});

test('unregistered chat router 404 has a final disabled notice and can be refreshed after enablement', async () => {
  let disabled = true;
  const fetcher = chatFetch(path => disabled && (path === '/v1/chat/config' || path.endsWith('/conversations')) ? response({ detail: 'Not Found' }, 404) : undefined);
  await workspace(); fireEvent.click(screen.getByRole('button', { name: '会话与聊天' }));
  await screen.findByText(/聊天接口尚未启用（404）/);
  expect(screen.queryByText('正在核对模型配置，尚不能发送。')).toBe(null);
  fireEvent.change(screen.getByLabelText('新会话标题'), { target: { value: '未启用时不能创建' } });
  expect((screen.getByRole('button', { name: '创建会话' }) as HTMLButtonElement).disabled).toBe(true);
  disabled = false; fireEvent.click(screen.getByRole('button', { name: '刷新会话' }));
  await screen.findByRole('button', { name: conversation.title });
  expect(screen.queryByText(/聊天接口尚未启用（404）/)).toBe(null);
  expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(0);
});

test.each(['late success', 'late failure'] as const)('hiding ChatPanel pauses parent reads and requires explicit refresh after %s', async outcome => {
  const lateDirectory = deferredResponse(); const lateConfig = deferredResponse();
  let directoryCalls = 0; let configCalls = 0; let directorySignal!: AbortSignal; let configSignal!: AbortSignal;
  const fetcher = chatFetch((path, init) => {
    if (path === '/v1/topics/topic-a/conversations') {
      directoryCalls++;
      if (directoryCalls === 2) { directorySignal = init.signal!; return lateDirectory.promise; }
      return response({ conversations: [conversation], next_after: null });
    }
    if (path === '/v1/chat/config') {
      configCalls++;
      if (configCalls === 2) { configSignal = init.signal!; return lateConfig.promise; }
      return response(config);
    }
  });
  render(<ChatPanel api={new Api('synthetic', vi.fn())} topicId="topic-a" recovery={{}} remember={() => {}} />);
  await waitFor(() => { expect(directoryCalls).toBe(1); expect(configCalls).toBe(1); });
  fireEvent.click(await screen.findByRole('button', { name: conversation.title }));
  await screen.findByText('还没有历史消息。');
  fireEvent.change(screen.getByLabelText('你的问题'), { target: { value: '中文问题' } });
  expect(sendAvailable()).toBe(true);

  fireEvent.click(screen.getByRole('button', { name: '刷新会话' }));
  await waitFor(() => { expect(directoryCalls).toBe(2); expect(configCalls).toBe(2); });

  pageVisibility(true);
  expect(directorySignal.aborted).toBe(true); expect(configSignal.aborted).toBe(true);
  pageVisibility(false);
  await screen.findByText(/会话目录尚未完成核对/);
  expect(directoryCalls).toBe(2); expect(configCalls).toBe(2);

  await act(async () => {
    if (outcome === 'late success') {
      lateDirectory.resolve(response({ conversations: [conversation], next_after: null }));
      lateConfig.resolve(response(config));
    } else {
      lateDirectory.reject(new TypeError('synthetic late directory failure'));
      lateConfig.reject(new TypeError('synthetic late config failure'));
    }
  });
  expect(screen.getByRole('button', { name: conversation.title })).toBeTruthy();
  expect(screen.queryByRole('alert')).toBe(null);
  expect(screen.getByText(/会话目录尚未完成核对/)).toBeTruthy();
  expect(screen.getByText(/模型配置核对已暂停/)).toBeTruthy();
  expect(sendBlocked()).toBe(true);
  expect(directoryCalls).toBe(2); expect(configCalls).toBe(2);

  fireEvent.click(screen.getByRole('button', { name: '刷新会话' }));
  await screen.findByRole('button', { name: conversation.title });
  await waitFor(() => expect(configCalls).toBe(3));
  expect(screen.queryByText(/会话目录尚未完成核对/)).toBe(null);
  expect(screen.queryByText(/模型配置核对已暂停/)).toBe(null);
  expect(sendAvailable()).toBe(true);
  expect(fetcher.mock.calls.filter(([path, init]) => path === '/v1/topics/topic-a/conversations' && init.method === 'GET')).toHaveLength(3);
  expect(fetcher.mock.calls.filter(([path, init]) => path === '/v1/chat/config' && init.method === 'GET')).toHaveLength(3);
  expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(0);
  pageVisibility(false);
});

test('initially hidden ChatPanel starts no parent reads and foreground does not auto-refresh', async () => {
  let directoryCalls = 0; let configCalls = 0;
  const fetcher = chatFetch((path, init) => {
    if (path === '/v1/topics/topic-a/conversations' && init.method === 'GET') directoryCalls++;
    if (path === '/v1/chat/config' && init.method === 'GET') configCalls++;
  });
  pageVisibility(true);
  render(<ChatPanel api={new Api('synthetic', vi.fn())} topicId="topic-a" recovery={{}} remember={() => {}} />);
  expect(screen.getByRole('button', { name: '刷新会话' }).getAttribute('disabled')).not.toBe(null);
  expect(screen.getByText(/会话目录尚未完成核对/)).toBeTruthy();
  expect(directoryCalls).toBe(0); expect(configCalls).toBe(0);
  pageVisibility(false);
  expect(directoryCalls).toBe(0); expect(configCalls).toBe(0);

  fireEvent.click(screen.getByRole('button', { name: '刷新会话' }));
  await screen.findByRole('button', { name: conversation.title });
  await waitFor(() => { expect(directoryCalls).toBe(1); expect(configCalls).toBe(1); });
  expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(0);
  pageVisibility(false);
});

test('failed ChatPanel directory recheck keeps old choices locked until a new snapshot succeeds', async () => {
  let directoryCalls = 0;
  const fetcher = chatFetch((path, init) => {
    if (path !== '/v1/topics/topic-a/conversations' || init.method !== 'GET') return;
    directoryCalls++;
    if (directoryCalls === 2) return response({ detail: 'Unavailable' }, 503);
  });
  render(<ChatPanel api={new Api('synthetic', vi.fn())} topicId="topic-a" recovery={{}} remember={() => {}} />);
  const choice = await screen.findByRole('button', { name: conversation.title }) as HTMLButtonElement;
  expect(choice.disabled).toBe(false);
  pageVisibility(true); pageVisibility(false);
  expect(choice.disabled).toBe(true);

  fireEvent.click(screen.getByRole('button', { name: '刷新会话' }));
  await screen.findByRole('alert');
  expect(choice.disabled).toBe(true);
  expect(screen.getByText(/会话目录尚未完成核对/)).toBeTruthy();

  fireEvent.click(screen.getByRole('button', { name: '刷新会话' }));
  await waitFor(() => expect((screen.getByRole('button', { name: conversation.title }) as HTMLButtonElement).disabled).toBe(false));
  expect(screen.queryByText(/会话目录尚未完成核对/)).toBe(null);
  expect(directoryCalls).toBe(3);
  expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(0);
  pageVisibility(false);
});

test('hiding ChatPanel never aborts an uncertain conversation creation or discards its ID', async () => {
  const pending = deferredResponse(); let createSignal!: AbortSignal;
  const fetcher = chatFetch((path, init) => {
    if (path === '/v1/topics/topic-a/conversations' && init.method === 'POST') { createSignal = init.signal!; return pending.promise; }
  });
  render(<ChatPanel api={new Api('synthetic', vi.fn())} topicId="topic-a" recovery={{}} remember={() => {}} />);
  await screen.findByRole('button', { name: conversation.title });
  fireEvent.change(screen.getByLabelText('新会话标题'), { target: { value: '新的中文会话' } });
  fireEvent.click(screen.getByRole('button', { name: '创建会话' }));
  const receipt = await screen.findByText(/待核对的会话 ID/);
  const originalId = receipt.textContent!.match(/[0-9a-f-]{36}/i)?.[0];
  expect(originalId).toBeTruthy();

  pageVisibility(true);
  expect(createSignal.aborted).toBe(false);
  expect(receipt.textContent).toContain(originalId);
  await act(async () => pending.reject(new TypeError('synthetic lost receipt')));
  expect(screen.getByText(/待核对的会话 ID/).textContent).toContain(originalId);
  expect(screen.getByRole('alert').textContent).toMatch(/不自动再次创建/);
  pageVisibility(false);
  fireEvent.click(screen.getByRole('button', { name: '刷新会话' }));
  await waitFor(() => expect((screen.getByRole('button', { name: '刷新会话' }) as HTMLButtonElement).disabled).toBe(false));
  expect(screen.getByText(/待核对的会话 ID/).textContent).toContain(originalId);
  expect(fetcher.mock.calls.filter(([path, init]) => path === '/v1/topics/topic-a/conversations' && init.method === 'POST')).toHaveLength(1);
  pageVisibility(false);
});

test('malformed successful receipt remains unknown instead of crashing or exposing object fields', async () => {
  const fetcher = chatFetch((path, init) => path === `${conversationPath}/responses` && init.method === 'POST' ? response({ response: { ...answer, result: { ...answer.result, citations: [{ quote: { private_payload: 'SECRET_RECEIPT_SENTINEL' } }] } } }) : undefined);
  await openChat(); ask(); await screen.findByText(/提交结果待核对/);
  expect(sendBlocked()).toBe(true);
  expect(document.body.textContent).not.toContain('SECRET_RECEIPT_SENTINEL');
  expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(1);
});

test('uncertain conversation creation retains UUID and never repeats creation', async () => {
  const fetcher = chatFetch((path, init) => String(path).endsWith('/conversations') && init.method === 'POST' ? Promise.reject(new TypeError('lost receipt')) : undefined);
  await workspace(); fireEvent.click(screen.getByRole('button', { name: '会话与聊天' }));
  await screen.findByRole('button', { name: conversation.title });
  fireEvent.change(screen.getByLabelText('新会话标题'), { target: { value: '新的中文会话' } });
  fireEvent.click(screen.getByRole('button', { name: '创建会话' }));
  await screen.findByText(/待核对的会话 ID/);
  fireEvent.click(screen.getByRole('button', { name: '刷新会话' }));
  await waitFor(() => expect((screen.getByRole('button', { name: '刷新会话' }) as HTMLButtonElement).disabled).toBe(false));
  expect((screen.getByRole('button', { name: '创建会话' }) as HTMLButtonElement).disabled).toBe(true);
  expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(1);
});

test('reading an older historical answer cannot unlock a different unknown submission', async () => {
  let historyLoaded = false;
  const fetcher = chatFetch((path, init) => {
    if (path === `${conversationPath}/responses` && init.method === 'POST') return Promise.reject(new TypeError('lost receipt'));
    if (path.includes('/history') && historyLoaded) return response({ conversation, messages: [{ seq: 1, role: 'assistant', text: '历史审计记录', response_id: answer.response_id }], next_after: null });
    if (path === responsePath) return response({ response: answer });
  });
  await openChat(); ask(); await screen.findByText(/提交结果待核对/);
  historyLoaded = true; fireEvent.click(screen.getByRole('button', { name: '刷新历史' }));
  fireEvent.click(await screen.findByRole('button', { name: `核验响应 ${answer.response_id}`, hidden: true }));
  await screen.findByText(answer.result!.answer);
  expect(sendBlocked()).toBe(true);
  expect((screen.getByLabelText('原响应恢复 key') as HTMLInputElement).readOnly).toBe(true);
  expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(1);
});

// Hegel's independent UI-R1 probe: keep the continuous A-success -> B-unknown
// sequence and strict lock/POST assertions; extend it with recovery/view boundaries.
test('R1: previously linked success must not unlock a newer unknown operation via old history', async () => {
  let sent = 0;
  const recovered = { ...answer, response_id: '62345678-1234-4234-8234-123456789012', question: '第二个可能已经计费的问题', result: { ...answer.result!, answer: '原 B key 核验后的答案' } };
  const fetcher = chatFetch((path, init) => {
    if (path === `${conversationPath}/responses` && init.method === 'POST') {
      sent++;
      return sent === 1 ? response({ response: answer }) : Promise.reject(new TypeError('synthetic lost receipt'));
    }
    if (path.includes('/history') && sent > 0) return response({ conversation, messages: [{ seq: 1, role: 'assistant', text: '首个回答历史审计', response_id: answer.response_id }], next_after: null });
    if (path === responsePath) return response({ response: answer });
    if (path.includes('/responses/by-key')) return response({ response: recovered });
  });
  const posts = () => fetcher.mock.calls.filter(([path, init]) => String(path).endsWith('/responses') && init.method === 'POST');
  const sendButton = () => screen.getByRole('button', { name: '发送问题' }) as HTMLButtonElement;
  const keyInput = () => screen.getByLabelText('原响应恢复 key') as HTMLInputElement;
  await openChat(); ask(); await screen.findByRole('region', { name: '回答与证据' });
  await waitFor(() => expect(sendAvailable()).toBe(true));
  const firstKey = keyInput().value;
  fireEvent.change(screen.getByLabelText('你的问题'), { target: { value: recovered.question } }); fireEvent.click(sendButton());
  await screen.findByText(/提交结果待核对/);
  const pendingKey = keyInput().value;
  expect(pendingKey).not.toBe(firstKey); expect(sendBlocked()).toBe(true);
  fireEvent.click(await screen.findByRole('button', { name: `核验响应 ${answer.response_id}`, hidden: true }));
  await screen.findByRole('region', { name: '回答与证据' });
  const wronglyUnlocked = sendAvailable();
  // Exercise the consequential third click while aria-disabled; no provider is involved.
  await act(async () => { fireEvent.click(sendButton()); });
  expect(wronglyUnlocked, 'reading the old success must preserve the newer pending-operation lock').toBe(false);
  expect(posts()).toHaveLength(2);
  expect(new Set(posts().map(([, init]) => JSON.parse(String(init.body)).key)).size).toBe(2);
  expect(keyInput().value).toBe(pendingKey); expect(keyInput().readOnly).toBe(true);
  expect((screen.getByLabelText('你的问题') as HTMLTextAreaElement).readOnly).toBe(true);
  // Submitting the form via keyboard/programmatically must also retain the lock.
  fireEvent.submit(screen.getByLabelText('你的问题').closest('form')!);
  expect(posts()).toHaveLength(2);
  fireEvent.click(screen.getByRole('button', { name: '模型与授权' }));
  await screen.findByRole('heading', { name: '模型、授权与费用' });
  fireEvent.click(screen.getByRole('button', { name: '会话与聊天' }));
  fireEvent.click(await screen.findByRole('button', { name: conversation.title }));
  await screen.findByText('首个回答历史审计');
  expect(keyInput().value).toBe(pendingKey); expect(keyInput().readOnly).toBe(true);
  expect((screen.getByLabelText('你的问题') as HTMLTextAreaElement).readOnly).toBe(true);
  fireEvent.click(screen.getByRole('button', { name: `核验响应 ${answer.response_id}`, hidden: true }));
  await screen.findByRole('region', { name: '回答与证据' });
  expect(keyInput().value).toBe(pendingKey); expect(keyInput().readOnly).toBe(true);
  expect(sendBlocked()).toBe(true);
  fireEvent.click(sendButton()); fireEvent.submit(screen.getByLabelText('你的问题').closest('form')!);
  expect(posts()).toHaveLength(2);
  // Only the actual B-key lookup may resolve the B pending marker.
  fireEvent.click(screen.getByRole('button', { name: '按原 key 查询响应' }));
  await screen.findByText(recovered.result.answer);
  expect(keyInput().value).toBe(pendingKey); expect(keyInput().readOnly).toBe(false);
  expect((screen.getByLabelText('你的问题') as HTMLTextAreaElement).readOnly).toBe(false);
  fireEvent.change(screen.getByLabelText('你的问题'), { target: { value: '查明 B 后才允许的新问题' } });
  expect(sendButton().disabled).toBe(false); expect(posts()).toHaveLength(2);
});

test('switching recovery key after A success clears its association and 404 keeps the new key pending', async () => {
  let sent = false;
  const fetcher = chatFetch((path, init) => {
    if (path === `${conversationPath}/responses` && init.method === 'POST') { sent = true; return response({ response: answer }); }
    if (path.includes('/history') && sent) return response({ conversation, messages: [{ seq: 1, role: 'assistant', text: '恢复前旧 A 审计', response_id: answer.response_id }], next_after: null });
    if (path === responsePath) return response({ response: answer });
    if (path.includes('/responses/by-key')) return response({ error: { code: 'not_found' } }, 404);
  });
  await openChat(); ask(); await screen.findByRole('region', { name: '回答与证据' });
  await waitFor(() => expect(sendAvailable()).toBe(true));
  const nextKey = 'explicit-manual-recovery-B';
  fireEvent.change(screen.getByLabelText('原响应恢复 key'), { target: { value: nextKey } });
  fireEvent.click(screen.getByRole('button', { name: '按原 key 查询响应' }));
  await screen.findByText(/查询未确认提交结果/);
  fireEvent.click(screen.getByRole('button', { name: `核验响应 ${answer.response_id}`, hidden: true }));
  await screen.findByRole('region', { name: '回答与证据' });
  const key = screen.getByLabelText('原响应恢复 key') as HTMLInputElement;
  expect(key.value).toBe(nextKey); expect(key.readOnly).toBe(true);
  expect(sendBlocked()).toBe(true);
  fireEvent.click(screen.getByRole('button', { name: '发送问题' }));
  fireEvent.submit(screen.getByLabelText('你的问题').closest('form')!);
  expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(1);
  expect(fetcher.mock.calls.find(([path]) => String(path).includes('/responses/by-key'))![0]).toBe(`${conversationPath}/responses/by-key?key=${nextKey}`);
});

test('conversation and audit history pagination use server cursors; history never auto-validates', async () => {
  // The API issues a continuation cursor only after a full 50-row page.
  const firstPage = [...Array.from({ length: 49 }, (_, i) => ({ ...conversation, conversation_id: `100000${(i + 1).toString(16).padStart(2, '0')}-1234-4234-8234-123456789012`, title: `历史会话 ${i + 1}` })), conversation];
  const historyPage = Array.from({ length: 50 }, (_, i) => ({ seq: i + 1, role: 'user', text: `旧问题 ${i + 1}`, response_id: answer.response_id }));
  const fetcher = chatFetch(path => {
    if (path === '/v1/topics/topic-a/conversations') return response({ conversations: firstPage, next_after: conversation.conversation_id });
    if (path.includes('/conversations?after=')) return response({ conversations: [{ ...conversation, conversation_id: '52345678-1234-4234-8234-123456789012', title: '下一页中文会话' }], next_after: null });
    if (path === `${conversationPath}/history`) return response({ conversation, messages: historyPage, next_after: 50 });
    if (path === `${conversationPath}/history?after=50`) return response({ conversation, messages: [{ seq: 51, role: 'assistant', text: '仅作审计的旧答案', response_id: answer.response_id }], next_after: null });
  });
  await workspace(); fireEvent.click(screen.getByRole('button', { name: '会话与聊天' }));
  fireEvent.click(await screen.findByRole('button', { name: '加载更多会话' }));
  await screen.findByRole('button', { name: '下一页中文会话' });
  fireEvent.click(screen.getByRole('button', { name: conversation.title }));
  fireEvent.click(await screen.findByRole('button', { name: '加载更多历史', hidden: true }));
  await screen.findByText('仅作审计的旧答案');
  expect(fetcher.mock.calls.some(([path]) => path === responsePath)).toBe(false);
  expect(screen.queryByRole('region', { name: '回答与证据' })).toBe(null);
});

test('memory data-scope denial explains the next action without expanding consent or resending', async () => {
  const fetcher = chatFetch((path, init) => path === `${conversationPath}/responses` && init.method === 'POST' ? response({ response: { ...answer, state: 'failed', result: null, error_code: 'grant_scope_denied' } }) : undefined);
  await openChat(); ask();
  await screen.findByText(/问题或上下文包含未授权的数据类别/);
  expect(screen.getByText(/问题或上下文包含未授权的数据类别/).textContent).toContain('不会自动扩大授权或重发');
  expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST').map(([path]) => path)).toEqual([`${conversationPath}/responses`]);
});

const locatorCitation = { ...answer.result!.citations[0], chunk_id: 'b'.repeat(64), source_id: 'source-one', quote: '😀中', start: 44, end: 46 };
const locatorFirstCitation = {
  ...answer.result!.citations[0], chunk_id: 'c'.repeat(64), source_id: 'source-two', version_sha256: 'c'.repeat(64),
  quote: '合成原文', start: 0, end: 4,
};
const locatorSnapshot = { generation_id: '92345678-1234-4234-8234-123456789012', index_revision: 7, data_revision: 11 };
const locatorAnswer = { ...answer, result: { ...answer.result!, snapshot: locatorSnapshot, citations: [locatorFirstCitation, locatorCitation] } };
const locatorFirstReceipt = {
  schema_version: 1, snapshot: { ...locatorSnapshot, profile_id: 'synthetic' }, missing_chunk_ids: [],
  evidence: [{ chunk_id: locatorFirstCitation.chunk_id, source_id: locatorFirstCitation.source_id,
    version_sha256: locatorFirstCitation.version_sha256, chunker: 'synthetic', ordinal: 0,
    start: 0, end: 4, text: '合成原文', pdf_page_map: null }],
};
const locatorReceipt = {
  schema_version: 1, snapshot: { ...locatorSnapshot, profile_id: 'synthetic' }, missing_chunk_ids: [],
  evidence: [{ chunk_id: locatorCitation.chunk_id, source_id: locatorCitation.source_id,
    version_sha256: locatorCitation.version_sha256, chunker: 'synthetic', ordinal: 1,
    start: 40, end: 47, text: '😀中｜🧭😀中。',
    pdf_page_map: { page_count: 3, ranges: [
      { page: 1, start: 40, end: 42 }, { page: 2, start: 42, end: 42 },
      { page: 3, start: 44, end: 47 },
    ] } }],
};

test('clicking a quote resolves just its saved chunk and highlights the exact code-point occurrence', async () => {
  pageVisibility(false);
  const fetcher = installFetch(() => response(locatorReceipt));
  const api = new Api('synthetic', vi.fn());
  const view = render(<ChatResult api={api} response={locatorAnswer} />);
  const [first, second] = screen.getAllByRole('listitem');
  const locate = within(second).getByRole('button', { name: '定位原文：😀中' });
  expect(fetcher).not.toHaveBeenCalled();
  await userEvent.click(within(locate).getByText('😀中'));
  const excerpt = await within(second).findByRole('region', { name: '重新核验的原文' });
  expect(fetcher).toHaveBeenCalledTimes(1);
  const [path, init] = fetcher.mock.calls[0];
  expect([path, init.method, JSON.parse(String(init.body))]).toEqual([
    '/v1/topics/topic-a/evidence/resolve', 'POST', { snapshot: locatorSnapshot, chunk_ids: [locatorCitation.chunk_id] },
  ]);
  const mark = within(excerpt).getByRole('mark');
  expect(mark.textContent).toBe('😀中');
  expect(mark.previousSibling?.textContent).toBe('😀中｜🧭');
  expect(mark.nextSibling?.textContent).toBe('。');
  expect(within(second).getByText('PDF 第 3 页')).toBeTruthy();
  expect(locate.getAttribute('aria-expanded')).toBe('true');
  expect(within(first).queryByRole('region')).toBeNull();

  view.rerender(<ChatResult api={api} response={{ ...locatorAnswer, response_id: 'another-saved-answer' }} />);
  expect(screen.queryByRole('mark')).toBeNull();
  expect(screen.queryByRole('region', { name: '重新核验的原文' })).toBeNull();
  expect(fetcher).toHaveBeenCalledTimes(1);
});

test('PDF citation page follows the exact quoted code-point span across pages', async () => {
  pageVisibility(false);
  const crossPageReceipt = {
    ...locatorReceipt,
    evidence: [{ ...locatorReceipt.evidence[0], pdf_page_map: { page_count: 2, ranges: [
      { page: 1, start: 40, end: 45 }, { page: 2, start: 45, end: 47 },
    ] } }],
  };
  installFetch(() => response(crossPageReceipt));
  const card = within(render(<ChatResult api={new Api('synthetic', vi.fn())} response={locatorAnswer} />)
    .getAllByRole('listitem')[1]);
  await userEvent.click(card.getByRole('button', { name: '定位原文：😀中' }));
  expect(await card.findByText('PDF 第 1–2 页')).toBeTruthy();
});

test.each([3, null])('legacy PDF without a trusted page map says unavailable (page count: %s)', async page_count => {
  pageVisibility(false);
  installFetch(() => response({
    ...locatorReceipt,
    evidence: [{ ...locatorReceipt.evidence[0], pdf_page_map: { page_count, ranges: null } }],
  }));
  const card = within(render(<ChatResult api={new Api('synthetic', vi.fn())} response={locatorAnswer} />)
    .getAllByRole('listitem')[1]);
  await userEvent.click(card.getByRole('button', { name: '定位原文：😀中' }));
  expect(await card.findByText('PDF 页码不可用')).toBeTruthy();
});

test.each(['changed snapshot', 'expired snapshot'])('activating a quote again clears its excerpt on %s', async failure => {
  pageVisibility(false);
  let attempt = 0;
  const fetcher = installFetch(() => {
    if (++attempt === 1) return response(locatorReceipt);
    return failure === 'changed snapshot'
      ? response({ ...locatorReceipt, snapshot: { ...locatorReceipt.snapshot, data_revision: 12 } })
      : response({ error: { code: 'snapshot_changed' } }, 410);
  });
  render(<ChatResult api={new Api('synthetic', vi.fn())} response={locatorAnswer} />);
  const card = within(screen.getAllByRole('listitem')[1]);
  const locate = card.getByRole('button', { name: '定位原文：😀中' });
  await userEvent.click(locate);
  await card.findByRole('mark');
  locate.focus();
  await userEvent.keyboard('{Enter}');
  expect((await screen.findByRole('alert')).textContent).toContain('资料快照已变化');
  const currentCard = within(screen.getAllByRole('listitem')[1]);
  const currentLocate = currentCard.getByRole('button', { name: '定位原文：😀中' }) as HTMLButtonElement;
  expect(currentCard.queryByRole('region')).toBeNull();
  expect(currentCard.queryByRole('mark')).toBeNull();
  expect(currentLocate.getAttribute('aria-disabled')).toBe('true');
  expect(currentLocate.getAttribute('aria-expanded')).toBe('false');
  expect(fetcher).toHaveBeenCalledTimes(2);
});

test('snapshot expiry on one citation clears every resolved excerpt and disables the answer citations', async () => {
  pageVisibility(false);
  const fetcher = installFetch((_path, init) => {
    const [chunkId] = JSON.parse(String(init.body)).chunk_ids as string[];
    return chunkId === locatorFirstCitation.chunk_id
      ? response(locatorFirstReceipt)
      : response({ error: { code: 'snapshot_changed' } }, 410);
  });
  render(<ChatResult api={new Api('synthetic', vi.fn())} response={locatorAnswer} />);
  const [first, second] = screen.getAllByRole('listitem').map(item => within(item));
  await userEvent.click(first.getByRole('button', { name: '定位原文：合成原文' }));
  await first.findByRole('region', { name: '重新核验的原文' });
  expect(await first.findByRole('mark')).toBeTruthy();

  await userEvent.click(second.getByRole('button', { name: '定位原文：😀中' }));
  expect((await screen.findByRole('alert')).textContent).toContain('资料快照已变化');
  expect(screen.queryByRole('region', { name: '重新核验的原文' })).toBeNull();
  expect(screen.queryByRole('mark')).toBeNull();
  expect(screen.getAllByRole('button', { name: /^定位原文：/ }).map(button => button.getAttribute('aria-disabled'))).toEqual(['true', 'true']);
  expect(fetcher).toHaveBeenCalledTimes(2);
});

test('a successful resolve for a different snapshot expires every citation in the answer', async () => {
  pageVisibility(false);
  const changedSnapshotReceipt = {
    ...locatorReceipt,
    snapshot: { ...locatorReceipt.snapshot, data_revision: locatorSnapshot.data_revision + 1 },
  };
  const fetcher = installFetch((_path, init) => {
    const [chunkId] = JSON.parse(String(init.body)).chunk_ids as string[];
    return chunkId === locatorFirstCitation.chunk_id
      ? response(locatorFirstReceipt)
      : response(changedSnapshotReceipt);
  });
  render(<ChatResult api={new Api('synthetic', vi.fn())} response={locatorAnswer} />);
  const [first, second] = screen.getAllByRole('listitem').map(item => within(item));
  await userEvent.click(first.getByRole('button', { name: '定位原文：合成原文' }));
  await first.findByRole('region', { name: '重新核验的原文' });
  await first.findByRole('mark');

  await userEvent.click(second.getByRole('button', { name: '定位原文：😀中' }));
  expect((await screen.findByRole('alert')).textContent).toContain('资料快照已变化');
  expect(screen.queryByRole('region', { name: '重新核验的原文' })).toBeNull();
  expect(screen.queryByRole('mark')).toBeNull();
  expect(screen.getAllByRole('button', { name: /^定位原文：/ }).every(button => button.getAttribute('aria-disabled') === 'true')).toBe(true);
  expect(fetcher).toHaveBeenCalledTimes(2);
});

test('a late citation receipt cannot restore another excerpt after snapshot expiry', async () => {
  pageVisibility(false);
  const firstReply = deferred<Response>();
  const fetcher = installFetch((_path, init) => {
    const [chunkId] = JSON.parse(String(init.body)).chunk_ids as string[];
    return chunkId === locatorFirstCitation.chunk_id
      ? firstReply.promise
      : response({ error: { code: 'snapshot_changed' } }, 410);
  });
  render(<ChatResult api={new Api('synthetic', vi.fn())} response={locatorAnswer} />);
  const [first, second] = screen.getAllByRole('listitem').map(item => within(item));
  await userEvent.click(first.getByRole('button', { name: '定位原文：合成原文' }));
  await waitFor(() => expect(fetcher).toHaveBeenCalledTimes(1));
  await userEvent.click(second.getByRole('button', { name: '定位原文：😀中' }));
  expect((await screen.findByRole('alert')).textContent).toContain('资料快照已变化');

  await act(async () => { firstReply.resolve(response(locatorFirstReceipt)); });
  expect(screen.queryByRole('region', { name: '重新核验的原文' })).toBeNull();
  expect(screen.queryByRole('mark')).toBeNull();
  expect(screen.queryByText('当前资料快照已重新核验：引用文字与原文位置一致。')).toBeNull();
  expect(fetcher).toHaveBeenCalledTimes(2);
});

test('a malformed receipt for another snapshot does not invalidate an already verified citation', async () => {
  pageVisibility(false);
  const malformedChangedSnapshot = structuredClone(locatorReceipt);
  malformedChangedSnapshot.snapshot.data_revision += 1;
  delete (malformedChangedSnapshot.evidence[0] as Partial<typeof malformedChangedSnapshot.evidence[number]>).chunker;
  const fetcher = installFetch((_path, init) => {
    const [chunkId] = JSON.parse(String(init.body)).chunk_ids as string[];
    return chunkId === locatorFirstCitation.chunk_id
      ? response(locatorFirstReceipt)
      : response(malformedChangedSnapshot);
  });
  render(<ChatResult api={new Api('synthetic', vi.fn())} response={locatorAnswer} />);
  const [first, second] = screen.getAllByRole('listitem').map(item => within(item));
  await userEvent.click(first.getByRole('button', { name: '定位原文：合成原文' }));
  await first.findByRole('mark');

  await userEvent.click(second.getByRole('button', { name: '定位原文：😀中' }));
  expect((await second.findByRole('status')).textContent).toContain('不匹配');
  expect(await first.findByRole('mark')).toBeTruthy();
  expect(screen.queryByRole('alert')).toBeNull();
  expect(fetcher).toHaveBeenCalledTimes(2);
});

test('keyboard location keeps focus on the quote button while resolving and after success', async () => {
  pageVisibility(false);
  const pending = deferred<Response>();
  const fetcher = installFetch(() => pending.promise);
  render(<ChatResult api={new Api('synthetic', vi.fn())} response={locatorAnswer} />);
  const locate = screen.getByRole('button', { name: '定位原文：😀中' });
  locate.focus();
  await userEvent.keyboard('{Enter}');
  await waitFor(() => expect(fetcher).toHaveBeenCalledTimes(1));
  expect(document.activeElement).toBe(locate);
  expect(locate.getAttribute('aria-disabled')).toBe('true');
  await act(async () => { pending.resolve(response(locatorReceipt)); });
  await screen.findByRole('region', { name: '重新核验的原文' });
  expect(document.activeElement).toBe(locate);
  expect(locate.getAttribute('aria-expanded')).toBe('true');
});

test('a 410 whose error body times out still invalidates every citation', async () => {
  pageVisibility(false);
  vi.useFakeTimers();
  try {
    const fetcher = installFetch((_path, init) => {
      const [chunkId] = JSON.parse(String(init.body)).chunk_ids as string[];
      if (chunkId === locatorFirstCitation.chunk_id) return response(locatorFirstReceipt);
      return Promise.resolve({
        status: 410,
        ok: false,
        json: () => new Promise((_resolve, reject) => {
          (init.signal as AbortSignal).addEventListener('abort', () => reject(new DOMException('aborted', 'AbortError')), { once: true });
        }),
      } as Response);
    });
    render(<ChatResult api={new Api('synthetic', vi.fn())} response={locatorAnswer} />);
    const [first, second] = screen.getAllByRole('listitem').map(item => within(item));
    fireEvent.click(first.getByRole('button', { name: '定位原文：合成原文' }));
    await act(async () => { await Promise.resolve(); await Promise.resolve(); });
    expect(first.getByRole('mark')).toBeTruthy();
    fireEvent.click(second.getByRole('button', { name: '定位原文：😀中' }));
    await act(async () => { await vi.advanceTimersByTimeAsync(45_000); });
    expect(screen.getByRole('alert').textContent).toContain('资料快照已变化');
    expect(screen.queryByRole('region', { name: '重新核验的原文' })).toBeNull();
    expect(screen.queryByRole('mark')).toBeNull();
    expect(screen.getAllByRole('button', { name: /^定位原文：/ }).every(button => button.getAttribute('aria-disabled') === 'true')).toBe(true);
    expect(fetcher).toHaveBeenCalledTimes(2);
  } finally {
    vi.useRealTimers();
  }
});

test.each([
  'missing profile_id', 'missing chunker', 'invalid ordinal',
  'newline generation_id', 'newline chunk_id', 'newline source_id', 'newline version_sha256',
  'blank profile_id with U+0085', 'blank chunker with U+0085',
])('rejects resolve receipts with %s', async defect => {
  pageVisibility(false);
  const malformed = structuredClone(locatorReceipt);
  let responseForTest = locatorAnswer;
  if (defect === 'missing profile_id') delete (malformed.snapshot as Partial<typeof malformed.snapshot>).profile_id;
  if (defect === 'missing chunker') delete (malformed.evidence[0] as Partial<typeof malformed.evidence[number]>).chunker;
  if (defect === 'invalid ordinal') malformed.evidence[0].ordinal = -1;
  if (defect === 'blank profile_id with U+0085') malformed.snapshot.profile_id = '\u0085';
  if (defect === 'blank chunker with U+0085') malformed.evidence[0].chunker = '\u0085';
  if (defect === 'newline generation_id') {
    const generationId = `${locatorSnapshot.generation_id}\n`;
    malformed.snapshot.generation_id = generationId;
    responseForTest = { ...locatorAnswer, result: { ...locatorAnswer.result!, snapshot: { ...locatorSnapshot, generation_id: generationId } } };
  }
  if (defect === 'newline chunk_id' || defect === 'newline source_id' || defect === 'newline version_sha256') {
    const invalidCitation = { ...locatorCitation };
    if (defect === 'newline chunk_id') invalidCitation.chunk_id += '\n';
    if (defect === 'newline source_id') invalidCitation.source_id += '\n';
    if (defect === 'newline version_sha256') invalidCitation.version_sha256 += '\n';
    malformed.evidence[0].chunk_id = invalidCitation.chunk_id;
    malformed.evidence[0].source_id = invalidCitation.source_id;
    malformed.evidence[0].version_sha256 = invalidCitation.version_sha256;
    responseForTest = { ...locatorAnswer, result: { ...locatorAnswer.result!, citations: [locatorAnswer.result!.citations[0], invalidCitation] } };
  }
  const fetcher = installFetch(() => response(malformed));
  render(<ChatResult api={new Api('synthetic', vi.fn())} response={responseForTest} />);
  const second = within(screen.getAllByRole('listitem')[1]);
  const locate = second.getByRole('button', { name: '定位原文：😀中' });
  await userEvent.click(locate);
  expect((await second.findByRole('status')).textContent).toContain('不匹配');
  expect(second.queryByRole('region', { name: '重新核验的原文' })).toBeNull();
  expect(second.queryByRole('mark')).toBeNull();
  expect(fetcher).toHaveBeenCalledTimes(1);
});

test('read-only citation timeout does not report an unknown write outcome', async () => {
  pageVisibility(false);
  const fetcher = installFetch(() => response({ error: { code: 'request_timeout' } }, 408));
  render(<ChatResult api={new Api('synthetic', vi.fn())} response={locatorAnswer} />);
  const locate = screen.getByRole('button', { name: '定位原文：😀中' }) as HTMLButtonElement;
  expect(document.hidden).toBe(false);
  expect(locate.disabled).toBe(false);
  await userEvent.click(locate);
  expect(fetcher).toHaveBeenCalledTimes(1);
  const alert = await screen.findByRole('alert');
  expect(alert.textContent).toContain('核验请求超时');
  expect(alert.textContent).not.toContain('写入结果未知');
  expect(screen.queryByRole('region', { name: '重新核验的原文' })).toBeNull();
  expect(fetcher).toHaveBeenCalledTimes(1);
});

test('read-only citation invalid JSON does not report an unknown write outcome', async () => {
  pageVisibility(false);
  const fetcher = installFetch(() => new Response('not-json', { status: 200, headers: { 'Content-Type': 'application/json' } }));
  render(<ChatResult api={new Api('synthetic', vi.fn())} response={locatorAnswer} />);
  await userEvent.click(screen.getByRole('button', { name: '定位原文：😀中' }));
  expect(fetcher).toHaveBeenCalledTimes(1);
  const alert = await screen.findByRole('alert');
  expect(alert.textContent).toContain('核验响应无效');
  expect(alert.textContent).not.toContain('写入结果未知');
  expect(screen.queryByRole('region', { name: '重新核验的原文' })).toBeNull();
});
