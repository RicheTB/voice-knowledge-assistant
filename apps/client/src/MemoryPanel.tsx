import { useEffect, useState } from 'react';
import type { FormEvent } from 'react';
import { Api, ApiError, aborted, errorMessage } from './api';
import { Notice, useRequests } from './ui';
import { normalizedText, validText } from './chat-contracts';

type Memory = { scope: string; topic_id: string | null; key: string; value: string; version: number };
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
  return <section className="panel"><p className="eyebrow">EXPLICIT MEMORY</p><h2>记忆管理</h2>
    <p className="field-help">仅保存你明确录入的记忆。更正或忘记会使旧问答上下文失效；忘记不等于抹除历史审计。</p>
    <div className="view-tabs" aria-label="记忆范围"><button aria-pressed={!personal} onClick={() => setPersonal(false)}>主题记忆</button><button aria-pressed={personal} onClick={() => setPersonal(true)}>个人记忆</button></div>
    <MemoryScope key={personal ? 'profile' : `topic:${topicId}`} api={api} topicId={personal ? null : topicId} onChanged={onChanged} />
  </section>;
}
function MemoryScope({ api, topicId, onChanged }: { api: Api; topicId: string | null; onChanged: () => void }) {
  const requests = useRequests(api);
  const [memories, setMemories] = useState<Memory[]>([]);
  const [ready, setReady] = useState(false);
  const [busy, setBusy] = useState(false);
  const [uncertain, setUncertain] = useState(false);
  const [error, setError] = useState('');
  const [key, setKey] = useState('');
  const [value, setValue] = useState('');
  const [editing, setEditing] = useState<Memory | null>(null);
  const [forget, setForget] = useState<Memory | null>(null);
  const validKey = /^[\x20-\x7e]{1,128}$/.test(key.trim());
  async function load() {
    requests.cancel(); setReady(false); setError(''); setMemories([]); setForget(null); setEditing(null); setKey(''); setValue('');
    try {
      const result = await requests.get<unknown>(`/v1/memories${topicId === null ? '' : `?topic_id=${encodeURIComponent(topicId)}`}`);
      setMemories(memoryList(result, topicId)); setReady(true); setUncertain(false); setBusy(false);
    } catch (cause) {
      if (!aborted(cause)) {
        // A completed write followed by a failed read must leave GET recovery usable.
        // ready stays false, so the failed read never unlocks another mutation.
        setBusy(false); setError(`${errorMessage(cause)} 请刷新当前记忆核对结果，勿重复提交。`);
      }
    }
  }
  useEffect(() => { void load(); }, []);
  async function mutate(deleting: boolean) {
    setBusy(true); setError('');
    // A lost write receipt can still have advanced context: invalidate before dispatch.
    onChanged();
    const memory = deleting ? forget : editing;
    try {
      await requests.get(`/v1/memories${deleting ? '/delete' : ''}`, {
        topic_id: topicId, key: memory?.key ?? key.trim(), expected_version: memory?.version ?? 0,
        ...(deleting ? {} : { value: normalizedText(value) }),
      });
      await load();
    } catch (cause) {
      if (!aborted(cause)) { setError(`${errorMessage(cause)} 请刷新当前记忆核对结果，勿重复提交。`); setUncertain(true); setBusy(false); }
    }
  }
  function submit(event: FormEvent) { event.preventDefault(); if (validKey && validText(value) && !busy && !uncertain && ready) void mutate(false); }
  return <>
    <div className="section-heading"><h3>{topicId === null ? '个人范围' : '当前主题范围'}</h3><button disabled={busy} onClick={() => void load()}>刷新记忆</button></div>
    {error && <Notice error>{error}</Notice>}{!ready && !error && <Notice>正在读取记忆…</Notice>}
    {ready && memories.length === 0 && <p className="field-help">此范围暂无记忆。</p>}
    <ul className="evidence-list">{memories.map(memory => <li className="evidence-card" key={memory.key}><strong className="break-word">{memory.key}</strong><p className="evidence-text">{memory.value}</p><p className="field-help">版本 {memory.version}</p>
      <button disabled={busy || uncertain} onClick={() => { setEditing(memory); setKey(memory.key); setValue(memory.value); setForget(null); }}>更正 {memory.key}</button>
      <button className="button-danger" disabled={busy || uncertain} onClick={() => setForget(memory)}>忘记 {memory.key}</button>
    </li>)}</ul>
    {forget && <div className="notice notice-error" role="alert"><p>确认忘记“{forget.key}”？旧问答将无法继续作为当前有效结果。</p><button disabled={busy || uncertain} onClick={() => void mutate(true)}>确认忘记</button><button disabled={busy} onClick={() => setForget(null)}>保留记忆</button></div>}
    <form onSubmit={submit}><label htmlFor="memory-key">记忆键</label><input id="memory-key" value={key} disabled={!!editing || busy || uncertain || !ready} onChange={event => setKey(event.target.value)} maxLength={128} placeholder="例如：answer-language" required /><p className="field-help">键使用 1–128 位可打印 ASCII；内容可用中文，最多 2000 字。</p>
      <label htmlFor="memory-value">记忆内容</label><textarea id="memory-value" value={value} disabled={busy || uncertain || !ready} onChange={event => setValue(event.target.value)} maxLength={2000} required />
      <button className="button-primary" disabled={busy || uncertain || !ready || !validKey || !validText(value)}>{editing ? '保存更正' : '明确保存记忆'}</button>
      {editing && <button type="button" disabled={busy} onClick={() => { setEditing(null); setKey(''); setValue(''); }}>取消更正</button>}
    </form>
  </>;
}
