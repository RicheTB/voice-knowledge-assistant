import { useEffect, useMemo, useRef, useState } from 'react';
import { Api, ApiError, Requests, aborted } from './api';
import { normalizedText, type ChatResponse } from './chat-contracts';
import { parseSupplementUrls } from './source-contracts';
import { Notice } from './ui';

type Open = (question: string, gap: 'missing_evidence', url: string) => void;
type Hit = { url: string; title: string; excerpt: string; reasons: string[] };
type Permit = { key: string; question: string; query: string; topic: string; id?: string };
type Outcome = { id: string; gap: string; hits: Hit[]; message: string };

// Never derive free text for egress from private documents, model output or chat history.
export function category(question: string) {
  if (/口碑|反馈|评价|玩家|体验|好看|喜欢|值得|reviews?/i.test(question))
    return { intent: 'experience', suffix: '体验 口碑 评价' };
  if (/价格|多少钱|售价|费用|price/i.test(question)) return { intent: 'facts', suffix: '价格 公告' };
  if (/何时|时间|日期|上线|发布|什么时候|date/i.test(question)) return { intent: 'facts', suffix: '发布时间 公告' };
  if (/版本|更新|版本号|version/i.test(question)) return { intent: 'facts', suffix: '版本 更新日志' };
  return { intent: 'general', suffix: '' };
}

export function useGapDiscovery(api: Api, scope: string, question: string, response: ChatResponse | null, open?: Open) {
  const requests = useMemo(() => new Requests(api), [api]);
  const [subject, setSubject] = useState('');
  const [edited, setEdited] = useState<string | null>(null);
  const [consent, setConsent] = useState(false);
  const [result, setResult] = useState<Outcome | null>(null);
  const [waiting, setWaiting] = useState(false);
  const pending = useRef<Permit | null>(null);
  const topic = subject.trim();
  const query = (edited ?? (topic ? topic + ' ' + category(question).suffix : '')).trim();
  const valid = !!topic && !!question.trim() && query.includes(topic) && Array.from(topic).length <= 80
    && Array.from(query).length <= 120 && !/[\p{C}@]|:\/\/|(?:sk|tvly)-|\d{7,}/iu.test(query);
  useEffect(() => { setConsent(false); setEdited(null); }, [question]);
  function stop() {
    pending.current = null; setWaiting(false); requests.cancel(); setResult(null); setConsent(false);
  }
  useEffect(() => {
    function hide() { if (document.hidden) stop(); }
    document.addEventListener('visibilitychange', hide);
    return () => { pending.current = null; requests.cancel(); document.removeEventListener('visibilitychange', hide); };
  }, [requests]);
  function begin(key: string) {
    stop();
    if (valid && consent && !document.hidden) {
      setWaiting(true);
      pending.current = { key, topic, query, question: normalizedText(question) };
    }
  }
  function receive(value: ChatResponse, key?: string) {
    const permit = pending.current;
    if (!permit) return;
    if (key === permit.key && !permit.id) permit.id = value.response_id;
    if (document.hidden || permit.id !== value.response_id || value.topic_id !== scope ||
        value.question !== permit.question) { stop(); return; }
    if (value.state === 'running') return;
    pending.current = null; setWaiting(false);
    const answer = value.result;
    if (value.state !== 'succeeded' || !answer ||
        !['insufficient_evidence', 'partially_answered'].includes(answer.status)) return;
    const gap = answer.status === 'partially_answered' ? answer.unanswered_questions?.[0] : value.question;
    if (!gap) return;
    const id = value.response_id;
    setResult({ id, gap, hits: [], message: '资料不足，正在按本次授权查找候选来源…' });
    const version = requests.revision;
    void requests.get<{provider:string; candidates:(Hit & {status:string})[]}>('/v1/discovery/search', {
      scope, topic: permit.topic, query: permit.query, intent: category(gap).intent,
      language: 'auto', consent: true,
    }, 'POST').then(data => {
      if (version !== requests.revision || document.hidden) return;
      if (data.provider !== 'tavily' || !Array.isArray(data.candidates)) throw new Error();
      const hits = data.candidates.filter(item => item?.status === 'keep' && typeof item.url === 'string'
        && parseSupplementUrls(item.url)?.[0] === item.url && typeof item.title === 'string'
        && typeof item.excerpt === 'string' && Array.isArray(item.reasons) && item.reasons.every(r => typeof r === 'string'));
      setResult({ id, gap, hits, message: hits.length ? '已找到候选来源，尚未访问。加入草稿后需核对主机授权并提交。' : '没有通过初筛的候选来源。' });
    }).catch(error => {
      if (version !== requests.revision || document.hidden || aborted(error)) return;
      const status = error instanceof ApiError ? error.responseStatus ?? error.status : 0;
      setResult({ id, gap, hits: [], message: status === 429 ? '搜索额度已用完。'
        : status === 422 ? '搜索词未通过隐私或格式检查。' : '未配置 Tavily 或搜索暂不可用。没有自动重试。' });
    });
  }
  return { begin, receive, stop,
    controls: waiting ? <div role="status">本次提问正在等待缺答判断。获准搜索词为「{pending.current?.query}」。
      <button type="button" onClick={stop}>撤销待执行搜索</button>
    </div> : <details className="trial-discovery"><summary>资料不足时搜索一次（可选）</summary>
      <p>仅向 Tavily 发送下方确认的公开搜索词，不发送原问题、文档或对话。请勿输入隐私信息。单次 Basic 搜索可能计费。</p>
      <label>公开主题或实体<input value={subject} onChange={e => { setSubject(e.target.value); setEdited(null); setConsent(false); }} /></label>
      <label>缺口搜索词<input value={query} onChange={e => { setEdited(e.target.value); setConsent(false); }} /></label>
      {topic && !valid && <p>请先填写问题，并确认公开主题不超过 80 字，搜索词包含该主题且不超过 120 字，无敏感内容。</p>}
      <label><input type="checkbox" disabled={!valid} checked={consent} onChange={e => setConsent(e.target.checked)} />仅本次提问缺答时允许自动搜索上述词一次</label>
    </details>,
    panel: result && response?.response_id === result.id && <section aria-label="缺口搜索结果">
      <Notice>{result.message}</Notice>
      {result.hits.map(hit => <article key={hit.url}><strong>{hit.title}</strong><p>{hit.excerpt}</p><p>{hit.url} · {hit.reasons.join('、')}</p>
        {open && <button type="button" onClick={() => open(result.gap, 'missing_evidence', hit.url)}>加入补采草稿 · {hit.title}</button>}</article>)}
    </section>,
  };
}
