import { useEffect, useId, useRef, useState } from 'react';
import { Api, ApiError, aborted, errorMessage } from './api';
import { SupplementPlan } from './SupplementPlan';
import type { ChatResponse, Citation, EvidenceAssessment } from './chat-contracts';
import { topicPath, type Evidence, type ResolveResult, type Snapshot } from './contracts';
import { useRequests } from './ui';
const assessmentLabels: Record<EvidenceAssessment['outcome'], string> = {
  no_candidates: '未返回片段',
  model_abstained: '模型未能据资料作答',
  location_unverified: '位置陈述未通过校验，已拒答',
  citations_validated: '引用位置已核验',
  possible_conflict: '两份资料可能存在分歧',
};
export function ChatResult({ api, response, onOpenMaterials, onOpenSupplement, onInvalidated, onPlanReading }: { onPlanReading?: (reading: boolean) => void; onInvalidated?: (cause: ApiError) => void; api?: Api; response: ChatResponse; onOpenMaterials?: () => void; onOpenSupplement?: (question: string, gap?: 'conflicting_evidence' | 'missing_evidence') => void }) {
  const limitsId = useId();
  const result = response.result;
  if (!result) return null;
  const assessment = result.evidence_assessment;
  return <section aria-label="回答与证据" aria-describedby={limitsId}><h3>{result.status === 'insufficient_evidence' ? '证据不足' : result.status === 'conflicting_evidence' ? '资料说法可能不一致' : result.status === 'partially_answered' ? '部分问题已回答' : '已保存的回答'}</h3>
    <p className="notice">证据分类：{assessment ? assessmentLabels[assessment.outcome] : '旧结果未记录，分类未知'}</p>
    {assessment && <p className="field-help">本次提供给生成模型的资料片段数：{assessment.provided_count}。这是检索后实际提供的数量，不是置信度，也不是全库匹配数。{assessment.outcome === 'no_candidates' && '本次未调用生成模型。'}</p>}
    <p id={limitsId} className="field-help">{result.status === 'answered' ? '引用与原文一致，不代表答案已被证据充分支持；请对照原文核对。' : result.status === 'partially_answered' ? '模型将下方内容标记为部分回答，并将列出的子问题标记为本轮未能回答。引用位置已通过结构校验，请对照原文判断是否支持答案；列项不代表全部资料中都不存在依据。' : result.status === 'conflicting_evidence' ? '两份资料的说法可能不一致。请核对日期和适用范围。' : '本次未形成带引用的回答。请补充相关资料，或缩小问题范围。'}</p>
    {result.status !== 'conflicting_evidence' && <p className="evidence-text">{result.answer}</p>}
    {result.status === 'partially_answered' && <div className="notice" role="note" aria-label="本次未能回答"><strong>本次未能回答：</strong><ul>{result.unanswered_questions?.map(question => <li key={question}>{question}</li>)}</ul></div>}
    {(result.status === 'insufficient_evidence' || result.status === 'conflicting_evidence' || result.status === 'partially_answered') && <div className="notice"><strong>可以这样补充问题与资料：</strong><ul><li>缩小问题，一次询问一个具体事实，并补充对象、时间和适用范围。</li><li>在当前主题补充直接涉及该问题的原始资料，等待索引完成后再显式提问。</li></ul>
      {onOpenMaterials && <button type="button" onClick={onOpenMaterials}>前往当前主题“资料与检索”</button>}
      {onOpenSupplement && <button type="button" onClick={() => onOpenSupplement(response.question)}>为此问题补采指定网址</button>}
      <p className="field-help">此入口只切换视图；补资料、检索和再次提问均需你明确操作。</p>
    </div>}
    {(result.status === 'conflicting_evidence' || result.status === 'partially_answered') && api && onOpenSupplement && <SupplementPlan api={api} response={response} onInvalidated={onInvalidated} onReadingChange={onPlanReading} onSelect={(question, gap) => onOpenSupplement(question, gap)} />}
    {result.context_limited && <p className="notice" role="status">上下文已受限：仅采用服务端选定的有限历史与资料，请核对答案覆盖范围。</p>}
    <p className="field-help">模型 {result.model_id ?? '未记录模型'} · 上下文版本 {result.context_revision}。引用只在本次核验时点有效；资料或记忆变化后请重新核验。</p>
    <p className="field-help">真实 usage：输入 {result.usage?.input_tokens ?? '未知'} / 输出 {result.usage?.output_tokens ?? '未知'} token。费用上界估算与占额见“模型与授权”，未知 usage 不作为零。</p>
    <ul className="evidence-list">{result.citations.map((citation, index) => <li className="evidence-card" key={JSON.stringify([index, response.topic_id, result.snapshot, citation.chunk_id, citation.source_id, citation.version_sha256, citation.start, citation.end, citation.quote])}><strong className="break-word">引用 {index + 1} · {citation.source_id}</strong><blockquote className="evidence-text">{citation.quote}</blockquote><dl className="evidence-identifiers"><dt>块</dt><dd>{citation.chunk_id}</dd><dt>版本</dt><dd>{citation.version_sha256}</dd><dt>原文位置</dt><dd>{citation.start}–{citation.end}</dd></dl>{api && result.snapshot && <CitationVerification api={api} topicId={response.topic_id} snapshot={result.snapshot} citation={citation} />}</li>)}</ul>
    {result.snapshot && <details><summary>本次证据快照</summary><p className="field-help break-word">代 {result.snapshot.generation_id} · 索引 {result.snapshot.index_revision} · 资料 {result.snapshot.data_revision}</p></details>}
  </section>;
}

function CitationVerification({ api, topicId, snapshot, citation }: { api: Api; topicId: string; snapshot: Omit<Snapshot, 'profile_id'>; citation: Citation }) {
  const requests = useRequests(api);
  const verificationId = useRef(0);
  const [pageHidden, setPageHidden] = useState(document.hidden);
  const [checking, setChecking] = useState(false);
  const [verified, setVerified] = useState<Evidence | null>(null);
  const [message, setMessage] = useState('');
  const [error, setError] = useState('');

  useEffect(() => {
    const visibility = () => {
      setPageHidden(document.hidden);
      if (!document.hidden) return;
      verificationId.current += 1;
      requests.cancel();
      setChecking(false);
      setVerified(null);
      setError('');
      setMessage('页面切到后台后已清除核验原文；返回前台后可手动重新核验。');
    };
    document.addEventListener('visibilitychange', visibility);
    visibility();
    return () => { document.removeEventListener('visibilitychange', visibility); verificationId.current += 1; requests.cancel(); };
  }, [requests]);

  async function verify() {
    if (document.hidden || pageHidden || checking) return;
    requests.cancel();
    const currentVerification = ++verificationId.current;
    setChecking(true); setVerified(null); setMessage(''); setError('');
    try {
      const result = await requests.get<ResolveResult>(`${topicPath(topicId)}/evidence/resolve`, {
        snapshot: { generation_id: snapshot.generation_id, index_revision: snapshot.index_revision, data_revision: snapshot.data_revision },
        chunk_ids: [citation.chunk_id],
      });
      const current = Array.isArray(result?.evidence) && result.evidence.length === 1 ? result.evidence[0] : null;
      const resolvedSnapshot = result?.snapshot;
      const sameSnapshot = result?.schema_version === 1 && Array.isArray(result.missing_chunk_ids)
        && result.missing_chunk_ids.length === 0 && !!resolvedSnapshot
        && resolvedSnapshot.generation_id === snapshot.generation_id
        && resolvedSnapshot.index_revision === snapshot.index_revision
        && resolvedSnapshot.data_revision === snapshot.data_revision;
      const validCitationRange = Number.isSafeInteger(citation.start) && Number.isSafeInteger(citation.end)
        && citation.start >= 0 && citation.end > citation.start
        && citation.end - citation.start === Array.from(citation.quote).length;
      const codepoints = current && typeof current.text === 'string' ? Array.from(current.text) : [];
      const chunkStart = current && Number.isSafeInteger(current.start) ? current.start : -1;
      const chunkEnd = current && Number.isSafeInteger(current.end) ? current.end : -1;
      const relativeStart = validCitationRange ? citation.start - chunkStart : -1;
      const relativeEnd = validCitationRange ? citation.end - chunkStart : -1;
      const validChunkRange = chunkStart >= 0 && chunkEnd > chunkStart
        && chunkEnd - chunkStart === codepoints.length
        && validCitationRange
        && citation.start >= chunkStart && citation.end <= chunkEnd;
      const quote = current && validChunkRange && relativeStart >= 0 && relativeEnd > relativeStart
        ? codepoints.slice(relativeStart, relativeEnd).join('') : '';
      if (currentVerification !== verificationId.current) return;
      if (!sameSnapshot || !current || typeof current.text !== 'string'
          || !Number.isSafeInteger(current.start) || !Number.isSafeInteger(current.end)
          || !validCitationRange
          || !validChunkRange
          || current.chunk_id !== citation.chunk_id || current.source_id !== citation.source_id
          || current.version_sha256 !== citation.version_sha256 || quote !== citation.quote) {
        setMessage('当前资料快照中的引用或原文位置不匹配，已清除核验正文；请刷新响应后再检查。');
      } else {
        setVerified(current);
        setMessage('当前资料快照已重新核验：引用文字与原文位置一致。');
      }
    } catch (cause) {
      if (currentVerification === verificationId.current && !aborted(cause)) {
        setVerified(null);
        setError(cause instanceof ApiError && (cause.status === 409 || cause.status === 410)
          ? '资料快照已变化，核验正文已清除；请刷新响应后再检查。'
          : errorMessage(cause));
      }
    } finally { if (currentVerification === verificationId.current) setChecking(false); }
  }

  return <div className="citation-verification">
    <button type="button" className="button-outline" onClick={() => void verify()} disabled={pageHidden || checking}>{checking ? '正在核验引用…' : '重新核验原文'}</button>
    {message && <p role="status" className="field-help">{message}</p>}
    {error && <p role="alert" className="field-help">{error}</p>}
    {verified && <section className="resolved-evidence" aria-label="重新核验的原文">
      <p className="field-help">{verified.source_id} · 字符 [{citation.start}, {citation.end}) · 版本 {verified.version_sha256}</p>
      <pre className="evidence-text">{verified.text}</pre>
      <p className="field-help">显示当前快照中重新解析的资料片段；文字与上述引文及字符位置一致。这不表示回答已被证据充分支持。</p>
    </section>}
  </div>;
}
