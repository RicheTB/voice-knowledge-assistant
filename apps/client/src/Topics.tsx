import { WebDiscovery } from './WebDiscovery';
import { useEffect, useState } from 'react';
import type { FormEvent } from 'react';
import { Api, ApiError, aborted, errorMessage, outcomeUnknown } from './api';
import { identifier } from './contracts';
import type { Topic } from './contracts';
import { parseAllowedHosts, parseTargets, specifiedUrl } from './source-contracts';
import { Empty, Notice, useRequests } from './ui';
import { appendTrialTarget, TrialDiscovery } from './TrialDiscovery';

type SelectionReason = 'directory' | 'create' | 'recovery';
type Props = { api: Api; refreshVersion: number; selected?: string; onSelect: (topic: Topic, reason: SelectionReason, initialUrls?: string) => void };
export function Topics({ api, selected, onSelect, refreshVersion }: Props) {
  const trialDiscoveryEnabled = !!document.querySelector('.vka-trial-banner[data-vka-discovery="trial_catalog_v1"]');
  const requests = useRequests(api);
  const createRequests = useRequests(api);
  const [topics, setTopics] = useState<Topic[]>([]);
  const [after, setAfter] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [creating, setCreating] = useState(false);
  const [createError, setCreateError] = useState('');
  const [id, setId] = useState(() => `topic-${crypto.randomUUID()}`);
  const [uncertain, setUncertain] = useState(false);
  const [name, setName] = useState('');
  const [open, setOpen] = useState(false);
  const [collectionMode, setCollectionMode] = useState<'local_only' | 'progressive'>('local_only');
  const [hosts, setHosts] = useState('');
  const [initialUrls, setInitialUrls] = useState('');
  const [ttl, setTtl] = useState('');
  const [consent, setConsent] = useState(false);
  function clearDraft() {
    setId(`topic-${crypto.randomUUID()}`); setName(''); setCollectionMode('local_only'); setHosts(''); setInitialUrls(''); setTtl(''); setConsent(false);
  }
  async function load(next?: string) {
    requests.cancel(); setLoading(true); setError('');
    if (!next) { setTopics([]); setAfter(null); }
    try {
      const result = await requests.get<{ topics: Topic[]; next_after: string | null }>(`/v1/topics${next ? `?after=${encodeURIComponent(next)}` : ''}`);
      setTopics(previous => next ? [...previous, ...result.topics.filter(topic => !previous.some(item => item.topic_id === topic.topic_id))] : result.topics);
      setAfter(result.next_after); setLoading(false);
      const confirmed = result.topics.find(topic => topic.topic_id === id);
      if (uncertain && confirmed) {
        if (confirmed.name.normalize('NFC').trim() === name.trim().normalize('NFC')) {
          onSelect(confirmed, 'recovery', initialUrls.trim() ? initialUrls : undefined); setUncertain(false); setCreateError(''); setOpen(false);
          clearDraft();
        } else {
          setUncertain(false);
          setCreateError('此主题 ID 已用于其他名称，未确认本次创建。草稿已保留；请修改主题 ID，或从目录中选择已有主题。');
        }
      }
    } catch (cause) { if (!aborted(cause)) { setError(errorMessage(cause)); setLoading(false); } }
  }
  useEffect(() => { void load(); }, [refreshVersion]); // Refresh after a task publishes new facts.
  const validName = name.trim().normalize('NFC');
  const validIdentity = identifier.test(id) && Array.from(validName).length >= 1 && Array.from(validName).length <= 80 && !/\p{C}/u.test(validName);
  const allowedHosts = parseAllowedHosts(hosts);
  const initialTargets = initialUrls.trim() ? parseTargets(initialUrls) : [];
  const initialUrlsValid = collectionMode !== 'progressive' || !initialUrls.trim() || !!initialTargets && initialTargets.length <= 3 && initialTargets.every(target => allowedHosts?.includes(specifiedUrl(target.url) ?? '') ?? false);
  const validTtl = /^[1-9]\d{0,4}$/.test(ttl) && Number(ttl) <= 86400;
  const validCollection = collectionMode === 'local_only' || (allowedHosts !== null && validTtl && consent && initialUrlsValid);
  const valid = validIdentity && validCollection;
  async function create(event: FormEvent) {
    event.preventDefault(); if (!valid || creating || uncertain) return;
    setCreating(true); setCreateError('');
    try {
      const body = collectionMode === 'progressive'
        ? { topic_id: id, name: validName, collection_mode: collectionMode, allowed_hosts: allowedHosts, ttl_seconds: Number(ttl), consent: true }
        : { topic_id: id, name: validName };
      const result = await createRequests.get<{ topic: Topic }>('/v1/topics', body);
      onSelect(result.topic, 'create', initialUrls.trim() ? initialUrls : undefined); clearDraft(); setOpen(false); setCreating(false); void load();
    } catch (cause) {
      if (!aborted(cause)) {
        const message = collectionMode === 'progressive' && cause instanceof ApiError && cause.status === 404
          ? '当前服务未启用网页采集；没有创建主题或保存网页授权。可先选择“仅使用本机资料”，或启用网页采集后再试。'
          : errorMessage(cause);
        setCreateError(`${message}${outcomeUnknown(cause) ? ` 创建结果未知，请先刷新目录查找主题 ID：${id}；未自动重发。` : ''}`);
        setUncertain(outcomeUnknown(cause)); setCreating(false);
      }
    }
  }
  return <aside className="sidebar" aria-label="主题目录"><div className="section-heading"><div><p className="eyebrow">LIBRARY</p><h2>主题目录</h2></div><button className="button-quiet" onClick={() => void load()} disabled={loading}>刷新</button></div>
    <button className="button-outline full" aria-expanded={open} onClick={() => setOpen(!open)}>＋ 创建主题</button>
    {open && <form className="create-form" onSubmit={create}><label htmlFor="topic-name">主题名称</label><input id="topic-name" disabled={creating || uncertain} value={name} onChange={event => setName(event.target.value)} placeholder="例如：产品研究" required /><p className="field-help">名称 1–80 字，请使用常规可见文字。</p>
      <label htmlFor="topic-collection-mode">资料采集模式</label><select id="topic-collection-mode" disabled={creating || uncertain} value={collectionMode} onChange={event => { const next = event.target.value === 'progressive' ? 'progressive' : 'local_only'; setCollectionMode(next); setConsent(false); if (next === 'local_only') setInitialUrls(''); }}><option value="local_only">仅使用本机资料</option><option value="progressive">渐进式网页采集</option></select>
      <p className="field-help">渐进模式只保存你明确指定的主机和有效期。创建主题不会访问网站或启动采集；之后仍须填写具体 HTTPS 网址并单独提交，不会自动搜索或发现网址。</p>
      {collectionMode === 'progressive' && <div className="topic-collection-scope"><label htmlFor="topic-allowed-hosts">允许连接的精确主机（每行一个，1–20 个）</label><textarea id="topic-allowed-hosts" disabled={creating || uncertain} value={hosts} maxLength={6000} onChange={event => { setHosts(event.target.value); setConsent(false); }} placeholder="docs.example.org" aria-describedby="topic-hosts-help" />
        <p id="topic-hosts-help" className="field-help">只填主机名，不含协议、路径、端口或通配符；子域与重定向主机须分别列出。主机将规范化并检查重复。</p>{hosts && !allowedHosts && <Notice error>请输入 1–20 个唯一的精确主机名，不要填写网址、端口、IP 或通配符。</Notice>}
        <label htmlFor="topic-collection-ttl">授权有效秒数（1–86400）</label><input id="topic-collection-ttl" disabled={creating || uncertain} inputMode="numeric" value={ttl} maxLength={5} onChange={event => { setTtl(event.target.value); setConsent(false); }} placeholder="例如 600" aria-describedby="topic-ttl-help" />
        <p id="topic-ttl-help" className="field-help">授权到期后，网页采集会停止，除非你再次明确授权。</p>
        <label htmlFor="topic-initial-urls">首次浅采集网址（可选；每行：来源 ID 空格 HTTPS URL，最多 3 行）</label><textarea id="topic-initial-urls" disabled={creating || uncertain} value={initialUrls} maxLength={7000} onChange={event => { setInitialUrls(event.target.value); setConsent(false); }} placeholder="overview-01 https://docs.example.org/guide" aria-describedby="topic-initial-urls-help" />
        <p id="topic-initial-urls-help" className="field-help">只预填你列出的页面，不搜索、不跟随页面链接。创建主题时不会访问网址；创建后请复核页面中的目标，再主动点击“开始首次浅采集”。</p>
        {!trialDiscoveryEnabled && name.trim() && <details>
          <summary>按主题查找首次采集网址</summary>
          <WebDiscovery api={api} topicId={id} initialTopic={name.trim()} urls={initialUrls}
            disabled={creating || uncertain || (parseTargets(initialUrls)?.length ?? 0) >= 3}
            onAdd={candidate => {
              const next = appendTrialTarget(initialUrls, candidate, 3);
              if (!next) return;
              setInitialUrls(next); setConsent(false);
              const host = specifiedUrl(candidate.url);
              if (host && !hosts.split(/\s+/).includes(host)) setHosts((hosts.trim() + '\n' + host).trim());
            }} />
          <p>添加候选会填入主机和网址草稿。移除网址后请复核主机列表，确认范围后再授权。</p>
        </details>}
        {trialDiscoveryEnabled && <TrialDiscovery api={api} disabled={creating || uncertain} mode="initial" maxSources={3} urls={initialUrls} onAdd={candidate => { setInitialUrls(current => appendTrialTarget(current, candidate, 3) ?? current); setConsent(false); }} />}
        {initialUrls.trim() && (!initialTargets || !initialUrlsValid) && <Notice error>请填写 1–3 个来源 ID 与 HTTPS 网址，且每个网址主机必须已列入上方精确授权主机。</Notice>}
        <label className="source-consent"><input type="checkbox" disabled={creating || uncertain} checked={consent} onChange={event => setConsent(event.target.checked)} />我明确同意在上述期限内连接这些主机，仅访问我之后指定的公开 HTTPS 网址</label>
        <p className="field-help">仅当主题 ID 和名称都匹配时才会打开已有主题；系统会读取并显示已保存的采集授权，不会应用本次请求中的新授权。若名称不同，服务端会返回冲突；旧版未命名主题可在首次命名时补上名称。</p>
      </div>}
      <details className="advanced-topic"><summary>高级选项 · 主题 ID</summary><label htmlFor="topic-id">主题 ID（可选编辑）</label><input id="topic-id" disabled={creating || uncertain} value={id} onChange={event => { setId(event.target.value); setConsent(false); }} maxLength={128} placeholder="例如：product-research" autoCapitalize="off" spellCheck={false} required aria-describedby="topic-id-help" /><p id="topic-id-help" className="field-help">1–128 位 ASCII 字母、数字、点、下划线或连字符；首位为字母或数字。复制此 ID 可在创建结果未知时确认原主题。</p></details>
      <button className="button-primary full" disabled={!valid || creating || uncertain}>{creating ? '创建中…' : uncertain ? '请先刷新目录确认结果' : initialUrls.trim() ? '创建主题并准备首次浅采集' : '创建并打开'}</button>{createError && <Notice error>{createError}</Notice>}</form>}
    {error && <Notice error>{error}</Notice>}
    <nav className="topic-list" aria-label="选择主题">{topics.map(topic => <button className={`topic-button ${selected === topic.topic_id ? 'is-selected' : ''}`} key={topic.topic_id} onClick={() => onSelect(topic, 'directory')} aria-current={selected === topic.topic_id ? 'page' : undefined}><span className="topic-icon" aria-hidden="true">▤</span><span className="topic-copy"><strong>{topic.name}</strong><span className="topic-id">{topic.topic_id}</span><span className="topic-meta">{topic.source_count} 个来源 · {topic.indexed ? '已有索引' : '待建索引'}</span></span></button>)}</nav>
    {loading && <Notice>正在读取主题目录…</Notice>}
    {!loading && !error && topics.length === 0 && <Empty status>还没有主题。先为你的资料建立一个空间。</Empty>}
    {after && <button className="button-quiet full" disabled={loading} onClick={() => void load(after)}>加载下一页（每页 50 条）</button>}
    <p className="sidebar-note">主题与任务保存在本机。退出只清空页面，不会取消服务端任务。</p>
  </aside>;
}
