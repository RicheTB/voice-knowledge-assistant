import { useGapDiscovery } from './GapDiscovery';
import { useEffect, useRef, useState } from 'react';
import type { FormEvent } from 'react';
import { Api, ApiError, aborted, errorMessage } from './api';
import { topicPath } from './contracts';
import type { ChatRecovery, ChatResponse, Conversation, Message, ModelConfig, StreamSnapshot } from './chat-contracts';
import { isChatResponse, normalizedText, running, validText } from './chat-contracts';
import { appendEvent, position, readEvents } from './chat-stream';
import { Notice, useRequests } from './ui';
import { ChatResult } from './ChatResult';
import { ResearchOutcome } from './ResearchPanel';
import { deletedReceipt, removalSession } from './removal-contracts';
import type { ConversationRemoval } from './removal-contracts';
import { conversationCreated, conversationHistory, conversationPage } from './conversation-contracts';

// Keep attempted origins locked across conversation switches, including ambiguous writes.
const attempted = new WeakMap<Api, Set<string>>();
export function ChatPanel({ api, topicId, recovery, remember, forgetConversation, onOpenMaterials, onOpenSupplement, onOpenResearch, onIndexed, initialQuestion, onInitialQuestionApplied, drafts = {}, onDraftChange }: { api: Api; topicId: string; recovery: ChatRecovery; remember: (id: string, key: string, pending: boolean) => void; forgetConversation?: (id: string) => void; onOpenMaterials?: () => void; onOpenSupplement?: (question: string, gap?: 'conflicting_evidence' | 'missing_evidence', url?: string) => void; onOpenResearch?: () => void; onIndexed?: () => void; initialQuestion?: string; onInitialQuestionApplied?: () => void; drafts?: Record<string, string>; onDraftChange?: (conversationId: string, value: string) => void }) {
  const requests = useRequests(api);
  const directoryReads = useRequests(api);
  const configuration = useRequests(api);
  const directoryGeneration = useRef(0);
  const configurationGeneration = useRef(0);
  const directoryInFlight = useRef(false);
  const configurationInFlight = useRef(false);
  const createInFlight = useRef(false);
  const removalRequests = useRequests(api);
  const removalStore = removalSession(api, topicId);
  const [removals, setRemovals] = useState(removalStore.conversations);
  const [removeSelection, setRemoveSelection] = useState<Conversation | null>(null);
  const [removing, setRemoving] = useState(false);
  const [config, setConfig] = useState<ModelConfig | null>(null);
  const [configNotice, setConfigNotice] = useState('正在核对模型配置，尚不能发送。');
  const [configBusy, setConfigBusy] = useState(false);
  const [configurationPaused, setConfigurationPaused] = useState(false);
  const [conversations, setConversations] = useState<Conversation[]>([]);
  const [directoryReading, setDirectoryReading] = useState(false);
  const [directoryReady, setDirectoryReady] = useState(false);
  const [after, setAfter] = useState<string | null>(null);
  const [directoryPaused, setDirectoryPaused] = useState(false);
  const [pageHidden, setPageHidden] = useState(document.hidden);
  const [selected, setSelected] = useState<Conversation | null>(null);
  const [title, setTitle] = useState('');
  const [createId, setCreateId] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const path = `${topicPath(topicId)}/conversations`;
  function saveRemoval(item: ConversationRemoval) {
    removalStore.conversations = [...removalStore.conversations.filter(previous => previous.conversation.conversation_id !== item.conversation.conversation_id), item];
    setRemovals(removalStore.conversations);
  }
  function inaccessible(conversation: Conversation) {
    return removals.some(item => item.conversation.conversation_id === conversation.conversation_id && item.state !== 'available');
  }
  function finishRemoval(item: ConversationRemoval, state: 'removed' | 'unavailable') {
    const id = item.conversation.conversation_id;
    saveRemoval({ ...item, state, message: state === 'removed' ? '会话已逻辑移除，审计与备份仍保留；在途调用可能已收费。' : '原会话当前不可访问（404），不表示历史、审计或备份已物理删除。' });
    setSelected(previous => previous?.conversation_id === id ? null : previous);
    setConversations(previous => previous.filter(conversation => conversation.conversation_id !== id));
    forgetConversation?.(id);
  }
  async function removeConversation() {
    const conversation = removeSelection;
    if (!conversation || removing || removals.some(item => item.conversation.conversation_id === conversation.conversation_id)) return;
    const item: ConversationRemoval = { conversation, state: 'unknown', message: '移除结果待核对，请按原会话 ID 读取历史，不重复提交。' };
    saveRemoval(item); setRemoveSelection(null); setRemoving(true); setSelected(null);
    // Unmounting ChatConversation cancels its history, send, control and SSE requests.
    requests.cancel(); setBusy(false);
    try {
      const value = await removalRequests.get<unknown>(`${path}/${encodeURIComponent(conversation.conversation_id)}/delete`, {});
      if (deletedReceipt(value)) { finishRemoval(item, 'removed'); void load(); }
      else saveRemoval({ ...item, message: '未收到移除成功确认，请按原会话 ID 核对历史；不重复提交。' });
    } catch (cause) {
      if (!aborted(cause)) saveRemoval({ ...item, message: `${errorMessage(cause)} 原会话 ID 已保留，请只读核对历史，不重发 POST。` });
    } finally { setRemoving(false); }
  }
  async function lookupRemoval(item: ConversationRemoval) {
    if (removing) return;
    setRemoving(true);
    try {
      conversationHistory(await removalRequests.get<unknown>(`${path}/${encodeURIComponent(item.conversation.conversation_id)}/history`), topicId, item.conversation.conversation_id);
      saveRemoval({ ...item, state: 'available', message: '原会话仍可访问，尚未确认移除。不会自动重新提交；可刷新会话目录核对。' });
    } catch (cause) {
      if (aborted(cause)) return;
      if (cause instanceof ApiError && cause.status === 404) finishRemoval(item, 'unavailable');
      else saveRemoval({ ...item, message: `${errorMessage(cause)} 尚不能确认移除结果，继续保留原会话 ID。` });
    } finally { setRemoving(false); }
  }
  async function load(cursor?: string) {
    if (document.hidden || pageHidden) { setDirectoryPaused(true); return; }
    if (busy || directoryInFlight.current) return;
    const generation = ++directoryGeneration.current;
    const requestRevision = directoryReads.revision;
    directoryInFlight.current = true;
    setBusy(true); setDirectoryReading(true); if (!cursor) setDirectoryReady(false); setDirectoryPaused(false); setError('');
    try {
      const result = conversationPage(await directoryReads.get<unknown>(`${path}${cursor ? `?after=${encodeURIComponent(cursor)}` : ''}`), topicId, cursor);
      if (generation !== directoryGeneration.current || requestRevision !== directoryReads.revision) return;
      setDirectoryReady(true); setDirectoryPaused(false);
      setConversations(previous => cursor ? [...previous.filter(item => !result.conversations.some(next => next.conversation_id === item.conversation_id)), ...result.conversations] : result.conversations); setAfter(result.next_after);
      const created = result.conversations.find(item => item.conversation_id === createId);
      if (created) { setSelected(created); setCreateId(''); setTitle(''); }
    } catch (cause) {
      if (generation === directoryGeneration.current && requestRevision === directoryReads.revision && !aborted(cause)) { if (!cursor) setDirectoryReady(false); setDirectoryPaused(true); setError(errorMessage(cause)); }
    } finally {
      if (generation === directoryGeneration.current && requestRevision === directoryReads.revision) {
        directoryInFlight.current = false;
        setDirectoryReading(false);
        setBusy(false);
      }
    }
  }
  async function loadConfig() {
    if (document.hidden || pageHidden) { setConfigurationPaused(true); return; }
    if (configurationInFlight.current) return;
    configuration.cancel();
    const generation = ++configurationGeneration.current;
    const requestRevision = configuration.revision;
    configurationInFlight.current = true;
    setConfigurationPaused(false); setConfigBusy(true); setConfig(null); setConfigNotice('正在核对模型配置，尚不能发送。');
    try {
      const value = await configuration.get<ModelConfig>('/v1/chat/config');
      if (generation !== configurationGeneration.current || requestRevision !== configuration.revision) return;
      setConfig(value); setConfigNotice(!value.enabled ? '聊天服务尚未启用，请检查服务端配置。' : !value.configured ? '模型未配置，历史与记忆仍可查看；请在“模型与授权”检查服务端配置。' : '');
    } catch (cause) {
      if (generation === configurationGeneration.current && requestRevision === configuration.revision && !aborted(cause)) setConfigNotice(cause instanceof ApiError && cause.status === 404 ? '聊天接口尚未启用（404）。整个聊天路由未注册，请在服务端启用后刷新；资料与检索仍可用。' : `模型配置读取失败：${errorMessage(cause)}`);
    } finally {
      if (generation === configurationGeneration.current && requestRevision === configuration.revision) {
        configurationInFlight.current = false;
        setConfigBusy(false);
      }
    }
  }
  useEffect(() => {
    const visibility = () => {
      setPageHidden(document.hidden);
      if (!document.hidden) return;
      directoryGeneration.current++;
      const cancelledDirectoryRead = directoryInFlight.current;
      directoryInFlight.current = false;
      directoryReads.cancel();
      if (cancelledDirectoryRead) { setDirectoryReading(false); if (!createInFlight.current) setBusy(false); }
      setDirectoryReady(false); setDirectoryPaused(true);
      configurationGeneration.current++;
      const cancelledConfigurationRead = configurationInFlight.current;
      configurationInFlight.current = false;
      configuration.cancel();
      if (cancelledConfigurationRead) setConfigBusy(false);
      setConfig(null); setConfigNotice(''); setConfigurationPaused(true);
      setError('');
    };
    document.addEventListener('visibilitychange', visibility);
    if (document.hidden) visibility();
    else { void load(); void loadConfig(); }
    return () => {
      document.removeEventListener('visibilitychange', visibility);
      directoryGeneration.current++; directoryInFlight.current = false; directoryReads.cancel();
      configurationGeneration.current++; configurationInFlight.current = false; configuration.cancel();
    };
  }, []);
  async function create(event: FormEvent) {
    event.preventDefault(); if (document.hidden || pageHidden || directoryPaused || configurationPaused || configBusy || !config?.enabled || !validText(title, 128) || createId || busy) return;
    const id = crypto.randomUUID(); createInFlight.current = true; setCreateId(id); setBusy(true); setError('');
    try {
      const normalizedTitle = title.trim().normalize('NFC');
      const result = conversationCreated(await requests.get<unknown>(path, { conversation_id: id, title: normalizedTitle }), topicId, id, normalizedTitle);
      setSelected(result); setConversations(previous => [result, ...previous]); setCreateId(''); setTitle('');
    } catch (cause) { if (!aborted(cause)) setError(`${errorMessage(cause)} 请刷新会话目录核对原 ID，不自动再次创建。`); }
    finally { createInFlight.current = false; setBusy(false); }
  }
  return <section className="panel"><div className="section-heading"><div><p className="eyebrow">GROUNDED CONVERSATION</p><h2>中文会话</h2></div><button disabled={pageHidden || busy || configBusy} onClick={() => { void load(); void loadConfig(); }}>刷新会话</button></div>
    {error && <Notice error>{error}</Notice>}
    {configNotice && <Notice>{configNotice}</Notice>}
    {directoryPaused && <Notice>会话目录尚未完成核对；刷新后再选择或创建会话。</Notice>}{configurationPaused && <Notice>模型配置核对已暂停；刷新后再创建或发送。</Notice>}
    <form onSubmit={create} className="conversation-create"><label htmlFor="conversation-title">新会话标题</label><div className="inline-controls"><input id="conversation-title" maxLength={128} value={title} disabled={pageHidden || directoryPaused || configurationPaused || busy || configBusy || !!createId} onChange={event => setTitle(event.target.value)} placeholder="例如：中文资料问答" /><button disabled={pageHidden || directoryPaused || configurationPaused || !config?.enabled || busy || configBusy || !!createId || !validText(title, 128)} className="button-outline">创建会话</button></div></form>
    {createId && <Notice>待核对的会话 ID：<code>{createId}</code>。刷新目录确认，未找到仍不重复创建。</Notice>}
    <div className="view-tabs conversation-list" role="group" aria-label="会话列表">{conversations.map(conversation => <button key={conversation.conversation_id} disabled={pageHidden || directoryPaused || busy || removing || inaccessible(conversation)} aria-pressed={selected?.conversation_id === conversation.conversation_id} onClick={() => { setRemoveSelection(null); setSelected(conversation); }}>{conversation.title || '未命名会话'}</button>)}</div>
    {after && <button disabled={pageHidden || directoryPaused || busy} onClick={() => void load(after)}>加载更多会话</button>}
    {directoryReading && <Notice>正在读取会话目录…</Notice>}
    {!selected && !busy && !createId && !directoryPaused && directoryReady && conversations.length === 0 && <p className="field-help">{initialQuestion ? '当前主题还没有会话。概览问题已准备好；创建会话后会作为可编辑草稿填入，问题尚未发送。' : '当前主题还没有会话。创建会话开始多轮提问。'}</p>}
    {!selected && !busy && !createId && !directoryPaused && directoryReady && conversations.length > 0 && <p className="field-help">{initialQuestion ? '概览问题已准备好。选择或创建会话后会作为可编辑草稿填入；问题尚未发送。' : '选择已有会话或创建会话开始。响应和凭据仅留在当前页面内存，刷新后从服务端会话历史定位。'}</p>}
    {selected && <button className="button-danger" disabled={pageHidden || directoryPaused || busy || removing || !!removeSelection || removals.some(item => item.conversation.conversation_id === selected.conversation_id)} onClick={() => setRemoveSelection({ ...selected })}>移除此会话</button>}
    {removeSelection && <div className="removal-confirm" role="group" aria-label="确认移除会话">
      <h3>确认移除会话 {removeSelection.title}</h3><p className="mono break-word">原会话 ID {removeSelection.conversation_id}</p>
      <p>移除会取消在途响应，已派发的调用仍可能收费。当前页面将清除旧回答、请求和该会话恢复 key；服务端审计记录与备份仍保留，不是彻底隐私删除。</p>
      <div className="inline-controls"><button autoFocus onClick={() => setRemoveSelection(null)}>暂不移除会话</button><button className="button-danger" disabled={removing} onClick={() => void removeConversation()}>确认移除此会话</button></div>
    </div>}
    {removals.map(item => <div className="recovery-details" key={item.conversation.conversation_id}>
      <h3>会话移除核对 · {item.conversation.title}</h3><p className="mono break-word">原会话 ID {item.conversation.conversation_id}</p>
      <Notice>{item.message}</Notice><button disabled={removing} onClick={() => void lookupRemoval(item)}>按原会话 ID 核对移除状态</button>
    </div>)}
    {selected && <ChatConversation key={topicId + ":" + selected.conversation_id} api={api} topicId={topicId} conversation={selected} canSend={!!config?.enabled && config.configured} recovery={recovery[selected.conversation_id]} remember={(key, pending) => remember(selected.conversation_id, key, pending)} draft={drafts[selected.conversation_id] ?? ''} onDraftChange={value => onDraftChange?.(selected.conversation_id, value)} initialQuestion={initialQuestion} onInitialQuestionApplied={onInitialQuestionApplied} onOpenMaterials={onOpenMaterials} onOpenSupplement={onOpenSupplement} onOpenResearch={onOpenResearch} onIndexed={onIndexed} />}
  </section>;
}

function ChatConversation({ api, topicId, conversation, canSend, recovery, remember, draft, onDraftChange, initialQuestion, onInitialQuestionApplied, onOpenMaterials, onOpenSupplement, onOpenResearch, onIndexed }: { api: Api; topicId: string; conversation: Conversation; canSend: boolean; recovery?: { key: string; pending: boolean }; remember: (key: string, pending: boolean) => void; draft: string; onDraftChange?: (value: string) => void; initialQuestion?: string; onInitialQuestionApplied?: () => void; onOpenMaterials?: () => void; onOpenSupplement?: (question: string, gap?: 'conflicting_evidence' | 'missing_evidence', url?: string) => void; onOpenResearch?: () => void; onIndexed?: () => void }) {
  const historyRequests = useRequests(api);
  const control = useRequests(api);
  const sending = useRequests(api);
  const stream = useRequests(api);
  const [history, setHistory] = useState<Message[]>([]);
  const [after, setAfter] = useState<number | null>(null);
  const [historyReady, setHistoryReady] = useState(false);
  const [historyBusy, setHistoryBusy] = useState(false);
  const [historyPausedMessage, setHistoryPausedMessage] = useState('');
  const historyBusyRef = useRef(false);
  const [question, setQuestion] = useState(draft);
  const [questionRestoreWarning, setQuestionRestoreWarning] = useState('');
  const [questionRestoreChoice, setQuestionRestoreChoice] = useState<{ question: string; responseId: string } | null>(null);
  const [initialQuestionWaiting, setInitialQuestionWaiting] = useState(false);
  const questionInput = useRef<HTMLTextAreaElement | null>(null);
  const initialQuestionApplied = useRef<string | null>(null);
  const [key, setKey] = useState(recovery?.key ?? '');
  const [locked, setLocked] = useState(recovery?.pending ?? false);
  const originalKey = useRef(recovery?.key ?? '');
  const linkedResponse = useRef<{ key: string; responseId: string } | null>(null);
  const [posting, setPosting] = useState(false);
  const [actionBusy, setBusy] = useState(false);
  const [planReading, setPlanReading] = useState(false);
  const busy = actionBusy || planReading;
  const [response, setResponse] = useState<ChatResponse | null>(null);
  const [staleResearchResponseId, setStaleResearchResponseId] = useState<string | null>(null);
  const discovery = useGapDiscovery(api, topicId, question, response, onOpenSupplement);
  const current = useRef<ChatResponse | null>(null);
  const [error, setError] = useState('');
  const [streamStatus, setStreamStatus] = useState('');
  const path = `${topicPath(topicId)}/conversations/${encodeURIComponent(conversation.conversation_id)}`;
  const responsePath = (id: string) => `${topicPath(topicId)}/responses/${encodeURIComponent(id)}`;
  useEffect(() => {
    if (!initialQuestion || !historyReady || initialQuestionApplied.current === initialQuestion) return;
    initialQuestionApplied.current = initialQuestion;
    if (!question) {
      setQuestion(initialQuestion);
      onDraftChange?.(initialQuestion);
      setQuestionRestoreWarning('');
      setInitialQuestionWaiting(false);
      questionInput.current?.focus();
      onInitialQuestionApplied?.();
    } else setInitialQuestionWaiting(true);
  }, [initialQuestion, historyReady, question, onDraftChange, onInitialQuestionApplied]);
  function beginPendingKey(value: string) {
    linkedResponse.current = null; originalKey.current = value;
    setKey(value); remember(value, true); setLocked(true);
  }
  function receive(value: ChatResponse, responseKey?: string) {
    if (!isChatResponse(value) || value.topic_id !== topicId || value.conversation_id !== conversation.conversation_id) throw new ApiError(502, 'invalid_response');
    if (responseKey !== undefined && responseKey !== originalKey.current) throw new DOMException('Response key superseded', 'AbortError');
    setStaleResearchResponseId(null);
    discovery.receive(value, responseKey);
    current.current = value; setResponse(value);
    if (responseKey !== undefined) linkedResponse.current = { key: responseKey, responseId: value.response_id };
    const association = linkedResponse.current;
    if (association && association.key === originalKey.current && association.responseId === value.response_id) {
      setLocked(running(value));
      remember(association.key, running(value));
    }
  }
  function clear() { current.current = null; setResponse(null); setQuestionRestoreChoice(null); }
  function isCurrentRestoreSource(responseId: string) {
    return current.current?.response_id === responseId || staleResearchResponseId === responseId;
  }
  function canRestoreQuestion(responseId: string) {
    const activeResponse = current.current ?? response;
    return isCurrentRestoreSource(responseId) && !locked && !posting && !busy && !(activeResponse && running(activeResponse));
  }
  function invalidateQuestionRestore(responseId: string) {
    setQuestionRestoreChoice(previous => previous?.responseId === responseId ? null : previous);
  }
  function restoreQuestion(value: string, responseId: string) {
    if (!canRestoreQuestion(responseId)) return;
    if (question.length > 0 && question !== value) {
      setQuestionRestoreChoice({ question: value, responseId });
      return;
    }
    applyRestoredQuestion(value, responseId);
  }
  function applyRestoredQuestion(value: string, responseId: string) {
    if (!canRestoreQuestion(responseId)) {
      invalidateQuestionRestore(responseId);
      return;
    }
    setQuestionRestoreChoice(null);
    setQuestion(value);
    onDraftChange?.(value);
    setQuestionRestoreWarning(validText(value) ? '' : '原问题含聊天输入不接受的字符。已保留原文，请编辑后再手动发送。');
    questionInput.current?.focus();
  }
  function clearInvalidatedAnswer() {
    historyRequests.cancel();
    control.cancel();
    stream.cancel();
    clear();
    setHistory([]);
    setAfter(null);
    setHistoryReady(false);
    setHistoryBusy(false);
    historyBusyRef.current = false;
    setHistoryPausedMessage('');
    setBusy(false);
    setStreamStatus('当前资料、记忆或授权已变化，旧回答与引用已清除；请刷新历史后再继续。');
  }
  function failure(cause: unknown) {
    if (aborted(cause)) return;
    if (cause instanceof ApiError && cause.status === 409) {
      clearInvalidatedAnswer();
    }
    setError(errorMessage(cause));
  }
  async function loadHistory(cursor?: number) {
    if (document.hidden) {
      setHistoryPausedMessage('页面处于后台，历史读取尚未启动；返回后请刷新历史。');
      return;
    }
    if (cursor !== undefined && (!historyReady || historyBusy || cursor !== after)) return;
    historyRequests.cancel(); setHistoryBusy(true); historyBusyRef.current = true; setHistoryPausedMessage(''); setError('');
    const requestRevision = historyRequests.revision;
    if (cursor === undefined) { setHistory([]); setAfter(null); setHistoryReady(false); }
    try {
      const result = conversationHistory(await historyRequests.get<unknown>(`${path}/history${cursor === undefined ? '' : `?after=${cursor}`}`), topicId, conversation.conversation_id, cursor);
      setHistory(previous => cursor === undefined ? result.messages : [...previous.filter(item => !result.messages.some(next => next.seq === item.seq)), ...result.messages]); setAfter(result.next_after); setHistoryReady(true);
    } catch (cause) { if (!aborted(cause)) setHistoryReady(false); failure(cause); }
    finally { if (requestRevision === historyRequests.revision) { historyBusyRef.current = false; setHistoryBusy(false); } }
  }
  useEffect(() => {
    void loadHistory();
    const hide = () => {
      if (!document.hidden) return;
      const cancelledHistoryRead = historyBusyRef.current;
      historyRequests.cancel(); historyBusyRef.current = false; setHistoryBusy(false);
      control.cancel(); stream.cancel(); sending.cancel(); clear(); setPosting(false); setBusy(false);
      setStreamStatus('页面已暂停并清除当前回答；返回后请显式查询或重取快照，重新核验资料。');
      if (cancelledHistoryRead) setHistoryPausedMessage('历史读取已取消；返回后请显式刷新历史。');
    };
    document.addEventListener('visibilitychange', hide);
    return () => document.removeEventListener('visibilitychange', hide);
  }, []);
  const origins = attempted.get(api) ?? new Set<string>();
  function send(event: FormEvent) {
    event.preventDefault();
    void submit(question, crypto.randomUUID());
  }
  async function submit(text: string, original: string, origin?: ChatResponse) {
    if (document.hidden || locked || posting || busy || (response && running(response)) || !canSend || !historyReady || !validText(text)) return;
    if (origin) {
      if (current.current !== origin || origin.question !== text || attempted.get(api)?.has(origin.response_id)) return;
      origins.add(origin.response_id);
      attempted.set(api, origins);
    }
    setQuestionRestoreChoice(null);
    setStaleResearchResponseId(null);
    control.cancel(); stream.cancel(); clear(); setError(''); setStreamStatus('尚无已保存输出。模型完成全文验证并持久化后才会交付；中止等待不等于取消。');
    if (origin) discovery.stop(); else discovery.begin(original);
    beginPendingKey(original); setPosting(true);
    try {
      const result = await sending.get<{ response: ChatResponse }>(`${path}/responses`, { key: original, question: normalizedText(text) }, 'POST', 130_000);
      if (origin && (result.response.question !== text || result.response.response_id === origin.response_id)) throw new ApiError(502, 'invalid_response');
      receive(result.response, original); setPosting(false); setStreamStatus(running(result.response) ? '尚无已保存输出，请查询状态或连接持久事件。' : '响应已持久保存；引用仅在此次查询时点有效。');
      void loadHistory();
    } catch (cause) {
      if (origin && cause instanceof ApiError && (
        (cause.status === 422 && cause.code === 'invalid_request')
        || (cause.status === 409 && cause.code === 'conversation_busy')
        || (cause.status === 429 && cause.code === 'chat_busy')
      )) {
        setPosting(false); setLocked(false); remember(original, false);
        setStreamStatus('重答未获准，未创建请求。请检查会话是否忙碌以及授权和索引状态。'); return;
      }
      if (!aborted(cause)) { failure(cause); setPosting(false); setStreamStatus('提交结果待核对，请使用原 key 查询；404 也不证明未提交。不会自动重发。'); } }
  }
  async function lookup(id?: string, fromHistory = false) {
    setQuestionRestoreChoice(null);
    setStaleResearchResponseId(null);
    const recoveryKey = id ? undefined : key.trim();
    if (recoveryKey !== undefined) beginPendingKey(recoveryKey);
    control.cancel(); stream.cancel(); sending.cancel(); setPosting(false); setBusy(true); setError(''); clear();
    const requestRevision = control.revision;
    try {
      const result = await control.get<{ response: ChatResponse }>(id ? responsePath(id) : `${path}/responses/by-key?key=${encodeURIComponent(recoveryKey!)}`);
      receive(result.response, recoveryKey); setStreamStatus(running(result.response) ? '响应仍在运行，尚无已保存输出。可取消或读取持久快照。' : '已按当前资料与授权重新核验响应。');
    } catch (cause) {
      if (!aborted(cause) && fromHistory && id && cause instanceof ApiError && cause.status === 409) {
        clearInvalidatedAnswer();
        setError('');
        setStaleResearchResponseId(id);
        setStreamStatus('原回答与引用已因资料、记忆或授权变化而失效，不再展示；仍可只读核验这条回答的补采回执。恢复问题后请刷新历史，再检查并手动发送。');
      } else {
        failure(cause);
        if (!aborted(cause) && !(cause instanceof ApiError && cause.status === 409)) setStreamStatus('查询未确认提交结果，保留原 key，稍后显式再查；不自动重新 POST。');
      }
    }
    // A superseded request must not unlock controls owned by the newer request.
    finally { if (requestRevision === control.revision) setBusy(false); }
  }
  async function cancel() {
    const value = current.current; if (!value || !running(value)) return;
    control.cancel(); stream.cancel(); sending.cancel(); setPosting(false); setBusy(true); setError('');
    const requestRevision = control.revision;
    try {
      const result = await control.get<{ response: ChatResponse }>(`${responsePath(value.response_id)}/cancel`, {});
      receive(result.response); setStreamStatus('已收到取消回执。已派发调用仍可能收费，请到费用列表核对。');
    } catch (cause) { failure(cause); if (!aborted(cause)) setStreamStatus('取消结果未知，请查询响应状态，不自动重发取消。'); }
    finally { if (requestRevision === control.revision) setBusy(false); }
  }
  async function reconnect() {
    const value = current.current; if (!value) return;
    stream.cancel(); control.cancel(); setBusy(true); setError(''); clear(); setStreamStatus('正在重取持久快照并核对当前资料…');
    const requestRevision = stream.revision;
    try {
      const snapshot = await stream.get<StreamSnapshot>(`${responsePath(value.response_id)}/snapshot`);
      let cursor = position(value.response_id, snapshot.cursor, snapshot.batch_seq, snapshot.text);
      receive(snapshot.response); setBusy(false);
      if (!running(snapshot.response)) { setStreamStatus('已读取持久快照并核验；未模拟 token 生成。'); return; }
      setStreamStatus('已连接持久事件。尚无已保存输出，等待全文验证与落库；这不是逐 token 推理。');
      await stream.stream(`${responsePath(value.response_id)}/events?after=${encodeURIComponent(snapshot.cursor)}`, async (body, signal) => {
        await readEvents(body, signal, (id, event) => { cursor = appendEvent(cursor, id, event); return cursor.terminal; });
      });
      // Revalidate terminal output before exposing text/citations. SSE text alone is never a current citation.
      if (cursor.terminal) {
        const result = await stream.get<{ response: ChatResponse }>(responsePath(value.response_id));
        receive(result.response); setStreamStatus('持久事件已交付，全文与引用已按当前资料核验。');
      } else setStreamStatus('事件连接已结束（最长 30 秒，也可能需要重验授权或资料），未确认终态；请显式重连 / 重取快照。不会重新发送问题。');
    } catch (cause) {
      if (!aborted(cause)) {
        failure(cause); setStreamStatus('事件中断、游标失效或序列有缺口。请显式重取快照恢复，旧正文已清除。'); clear();
        // Preserve the identifier for an explicit recovery after stream transport errors.
        current.current = { ...value, result: null }; setResponse({ ...value, result: null });
      }
    } finally { if (requestRevision === stream.revision) setBusy(false); }
  }
  return <div className="chat-conversation"><div className="section-heading"><h3>{conversation.title}</h3><button disabled={historyBusy} onClick={() => void loadHistory()}>刷新历史</button></div>
    <p className="field-help mono break-word">会话 {conversation.conversation_id}</p>
    {error && <Notice error>{error}</Notice>}
    {historyPausedMessage && <Notice>{historyPausedMessage}</Notice>}
    <details className="chat-history"><summary>会话历史（审计记录，引用未作当前核验）</summary>
      {historyBusy && <p>正在读取历史…</p>}{historyReady && history.length === 0 && <p>还没有历史消息。</p>}
      <ol>{history.map(message => <li key={message.seq}><strong>{message.role === 'user' ? '你' : '助手'} · #{message.seq}</strong><p className="evidence-text">{message.text}</p><button disabled={busy} onClick={() => void lookup(message.response_id, true)}>核验响应 {message.response_id}</button></li>)}</ol>
      {historyReady && after !== null && <button disabled={historyBusy} onClick={() => void loadHistory(after)}>加载更多历史</button>}
    </details>
    {discovery.controls}
    <form onSubmit={send}>
      <label htmlFor="chat-question">你的问题</label>
      <textarea ref={questionInput} id="chat-question" value={question} onChange={event => { const value = event.target.value; setQuestion(value); onDraftChange?.(value); if (questionRestoreWarning) setQuestionRestoreWarning(validText(value) ? '' : '原问题含聊天输入不接受的字符。已保留原文，请编辑后再手动发送。'); }} maxLength={2000} readOnly={locked || posting || busy} aria-busy={posting || busy} placeholder="基于当前主题资料提问…" />
      <p className="field-help">问题最多 2000 字；可用中文、换行和制表，不接受隐形控制字符。</p>
      {questionRestoreWarning && <Notice>{questionRestoreWarning}</Notice>}
      {questionRestoreChoice && <Notice>
        <span>当前已有不同的未发送草稿。你可以保留草稿，也可以替换为补采回执中的问题。</span>
        <span className="inline-controls" role="group" aria-label="补采问题草稿冲突">
          <button type="button" autoFocus onClick={() => { setQuestionRestoreChoice(null); questionInput.current?.focus(); }}>保留草稿</button>
          <button type="button" disabled={!canRestoreQuestion(questionRestoreChoice.responseId)} onClick={() => applyRestoredQuestion(questionRestoreChoice.question, questionRestoreChoice.responseId)}>替换草稿</button>
        </span>
      </Notice>}
      {initialQuestionWaiting && <Notice>{question ? '当前会话已有未发送草稿，已保留原内容。主题概览问题仍未填入；选择一个没有草稿的会话即可继续。' : '当前草稿已清空，主题概览问题仍未填入。'}{!question && initialQuestion && <button type="button" onClick={() => { setQuestion(initialQuestion); onDraftChange?.(initialQuestion); setInitialQuestionWaiting(false); onInitialQuestionApplied?.(); questionInput.current?.focus(); }}>填入主题概览问题</button>}</Notice>}
      <button className="button-primary" disabled={!canSend || !historyReady || !validText(question)} aria-disabled={locked || posting || busy || !!(response && running(response))} aria-busy={posting || busy}>发送问题</button></form>
    <div className="recovery-details"><label htmlFor="chat-key">原响应恢复 key</label><input id="chat-key" maxLength={128} autoComplete="off" value={key} readOnly={locked && !!key} onChange={event => { linkedResponse.current = null; originalKey.current = event.target.value.trim(); setKey(event.target.value); }} placeholder="刷新前请自行记下原 key" /><button disabled={busy || !key.trim()} onClick={() => void lookup()}>按原 key 查询响应</button><p className="field-help">提交前生成 key，仅在内存保留。超时、404 或断开后继续查原 key；刷新后也可从历史找到响应。没有自动 POST 重试。</p></div>
    {streamStatus && <Notice>{streamStatus}</Notice>}
    {response && <div className="chat-response"><p className="field-help">响应 <code>{response.response_id}</code> · 状态 {response.state === 'succeeded' && !response.result ? '待重新核验' : response.state}</p>
      <div className="inline-controls"><button disabled={busy} onClick={() => void lookup(response.response_id)}>核验当前响应</button><button disabled={busy} onClick={() => void reconnect()}>重连 / 重取快照</button>{running(response) && <button disabled={busy} className="button-danger" onClick={() => void cancel()}>取消响应</button>}</div>
      {discovery.panel}
      <ResearchOutcome api={api} topicId={topicId} responseId={response.response_id} responseState={response.state} question={response.question} onReanswer={canSend && historyReady && !historyBusy && !origins.has(response.response_id)
        && (response.result?.status === 'partially_answered' || response.result?.evidence_assessment?.outcome === 'no_candidates')
        && validText(response.question) && normalizedText(response.question) === response.question
        ? (grant, network) => void submit(response.question, `research-reanswer:${response.response_id}:${grant}:${network}`, response) : undefined}
        missingEvidence={response.result?.evidence_assessment?.outcome === 'no_candidates'} onOpenPolicy={onOpenResearch} onOpenSupplement={onOpenSupplement} onIndexed={onIndexed} onRestoreQuestion={restoreQuestion} onRestoreQuestionInvalidated={invalidateQuestionRestore} restoreDisabled={locked || posting || busy || running(response)} />
      {response.state === 'cancelled' && <Notice>响应已取消；取消不代表免收费。</Notice>}
      {response.state === 'failed' && <Notice error>{response.error_code === 'grant_scope_denied' ? '问题或上下文包含未授权的数据类别。请到“模型与授权”核对数据类别（包括新保存的个人或主题记忆），或到“记忆管理”调整记忆，再手动提问。不会自动扩大授权或重发。' : '响应失败，请核对当前资料、授权和费用状态。'}</Notice>}
      {response.state === 'succeeded' && response.result && <ChatResult key={JSON.stringify(response)} api={api} response={response}
        onPlanReading={setPlanReading}
        onInvalidated={cause => {
          if (current.current !== response) return;
          clearInvalidatedAnswer();
          setError(errorMessage(cause));
        }} onOpenMaterials={onOpenMaterials} onOpenSupplement={onOpenSupplement} />}
    </div>}
    {staleResearchResponseId && !response && <div className="chat-response"><p className="field-help">原回答已因资料、记忆或授权变化而失效；此处不显示旧正文或引用，只查询与其绑定的补采回执。</p>
      <ResearchOutcome api={api} topicId={topicId} responseId={staleResearchResponseId} onOpenPolicy={onOpenResearch} onIndexed={onIndexed} onRestoreQuestion={restoreQuestion} onRestoreQuestionInvalidated={invalidateQuestionRestore} restoreDisabled={locked || posting || busy} />
    </div>}
  </div>;
}
