import { useEffect, useState } from 'react';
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
import { SourcePanel } from './SourcePanel';
import { MaterialRemoval } from './MaterialRemoval';
import type { ChatRecovery } from './chat-contracts';
import { PrivacyPanel } from './PrivacyPanel';
import { privacySession } from './privacy-contracts';
import { ResearchPanel } from './ResearchPanel';

type Props = {
  api: Api; topic: Topic; recoveryKey: string; rememberKey: (key: string) => void; onFactsChanged: () => void;
};
export function Workspace(props: Props) {
  return <ConnectedWorkspace key={`${privacySession(props.api).id}:${props.topic.topic_id}`} {...props} />;
}
function ConnectedWorkspace({ api, topic, recoveryKey, rememberKey, onFactsChanged }: Props) {
  const requests = useRequests(api);
  const [sources, setSources] = useState<Source[]>([]);
  const [hasMore, setHasMore] = useState(false);
  const [sourceLoading, setSourceLoading] = useState(true);
  const [sourceError, setSourceError] = useState('');
  const [jobsVersion, setJobsVersion] = useState(0);
  const [advancedImport, setAdvancedImport] = useState(!!recoveryKey);
  const [searchVersion, setSearchVersion] = useState(0);
  const [privacyLocked, setPrivacyLocked] = useState(() => privacySession(api).attempts.has(topic.topic_id));
  const [view, setView] = useState(privacyLocked ? 'privacy' : 'materials');
  const [supplementQuestion, setSupplementQuestion] = useState('');
  const [supplementGap, setSupplementGap] = useState<'conflicting_evidence' | 'missing_evidence' | undefined>();
  const [chatRecovery, setChatRecovery] = useState<ChatRecovery>({});
  function clearContent() {
    requests.cancel(); setSources([]); setSourceLoading(true); setSourceError(''); setHasMore(false);
    setChatRecovery({}); setSupplementQuestion(''); setSupplementGap(undefined); setSearchVersion(value => value + 1);
  }
  function openView(next: string) {
    if (privacyLocked && next !== 'privacy') return;
    if (next === 'privacy') clearContent();
    if (next === 'supplement' && view !== 'supplement') { setSupplementQuestion(''); setSupplementGap(undefined); }
    setView(next);
    if (next === 'materials' && view !== 'materials') void loadSources();
  }
  function forgetConversation(id: string) {
    setChatRecovery(previous => {
      const next = { ...previous }; delete next[id]; return next;
    });
  }
  function refreshIndexedSources() {
    setSearchVersion(value => value + 1);
    void loadSources();
    onFactsChanged();
  }
  function sourcesChanged() {
    setJobsVersion(value => value + 1);
    refreshIndexedSources();
  }
  async function loadSources() {
    requests.cancel(); setSourceLoading(true); setSourceError('');
    try {
      const result = await requests.get<{ sources: Source[]; has_more: boolean }>(`${topicPath(topic.topic_id)}/sources`);
      setSources(result.sources); setHasMore(result.has_more); setSourceLoading(false);
    } catch (cause) { if (!aborted(cause)) { setSourceError(errorMessage(cause)); setSourceLoading(false); } }
  }
  useEffect(() => { if (!privacyLocked) void loadSources(); }, []);
  useEffect(() => { if (recoveryKey) setAdvancedImport(true); }, [recoveryKey]);
  return <section className="workspace-content" aria-label={privacyLocked ? '隐私清除回执工作区' : `${topic.name}工作区`}><div className="workspace-heading"><div><p className="eyebrow">TOPIC WORKSPACE</p><h1>{privacyLocked ? '隐私清除回执' : topic.name}</h1><p className="muted mono">{topic.topic_id}</p></div><span className="pill">采集资料 → 本机索引 → 原文证据</span></div>
    <nav className="view-tabs" aria-label="主题工作视图">{[['materials', '资料与检索'], ['supplement', '问题补采'], ['research', '自动补采'], ['chat', '会话与聊天'], ['memory', '记忆管理'], ['settings', '模型与授权'], ['privacy', '主题隐私清除']].map(([id, label]) => <button key={id} disabled={privacyLocked && id !== 'privacy'} aria-pressed={view === id} onClick={() => openView(id)}>{label}</button>)}</nav>
    {view === 'privacy' && <PrivacyPanel api={api} topicId={topic.topic_id} onStart={() => { clearContent(); setPrivacyLocked(true); }} onPurged={() => { setPrivacyLocked(true); onFactsChanged(); }} />}
    {view === 'chat' && <ChatPanel onIndexed={sourcesChanged} api={api} topicId={topic.topic_id} recovery={chatRecovery} forgetConversation={forgetConversation} remember={(id, key, pending) => setChatRecovery(previous => ({ ...previous, [id]: { key, pending } }))} onOpenResearch={() => setView('research')} onOpenMaterials={() => setView('materials')} onOpenSupplement={(question, gap) => { setSupplementQuestion(question); setSupplementGap(gap); setView('supplement'); }} />}
    {view === 'research' && <ResearchPanel onIndexed={sourcesChanged} api={api} topicId={topic.topic_id} />}
    {view === 'supplement' && <SourcePanel api={api} topicId={topic.topic_id} initialKind="supplement" initialQuestion={supplementQuestion} initialGapKind={supplementGap} onFactsChanged={sourcesChanged} onOpenChat={() => setView('chat')} />}
    {view === 'memory' && <MemoryPanel api={api} topicId={topic.topic_id} onChanged={onFactsChanged} />}
    {view === 'settings' && <ChatSettings api={api} topicId={topic.topic_id} onChanged={onFactsChanged} />}
    {view === 'materials' && <><div className="workflow-note"><strong>先整理，再检索。</strong><span>采集指定资料，等待索引完成后检索候选；在使用证据前重新核验。</span></div>
    <div className="workbench-jumps"><a href="#workspace-upload">添加资料</a><a href="#workspace-search">跳到检索</a></div>
    <div className="workbench"><div className="materials-column"><div className="upload-slot" id="workspace-upload" tabIndex={-1}><SourcePanel api={api} topicId={topic.topic_id} onFactsChanged={sourcesChanged} onOpenChat={() => setView('chat')} /></div><details className="advanced-import" open={advancedImport} onToggle={event => setAdvancedImport(event.currentTarget.open)}><summary>高级操作：完整 TXT 快照导入</summary><section className="panel" aria-labelledby="import-title"><div className="section-heading"><div><p className="eyebrow">01 / MATERIALS</p><h2 id="import-title">高级完整快照 · TXT</h2></div><button className="button-quiet" disabled={sourceLoading} onClick={refreshIndexedSources}>刷新来源</button></div>
      {sourceLoading && <Notice>正在读取当前来源…</Notice>}{sourceError && <Notice error>{sourceError}</Notice>}
      <ImportPanel api={api} topicId={topic.topic_id} sources={sources} sourcesReady={!sourceLoading && !sourceError} hasMore={hasMore} recoveryKey={recoveryKey} rememberKey={rememberKey} onJob={() => { setJobsVersion(value => value + 1); void loadSources(); }} />
    </section></details><MaterialRemoval api={api} topicId={topic.topic_id} sources={sources} sourcesReady={!sourceLoading && !sourceError} hasMore={hasMore} onStart={() => setSearchVersion(value => value + 1)} onChanged={sourcesChanged} /><Jobs api={api} topicId={topic.topic_id} refreshVersion={jobsVersion} onSuccess={refreshIndexedSources} /></div>
    <div className="search-slot" id="workspace-search" tabIndex={-1}><SearchPanel key={searchVersion} api={api} topicId={topic.topic_id} /></div>
    </div></>}
  </section>;
}
