import { useEffect, useRef, useState } from 'react';
import { Api, aborted, errorMessage } from './api';
import type { Source, Topic } from './contracts';
import { topicPath } from './contracts';
import { ImportPanel } from './ImportPanel';
import { Jobs } from './Jobs';
import { SearchPanel } from './SearchPanel';
import { Notice, useRequests } from './ui';
import { ChatPanel } from './ChatPanel';
import { ChatSettings } from './ChatSettings';
import { MemoryPanel } from './MemoryPanel';
import { KnowledgePanel } from './KnowledgePanel';
import { SourcePanel } from './SourcePanel';
import { MaterialRemoval } from './MaterialRemoval';
import type { ChatRecovery } from './chat-contracts';
import { PrivacyPanel } from './PrivacyPanel';
import { privacySession } from './privacy-contracts';
import { ResearchPanel } from './ResearchPanel';
import { envelope, isPolicy, sourceError } from './source-contracts';
import type { CollectionPolicy } from './source-contracts';

type Props = {
  api: Api; topic: Topic; recoveryKey: string; rememberKey: (key: string) => void; onFactsChanged: () => void; onRefreshPolicy?: () => void; policyRefreshVersion?: number; initialCollectionUrls?: string; initialCollectionTaskKey?: string; onInitialCollectionSubmitted?: (key: string) => void; onClearInitialCollectionTaskKey?: () => void;
};
const FIRST_COLLECTION_OVERVIEW_QUESTION = '请概览当前主题已索引的资料，列出1–3条有来源支持的要点，每条附引用；再简要列出资料尚未说明的问题。只依据当前资料，不要推断。';
export function Workspace(props: Props) {
  return <ConnectedWorkspace key={`${privacySession(props.api).id}:${props.topic.topic_id}`} {...props} />;
}
function ConnectedWorkspace({ api, topic, recoveryKey, rememberKey, onFactsChanged, onRefreshPolicy, policyRefreshVersion = 0, initialCollectionUrls, initialCollectionTaskKey = '', onInitialCollectionSubmitted, onClearInitialCollectionTaskKey }: Props) {
  const sourceReads = useRequests(api);
  const sourceReadGeneration = useRef(0);
  const activeSourceRead = useRef<number | null>(null);
  const sourceReadNeedsFollowUp = useRef(false);
  const sourceReadRequiresRefresh = useRef(document.hidden);
  const [sourceReadRecoveryRequired, setSourceReadRecoveryRequired] = useState(document.hidden);
  const [pageHidden, setPageHidden] = useState(document.hidden);
  const [sources, setSources] = useState<Source[]>([]);
  const [hasMore, setHasMore] = useState(false);
  const [sourceLoading, setSourceLoading] = useState(true);
  const [sourceError, setSourceError] = useState('');
  const [jobsVersion, setJobsVersion] = useState(0);
  const [advancedImport, setAdvancedImport] = useState(!!recoveryKey);
  const [searchVersion, setSearchVersion] = useState(0);
  const [privacyLocked, setPrivacyLocked] = useState(() => privacySession(api).attempts.has(topic.topic_id));
  const [view, setView] = useState(privacyLocked ? 'privacy' : 'materials');
  const [supplementUrl, setSupplementUrl] = useState('');
  const [supplementQuestion, setSupplementQuestion] = useState('');
  const [overviewQuestion, setOverviewQuestion] = useState('');
  const [chatDrafts, setChatDrafts] = useState<Record<string, string>>({});
  const [supplementGap, setSupplementGap] = useState<'conflicting_evidence' | 'missing_evidence' | undefined>();
  const [chatRecovery, setChatRecovery] = useState<ChatRecovery>({});
  const [policySnapshot, setPolicySnapshot] = useState<{ version: number; policy: CollectionPolicy | null } | null>(null);
  function clearContent(requireExplicitSourceRefresh = sourceReadRequiresRefresh.current) {
    sourceReadGeneration.current++;
    activeSourceRead.current = null; sourceReadNeedsFollowUp.current = false;
    sourceReads.cancel(); sourceReadRequiresRefresh.current = requireExplicitSourceRefresh; setSourceReadRecoveryRequired(requireExplicitSourceRefresh);
    setSources([]); setSourceLoading(false); setSourceError(''); setHasMore(false);
    setChatRecovery({}); setChatDrafts({}); setSupplementUrl(''); setSupplementQuestion(''); setSupplementGap(undefined); setOverviewQuestion(''); onClearInitialCollectionTaskKey?.(); setSearchVersion(value => value + 1);
  }
  function openView(next: string) {
    if (privacyLocked && next !== 'privacy') return;
    if (next === 'privacy') clearContent();
    if (next === 'supplement' && view !== 'supplement') { setSupplementUrl(''); setSupplementQuestion(''); setSupplementGap(undefined); }
    setView(next);
    if (next === 'materials' && view !== 'materials') void loadSources();
  }
  function forgetConversation(id: string) {
    setChatRecovery(previous => {
      const next = { ...previous }; delete next[id]; return next;
    });
  }
  function refreshIndexedSources(explicit = false) {
    setSearchVersion(value => value + 1);
    void loadSources(explicit);
    onFactsChanged();
  }
  function sourcesChanged() {
    setJobsVersion(value => value + 1);
    refreshIndexedSources();
  }
  function prepareOverview() { setOverviewQuestion(FIRST_COLLECTION_OVERVIEW_QUESTION); setView('chat'); }
  async function loadSources(explicit = false) {
    if (document.hidden || (sourceReadRequiresRefresh.current && !explicit)) {
      if (document.hidden) {
        sourceReadRequiresRefresh.current = true; setSourceReadRecoveryRequired(true);
        setSources([]); setHasMore(false); setSourceLoading(false); setSourceError('');
      } else if (activeSourceRead.current !== null) sourceReadNeedsFollowUp.current = true;
      return;
    }
    sourceReads.cancel();
    const generation = ++sourceReadGeneration.current;
    activeSourceRead.current = generation; sourceReadNeedsFollowUp.current = false;
    setSourceLoading(true); setSourceError('');
    try {
      const result = await sourceReads.get<{ sources: Source[]; has_more: boolean }>(`${topicPath(topic.topic_id)}/sources`);
      if (generation !== sourceReadGeneration.current || document.hidden) return;
      setSources(result.sources); setHasMore(result.has_more);
      sourceReadRequiresRefresh.current = false; setSourceReadRecoveryRequired(false);
    } catch (cause) {
      if (generation !== sourceReadGeneration.current || aborted(cause)) return;
      setSources([]); setHasMore(false); setSourceError(errorMessage(cause));
      sourceReadRequiresRefresh.current = true; setSourceReadRecoveryRequired(true);
    } finally {
      if (generation === sourceReadGeneration.current && !document.hidden) {
        if (activeSourceRead.current === generation) activeSourceRead.current = null;
        setSourceLoading(false);
        if (sourceReadNeedsFollowUp.current) {
          sourceReadNeedsFollowUp.current = false;
          void loadSources(true);
        }
      }
    }
  }
  useEffect(() => {
    const visibility = () => {
      const hidden = document.hidden;
      setPageHidden(hidden);
      if (!hidden) return;
      sourceReadGeneration.current++;
      activeSourceRead.current = null; sourceReadNeedsFollowUp.current = false;
      sourceReads.cancel(); sourceReadRequiresRefresh.current = true; setSourceReadRecoveryRequired(true);
      setSources([]); setHasMore(false); setSourceError(''); setSourceLoading(false);
    };
    document.addEventListener('visibilitychange', visibility);
    if (document.hidden) visibility(); else if (!privacyLocked) void loadSources();
    return () => { sourceReadGeneration.current++; sourceReads.cancel(); document.removeEventListener('visibilitychange', visibility); };
  }, []);
  useEffect(() => { if (recoveryKey) setAdvancedImport(true); }, [recoveryKey]);
  const sourcesReady = !sourceLoading && !sourceError && !sourceReadRecoveryRequired;
  return <section className="workspace-content" aria-label={privacyLocked ? '隐私清除回执工作区' : `${topic.name}工作区`}><div className="workspace-heading"><div><p className="eyebrow">TOPIC WORKSPACE</p><h1>{privacyLocked ? '隐私清除回执' : topic.name}</h1><p className="muted mono">{topic.topic_id}</p></div><span className="pill">采集资料 → 本机索引 → 原文证据</span></div>
    <nav className="view-tabs" aria-label="主题工作视图">{[['materials', '资料与检索'], ['supplement', '问题补采'], ['research', '自动补采'], ['chat', '会话与聊天'], ['knowledge', '知识审核'], ['memory', '记忆管理'], ['settings', '模型与授权'], ['privacy', '主题隐私清除']].map(([id, label]) => <button key={id} disabled={privacyLocked && id !== 'privacy'} aria-pressed={view === id} onClick={() => openView(id)}>{label}</button>)}</nav>
    <ReplayedPolicyStatus api={api} topicId={topic.topic_id} refreshVersion={policyRefreshVersion} enabled={!privacyLocked && view !== 'materials' && view !== 'supplement'} onSnapshot={setPolicySnapshot} />
    {view === 'privacy' && <PrivacyPanel api={api} topicId={topic.topic_id} onStart={() => { clearContent(true); setPrivacyLocked(true); }} onPurged={() => { setPrivacyLocked(true); onFactsChanged(); }} />}
    {view === 'chat' && <ChatPanel onIndexed={sourcesChanged} api={api} topicId={topic.topic_id} recovery={chatRecovery} drafts={chatDrafts} onDraftChange={(id, value) => setChatDrafts(previous => ({ ...previous, [id]: value }))} forgetConversation={forgetConversation} remember={(id, key, pending) => setChatRecovery(previous => ({ ...previous, [id]: { key, pending } }))} initialQuestion={overviewQuestion} onInitialQuestionApplied={() => setOverviewQuestion('')} onOpenResearch={() => setView('research')} onOpenMaterials={() => openView('materials')} onOpenSupplement={(question, gap, url) => { setSupplementUrl(url ?? ''); setSupplementQuestion(question); setSupplementGap(gap); setView('supplement'); }} />}
    {view === 'research' && <ResearchPanel onIndexed={sourcesChanged} api={api} topicId={topic.topic_id} policyRefreshVersion={policyRefreshVersion} refreshedSourcePolicyVersion={policySnapshot?.version ?? null} refreshedSourcePolicy={policySnapshot?.policy ?? null} onRefreshSourcePolicy={onRefreshPolicy} />}
    {view === 'supplement' && <SourcePanel api={api} topicId={topic.topic_id} policyRefreshVersion={policyRefreshVersion} initialKind="supplement" initialSupplementUrl={supplementUrl} initialQuestion={supplementQuestion} initialGapKind={supplementGap} onFactsChanged={sourcesChanged} onOpenChat={() => setView('chat')} />}
    {view === 'knowledge' && <KnowledgePanel api={api} topicId={topic.topic_id} />}
    {view === 'memory' && <MemoryPanel api={api} topicId={topic.topic_id} onChanged={onFactsChanged} />}
    {view === 'settings' && <ChatSettings api={api} topicId={topic.topic_id} onChanged={onFactsChanged} />}
    {view === 'materials' && <><div className="workflow-note"><strong>先整理，再检索。</strong><span>采集指定资料，等待索引完成后检索候选；在使用证据前重新核验。</span></div>
    <div className="section-heading"><div><p className="eyebrow">SOURCE SNAPSHOT</p><h2>当前来源</h2></div><button className="button-quiet" disabled={sourceLoading || pageHidden} onClick={() => refreshIndexedSources(true)}>刷新来源</button></div>
    {sourceLoading && <Notice>正在读取当前来源…完整导入和来源移除暂不可用。</Notice>}
    {sourceError && <Notice error>{sourceError} 请点击“刷新来源”重试；刷新成功前，完整导入和来源移除保持锁定。</Notice>}
    {sourceReadRecoveryRequired && !sourceError && !sourceLoading && <Notice>来源列表需要重新核对。刷新完成前，完整导入和来源移除保持锁定。</Notice>}
    {sourcesReady && <p className="field-help" role={hasMore && sources.length === 0 ? 'alert' : 'status'}>{sources.length === 0 ? hasMore ? '来源列表不完整，无法确认主题是否为空；请刷新来源后重新核对。' : '当前主题暂无来源。添加本机资料或经授权的网址，等待索引完成后即可检索。' : `当前已核对 ${sources.length} 个来源${hasMore ? '；主题还有更多来源未显示。' : '。'}`}</p>}
    <div className="workbench-jumps"><a href="#workspace-upload">添加资料</a><a href="#workspace-search">跳到检索</a></div>
    <div className="workbench"><div className="materials-column"><div className="upload-slot" id="workspace-upload" tabIndex={-1}><SourcePanel api={api} topicId={topic.topic_id} policyRefreshVersion={policyRefreshVersion} topicName={topic.name} initialKind={initialCollectionUrls ? 'urls' : undefined} initialUrls={initialCollectionUrls} initialCollectionTaskKey={initialCollectionTaskKey} onInitialCollectionSubmitted={key => onInitialCollectionSubmitted?.(key)} onFactsChanged={sourcesChanged} onOpenChat={() => setView('chat')} onPrepareOverview={prepareOverview} /></div><details className="advanced-import" open={advancedImport} onToggle={event => setAdvancedImport(event.currentTarget.open)}><summary>高级操作：完整 TXT / Markdown 快照导入</summary><section className="panel" aria-labelledby="import-title"><div className="section-heading"><div><p className="eyebrow">01 / MATERIALS</p><h2 id="import-title">高级完整快照 · TXT / Markdown</h2></div></div>
      <ImportPanel api={api} topicId={topic.topic_id} sources={sources} sourcesReady={sourcesReady} hasMore={hasMore} recoveryKey={recoveryKey} rememberKey={rememberKey} onJob={() => { setJobsVersion(value => value + 1); void loadSources(); }} />
    </section></details><MaterialRemoval api={api} topicId={topic.topic_id} sources={sources} sourcesReady={sourcesReady} hasMore={hasMore} onStart={() => setSearchVersion(value => value + 1)} onChanged={sourcesChanged} /><Jobs api={api} topicId={topic.topic_id} refreshVersion={jobsVersion} onSuccess={refreshIndexedSources} /></div>
    <div className="search-slot" id="workspace-search" tabIndex={-1}><SearchPanel key={searchVersion} api={api} topicId={topic.topic_id} /></div>
    </div></>}
  </section>;
}

function ReplayedPolicyStatus({ api, topicId, refreshVersion, enabled, onSnapshot }: { api: Api; topicId: string; refreshVersion: number; enabled: boolean; onSnapshot: (snapshot: { version: number; policy: CollectionPolicy | null }) => void }) {
  const requests = useRequests(api);
  const [policy, setPolicy] = useState<CollectionPolicy | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const loadedVersion = useRef<number | null>(null);
  const generation = useRef(0);
  const [, tick] = useState(0);
  const [pageHidden, setPageHidden] = useState(document.hidden);
  const networkLive = !!policy && policy.mode === 'progressive' && policy.network_authorized && !!policy.expires_at && Date.parse(policy.expires_at) > Date.now();
  useEffect(() => {
    if (document.hidden) {
      generation.current++;
      requests.cancel();
      loadedVersion.current = null;
      setPolicy(null); setError(''); setLoading(false);
      onSnapshot({ version: refreshVersion, policy: null });
      return;
    }
    if (!enabled) {
      generation.current++;
      requests.cancel();
      loadedVersion.current = null;
      setPolicy(null); setError(''); setLoading(false);
      onSnapshot({ version: refreshVersion, policy: null });
      return;
    }
    if (refreshVersion === 0 || loadedVersion.current === refreshVersion) return;
    requests.cancel();
    const requestGeneration = ++generation.current;
    setPolicy(null); setError(''); setLoading(true);
    onSnapshot({ version: refreshVersion, policy: null });
    let active = true;
    void requests.get<unknown>(`${topicPath(topicId)}/collection-policy`)
      .then(value => {
        if (!active || requestGeneration !== generation.current) return;
        const current = envelope(value, 'policy', isPolicy);
        loadedVersion.current = refreshVersion;
        setPolicy(current);
        onSnapshot({ version: refreshVersion, policy: current });
      })
      .catch(cause => {
        if (!active || requestGeneration !== generation.current || aborted(cause)) return;
        setError(sourceError(cause));
        onSnapshot({ version: refreshVersion, policy: null });
      })
      .finally(() => { if (active && requestGeneration === generation.current) setLoading(false); });
    return () => { active = false; requests.cancel(); };
  }, [enabled, refreshVersion, requests, topicId, onSnapshot]);
  useEffect(() => {
    const visibility = () => {
      setPageHidden(document.hidden);
      if (!document.hidden) return;
      generation.current++;
      requests.cancel();
      loadedVersion.current = null;
      setPolicy(null); setError(''); setLoading(false);
      onSnapshot({ version: refreshVersion, policy: null });
    };
    document.addEventListener('visibilitychange', visibility);
    if (document.hidden) visibility();
    return () => document.removeEventListener('visibilitychange', visibility);
  }, [onSnapshot, refreshVersion, requests]);
  useEffect(() => {
    if (!networkLive || !policy?.expires_at) return;
    const remaining = Date.parse(policy.expires_at) - Date.now();
    const timeout = setTimeout(() => tick(value => value + 1), Math.min(2_147_483_647, Math.max(1, remaining + 1)));
    return () => clearTimeout(timeout);
  }, [policy, networkLive]);
  if (!enabled || refreshVersion === 0 || pageHidden) return null;
  if (loading) return <div role="status" className="notice" aria-label="当前采集授权">正在重新核对当前主题的采集授权…</div>;
  if (error) return <div role="alert" className="notice notice-error">{error}</div>;
  if (!policy) return null;
  return <div role="status" className="notice" aria-label="当前采集授权"><p>{policy.mode === 'local_only' ? '当前仅使用本机资料' : networkLive ? '当前渐进式网页授权有效' : '网页授权已到期或已撤销'} · 授权版本 {policy.revision}</p><p>精确主机：{policy.allowed_hosts.join('、') || '无'}</p><p>到期：{policy.expires_at || '无网页授权'}；每次最多 5 个来源 / 20 次请求（含重定向）/ 10 分钟。</p></div>;
}
