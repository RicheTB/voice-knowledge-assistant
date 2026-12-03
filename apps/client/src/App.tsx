import { useEffect, useRef, useState } from 'react';
import type { FormEvent, MouseEvent } from 'react';
import { Api } from './api';
import { Topics } from './Topics';
import { Workspace } from './Workspace';
import { PrivacyRecovery } from './PrivacyPanel';
import type { Topic } from './contracts';
import { Notice } from './ui';
import { GettingStarted } from './GettingStarted';

function focusMainAfterFragment(event: MouseEvent<HTMLAnchorElement>) {
  const target = event.currentTarget.ownerDocument.getElementById('main');
  if (!target) return;
  event.preventDefault();
  const view = target.ownerDocument.defaultView;
  if (view && view.location.hash !== '#main') view.history.pushState(null, '', '#main');
  target.focus();
  target.scrollIntoView?.({ block: 'start' });
}

export function App() {
  const [api, setApi] = useState<Api | null>(null);
  const [credential, setCredential] = useState('');
  const [expired, setExpired] = useState(false);
  useEffect(() => () => api?.dispose(), [api]);
  function logout() {
    api?.dispose(); setApi(null); setCredential('');
  }
  function connect(event: FormEvent) {
    event.preventDefault();
    const token = credential.trim();
    if (!token || /[\s\x00-\x1f\x7f]/.test(token)) return;
    setApi(new Api(token, () => { setApi(null); setCredential(''); setExpired(true); }));
    setCredential(''); setExpired(false);
  }
  return <>
    <a className="skip-link" href="#main" onClick={focusMainAfterFragment}>跳至工作区</a>
    <header className="topbar">
      <a className="brand" href="#main" aria-label="知序工作区" onClick={focusMainAfterFragment}><span className="brand-mark" aria-hidden="true">知</span><span>知序<span className="brand-subtitle">本机知识工作区</span></span></a>
      <div className="header-actions"><span className="local-tag">本机 · 同源连接</span>{api && <button className="button-quiet" title="退出当前页面，保留本机资料和后台任务" onClick={logout}>退出登录</button>}</div>
    </header>
    {api ? <Session api={api} /> : <main id="main" className="login-layout" tabIndex={-1}>
      <section className="intro"><p className="eyebrow">LOCAL KNOWLEDGE / 01</p><h1>让资料有序，<br />让证据可寻。</h1><p className="intro-copy">把本机文件或明确指定的静态网页整理为独立主题，从原文中检索线索，在使用前重新核验来源。</p><div className="intro-steps"><span>01 建立主题</span><span>02 采集资料</span><span>03 检索与问答</span></div><p className="muted">网页采集与模型问答各需明确授权；资料检索与记忆可独立使用。</p></section>
      <section className="panel login-panel" aria-labelledby="login-title"><p className="eyebrow">连接工作区</p><h2 id="login-title">使用本机访问令牌</h2><p className="muted">请输入 API 配置的 Bearer token。凭据仅留在当前页面内存，刷新或退出后需要重新输入。</p>
        <form onSubmit={connect}><label htmlFor="token">访问令牌</label><input id="token" type="password" name="vka-token" autoComplete="off" autoCapitalize="off" spellCheck={false} required value={credential} onChange={event => setCredential(event.target.value)} placeholder="输入 Bearer token（不含前缀）" /><button className="button-primary full" disabled={!credential.trim() || /[\s\x00-\x1f\x7f]/.test(credential.trim())}>进入工作区 <span aria-hidden="true">→</span></button></form>
        {expired && <Notice error>凭据无效或已过期，连接已退出，页面状态已清空。</Notice>}
        <div className="login-footnote">请从本机 API 提供的 <code>/app/</code> 地址访问。连接后会读取主题目录以验证权限。</div>
      </section>
    </main>}
    <footer className="app-footer">知序 / LOCAL WORKSPACE<span>资料留在本机 · 引用回到原文</span></footer>
  </>;
}

function Session({ api }: { api: Api }) {
  const [topic, setTopic] = useState<Topic | null>(null);
  const [initialCollectionDrafts, setInitialCollectionDrafts] = useState(() => new Map<string, string>());
  const [topicPolicyRefreshVersions, setTopicPolicyRefreshVersions] = useState(() => new Map<string, number>());
  const selectedTopicId = useRef<string | null>(null);
  const [directoryVersion, setDirectoryVersion] = useState(0);
  const [recovery, setRecovery] = useState(() => new Map<string, string>());
  const [initialCollectionRecovery, setInitialCollectionRecovery] = useState(() => new Map<string, string>());
  function remember(id: string, key: string) {
    setRecovery(previous => new Map(previous).set(id, key));
  }
  function rememberInitialCollection(topicId: string, key: string) {
    setInitialCollectionRecovery(previous => new Map(previous).set(topicId, key));
  }
  function forgetInitialCollection(topicId: string) {
    setInitialCollectionRecovery(previous => {
      if (!previous.has(topicId)) return previous;
      const next = new Map(previous); next.delete(topicId); return next;
    });
  }
  function refreshTopicPolicy(topicId: string) {
    setTopicPolicyRefreshVersions(previous => new Map(previous).set(topicId, (previous.get(topicId) ?? 0) + 1));
  }
  function selectTopic(next: Topic, reason: 'directory' | 'create' | 'recovery', initialUrls?: string) {
    const replay = reason !== 'directory' && selectedTopicId.current === next.topic_id;
    selectedTopicId.current = next.topic_id;
    setTopic(next);
    if (initialUrls) setInitialCollectionDrafts(previous => new Map(previous).set(next.topic_id, initialUrls));
    if (replay) refreshTopicPolicy(next.topic_id);
  }
  function consumeInitialCollectionDraft(topicId: string) {
    setInitialCollectionDrafts(previous => {
      if (!previous.has(topicId)) return previous;
      const next = new Map(previous); next.delete(topicId); return next;
    });
  }
  function clearSelection() { selectedTopicId.current = null; setTopic(null); }
  return <><main id="main" className="workspace-layout" tabIndex={-1}>
    <Topics api={api} refreshVersion={directoryVersion} selected={topic?.topic_id} onSelect={selectTopic} />
    {topic ? <Workspace key={topic.topic_id} initialCollectionUrls={initialCollectionDrafts.get(topic.topic_id)} initialCollectionTaskKey={initialCollectionRecovery.get(topic.topic_id) ?? ''} onInitialCollectionSubmitted={key => { rememberInitialCollection(topic.topic_id, key); consumeInitialCollectionDraft(topic.topic_id); }} onClearInitialCollectionTaskKey={() => forgetInitialCollection(topic.topic_id)} policyRefreshVersion={topicPolicyRefreshVersions.get(topic.topic_id) ?? 0} onRefreshPolicy={() => refreshTopicPolicy(topic.topic_id)} onFactsChanged={() => setDirectoryVersion(version => version + 1)} api={api} topic={topic} recoveryKey={recovery.get(topic.topic_id) ?? ''} rememberKey={key => remember(topic.topic_id, key)} /> : <GettingStarted />}
  </main><div className="privacy-recovery"><details><summary>找回已清除主题的回执</summary><PrivacyRecovery api={api} onStart={clearSelection} onPurged={() => setDirectoryVersion(version => version + 1)} /></details></div></>;
}
