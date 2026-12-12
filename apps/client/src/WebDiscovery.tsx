import { useEffect, useMemo, useRef, useState } from 'react';
import { Api, ApiError, Requests, aborted } from './api';
import { appendTrialTarget } from './TrialDiscovery';
import { detectDomain, domains, topicPlan, type Domain, type Intent, type Language } from './topic-plan';
import { Notice } from './ui';

type Target = { source_id: string; url: string };
type Props = { api: Api; disabled: boolean; urls: string; onAdd: (target: Target) => void; topicId: string;
  initialTopic?: string; initialQuery?: string };
type Candidate = Target & {
  title: string; excerpt: string; status: 'keep' | 'review' | 'ad'; kind: string; reasons: string[];
};
function isCandidate(item: unknown): item is Candidate {
  if (!item || typeof item !== 'object') return false;
  const row = item as Record<string, unknown>;
  return ['title', 'url', 'excerpt', 'kind', 'source_id'].every(key => typeof row[key] === 'string')
    && (row.status === 'keep' || row.status === 'review' || row.status === 'ad')
    && Array.isArray(row.reasons) && row.reasons.every(reason => typeof reason === 'string');
}

export function WebDiscovery(props: Props) {
  return <Search key={JSON.stringify([props.topicId, props.initialTopic, props.initialQuery])} {...props} />;
}

function Search({ api, disabled, urls, onAdd, topicId, initialTopic = '', initialQuery }: Props) {
  const requests = useMemo(() => new Requests(api), [api]);
  const [subject, setSubject] = useState(initialTopic);
  const [domain, setDomain] = useState<Domain | 'auto'>('auto');
  const [language, setLanguage] = useState<Language>('zh');
  const [intent, setIntent] = useState<Intent>('general');
  const [edited, setEdited] = useState<string | null>(initialQuery ?? null);
  const [consent, setConsent] = useState(false);
  const [items, setItems] = useState<Candidate[] | null>(null);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(false);
  const pending = useRef(false);
  const [alias, setAlias] = useState('');
  const topic = (language === 'en' && alias.trim() ? alias : subject).trim();
  const detected = detectDomain(subject + ' ' + topic);
  const plan = topicPlan(topic, domain === 'auto' ? detected : domain, language, intent);
  const input = edited ?? plan[0].query;
  const query = input.trim();
  const valid = !!topic && Array.from(topic).length <= 80 && Array.from(query).length <= 120
    && query.includes(topic) && !/[\p{Cc}\p{Cs}]/u.test(subject + input);

  function reset() {
    requests.cancel();
    pending.current = false;
    setLoading(false);
    setConsent(false);
    setItems(null);
    setError('');
  }
  useEffect(() => {
    reset();
    return () => requests.cancel();
  }, [requests, disabled]);

  async function search() {
    if (disabled || !valid || !consent || pending.current) return;
    reset();
    pending.current = true;
    setLoading(true);
    const revision = requests.revision;
    try {
      const result = await requests.get<{ provider: unknown; candidates: unknown }>('/v1/discovery/search',
        { scope: topicId, topic, query, language, intent, consent: true }, 'POST');
      if (revision !== requests.revision) return;
      if (result?.provider !== 'tavily' || !Array.isArray(result.candidates) || !result.candidates.every(isCandidate)) {
        setError('搜索结果格式无效。');
        return;
      }
      setItems(result.candidates);
    } catch (cause) {
      if (revision !== requests.revision || aborted(cause)) return;
      const status = cause instanceof ApiError ? cause.responseStatus ?? cause.status : 0;
      setError(status === 429 ? '本次启动的搜索额度已用完，重新勾选不会增加额度。'
        : status === 422 ? '请检查搜索词，移除可能含隐私的数据。'
        : status === 503
        ? 'Tavily 未配置或供应商暂不可用。' : '搜索失败，请重新授权后重试。');
    } finally {
      if (revision === requests.revision) {
        pending.current = false;
        setLoading(false);
      }
    }
  }

  return <div className="trial-discovery" onKeyDown={event => {
    if (event.key === 'Enter' && event.target instanceof HTMLInputElement) event.preventDefault();
  }}>
    <h3>主题资料发现</h3>
    <p className="field-help">独立联网搜索，仅向 Tavily 发送确认后的搜索词。结果在当前主题内存中复用最多 15 分钟。来源和推广标记为初筛，个别评论不代表整体意见。</p>
    <label>搜索主题<input disabled={disabled} value={subject} onChange={event => {
      reset(); setSubject(event.target.value); setAlias(''); setEdited(null);
    }} /></label>
    <label>主题领域<select disabled={disabled} value={domain} onChange={event => {
      reset(); setDomain(event.target.value as typeof domain); setEdited(null);
    }}>
      <option value="auto">自动识别（{domains[detected]}）</option>
      {Object.entries(domains).map(([id, name]) => <option key={id} value={id}>{name}</option>)}
    </select></label>
    <label>搜索语言<select disabled={disabled} value={language} onChange={event => {
      reset(); setLanguage(event.target.value as typeof language); setEdited(null);
    }}>
      <option value="zh">中文优先</option><option value="auto">不限语言</option><option value="en">英文</option>
    </select></label>
    {language === 'en' && <label>英文别名（选填，替代原主题检索）<input disabled={disabled} value={alias} onChange={event => {
      reset(); setAlias(event.target.value); setEdited(null);
    }} /></label>}
    <label>搜索意图<select disabled={disabled} value={intent} onChange={event => {
      reset(); setIntent(event.target.value as typeof intent); setEdited(null);
    }}>
      <option value="general">综合</option><option value="facts">事实核查</option><option value="experience">口碑与体验</option>
    </select></label>
    {topic && <fieldset disabled={disabled}>
      <legend>搜索计划</legend>
      <p className="field-help">按当前意图优先排列。选择一个方向带入搜索词和意图，可在下方编辑后单次授权。</p>
      {plan.map(direction => <button type="button" key={direction.label} onClick={() => {
        reset(); setIntent(direction.intent); setEdited(direction.query);
      }}>{direction.label} · {direction.query}</button>)}
    </fieldset>}
    <label>搜索词<input disabled={disabled} value={input} onChange={event => {
      reset(); setEdited(event.target.value);
    }} /></label>
    <p className="field-help">修改主题、领域、语言或意图会重新生成建议。请检查搜索词，勿填写私密信息。加入草稿后仍需手动提交采集。</p>
    {(subject || input) && !valid && <Notice error>主题需为 1–80 个字符，搜索词需为 1–120 个字符且包含完整主题，请移除控制字符。</Notice>}
    <label><input type="checkbox" checked={consent} disabled={disabled || !valid || loading}
      onChange={event => setConsent(event.target.checked)} />仅授权本次向 Tavily 外发上述搜索词，最多 1 次 basic 请求</label>
    <button type="button" disabled={disabled || !valid || loading || !consent} onClick={search}>
      {loading ? '正在搜索…' : '搜索一次'}
    </button>
    {error && <Notice error>{error}</Notice>}
    {items && (items.length ? <ul>{items.map((item, index) => {
      const target = { source_id: item.source_id, url: item.url };
      const keep = item.status === 'keep';
      const canAdd = keep && !/\s/u.test(item.source_id + item.url) && appendTrialTarget(urls, target) !== null;
      return <li key={index}>
        <strong>{item.title}</strong> · {{ official: '疑似官方', community: '社区', other: '其他' }[item.kind] ?? '其他'} · {{ keep: '可加入', review: '待核实', ad: '疑似推广' }[item.status]}
        <p>{item.reasons.join('、')}</p>
        {item.status === 'review' && <p>{item.excerpt} · {item.url}</p>}
        {keep && <><p>{item.excerpt}</p><p>{item.url}</p>
          <button type="button" disabled={disabled || !canAdd} onClick={() => onAdd(target)}>
            {canAdd ? '添加到网址草稿' : '无法加入草稿（重复、格式无效或已达上限）'} · {item.title}
          </button></>}
      </li>;
    })}</ul> : <p>没有匹配的候选资料。</p>)}
  </div>;
}
