import { useEffect, useState } from 'react';
import type { FormEvent } from 'react';
import { Api, aborted, errorMessage, outcomeUnknown } from './api';
import { identifier } from './contracts';
import type { Topic } from './contracts';
import { Empty, Notice, useRequests } from './ui';

type Props = { api: Api; refreshVersion: number; selected?: string; onSelect: (topic: Topic) => void };
export function Topics({ api, selected, onSelect, refreshVersion }: Props) {
  const requests = useRequests(api);
  const createRequests = useRequests(api);
  const [topics, setTopics] = useState<Topic[]>([]);
  const [after, setAfter] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [creating, setCreating] = useState(false);
  const [createError, setCreateError] = useState('');
  const [id, setId] = useState(() => `topic-${crypto.randomUUID()}`);
  const [uncertain, setUncertain] = useState(false);
  const [name, setName] = useState('');
  const [open, setOpen] = useState(false);
  async function load(next?: string) {
    requests.cancel(); setLoading(true); setError('');
    if (!next) { setTopics([]); setAfter(null); }
    try {
      const result = await requests.get<{ topics: Topic[]; next_after: string | null }>(`/v1/topics${next ? `?after=${encodeURIComponent(next)}` : ''}`);
      setTopics(previous => next ? [...previous, ...result.topics.filter(topic => !previous.some(item => item.topic_id === topic.topic_id))] : result.topics);
      setAfter(result.next_after); setLoading(false);
      const confirmed = result.topics.find(topic => topic.topic_id === id);
      if (uncertain && confirmed) {
        onSelect(confirmed); setUncertain(false); setCreateError(''); setOpen(false);
        setId(`topic-${crypto.randomUUID()}`); setName('');
      }
    } catch (cause) { if (!aborted(cause)) { setError(errorMessage(cause)); setLoading(false); } }
  }
  useEffect(() => { void load(); }, [refreshVersion]); // Refresh after a task publishes new facts.
  const validName = name.trim().normalize('NFC');
  const valid = identifier.test(id) && Array.from(validName).length >= 1 && Array.from(validName).length <= 80 && !/\p{C}/u.test(validName);
  async function create(event: FormEvent) {
    event.preventDefault(); if (!valid || creating || uncertain) return;
    setCreating(true); setCreateError('');
    try {
      const result = await createRequests.get<{ topic: Topic }>('/v1/topics', { topic_id: id, name: validName });
      onSelect(result.topic); setId(`topic-${crypto.randomUUID()}`); setName(''); setOpen(false); setCreating(false); void load();
    } catch (cause) {
      if (!aborted(cause)) {
        setCreateError(`${errorMessage(cause)}${outcomeUnknown(cause) ? ` 创建结果未知，请先刷新目录查找主题 ID：${id}；未自动重发。` : ''}`);
        setUncertain(outcomeUnknown(cause)); setCreating(false);
      }
    }
  }
  return <aside className="sidebar" aria-label="主题目录"><div className="section-heading"><div><p className="eyebrow">LIBRARY</p><h2>主题目录</h2></div><button className="button-quiet" onClick={() => void load()} disabled={loading}>刷新</button></div>
    <button className="button-outline full" aria-expanded={open} onClick={() => setOpen(!open)}>＋ 创建主题</button>
    {open && <form className="create-form" onSubmit={create}><label htmlFor="topic-name">主题名称</label><input id="topic-name" disabled={creating || uncertain} value={name} onChange={event => setName(event.target.value)} placeholder="例如：产品研究" required /><p className="field-help">名称 1–80 字，请使用常规可见文字。</p><details className="advanced-topic"><summary>高级选项 · 主题 ID</summary><label htmlFor="topic-id">主题 ID（可选编辑）</label><input id="topic-id" disabled={creating || uncertain} value={id} onChange={event => setId(event.target.value)} maxLength={128} placeholder="例如：product-research" autoCapitalize="off" spellCheck={false} required aria-describedby="topic-id-help" /><p id="topic-id-help" className="field-help">1–128 位 ASCII 字母、数字、点、下划线或连字符；首位为字母或数字。复制此 ID 可在创建结果未知时确认原主题。</p></details><button className="button-primary full" disabled={!valid || creating || uncertain}>{creating ? '创建中…' : uncertain ? '请先刷新目录确认结果' : '创建并打开'}</button>{createError && <Notice error>{createError}</Notice>}</form>}
    {error && <Notice error>{error}</Notice>}
    <nav className="topic-list" aria-label="选择主题">{topics.map(topic => <button className={`topic-button ${selected === topic.topic_id ? 'is-selected' : ''}`} key={topic.topic_id} onClick={() => onSelect(topic)} aria-current={selected === topic.topic_id ? 'page' : undefined}><span className="topic-icon" aria-hidden="true">▤</span><span className="topic-copy"><strong>{topic.name}</strong><span className="topic-id">{topic.topic_id}</span><span className="topic-meta">{topic.source_count} 个来源 · {topic.indexed ? '已有索引' : '待建索引'}</span></span></button>)}</nav>
    {loading && <Notice>正在读取主题目录…</Notice>}
    {!loading && !error && topics.length === 0 && <Empty>还没有主题。先为你的资料建立一个空间。</Empty>}
    {after && <button className="button-quiet full" disabled={loading} onClick={() => void load(after)}>加载下一页（每页 50 条）</button>}
    <p className="sidebar-note">主题与任务保存在本机。退出只清空页面，不会取消服务端任务。</p>
  </aside>;
}
