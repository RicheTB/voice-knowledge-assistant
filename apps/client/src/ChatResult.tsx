import { useEffect, useId, useRef, useState } from 'react';
import { Api, ApiError, aborted, errorMessage } from './api';
import { SupplementPlan } from './SupplementPlan';
import type { ChatResponse, Citation, EvidenceAssessment } from './chat-contracts';
import { topicPath, type PDFPageMap, type ResolveResult, type Snapshot } from './contracts';
import { useRequests } from './ui';
const assessmentLabels: Record<EvidenceAssessment['outcome'], string> = {
  no_candidates: '未返回片段',
  model_abstained: '模型未能据资料作答',
  time_unverified: '时刻缺少引文支持，已拒答',
  location_unverified: '位置陈述未通过校验，已拒答',
  citations_validated: '引用位置已核验',
  possible_conflict: '两份资料可能存在分歧',
};

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function hasExactKeys(value: unknown, keys: readonly string[]): value is Record<string, unknown> {
  return isRecord(value) && Object.keys(value).length === keys.length
    && keys.every(key => Object.prototype.hasOwnProperty.call(value, key));
}

function isWellFormedUnicode(value: string): boolean {
  for (let index = 0; index < value.length; index += 1) {
    const unit = value.charCodeAt(index);
    if (unit >= 0xd800 && unit <= 0xdbff) {
      const next = value.charCodeAt(index + 1);
      if (!(next >= 0xdc00 && next <= 0xdfff)) return false;
      index += 1;
    } else if (unit >= 0xdc00 && unit <= 0xdfff) return false;
  }
  return true;
}

function isPublicIdentifier(value: unknown): value is string {
  return typeof value === 'string'
    && /[^\u0009-\u000d\u001c-\u0020\u0085\u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000]/u.test(value)
    && !value.includes('\0')
    && isWellFormedUnicode(value) && new TextEncoder().encode(value).length <= 512;
}

function isNonNegativeSafeInteger(value: unknown, maximum = Number.MAX_SAFE_INTEGER): value is number {
  return typeof value === 'number' && Number.isSafeInteger(value) && value >= 0 && value <= maximum;
}

function matchesEntire(value: string, pattern: RegExp): boolean {
  const match = pattern.exec(value);
  return match?.index === 0 && match[0] === value;
}

function validPDFPageMap(value: unknown): value is PDFPageMap | null {
  if (value === null) return true;
  if (!hasExactKeys(value, ['page_count', 'ranges'])
      || (value.page_count !== null
        && (!isNonNegativeSafeInteger(value.page_count, 200) || value.page_count < 1))) return false;
  if (value.ranges === null) return true;
  if (value.page_count === null) return false;
  if (!Array.isArray(value.ranges) || value.ranges.length !== value.page_count) return false;
  let previousEnd = 0;
  return value.ranges.every((range, index) => {
    if (!hasExactKeys(range, ['page', 'start', 'end'])
        || range.page !== index + 1
        || !isNonNegativeSafeInteger(range.start, 250_000)
        || !isNonNegativeSafeInteger(range.end, 250_000)
        || range.end < range.start || range.start < previousEnd) return false;
    previousEnd = range.end;
    return true;
  });
}

function pdfPageLabel(pageMap: PDFPageMap | null, citation: Citation): string | null {
  if (pageMap === null) return null;
  if (pageMap.ranges === null) return 'PDF 页码不可用';
  const pages = pageMap.ranges.filter(range => citation.start < range.end && citation.end > range.start);
  if (pages.length === 0) return 'PDF 页码不可用';
  const first = pages[0].page;
  const last = pages[pages.length - 1].page;
  return first === last ? `PDF 第 ${first} 页` : `PDF 第 ${first}–${last} 页`;
}

type CitationResolution =
  | { kind: 'valid'; evidence: ResolveResult['evidence'][number] }
  | { kind: 'snapshot_changed' }
  | { kind: 'invalid' };

function validateResolvedCitation(value: unknown, snapshot: Omit<Snapshot, 'profile_id'>, citation: Citation): CitationResolution {
  if (!hasExactKeys(value, ['schema_version', 'snapshot', 'evidence', 'missing_chunk_ids'])
      || value.schema_version !== 1
      || !hasExactKeys(value.snapshot, ['generation_id', 'index_revision', 'data_revision', 'profile_id'])) return { kind: 'invalid' };
  const resolvedSnapshot = value.snapshot;
  if (typeof resolvedSnapshot.generation_id !== 'string'
      || !matchesEntire(resolvedSnapshot.generation_id, /^[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}$/)
      || !isNonNegativeSafeInteger(resolvedSnapshot.index_revision)
      || !isNonNegativeSafeInteger(resolvedSnapshot.data_revision)
      || !isPublicIdentifier(resolvedSnapshot.profile_id)) return { kind: 'invalid' };
  if (!Array.isArray(value.evidence) || value.evidence.length !== 1
      || !Array.isArray(value.missing_chunk_ids) || value.missing_chunk_ids.length !== 0) return { kind: 'invalid' };
  const evidence = value.evidence[0];
  if (!hasExactKeys(evidence, ['chunk_id', 'source_id', 'version_sha256', 'chunker', 'ordinal', 'start', 'end', 'text', 'pdf_page_map'])
      || !validPDFPageMap(evidence.pdf_page_map)) return { kind: 'invalid' };
  if (typeof evidence.chunk_id !== 'string' || !matchesEntire(evidence.chunk_id, /^[0-9a-f]{64}$/)
      || typeof evidence.source_id !== 'string' || !matchesEntire(evidence.source_id, /^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$/)
      || typeof evidence.version_sha256 !== 'string' || !matchesEntire(evidence.version_sha256, /^[0-9a-f]{64}$/)
      || !isPublicIdentifier(evidence.chunker)
      || !isNonNegativeSafeInteger(evidence.ordinal, 2_147_483_647)
      || !isNonNegativeSafeInteger(evidence.start, 250_000)
      || !isNonNegativeSafeInteger(evidence.end, 250_000)
      || evidence.end <= evidence.start
      || typeof evidence.text !== 'string' || evidence.text.length === 0
      || evidence.text.includes('\0') || !isWellFormedUnicode(evidence.text)) return { kind: 'invalid' };
  const textLength = Array.from(evidence.text).length;
  if (textLength > 8_000 || evidence.end - evidence.start !== textLength) return { kind: 'invalid' };
  if (resolvedSnapshot.generation_id !== snapshot.generation_id
      || resolvedSnapshot.index_revision !== snapshot.index_revision
      || resolvedSnapshot.data_revision !== snapshot.data_revision) return { kind: 'snapshot_changed' };
  if (evidence.chunk_id !== citation.chunk_id || evidence.source_id !== citation.source_id
      || evidence.version_sha256 !== citation.version_sha256
      || typeof citation.quote !== 'string' || !Number.isSafeInteger(citation.start) || !Number.isSafeInteger(citation.end)
      || citation.start < evidence.start || citation.end > evidence.end || citation.end <= citation.start
      || citation.end - citation.start !== Array.from(citation.quote).length) return { kind: 'invalid' };
  const codepoints = Array.from(evidence.text);
  return codepoints.slice(citation.start - evidence.start, citation.end - evidence.start).join('') === citation.quote
    ? { kind: 'valid', evidence: evidence as ResolveResult['evidence'][number] }
    : { kind: 'invalid' };
}

function citationResolveErrorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.code === 'request_timeout') return '原文核验请求超时；未展示新原文，可以手动重试。';
    if (error.code === 'invalid_response') return '原文核验响应无效；已清除核验正文，请刷新响应后再检查。';
  }
  return errorMessage(error);
}

export function ChatResult({ api, response, onOpenMaterials, onOpenSupplement, onInvalidated, onPlanReading }: { onPlanReading?: (reading: boolean) => void; onInvalidated?: (cause: ApiError) => void; api?: Api; response: ChatResponse; onOpenMaterials?: () => void; onOpenSupplement?: (question: string, gap?: 'conflicting_evidence' | 'missing_evidence') => void }) {
  const limitsId = useId();
  const invalidatedSnapshotRef = useRef<string | null>(null);
  const [, setSnapshotInvalidationRevision] = useState(0);
  const result = response.result;
  if (!result) return null;
  const snapshotIdentity = result.snapshot
    ? JSON.stringify([response.topic_id, response.conversation_id, response.response_id, result.snapshot])
    : '';
  const snapshotInvalidated = !!snapshotIdentity && invalidatedSnapshotRef.current === snapshotIdentity;
  function invalidateSnapshot() {
    invalidatedSnapshotRef.current = snapshotIdentity;
    setSnapshotInvalidationRevision(revision => revision + 1);
  }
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
    <p className="field-help">本次运行回报的 usage：输入 {result.usage?.input_tokens ?? '未知'} / 输出 {result.usage?.output_tokens ?? '未知'} token。模拟试用中的数值为模拟值；费用上界估算与占额见“模型与授权”，未知 usage 不作为零。</p>
    <ul className="evidence-list">{result.citations.map((citation, index) => {
      const key = JSON.stringify([index, response.topic_id, response.conversation_id, response.response_id, result.snapshot,
        citation.chunk_id, citation.source_id, citation.version_sha256, citation.start, citation.end, citation.quote]);
      return <li className="evidence-card" key={key}>
        <strong className="break-word">引用 {index + 1} · {citation.source_id}</strong>
        {api && result.snapshot
          ? <CitationVerification api={api} topicId={response.topic_id} snapshot={result.snapshot} citation={citation}
            snapshotInvalidated={snapshotInvalidated} isSnapshotInvalidated={() => invalidatedSnapshotRef.current === snapshotIdentity}
            onSnapshotInvalidated={invalidateSnapshot} />
          : <><blockquote className="evidence-text">{citation.quote}</blockquote><CitationDetails citation={citation} /></>}
      </li>;
    })}</ul>
    {snapshotInvalidated && <p role="alert" className="field-help">资料快照已变化；已清除这条回答下所有定位原文，并禁用再次定位。请刷新响应后重新核验。</p>}
    {result.snapshot && <details><summary>本次证据快照</summary><p className="field-help break-word">代 {result.snapshot.generation_id} · 索引 {result.snapshot.index_revision} · 资料 {result.snapshot.data_revision}</p></details>}
  </section>;
}

function CitationDetails({ citation }: { citation: Citation }) {
  return <dl className="evidence-identifiers">
    <dt>块</dt><dd>{citation.chunk_id}</dd>
    <dt>版本</dt><dd>{citation.version_sha256}</dd>
    <dt>原文位置</dt><dd>{citation.start}–{citation.end}</dd>
  </dl>;
}

function CitationVerification({ api, topicId, snapshot, citation, snapshotInvalidated, isSnapshotInvalidated, onSnapshotInvalidated }: {
  api: Api; topicId: string; snapshot: Omit<Snapshot, 'profile_id'>; citation: Citation;
  snapshotInvalidated: boolean; isSnapshotInvalidated: () => boolean; onSnapshotInvalidated: () => void;
}) {
  const requests = useRequests(api);
  const verificationId = useRef(0);
  const excerptId = useId();
  const [pageHidden, setPageHidden] = useState(document.hidden);
  const [checking, setChecking] = useState(false);
  const [verified, setVerified] = useState<{ before: string; quote: string; after: string; highlight: boolean; pdfPageLabel: string | null } | null>(null);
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

  useEffect(() => {
    if (!snapshotInvalidated) return;
    setChecking(false);
    setVerified(null);
    setError('');
    setMessage('资料快照已变化；本回答所有引用定位正文已清除并停用，请刷新响应后重新核验。');
  }, [snapshotInvalidated]);

  async function verify(highlight: boolean) {
    if (document.hidden || pageHidden || checking || snapshotInvalidated) return;
    requests.cancel();
    const currentVerification = ++verificationId.current;
    setChecking(true); setVerified(null); setMessage(''); setError('');
    try {
      const result = await requests.get<unknown>(`${topicPath(topicId)}/evidence/resolve`, {
        snapshot: { generation_id: snapshot.generation_id, index_revision: snapshot.index_revision, data_revision: snapshot.data_revision },
        chunk_ids: [citation.chunk_id],
      });
      if (currentVerification !== verificationId.current || isSnapshotInvalidated()) return;
      const resolution = validateResolvedCitation(result, snapshot, citation);
      if (resolution.kind === 'snapshot_changed') {
        onSnapshotInvalidated();
        return;
      }
      if (resolution.kind === 'invalid') {
        setMessage('当前资料快照中的引用或原文位置不匹配，已清除核验正文；请刷新响应后再检查。');
      } else {
        const current = resolution.evidence;
        const codepoints = Array.from(current.text);
        const relativeStart = citation.start - current.start;
        const relativeEnd = citation.end - current.start;
        const quote = codepoints.slice(relativeStart, relativeEnd).join('');
        setVerified({
          before: codepoints.slice(0, relativeStart).join(''), quote,
          after: codepoints.slice(relativeEnd).join(''), highlight,
          pdfPageLabel: pdfPageLabel(current.pdf_page_map, citation),
        });
        setMessage('当前资料快照已重新核验：引用文字与原文位置一致。');
      }
    } catch (cause) {
      if (currentVerification === verificationId.current && !aborted(cause) && !isSnapshotInvalidated()) {
        setVerified(null);
        const responseStatus = cause instanceof ApiError ? cause.responseStatus ?? cause.status : undefined;
        if (responseStatus === 409 || responseStatus === 410) {
          onSnapshotInvalidated();
          return;
        }
        setError(citationResolveErrorMessage(cause));
      }
    } finally { if (currentVerification === verificationId.current) setChecking(false); }
  }

  return <div className="citation-verification">
    <blockquote className="evidence-text">
      <button type="button" className="button-outline" aria-controls={excerptId} aria-expanded={!!verified && !snapshotInvalidated} aria-disabled={pageHidden || checking || snapshotInvalidated} aria-busy={checking}
        disabled={pageHidden} onClick={() => void verify(true)}>
        定位原文：<span>{citation.quote}</span>
      </button>
    </blockquote>
    <CitationDetails citation={citation} />
    <button type="button" className="button-outline" onClick={() => void verify(false)} disabled={pageHidden || checking || snapshotInvalidated}>{checking ? '正在核验引用…' : '重新核验原文'}</button>
    {message && <p role="status" className="field-help">{message}</p>}
    {error && <p role="alert" className="field-help">{error}</p>}
    <div id={excerptId}>{verified && !snapshotInvalidated && <section className="resolved-evidence" aria-label="重新核验的原文">
      <p className="field-help">{citation.source_id} · 字符 [{citation.start}, {citation.end}) · 版本 {citation.version_sha256}</p>
      {verified.pdfPageLabel && <p className="field-help">{verified.pdfPageLabel}</p>}
      <pre className="evidence-text">{verified.highlight
        ? <>{verified.before}<mark>{verified.quote}</mark>{verified.after}</>
        : verified.before + verified.quote + verified.after}</pre>
      <p className="field-help">字符位置按索引保存的原文计算。</p>
    </section>}</div>
  </div>;
}
