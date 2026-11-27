import { useEffect, useState } from 'react';
import type { FormEvent } from 'react';
import { Api, ApiError, aborted, errorMessage } from './api';
import { topicPath } from './contracts';
import type { Evidence, SearchResult } from './contracts';
import { parseRelations, RelationsView, validEvidence, validSnapshot } from './Relations';
import { Notice, useRequests } from './ui';

type Direction = 'outgoing' | 'incoming';
type Parsed = NonNullable<ReturnType<typeof parseRelations>>;

export function parseEntityRelations(value: unknown, topic: string, entity: string, direction: Direction): { relations: Parsed; snapshot: SearchResult['snapshot'] } | null {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return null;
  const v = value as Record<string, unknown>;
  const fields = ['schema_version', 'topic_id', 'entity', 'direction', 'snapshot', 'edges', 'paths', 'truncated', 'evidence'];
  if (Object.keys(v).length !== fields.length || !fields.every(k => Object.hasOwn(v, k)) || v.schema_version !== 1
      || v.topic_id !== topic || v.entity !== entity || v.direction !== direction || !validSnapshot(v.snapshot)
      || !Array.isArray(v.evidence) || v.evidence.length > 16 || !v.evidence.every(validEvidence)) return null;
  const evidence: Evidence[] = v.evidence;
  if (new Set(evidence.map(e => e.chunk_id)).size !== evidence.length) return null;
  const relations = parseRelations({ schema_version: 1, topic_id: topic, snapshot: v.snapshot, edges: v.edges, paths: v.paths, truncated: v.truncated }, topic, { snapshot: v.snapshot, evidence });
  if (!relations) return null;
  const used = new Set(relations.edges.map(e => e.chunk_id));
  if (used.size !== evidence.length || evidence.some(e => !used.has(e.chunk_id))) return null;
  const pathEdges = new Set<number>();
  for (const [a, b] of relations.paths) {
    if (direction === 'outgoing' ? relations.edges[a].subject !== entity : relations.edges[b].object !== entity) return null;
    pathEdges.add(a); pathEdges.add(b);
  }
  if (relations.edges.some((edge, i) => (direction === 'outgoing' ? edge.subject !== entity : edge.object !== entity) && !pathEdges.has(i))) return null;
  return { relations, snapshot: v.snapshot };
}

export function EntityRelations({ api, topicId }: { api: Api; topicId: string }) {
  const requests = useRequests(api);
  const [pageHidden, setPageHidden] = useState(document.hidden);
  const [readPaused, setReadPaused] = useState(document.hidden);
  const [entity, setEntity] = useState('');
  const [direction, setDirection] = useState<Direction>('outgoing');
  const [result, setResult] = useState<ReturnType<typeof parseEntityRelations>>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const trimmed = entity.trim();
  const valid = Array.from(trimmed).length >= 1 && Array.from(trimmed).length <= 64 && !/[【】｜\p{Cc}\p{Cf}\p{Cs}\p{Zl}\p{Zp}]/u.test(entity);
  function clear() { requests.cancel(); setResult(null); setLoading(false); setError(''); }
  useEffect(() => {
    const visibility = () => {
      setPageHidden(document.hidden);
      if (!document.hidden) return;
      requests.cancel(); setResult(null); setLoading(false); setError(''); setReadPaused(true);
    };
    document.addEventListener('visibilitychange', visibility);
    visibility();
    return () => { document.removeEventListener('visibilitychange', visibility); requests.cancel(); };
  }, [requests]);
  async function submit(event: FormEvent) {
    event.preventDefault(); if (document.hidden || pageHidden || !valid || loading) return;
    clear(); setReadPaused(false); setLoading(true);
    try {
      const response = await requests.get<unknown>(`${topicPath(topicId)}/relations/explore`, { entity: trimmed, direction });
      const parsed = parseEntityRelations(response, topicId, trimmed, direction);
      if (!parsed) throw new ApiError(502, 'invalid_response');
      setResult(parsed); setLoading(false);
    } catch (cause) {
      if (!aborted(cause)) {
        setLoading(false); setResult(null);
        setError(cause instanceof ApiError && cause.status === 409 && cause.code === 'relation_index_not_ready'
          ? '当前索引还没有关系数据。请先完成关系索引升级，或重建当前主题索引后再查询。'
          : cause instanceof ApiError && (cause.status === 409 || cause.status === 410)
            ? '主题或索引已变化，旧关系已清除；请检查当前主题与索引后重新查询。' : errorMessage(cause));
      }
    }
  }
  return <section aria-label="按实体查询主题关系">
    <h3>按实体查询主题关系</h3>
    <p className="field-help">输入资料里标注的实体名，如“书林路”，查看当前主题已发布的关系。</p>
    <form onSubmit={submit}>
      <label htmlFor="relation-entity">实体名称</label>
      <input id="relation-entity" value={entity} disabled={pageHidden} onChange={e => { clear(); setEntity(e.target.value); }} />
      <label htmlFor="relation-direction">关系方向</label>
      <select id="relation-direction" value={direction} disabled={pageHidden} onChange={e => { clear(); setDirection(e.target.value as Direction); }}>
        <option value="outgoing">从实体出发</option><option value="incoming">指向实体</option>
      </select>
      <button className="button-outline" disabled={pageHidden || !valid || loading}>{loading ? '查询实体关系中…' : '查询实体关系'}</button>
      <p className="field-help">去除首尾空白后 1–64 字；不能包含关系标记分隔符或控制字符。</p>
    </form>
    {readPaused && <Notice>页面切到后台后已清除本轮实体关系；请返回前台后显式重新查询。</Notice>}{loading && <Notice>正在查询当前主题关系…</Notice>}{error && <Notice error>{error}</Notice>}
    {result && <><details className="snapshot"><summary>查询快照 · 数据 {result.snapshot.data_revision} / 索引 {result.snapshot.index_revision}</summary><p className="break-word">{result.snapshot.generation_id} · {result.snapshot.profile_id}</p></details><RelationsView relations={result.relations} scope="entity" root={trimmed} direction={direction} /></>}
  </section>;
}
