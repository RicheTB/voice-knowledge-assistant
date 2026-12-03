import { useEffect, useId, useMemo, useRef, useState } from 'react';
import { Api, ApiError, Requests, aborted, errorMessage } from './api';
import { canonicalSupplementUrl, parseSupplementUrls, parseTargets, trimSupplementQuestion } from './source-contracts';
import { Notice } from './ui';

type Target = { source_id: string; url: string };
type Candidate = Target & { title: string; excerpt: string };
type Props = { api: Api; disabled: boolean; urls: string; mode?: 'sources' | 'initial' | 'supplement'; maxSources?: number; suggestedQuery?: string; onAdd: (candidate: Target) => void };

function hasFields(value: unknown, fields: string[]): value is Record<string, unknown> {
  return !!value && typeof value === 'object' && !Array.isArray(value)
    && Object.keys(value).length === fields.length && fields.every(key => Object.hasOwn(value, key));
}

function displayText(value: unknown, limit: number): value is string {
  return typeof value === 'string' && value.length <= limit && !!value.trim() && !/[\p{Cc}\p{Cs}]/u.test(value);
}

function readCandidates(value: unknown, query: string): Candidate[] {
  const invalid = () => new ApiError(502, 'invalid_response');
  if (!hasFields(value, ['provider', 'query', 'candidates']) || value.provider !== 'trial_catalog_v1'
      || value.query !== query || !Array.isArray(value.candidates) || value.candidates.length > 3) throw invalid();
  const seen = new Set<string>();
  return value.candidates.map(item => {
    if (!hasFields(item, ['source_id', 'title', 'url', 'excerpt']) || typeof item.url !== 'string'
        || typeof item.source_id !== 'string' || !displayText(item.title, 128) || !displayText(item.excerpt, 2048)) throw invalid();
    const match = /^https:\/\/example\.org\/(hours|fees|rules)$/.exec(item.url);
    if (!match || item.source_id !== `trial-${match[1]}` || seen.has(item.source_id)) throw invalid();
    seen.add(item.source_id);
    return { source_id: item.source_id, url: item.url, title: item.title, excerpt: item.excerpt };
  });
}

// Use the same check when rendering the button and when applying it to the latest draft.
export function appendTrialSupplementUrl(current: string, value: string): string | null {
  const urls = current.trim() ? parseSupplementUrls(current) : [];
  const candidate = canonicalSupplementUrl(value);
  if (!urls || urls.length >= 5 || !candidate || urls.includes(candidate)) return null;
  const prefix = current.trimEnd();
  const next = prefix ? prefix + '\n' + candidate : candidate;
  return next.length <= 11000 && parseSupplementUrls(next) ? next : null;
}

export function appendTrialTarget(current: string, candidate: Target, maxSources = 5): string | null {
  const targets = current.trim() ? parseTargets(current) : [];
  if (!Number.isSafeInteger(maxSources) || maxSources < 1 || !targets || targets.length >= maxSources) return null;
  const urls = new Set(targets.map(target => new URL(target.url).href));
  if (urls.size !== targets.length || urls.has(candidate.url) || targets.some(target => target.source_id === candidate.source_id)) return null;
  const line = `${candidate.source_id} ${candidate.url}`;
  const prefix = current.trimEnd();
  const next = prefix ? prefix + '\n' + line : line;
  return next.length <= 11000 && parseTargets(next) ? next : null;
}

export function TrialDiscovery({ api, disabled, urls, mode = 'sources', maxSources = 5, suggestedQuery, onAdd }: Props) {
  const queryId = useId();
  const requests = useMemo(() => new Requests(api), [api]);
  const querySuggestion = mode === 'supplement' ? suggestedQuery ?? '' : '';
  const [query, setQuery] = useState(querySuggestion);
  const querySuggestionRef = useRef(querySuggestion);
  const queryEdited = useRef(false);
  const [items, setItems] = useState<Candidate[] | null>(null);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(false);
  const inFlight = useRef(false);
  useEffect(() => () => requests.cancel(), [requests]);

  function clearPreview() {
    requests.cancel();
    inFlight.current = false;
    setLoading(false);
    setItems(null);
    setError('');
  }
  useEffect(() => {
    if (querySuggestionRef.current === querySuggestion) return;
    querySuggestionRef.current = querySuggestion;
    requests.cancel();
    inFlight.current = false;
    setLoading(false);
    setItems(null);
    setError('');
    if (!queryEdited.current) setQuery(querySuggestion);
  }, [querySuggestion, requests]);
  useEffect(() => { if (disabled) clearPreview(); }, [disabled, requests]);

  const trimmed = trimSupplementQuestion(query);
  const valid = !!trimmed && Array.from(trimmed).length <= 120 && !/[\p{Cc}\p{Cs}]/u.test(query);
  const initialTargets = urls.trim() ? parseTargets(urls) : [];
  const initialDraftWithinLimit = mode !== 'initial' || !!initialTargets && initialTargets.length <= maxSources;
  const append = (candidate: Target) => mode === 'supplement'
    ? appendTrialSupplementUrl(urls, candidate.url)
    : appendTrialTarget(urls, candidate, maxSources);
  const alreadyInDraft = (candidate: Target) => mode === 'supplement'
    ? (urls.trim() ? parseSupplementUrls(urls) : [])?.includes(canonicalSupplementUrl(candidate.url) ?? '') ?? false
    : (urls.trim() ? parseTargets(urls) : [])?.some(target => target.source_id === candidate.source_id
      && new URL(target.url).href === new URL(candidate.url).href) ?? false;

  async function preview() {
    if (disabled || !valid || inFlight.current) return;
    clearPreview();
    inFlight.current = true;
    setLoading(true);
    const revision = requests.revision;
    try {
      const receipt = await requests.get<unknown>('/v1/trial/discovery-preview', { query: trimmed });
      setItems(readCandidates(receipt, trimmed));
    } catch (cause) {
      if (!aborted(cause)) setError(cause instanceof ApiError && cause.code === 'invalid_response'
        ? '预览回执格式无效，请重新查询。' : `${errorMessage(cause)} 请手动重试预览。`);
    } finally {
      if (requests.revision === revision) { inFlight.current = false; setLoading(false); }
    }
  }
  return <div className="trial-discovery">
    <h3>模拟目录候选预览</h3>
    <p className="field-help">输入“费用”“开放”或“借阅”搜索本机示例。{mode === 'supplement' && '查询框会先带入当前补采问题，你可以修改；需手动点击预览。'}候选只会加入草稿；{mode === 'initial'
      ? initialDraftWithinLimit
        ? '在上方字段有效后，请重新确认授权并由你显式创建主题；之后仍需单独启动采集。'
        : '当前首次浅采集草稿格式无效或已超过上限，请修正后再重新确认授权并创建主题。'
      : '请检查候选状态，再由你显式提交。'}</p>
    <label htmlFor={`trial-discovery-query-${queryId}`}>模拟目录查询</label>
    <input id={`trial-discovery-query-${queryId}`} value={query} disabled={disabled} onKeyDown={event => {
      if (event.key === 'Enter') {
        event.preventDefault();
        if (!event.nativeEvent.isComposing) void preview();
      }
    }} onChange={event => { queryEdited.current = true; clearPreview(); setQuery(event.target.value); }} />
    {query && !valid && <Notice error>请输入 1–120 个字符，并移除控制字符。</Notice>}
    <button type="button" disabled={disabled || loading || !valid} onClick={() => void preview()}>{loading ? '正在预览…' : '预览模拟候选'}</button>
    {error && <Notice error>{error}</Notice>}
    {items && (items.length ? <ul>{items.map(item => {
      const inDraft = alreadyInDraft(item);
      const canAppend = !inDraft && append(item) !== null;
      return <li key={item.source_id}>
        <strong>{item.title}</strong><p>{item.excerpt}</p><p>{item.url} · {item.source_id}</p>
        <button type="button" disabled={disabled || loading || !canAppend} onClick={() => onAdd(item)}>
          {inDraft ? '已在草稿中' : canAppend
            ? `添加到${mode === 'supplement' ? '补采' : mode === 'initial' ? '首次浅采集' : '网址'}草稿`
            : '无法加入草稿（重复、格式无效或已达上限）'} · {item.title}
        </button>
      </li>;
    })}</ul> : <p>没有匹配的模拟候选。</p>)}
  </div>;
}
