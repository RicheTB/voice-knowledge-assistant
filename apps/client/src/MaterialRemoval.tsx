import { useState } from 'react';
import { Api, aborted, errorMessage } from './api';
import type { Source } from './contracts';
import { topicPath } from './contracts';
import { indexMessages, removalReceipt, removalSession, validRemovalSource } from './removal-contracts';
import type { SourceRemoval } from './removal-contracts';
import { Notice, useRequests } from './ui';

export function MaterialRemoval({ api, topicId, sources, sourcesReady, hasMore, onStart, onChanged }: {
  api: Api; topicId: string; sources: Source[]; sourcesReady: boolean; hasMore: boolean;
  onStart: () => void; onChanged: () => void;
}) {
  const requests = useRequests(api);
  const session = removalSession(api, topicId);
  const [attempts, setAttempts] = useState(session.sources);
  const [selection, setSelection] = useState<Source | null>(null);
  const [busy, setBusy] = useState(false);
  const attempted = (source: Source) => attempts.some(item => item.source.source_id === source.source_id && item.source.version_sha256 === source.version_sha256);
  function save(item: SourceRemoval) {
    session.sources = [...session.sources.filter(previous => previous.source.source_id !== item.source.source_id || previous.source.version_sha256 !== item.source.version_sha256), item];
    setAttempts(session.sources);
  }
  const base = (source: Source) => `${topicPath(topicId)}/sources/${encodeURIComponent(source.source_id)}`;
  async function remove() {
    const source = selection;
    if (!source || busy || !sourcesReady || !validRemovalSource(source) || attempted(source) ||
      !sources.some(current => current.source_id === source.source_id && current.version_sha256 === source.version_sha256)) return;
    // Record before IO. An abort, invalid receipt or view switch leaves GET-only recovery.
    const attempt: SourceRemoval = { source, receipt: null, message: '移除结果待核对，请保留原 ID 和版本，仅查询状态。' };
    save(attempt); setSelection(null); setBusy(true); onStart();
    try {
      const value = await requests.get<unknown>(`${base(source)}/remove`, { expected_version_sha256: source.version_sha256 });
      const receipt = removalReceipt(value, topicId, source);
      save({ ...attempt, receipt, message: '' });
      if (receipt.removed) onChanged();
    } catch (cause) {
      if (!aborted(cause)) save({ ...attempt, message: `${errorMessage(cause)} 原 ID 和版本已保留；仅查询移除状态，不自动重发。来源列表缺项不表示物理删除。` });
    } finally { setBusy(false); }
  }
  async function lookup(attempt: SourceRemoval) {
    if (busy) return;
    setBusy(true);
    try {
      const value = await requests.get<unknown>(`${base(attempt.source)}/removal?version_sha256=${attempt.source.version_sha256}`);
      const receipt = removalReceipt(value, topicId, attempt.source, attempt.receipt);
      save({ ...attempt, receipt, message: '' });
      if (receipt.removed) { onStart(); onChanged(); }
    } catch (cause) {
      if (!aborted(cause)) save({ ...attempt, message: `${errorMessage(cause)} 仍不能确认移除结果；保留原 ID 和版本继续只读核对，不重发 POST。` });
    } finally { setBusy(false); }
  }
  return <section className="panel" aria-labelledby="removal-title">
    <p className="eyebrow">MATERIALS / REMOVE</p><h2 id="removal-title">移除当前来源</h2>
    <p className="field-help">普通逻辑移除：保留审计记录、原件历史、旧索引和备份，不是彻底隐私删除。</p>
    {hasMore && <Notice>仅展示当前页来源，主题还有更多来源；仍可精确移除此处选定的来源。</Notice>}
    {!sourcesReady && <Notice>正在核对来源或来源读取失败，请刷新来源后再确认移除。</Notice>}
    <ul className="sources removal-sources">{sources.map(source => <li key={source.source_id}>
      <strong className="mono">{source.source_id}</strong><code className="break-word">版本 {source.version_sha256}</code>
      <button className="button-danger" disabled={!sourcesReady || busy || !!selection || !validRemovalSource(source) || attempted(source)} onClick={() => setSelection({ ...source })}>移除来源 {source.source_id}</button>
    </li>)}</ul>
    {selection && <div className="removal-confirm" role="group" aria-label="确认移除来源">
      <h3>确认移除来源 {selection.source_id}</h3><p className="mono break-word">原版本 {selection.version_sha256}</p>
      <p>这会使旧证据与对话上下文失效，取消该主题中过时的采集和导入任务。剩余资料索引重建期间暂时不可用；保留审计与备份，不会彻底擦除历史数据。</p>
      <div className="inline-controls"><button autoFocus onClick={() => setSelection(null)}>暂不移除来源</button><button className="button-danger" disabled={busy || !sourcesReady || !sources.some(source => source.source_id === selection.source_id && source.version_sha256 === selection.version_sha256)} onClick={() => void remove()}>确认移除此来源</button></div>
    </div>}
    {attempts.map(attempt => <div className="recovery-details" key={`${attempt.source.source_id}:${attempt.source.version_sha256}`}>
      <h3>来源移除核对 · {attempt.source.source_id}</h3><p className="mono break-word">原版本 {attempt.source.version_sha256}</p>
      {attempt.message && <Notice>{attempt.message}</Notice>}
      {!attempt.message && attempt.receipt && <Notice>{indexMessages[attempt.receipt.index_state]}</Notice>}
      {attempt.receipt?.index && <p className="field-help break-word">原索引任务 <code>{attempt.receipt.index.task_id}</code> · {attempt.receipt.index.state} · 尝试 {attempt.receipt.index.attempts}{attempt.receipt.index.error_code ? ` · ${attempt.receipt.index.error_code}` : ''}</p>}
      <button disabled={busy} onClick={() => void lookup(attempt)}>查询来源 {attempt.source.source_id} 的移除状态</button>
    </div>)}
    {attempts.length > 0 && <p className="field-help">只读核对会同时刷新原索引任务进度。ID 和版本只保留在当前页面内存，刷新前请自行记下。不会自动重发移除或创建索引任务。</p>}
  </section>;
}
