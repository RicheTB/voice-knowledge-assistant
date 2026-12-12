import { pdfPageLabel, validPDFPageMap } from './pdf-pages';
import { useEffect, useState } from 'react';
import type { FormEvent } from 'react';
import { Api, ApiError, aborted, errorMessage } from './api';
import { topicPath } from './contracts';
import type { Evidence, ResolveResult, SearchResult } from './contracts';
import { Empty, Notice, shortHash, useRequests } from './ui';
import { parseRelations, RelationsView, validSearch } from './Relations';
import { EntityRelations } from './EntityRelations';

export function SearchPanel({ api, topicId }: { api: Api; topicId: string }) {
  return <SearchPanelContent key={topicId} api={api} topicId={topicId} />;
}

function SearchPanelContent({ api, topicId }: { api: Api; topicId: string }) {
  const requests = useRequests(api);
  const [pageHidden, setPageHidden] = useState(document.hidden);
  const [readPaused, setReadPaused] = useState(document.hidden);
  const [query, setQuery] = useState('');
  const [k, setK] = useState('5');
  const [result, setResult] = useState<SearchResult | null>(null);
  const [relations, setRelations] = useState<ReturnType<typeof parseRelations>>(null);
  const [relating, setRelating] = useState(false);
  const [resolved, setResolved] = useState<ResolveResult['evidence'][number] | null>(null);
  const [searching, setSearching] = useState(false);
  const [resolving, setResolving] = useState('');
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');
  const [announcement, setAnnouncement] = useState('');
  const normalized = query.replace(/\r\n?/g, '\n').trim().normalize('NFC');
  const valid = Array.from(normalized).length >= 1 && Array.from(normalized).length <= 256 && new TextEncoder().encode(query).length <= 4096 && !/[\0\p{Cs}]/u.test(normalized) && Number.isInteger(Number(k)) && Number(k) >= 1 && Number(k) <= 10;
  function invalidate() {
    requests.cancel(); setResult(null); setResolved(null); setRelations(null); setRelating(false); setSearching(false); setResolving(''); setError(''); setMessage(''); setAnnouncement('');
  }
  useEffect(() => {
    const visibility = () => {
      setPageHidden(document.hidden);
      if (!document.hidden) return;
      requests.cancel(); setResult(null); setResolved(null); setRelations(null); setRelating(false); setSearching(false); setResolving(''); setError(''); setMessage(''); setAnnouncement(''); setReadPaused(true);
    };
    document.addEventListener('visibilitychange', visibility);
    visibility();
    return () => { document.removeEventListener('visibilitychange', visibility); requests.cancel(); };
  }, [requests]);
  async function search(event: FormEvent) {
    event.preventDefault(); if (document.hidden || pageHidden || !valid || searching) return;
    invalidate(); setReadPaused(false); setAnnouncement('正在检索候选证据。'); setSearching(true);
    try {
      const response = await requests.get<SearchResult>(`${topicPath(topicId)}/search`, { query: normalized, k: Number(k) });
      if (!validSearch(response)) throw new ApiError(502, 'invalid_response');
      setResult(response); setAnnouncement(`${response.evidence.length} 条候选证据。`); setSearching(false);
    } catch (cause) { if (!aborted(cause)) { setSearching(false); setError(errorMessage(cause)); setAnnouncement('检索失败。'); } }
  }
  async function resolve(evidence: Evidence) {
    if (document.hidden || pageHidden || readPaused || !result) return;
    requests.cancel(); setRelating(false); setRelations(null); setResolved(null); setResolving(evidence.chunk_id); setError(''); setMessage('');
    const { generation_id, index_revision, data_revision } = result.snapshot;
    try {
      const response = await requests.get<ResolveResult>(`${topicPath(topicId)}/evidence/resolve`, {
        snapshot: { generation_id, index_revision, data_revision }, chunk_ids: [evidence.chunk_id],
      });
      const current = response.evidence.find(item => item.chunk_id === evidence.chunk_id);
      if (response.missing_chunk_ids.length || !current || response.snapshot.generation_id !== generation_id || response.snapshot.index_revision !== index_revision || response.snapshot.data_revision !== data_revision) {
        setResult(null); setResolved(null); setMessage('证据已缺失或快照已变化，旧正文已清除，请重新检索。');
      } else {
        setResolved(current); setMessage('已按当前快照重新核验。资料后续仍可能变化，再次使用时请再次核验。');
      }
      setResolving('');
    } catch (cause) {
      if (!aborted(cause)) {
        setResolved(null); setResolving('');
        if (cause instanceof ApiError && (cause.status === 409 || cause.status === 410)) {
          setResult(null); setError('证据版本已失效，旧正文已清除，请重新检索。');
        } else setError(errorMessage(cause));
      }
    }
  }
  async function getRelations() {
    if (document.hidden || pageHidden || readPaused || !result || !result.evidence.length || relating) return;
    const ids = result.evidence.map(item => item.chunk_id);
    if (new Set(ids).size !== ids.length) { setError('候选片段标识重复，请重新检索。'); return; }
    requests.cancel(); setResolving(''); setResolved(null); setRelations(null); setRelating(true); setError(''); setMessage('');
    const { generation_id, index_revision, data_revision } = result.snapshot;
    try {
      const response = await requests.get<unknown>(`${topicPath(topicId)}/evidence/relations`, { snapshot: { generation_id, index_revision, data_revision }, chunk_ids: ids });
      const parsed = parseRelations(response, topicId, result);
      if (!parsed) throw new ApiError(502, 'invalid_response');
      setRelations(parsed); setRelating(false);
    } catch (cause) {
      if (!aborted(cause)) {
        setRelating(false); setRelations(null);
        if (cause instanceof ApiError && (cause.status === 409 || cause.status === 410)) {
          setResult(null); setResolved(null); setError('证据版本已失效，旧正文已清除，请重新检索。');
        } else setError(errorMessage(cause));
      }
    }
  }
  return <section className="panel search-panel" aria-labelledby="search-title"><div className="section-heading"><div><p className="eyebrow">03 / EVIDENCE</p><h2 id="search-title">从原文寻找证据</h2></div><span className="pill">候选检索</span></div>
    <p className="muted">检索只返回资料片段。相关分数不是可回答概率，也不代表事实已经核验。</p>
    <form onSubmit={search}><label htmlFor="query">检索内容</label><textarea id="query" rows={3} value={query} disabled={pageHidden} onChange={event => { invalidate(); setQuery(event.target.value); }} placeholder="输入要查找的概念、问题或关键词…" aria-describedby="query-help" /><div className="search-controls"><div><label htmlFor="candidate-count">候选数量</label><input id="candidate-count" type="number" min={1} max={10} step={1} value={k} disabled={pageHidden} onChange={event => { invalidate(); setK(event.target.value); }} /></div><button className="button-primary" disabled={pageHidden || !valid} aria-disabled={searching} aria-busy={searching}>{searching ? '本机检索中…' : '检索候选'} <span aria-hidden="true">↗</span></button></div><p id="query-help" className="field-help">归一化后 1–256 字；本机模型冷加载可能需要数十秒。修改查询即清空上一轮证据。</p></form>
    <p className="sr-only" role="status" aria-live="polite" aria-atomic="true">{announcement}</p>
    {readPaused && <Notice>页面切到后台后已清除本轮检索与证据结果；请返回前台后显式重新检索。</Notice>}{relating && <Notice>正在核验当前候选的关系声明…</Notice>}{searching && <Notice>正在检索本机索引，请稍候。没有自动重试。</Notice>}{resolving && <Notice>正在按当前资料快照重新核验证据…</Notice>}{error && <Notice error>{error}</Notice>}{message && <Notice>{message}</Notice>}
    {!result && !searching && !error && !message && <Empty><span className="empty-symbol" aria-hidden="true">⌕</span><strong>证据，从你的资料开始</strong><span>先在“采集资料”添加本地文件或指定网址，等待索引完成后再检索。</span></Empty>}
    {result && <div className="search-results"><div className="result-heading"><h3>{result.evidence.length} 条候选证据</h3><span className="pill">{result.retrieval_mode}</span></div><details className="snapshot"><summary>检索快照 · 数据 {result.snapshot.data_revision} / 索引 {result.snapshot.index_revision}</summary><dl><dt>类型</dt><dd>evidence_candidates</dd><dt>Generation</dt><dd>{result.snapshot.generation_id}</dd><dt>Profile</dt><dd>{result.snapshot.profile_id}</dd></dl></details>
      {result.retrieval_mode === 'hybrid' && <p className="field-help">已合并语义和关键词结果。多条候选按相关度、词项覆盖和实体匹配重新排序，显示的融合分数不一定递减。</p>}
      {result.evidence.length === 0 && <Empty>本次没有候选片段。可调整关键词；空结果不能证明资料中没有答案。</Empty>}
      {result.evidence.length > 0 && <div><p className="field-help">仅检查当前 {result.evidence.length} 条候选（最多 10 条），关系不覆盖全部资料。</p><button className="button-outline" onClick={() => void getRelations()} disabled={pageHidden || readPaused || relating}>{relating ? '查询关系中…' : '查看候选原文声明的关系'}</button></div>}
      {relations && <RelationsView relations={relations} />}
      <ol className="evidence-list">{result.evidence.map((evidence, index) => <li className="evidence-card" key={evidence.chunk_id}><div className="evidence-heading"><span className="evidence-number">{String(index + 1).padStart(2, '0')}</span><strong className="break-word">{evidence.source_id}</strong><span className="score">相关分数 {evidence.score.toFixed(4)}</span></div><pre className="evidence-text">{evidence.text}</pre><div className="evidence-meta"><span>第 {evidence.ordinal + 1} 块 · 字符 [{evidence.start}, {evidence.end})</span><abbr title={evidence.version_sha256}>版本 {shortHash(evidence.version_sha256)}</abbr></div><button className="button-outline" onClick={() => void resolve(evidence)} disabled={pageHidden || readPaused || !!resolving}>{resolving === evidence.chunk_id ? '核验中…' : '核验并选用此证据'}</button></li>)}</ol>
    </div>}
    {resolved && <section className="resolved-evidence" aria-labelledby="resolved-title"><p className="eyebrow">VERIFIED EXCERPT</p><h3 id="resolved-title">本次核验通过的原文</h3><p className="break-word"><strong>{resolved.source_id}</strong> · 字符 [{resolved.start}, {resolved.end})</p><PageLocation evidence={resolved} query={normalized} /><pre className="evidence-text">{resolved.text}</pre><dl className="evidence-identifiers"><dt>Chunk ID</dt><dd>{resolved.chunk_id}</dd><dt>来源版本</dt><dd>{resolved.version_sha256}</dd><dt>分块器</dt><dd>{resolved.chunker}</dd></dl><p className="field-help">这是本次核验回传的纯文本；每次选用都会重新 resolve。</p></section>}
    <EntityRelations api={api} topicId={topicId} />
  </section>;
}

function PageLocation({ evidence, query }: { evidence: ResolveResult['evidence'][number]; query: string }) {
  const map = evidence.pdf_page_map;
  if (!map) return null;
  const text = Array.from(evidence.text);
  if (!validPDFPageMap(map) || !map.ranges || text.length !== evidence.end - evidence.start) {
    return <p>PDF 页码不可用</p>;
  }
  const matches = map.ranges.filter(range => {
    const from = Math.max(range.start, evidence.start);
    const to = Math.min(range.end, evidence.end);
    return from < to && query && text.slice(from - evidence.start, to - evidence.start).join('').includes(query);
  });
  return <p className="field-help">{pdfPageLabel(map, evidence)}
    {matches.length > 0 && <> · 检索词原文位于第 {matches.map(m => m.page).join('、')} 页</>}
  </p>;
}
