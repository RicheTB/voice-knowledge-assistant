import type { Evidence, SearchResult } from './contracts';

type Edge = {
  subject: string; predicate: string; object: string; chunk_id: string;
  source_id: string; version_sha256: string; start: number; end: number; quote: string;
};
type Relations = { edges: Edge[]; paths: [number, number][]; truncated: boolean };

function hasFields(value: unknown, fields: string[]): value is Record<string, unknown> {
  return !!value && typeof value === 'object' && !Array.isArray(value)
    && Object.keys(value).length === fields.length && fields.every(key => Object.hasOwn(value, key));
}
function integer(value: unknown, min: number, max: number): value is number {
  return typeof value === 'number' && Number.isSafeInteger(value) && value >= min && value <= max;
}
const digest = (v: unknown) => typeof v === 'string' && /^[0-9a-f]{64}$/.test(v);
const publicText = (v: unknown) => typeof v === 'string' && !!v.trim()
  && !/[\0\p{Cs}]/u.test(v) && new TextEncoder().encode(v).length <= 512;

export function validSnapshot(v: unknown): v is SearchResult['snapshot'] {
  return hasFields(v, ['generation_id', 'index_revision', 'data_revision', 'profile_id'])
    && typeof v.generation_id === 'string' && /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/.test(v.generation_id)
    && integer(v.index_revision, 0, Number.MAX_SAFE_INTEGER) && integer(v.data_revision, 0, Number.MAX_SAFE_INTEGER)
    && publicText(v.profile_id);
}
export function validEvidence(e: unknown): e is Evidence {
  if (!hasFields(e, ['chunk_id', 'source_id', 'version_sha256', 'chunker', 'ordinal', 'start', 'end', 'text'])) return false;
  return digest(e.chunk_id) && digest(e.version_sha256) && publicText(e.chunker)
    && typeof e.source_id === 'string' && /^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$/.test(e.source_id)
    && integer(e.ordinal, 0, 2147483647) && integer(e.start, 0, 250000) && integer(e.end, 1, 250000)
    && typeof e.text === 'string' && !/[\0\p{Cs}]/u.test(e.text) && e.end > e.start && e.end - e.start <= 8000
    && Array.from(e.text).length === e.end - e.start;
}
function validCandidate(e: unknown): e is SearchResult['evidence'][number] {
  if (!hasFields(e, ['chunk_id', 'source_id', 'version_sha256', 'chunker', 'ordinal', 'start', 'end', 'text', 'score'])) return false;
  const { score, ...evidence } = e;
  return validEvidence(evidence) && typeof score === 'number' && Number.isFinite(score) && score >= -1 && score <= 1;
}
export function validSearch(v: unknown): v is SearchResult {
  if (!hasFields(v, ['schema_version', 'result_kind', 'retrieval_mode', 'snapshot', 'evidence'])) return false;
  return v.schema_version === 1 && v.result_kind === 'evidence_candidates'
    && (v.retrieval_mode === 'dense' || v.retrieval_mode === 'hybrid') && validSnapshot(v.snapshot)
    && Array.isArray(v.evidence) && v.evidence.length <= 10 && v.evidence.every(validCandidate)
    && new Set(v.evidence.map(e => e.chunk_id)).size === v.evidence.length;
}

const marker = /^【关系：([^【】｜]{1,64})｜([^【】｜]{1,32})｜([^【】｜]{1,64})】$/u;
function matchesEdge(e: unknown, candidates: Evidence[]): e is Edge {
  if (!hasFields(e, ['subject', 'predicate', 'object', 'chunk_id', 'source_id', 'version_sha256', 'start', 'end', 'quote'])) return false;
  if (!integer(e.start, 0, 250000) || !integer(e.end, 1, 250000) || typeof e.quote !== 'string'
      || /[\p{Cc}\p{Cf}\p{Cs}\p{Zl}\p{Zp}]/u.test(e.quote)) return false;
  const fields = marker.exec(e.quote)?.slice(1).map(s => s.trim());
  if (!fields || fields.some(s => !s) || fields[0] === fields[2]
      || e.subject !== fields[0] || e.predicate !== fields[1] || e.object !== fields[2]) return false;
  const candidate = candidates.find(c => c.chunk_id === e.chunk_id);
  return !!candidate && e.source_id === candidate.source_id && e.version_sha256 === candidate.version_sha256
    && e.start >= candidate.start && e.end <= candidate.end && e.end > e.start
    && Array.from(candidate.text).slice(e.start - candidate.start, e.end - candidate.start).join('') === e.quote;
}

export function parseRelations(v: unknown, topic: string, result: { snapshot: SearchResult['snapshot']; evidence: Evidence[] }): Relations | null {
  if (!hasFields(v, ['schema_version', 'topic_id', 'snapshot', 'edges', 'paths', 'truncated'])
      || v.schema_version !== 1 || v.topic_id !== topic || !validSnapshot(v.snapshot)) return null;
  const actual = v.snapshot, expected = result.snapshot;
  if (actual.generation_id !== expected.generation_id || actual.profile_id !== expected.profile_id
      || actual.index_revision !== expected.index_revision || actual.data_revision !== expected.data_revision) return null;
  if (!Array.isArray(v.edges) || v.edges.length > 16 || !Array.isArray(v.paths) || v.paths.length > 12
      || typeof v.truncated !== 'boolean') return null;
  const edges: Edge[] = [];
  const positions = new Set<string>();
  for (const edge of v.edges) {
    if (!matchesEdge(edge, result.evidence)) return null;
    const key = JSON.stringify([edge.source_id, edge.version_sha256, edge.start, edge.end]);
    if (positions.has(key)) return null;
    positions.add(key);
    edges.push(edge);
  }
  const paths: [number, number][] = [];
  for (const path of v.paths) {
    if (!Array.isArray(path) || path.length !== 2 || !path.every(i => integer(i, 0, edges.length - 1))) return null;
    const [a, b] = path;
    if (edges[a].object !== edges[b].subject || edges[a].subject === edges[b].object
        || paths.some(([i, j]) => i === a && j === b)) return null;
    paths.push([a, b]);
  }
  return { edges, paths, truncated: v.truncated };
}

export function RelationsView({ relations, scope = 'candidate', root, direction }: { relations: Relations; scope?: 'candidate' | 'entity'; root?: string; direction?: 'outgoing' | 'incoming' }) {
  const { edges, paths, truncated } = relations;
  const prefix = scope === 'candidate' ? 'relation-edge' : 'entity-relation-edge';
  return <section aria-label={scope === 'candidate' ? '候选原文声明的关系' : '实体原文声明的关系'}>
    <h3>{scope === 'candidate' ? '候选原文声明的关系' : '实体原文声明的关系'}</h3>
    <p>{scope === 'candidate' ? '只查看当前候选' : '查看当前主题已发布索引中的可见片段'}，最多 16 条关系、12 条两跳路径。未显示关系不代表其他资料中没有声明。</p>
    {truncated && <p>结果达到上限，部分关系或路径未显示。</p>}
    {!edges.length && <p>{scope === 'candidate' ? '当前候选中没有可展示的关系声明。' : '当前主题中没有可展示的关系声明。'}</p>}
    <ol>{edges.map((edge, i) => <li id={`${prefix}-${i}`} key={i}>
      {scope === 'entity' && <span>{(direction === 'outgoing' ? edge.subject === root : edge.object === root) ? '直接关系 · ' : '两跳关系 · '}</span>}<strong>{edge.subject} → {edge.predicate} → {edge.object}</strong>
      <p className="break-word">来源 {edge.source_id} · 版本 {edge.version_sha256} · Unicode 码点 [{edge.start}, {edge.end})</p>
      <pre className="evidence-text">{edge.quote}</pre>
    </li>)}</ol>
    {!!edges.length && <><h4>两跳路径</h4>
      {!paths.length && <p>{scope === 'candidate' ? '当前候选中没有可展示的两跳路径。' : '当前主题中没有可展示的两跳路径。'}</p>}
      <ol>{paths.map(([a, b]) => <li key={`${a}-${b}`}>
        <a href={`#${prefix}-${a}`}>关系 {a + 1}</a> → <a href={`#${prefix}-${b}`}>关系 {b + 1}</a>
        <p>{edges[a].subject} → {edges[a].predicate} → {edges[a].object} → {edges[b].predicate} → {edges[b].object}</p>
      </li>)}</ol>
    </>}
  </section>;
}
