import { useEffect, useRef, useState } from 'react';
import type { FormEvent } from 'react';
import { Api, ApiError, Requests, aborted, errorMessage } from './api';
import { Notice, useRequests } from './ui';
import { normalizedText, validText } from './chat-contracts';

type Memory = { scope: string; topic_id: string | null; key: string; value: string; version: number };
type MemoryWriteState = { requests: Requests; active: boolean; activeScope: string | null; pending: Promise<void> | null; refreshRequired: Set<string>; confirmedWrites: Map<string, Map<string, Memory>>; visibilityEpoch: number; listeners: Set<() => void> };
const memoryWrites = new WeakMap<Api, MemoryWriteState>();
function memoryWriteState(api: Api) {
  let state = memoryWrites.get(api);
  if (!state) { state = { requests: new Requests(api), active: false, activeScope: null, pending: null, refreshRequired: new Set(), confirmedWrites: new Map(), visibilityEpoch: 0, listeners: new Set() }; memoryWrites.set(api, state); }
  return state;
}
const scopeKey = (topicId: string | null) => topicId === null ? 'profile' : `topic:${topicId}`;
function writeReceipt(value: unknown, topicId: string | null, key: string, submittedValue: string, expectedVersion: number): Memory | null {
  if (!value || typeof value !== 'object' || Array.isArray(value) || !('memory' in value)) return null;
  try {
    const [memory] = memoryList({ memories: [(value as { memory: unknown }).memory] }, topicId);
    return memory.key === key && memory.value === submittedValue && memory.version === expectedVersion + 1 ? memory : null;
  } catch { return null; }
}
function memoryList(value: unknown, topicId: string | null): Memory[] {
  const invalid = () => new ApiError(502, 'invalid_response');
  if (!value || typeof value !== 'object' || Array.isArray(value) || Object.keys(value).length !== 1 || !('memories' in value) || !Array.isArray(value.memories)) throw invalid();
  const keys = new Set<string>();
  for (const item of value.memories) {
    if (!item || typeof item !== 'object' || Array.isArray(item) || Object.keys(item).length !== 5 ||
      item.scope !== (topicId === null ? 'profile' : 'topic') || item.topic_id !== topicId ||
      typeof item.key !== 'string' || !/^[\x20-\x7e]{1,128}$/.test(item.key) || keys.has(item.key) ||
      typeof item.value !== 'string' || !validText(item.value) || !Number.isSafeInteger(item.version) || item.version < 1) throw invalid();
    keys.add(item.key);
  }
  return value.memories;
}
export function MemoryPanel({ api, topicId, onChanged }: { api: Api; topicId: string; onChanged: () => void }) {
  const [personal, setPersonal] = useState(false);
  const mutation = memoryWriteState(api);
  const activeScope = personal ? 'profile' : scopeKey(topicId);
  const [scopeWriteBusy, setScopeWriteBusy] = useState(mutation.active);
  const [, setRefreshVersion] = useState(0);
  const scopeRefreshRequired = mutation.refreshRequired.has(activeScope);
  const parentMounted = useRef(true);
  useEffect(() => {
    parentMounted.current = true;
    const sync = () => { setScopeWriteBusy(mutation.active); setRefreshVersion(version => version + 1); };
    mutation.listeners.add(sync);
    return () => { parentMounted.current = false; mutation.listeners.delete(sync); };
  }, [mutation, activeScope]);
  function reportMutationBusy(busy: boolean) {
    mutation.active = busy;
    if (parentMounted.current) setScopeWriteBusy(busy);
    for (const listener of mutation.listeners) listener();
  }
  function reportRefreshRequired(targetScope: string, required: boolean) {
    if (required) mutation.refreshRequired.add(targetScope);
    else mutation.refreshRequired.delete(targetScope);
    for (const listener of mutation.listeners) listener();
  }
  return <section className="panel"><p className="eyebrow">EXPLICIT MEMORY</p><h2>记忆管理</h2>
    <p className="field-help">仅保存你明确录入的记忆。更正或忘记会使旧问答上下文失效；忘记不等于抹除历史审计。</p>
    <p className="field-help">个人记忆可跨你的主题和会话使用；主题记忆仅属于当前主题。记忆是否随问题发送，取决于“模型与授权”的数据类别设置；未授权所需类别时，本次请求会被拒绝。</p>
    <div className="view-tabs" aria-label="记忆范围"><button disabled={scopeWriteBusy} aria-pressed={!personal} onClick={() => setPersonal(false)}>主题记忆</button><button disabled={scopeWriteBusy} aria-pressed={personal} onClick={() => setPersonal(true)}>个人记忆</button></div>
    <MemoryScope key={activeScope} api={api} mutation={mutation} scopeId={activeScope} topicId={personal ? null : topicId} manualRefreshRequired={scopeRefreshRequired} onRefreshRequired={reportRefreshRequired} onChanged={onChanged} onMutationBusy={reportMutationBusy} />
  </section>;
}
function MemoryScope({ api, mutation, scopeId, topicId, manualRefreshRequired, onRefreshRequired, onChanged, onMutationBusy }: { api: Api; mutation: MemoryWriteState; scopeId: string; topicId: string | null; manualRefreshRequired: boolean; onRefreshRequired: (scope: string, required: boolean) => void; onChanged: () => void; onMutationBusy: (busy: boolean) => void }) {
  const reads = useRequests(api);
  const [memories, setMemories] = useState<Memory[]>([]);
  const [ready, setReady] = useState(false);
  const [busy, setBusy] = useState(false);
  const [reading, setReading] = useState(false);
  const [readPaused, setReadPaused] = useState(false);
  const [uncertain, setUncertain] = useState(false);
  const [error, setError] = useState('');
  const [key, setKey] = useState('');
  const [value, setValue] = useState('');
  const [editing, setEditing] = useState<Memory | null>(null);
  const editingRef = useRef<Memory | null>(null);
  const [editingStale, setEditingStale] = useState(false);
  const [forget, setForget] = useState<Memory | null>(null);
  const readInFlight = useRef(false);
  const requireManualRefresh = useRef(manualRefreshRequired);
  requireManualRefresh.current = manualRefreshRequired;
  const mounted = useRef(true);
  const validKey = /^[\x20-\x7e]{1,128}$/.test(key.trim());
  function pauseRead(writeSettled = false) {
    if (document.hidden) { requireManualRefresh.current = true; onRefreshRequired(scopeId, true); }
    setReady(false); setMemories([]); setForget(null); setReadPaused(true);
    if (writeSettled || !mutation.active) setBusy(false);
  }
  async function load(explicit = false) {
    const startedEpoch = mutation.visibilityEpoch;
    if (document.hidden || (requireManualRefresh.current && !explicit)) {
      pauseRead();
      return;
    }
    const pendingWrite = mutation.pending;
    if (mutation.active && pendingWrite) {
      setBusy(true);
      await pendingWrite;
      if (!mounted.current) return;
      if (document.hidden || mutation.visibilityEpoch !== startedEpoch || (requireManualRefresh.current && !explicit)) { pauseRead(true); return; }
      setBusy(false);
    }
    if (readInFlight.current) return;
    reads.cancel();
    const revision = reads.revision;
    readInFlight.current = true;
    setReading(true); setReadPaused(false); setReady(false); setError(''); setMemories([]); setForget(null);
    if (!explicit) { editingRef.current = null; setEditing(null); setEditingStale(false); setKey(''); setValue(''); }
    try {
      const result = await reads.get<unknown>(`/v1/memories${topicId === null ? '' : `?topic_id=${encodeURIComponent(topicId)}`}`);
      if (revision !== reads.revision || !mounted.current) return;
      const loaded = memoryList(result, topicId);
      setMemories(loaded);
      const currentEdit = editingRef.current;
      if (explicit && currentEdit) {
        const current = loaded.find(item => item.key === currentEdit.key);
        const confirmedWrite = mutation.confirmedWrites.get(scopeId)?.get(currentEdit.key);
        const matchesOwnWrite = current && confirmedWrite && current.version === confirmedWrite.version && current.value === confirmedWrite.value;
        if (matchesOwnWrite) { editingRef.current = current; setEditing(current); setEditingStale(false); }
        else setEditingStale(!current || current.version !== currentEdit.version);
      }
      setReady(true); setUncertain(false); setBusy(false); requireManualRefresh.current = false; onRefreshRequired(scopeId, false);
      mutation.confirmedWrites.delete(scopeId);
    } catch (cause) {
      if (revision === reads.revision && mounted.current && !aborted(cause)) {
        // A completed write followed by a failed read must leave GET recovery usable.
        // ready stays false, so the failed read never unlocks another mutation.
        setBusy(false); setError(`${errorMessage(cause)} 请刷新当前记忆核对结果，勿重复提交。`);
      }
    } finally {
      if (revision === reads.revision) { readInFlight.current = false; setReading(false); }
    }
  }
  useEffect(() => {
    mounted.current = true;
    void load();
    const visibility = () => {
      if (!document.hidden) return;
      mutation.visibilityEpoch++;
      requireManualRefresh.current = true;
      onRefreshRequired(scopeId, true);
      reads.cancel();
      readInFlight.current = false;
      setReading(false);
      setReady(false); setMemories([]); setForget(null); setReadPaused(true); setError('');
      if (!mutation.active) setBusy(false);
    };
    document.addEventListener('visibilitychange', visibility);
    return () => { mounted.current = false; readInFlight.current = false; reads.cancel(); document.removeEventListener('visibilitychange', visibility); };
  }, []);
  async function mutate(deleting: boolean) {
    setBusy(true); setError('');
    mutation.activeScope = scopeId;
    onMutationBusy(true);
    // Keep observing visibility for the lifetime of the write, even if this panel unmounts.
    const visibilityWhileWriting = () => {
      if (!document.hidden || !mutation.activeScope) return;
      mutation.visibilityEpoch++;
      mutation.refreshRequired.add(mutation.activeScope);
      for (const listener of mutation.listeners) listener();
    };
    document.addEventListener('visibilitychange', visibilityWhileWriting);
    // A lost write receipt can still have advanced context: invalidate before dispatch.
    onChanged();
    const memory = deleting ? forget : editing;
    try {
      const request = mutation.requests.get(`/v1/memories${deleting ? '/delete' : ''}`, {
        topic_id: topicId, key: memory?.key ?? key.trim(), expected_version: memory?.version ?? 0,
        ...(deleting ? {} : { value: normalizedText(value) }),
      });
      mutation.pending = request.then(() => undefined, () => undefined);
      const result = await request;
      if (!deleting) {
        const submittedKey = memory?.key ?? key.trim();
        const submittedValue = normalizedText(value);
        const expectedVersion = memory?.version ?? 0;
        const receipt = writeReceipt(result, topicId, submittedKey, submittedValue, expectedVersion);
        if (receipt) {
          let writes = mutation.confirmedWrites.get(scopeId);
          if (!writes) { writes = new Map(); mutation.confirmedWrites.set(scopeId, writes); }
          writes.set(receipt.key, receipt);
        }
      }
      if (mounted.current) await load();
    } catch (cause) {
      if (mounted.current && !aborted(cause)) { setError(`${errorMessage(cause)} 请刷新当前记忆核对结果，勿重复提交。`); setUncertain(true); setBusy(false); }
    } finally {
      document.removeEventListener('visibilitychange', visibilityWhileWriting);
      mutation.pending = null;
      mutation.activeScope = null;
      onMutationBusy(false);
      if (mounted.current && !readInFlight.current) setBusy(false);
    }
  }
  function submit(event: FormEvent) { event.preventDefault(); if (validKey && validText(value) && !busy && !uncertain && !editingStale && ready) void mutate(false); }
  return <>
    <div className="section-heading"><h3>{topicId === null ? '个人范围' : '当前主题范围'}</h3><button disabled={busy || reading} onClick={() => void load(true)}>刷新记忆</button></div>
    {error && <Notice error>{error}</Notice>}
    <p className="field-help" role="status" aria-live="polite" aria-atomic="true">{reading ? '正在读取记忆…' : readPaused ? '页面进入后台后已暂停记忆读取；返回后请手动刷新以核对当前记忆。' : ready && memories.length === 0 ? '此范围暂无记忆。' : ''}</p>
    {editingStale && <Notice error>此记忆已在其他位置更新。你的草稿仍保留，但不能用旧版本覆盖；请取消更正或从当前列表重新选择。</Notice>}
    <ul className="evidence-list">{memories.map(memory => <li className="evidence-card" key={memory.key}><strong className="break-word">{memory.key}</strong><p className="evidence-text">{memory.value}</p><p className="field-help">版本 {memory.version}</p>
      <button disabled={busy || uncertain || !ready} onClick={() => { editingRef.current = memory; setEditing(memory); setEditingStale(false); setKey(memory.key); setValue(memory.value); setForget(null); }}>更正 {memory.key}</button>
      <button className="button-danger" disabled={busy || uncertain || !ready} onClick={() => setForget(memory)}>忘记 {memory.key}</button>
    </li>)}</ul>
    {forget && <div className="notice notice-error" role="alert"><p>确认忘记“{forget.key}”？旧问答将无法继续作为当前有效结果。</p><button disabled={busy || uncertain || !ready} onClick={() => void mutate(true)}>确认忘记</button><button disabled={busy} onClick={() => setForget(null)}>保留记忆</button></div>}
    <form onSubmit={submit}><label htmlFor="memory-key">记忆键</label><input id="memory-key" value={key} disabled={!!editing || busy || uncertain || !ready} onChange={event => setKey(event.target.value)} maxLength={128} placeholder="例如：answer-language" required /><p className="field-help">键使用 1–128 位可打印 ASCII；内容可用中文，最多 2000 字。</p>
      <label htmlFor="memory-value">记忆内容</label><textarea id="memory-value" value={value} disabled={busy || uncertain || !ready} onChange={event => setValue(event.target.value)} maxLength={2000} required />
      <button className="button-primary" disabled={busy || uncertain || editingStale || !ready || !validKey || !validText(value)}>{editing ? '保存更正' : '明确保存记忆'}</button>
      {editing && <button type="button" disabled={busy} onClick={() => { editingRef.current = null; setEditing(null); setEditingStale(false); setKey(''); setValue(''); }}>取消更正</button>}
    </form>
  </>;
}
