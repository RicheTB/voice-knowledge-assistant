import { useEffect, useRef, useState } from 'react';
import { Api, aborted, errorMessage } from './api';
import { knowledgeImportReceipt, knowledgeProposals, knowledgeReviewReceipt } from './knowledge-contracts';
import type { KnowledgeProposal } from './knowledge-contracts';
import { Notice, useRequests } from './ui';

const path = (topic: string) => `/v1/topics/${encodeURIComponent(topic)}/knowledge-proposals`;
const dateValue = (value: string) => value ? `${value}T00:00:00Z` : null;
const datePart = (value: string | null) => value ? value.slice(0, 10) : '';
const labels = { pending: '待审核', accepted: '已接受', rejected: '已拒绝' };

export function KnowledgePanel({ api, topicId }: { api: Api; topicId: string }) {
  const readRequests = useRequests(api);
  const writeRequests = useRequests(api);
  const readRevision = useRef(0);
  const writeInFlight = useRef(false);
  const manualRefreshRequired = useRef(document.hidden);
  const [proposals, setProposals] = useState<KnowledgeProposal[]>([]);
  const [ready, setReady] = useState(false);
  const [loading, setLoading] = useState(false);
  const [pageHidden, setPageHidden] = useState(document.hidden);
  const [readPaused, setReadPaused] = useState(document.hidden);
  const [busy, setBusy] = useState<string | null>(null);
  const [uncertain, setUncertain] = useState(false);
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');

  async function load(recover = false, manual = false) {
    if (document.hidden) {
      manualRefreshRequired.current = true;
      setPageHidden(true); setReadPaused(true); setReady(false); setProposals([]); setLoading(false);
      return;
    }
    if (manualRefreshRequired.current && !manual) return;
    const currentRead = ++readRevision.current;
    readRequests.cancel(); setLoading(true); setReady(false); setProposals([]); setError('');
    if (manual) setMessage('');
    try {
      const value = knowledgeProposals(await readRequests.get<unknown>(path(topicId)), topicId);
      if (currentRead !== readRevision.current || document.hidden) return;
      setProposals(value); setReady(true); setUncertain(false);
      manualRefreshRequired.current = false;
      setReadPaused(false);
      if (recover) setMessage(value.length === 0 ? '已核对当前主题状态：尚无候选。' : '已按当前主题状态完成只读核对。');
    } catch (cause) {
      if (currentRead === readRevision.current && !document.hidden && !aborted(cause)) {
        setProposals([]); setError(`${errorMessage(cause)}${recover ? ' 写入核对仍未完成，请保持本页并刷新。' : ''}`);
        if (recover) {
          setUncertain(true); manualRefreshRequired.current = true; setReadPaused(true);
        }
      }
    } finally {
      if (currentRead === readRevision.current && !document.hidden) setLoading(false);
    }
  }

  useEffect(() => {
    const visibility = () => {
      const hidden = document.hidden;
      setPageHidden(hidden);
      if (!hidden) return;
      manualRefreshRequired.current = true;
      readRevision.current++;
      readRequests.cancel();
      setReadPaused(true); setReady(false); setProposals([]); setLoading(false); setError(''); setMessage('');
      if (writeInFlight.current) setUncertain(true);
    };
    document.addEventListener('visibilitychange', visibility);
    if (document.hidden) visibility(); else void load();
    return () => {
      readRevision.current++;
      readRequests.cancel(); writeRequests.cancel();
      document.removeEventListener('visibilitychange', visibility);
    };
  }, []);

  async function importCurrent() {
    if (document.hidden || pageHidden || readPaused || !ready || loading || busy || uncertain) return;
    setBusy('import'); setError(''); setMessage('');
    writeInFlight.current = true;
    try {
      const receipt = knowledgeImportReceipt(await writeRequests.get<unknown>(`${path(topicId)}/import`, {}, 'POST'));
      if (document.hidden || manualRefreshRequired.current) {
        setReady(false); setProposals([]); setReadPaused(true); setUncertain(true);
        setMessage('生成请求已返回；请显式刷新候选列表核对当前状态。');
        return;
      }
      setMessage(`候选已生成：新增 ${receipt.created_count} 条，已有 ${receipt.existing_count} 条。正在核对列表…`);
      setUncertain(true);
      await load(true, false);
    } catch (cause) {
      if (!aborted(cause)) {
        setError(`${errorMessage(cause)} 请刷新候选列表核对提交结果。`); setUncertain(true);
        manualRefreshRequired.current = true; setReadPaused(true);
      }
    } finally { writeInFlight.current = false; setBusy(null); }
  }

  async function review(proposal: KnowledgeProposal, decision: 'accepted' | 'rejected', from: string, until: string) {
    if (document.hidden || pageHidden || readPaused || busy || uncertain) return;
    if (from && until && from >= until) { setError('生效日期必须早于失效日期。'); return; }
    setBusy(proposal.proposal_id); setError(''); setMessage('');
    writeInFlight.current = true;
    try {
      const receipt = knowledgeReviewReceipt(await writeRequests.get<unknown>(`${path(topicId)}/${proposal.proposal_id}/review`, {
        decision, expected_version: proposal.version, valid_from: dateValue(from), valid_until: dateValue(until),
      }, 'POST'), proposal.proposal_id, decision, proposal.version);
      if (document.hidden || manualRefreshRequired.current) {
        setReady(false); setProposals([]); setReadPaused(true); setUncertain(true);
        setMessage('审核请求已返回；请显式刷新候选列表核对当前状态。');
        return;
      }
      setMessage(`${labels[receipt.status]}已保存，正在核对当前列表…`);
      setUncertain(true);
      await load(true, false);
    } catch (cause) {
      if (!aborted(cause)) {
        setError(`${errorMessage(cause)} 请刷新候选列表核对结果；不要重复提交。`); setUncertain(true);
        manualRefreshRequired.current = true; setReadPaused(true);
      }
    } finally { writeInFlight.current = false; setBusy(null); }
  }

  const byId = new Map(proposals.map(proposal => [proposal.proposal_id, proposal]));
  return <section className="panel" aria-labelledby="knowledge-title">
    <p className="eyebrow">KNOWLEDGE REVIEW</p><h2 id="knowledge-title">知识审核</h2>
    <p className="field-help">只从当前索引中已明确标记的“关系”语法生成候选。每条保留来源原文和版本；接受或拒绝由你确认。这里不会调用模型，也不会把接受项写入个人记忆或自动交给回答模型。</p>
    <div className="section-heading"><h3>当前主题候选</h3>
      <div><button disabled={pageHidden || loading || !!busy} onClick={() => void load(uncertain, true)}>刷新候选</button>{' '}
        <button className="button-primary" disabled={pageHidden || readPaused || !ready || loading || !!busy || uncertain} onClick={() => void importCurrent()}>从当前索引生成候选</button></div>
    </div>
    {readPaused && <Notice>页面隐藏期间已暂停候选读取；返回后请显式刷新，以核对当前主题状态。</Notice>}
    {uncertain && <Notice error>上次写入结果正在核对；当前已锁定新写入。请刷新候选列表。</Notice>}
    {error && <Notice error>{error}</Notice>}{message && !error && <Notice>{message}</Notice>}
    {loading && <Notice>正在读取当前主题候选…</Notice>}
    {ready && proposals.length === 0 && <p className="field-help" role={message ? undefined : 'status'}>尚无候选。先在资料中使用显式关系标记“【关系：主体｜关系｜客体】”，等待索引完成后再生成候选。</p>}
    <ul className="evidence-list">{proposals.map(proposal => {
      const conflicts = proposal.conflicts_with.map(id => byId.get(id)).filter((item): item is KnowledgeProposal => !!item);
      return <ProposalCard key={proposal.proposal_id} proposal={proposal} conflicts={conflicts}
        disabled={!ready || !!busy || uncertain} busy={busy === proposal.proposal_id}
        onReview={review} />;
    })}</ul>
  </section>;
}

function ProposalCard({ proposal, conflicts, disabled, busy, onReview }: {
  proposal: KnowledgeProposal; conflicts: KnowledgeProposal[]; disabled: boolean; busy: boolean;
  onReview: (proposal: KnowledgeProposal, decision: 'accepted' | 'rejected', from: string, until: string) => void;
}) {
  const [from, setFrom] = useState(datePart(proposal.valid_from));
  const [until, setUntil] = useState(datePart(proposal.valid_until));
  return <li className="evidence-card">
    <div className="section-heading"><strong>{proposal.subject} · {proposal.predicate} · {proposal.object}</strong><span className="pill">{labels[proposal.status]}</span></div>
    {!proposal.evidence_current && <Notice error>引用来源或当前索引代次已变化；此提案已过期，不能接受。</Notice>}
    {conflicts.length > 0 && <Notice error>潜在冲突：同一主体和关系还有不同客体：{conflicts.map(item => item.object).join('、')}。系统不会替你选择。</Notice>}
    <blockquote className="evidence-text">{proposal.quote}</blockquote>
    <p className="field-help">来源 {proposal.source_id} · 版本 {proposal.version_sha256.slice(0, 12)}… · 字符 {proposal.start}–{proposal.end}</p>
    <p className="field-help">提案状态版本 {proposal.version} · 证据 {proposal.evidence_current ? '当前' : '已失效'}</p>
    <div className="form-grid">
      <label htmlFor={`knowledge-from-${proposal.proposal_id}`}>生效日期（可选）</label>
      <input id={`knowledge-from-${proposal.proposal_id}`} type="date" value={from} disabled={disabled || proposal.status !== 'pending'} onChange={event => setFrom(event.target.value)} />
      <label htmlFor={`knowledge-until-${proposal.proposal_id}`}>失效日期（可选）</label>
      <input id={`knowledge-until-${proposal.proposal_id}`} type="date" value={until} disabled={disabled || proposal.status !== 'pending'} onChange={event => setUntil(event.target.value)} />
    </div>
    {proposal.status === 'pending' && <div className="button-row">
      <button className="button-primary" disabled={disabled || !proposal.evidence_current || busy} onClick={() => onReview(proposal, 'accepted', from, until)}>{busy ? '正在保存…' : '接受此提案'}</button>
      <button className="button-danger" disabled={disabled || busy} onClick={() => onReview(proposal, 'rejected', from, until)}>拒绝</button>
    </div>}
  </li>;
}
