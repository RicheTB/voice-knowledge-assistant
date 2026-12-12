import { useLayoutEffect, useEffect, useRef, useState } from 'react';
import type { FormEvent } from 'react';
import { Api, ApiError, aborted, errorMessage, outcomeUnknown } from './api';
import { topicPath } from './contracts';
import { Notice, useRequests } from './ui';
import { collectionTerminal, envelope, isPolicy, parseSupplementUrls, sourceError } from './source-contracts';
import type { ModelConfig, PolicySummary } from './chat-contracts';
import type { CollectionPolicy } from './source-contracts';
import { isResearchPolicyInput, rememberResearchRun, researchOutcome, researchPolicy, researchReasons, researchRuns, researchSession, researchUuid } from './research-contracts';
import type { ResearchPolicy, ResearchPolicyInput, ResearchRun } from './research-contracts';

const unavailable = (cause: unknown) => cause instanceof ApiError && [403, 404, 503].includes(cause.status)
  ? '自动补采不可用：来源接口、网络授权或本机服务门禁未开放。请核对服务端与“资料与检索”的来源授权；页面不会自动启用网络。'
  : errorMessage(cause);
const networkIsAuthorized = (network: CollectionPolicy | null) => network?.mode === 'progressive' && network.network_authorized && !!network.expires_at && Date.parse(network.expires_at) > Date.now();
const phases = {
  queued: '采集排队', running: '正在采集', failed: '采集失败', cancelled: '采集已取消',
  index_queued: '采集完成，索引排队', index_running: '正在建立本机索引', index_failed: '索引失败',
  index_cancelled: '索引已取消', index_stale: '资料或索引已失效', complete: '索引可用', no_new_information: '没有新文字，已停止',
};
function useRunCancel(api: Api, topicId: string) {
  const requests = useRequests(api);
  const store = researchSession(api, topicId).state;
  const [busy, setBusy] = useState(false);
  const [, redraw] = useState(0);
  async function cancel(run: ResearchRun): Promise<ResearchRun | null> {
    if (busy || store.cancellations.has(run.run_id) || !run.collection || collectionTerminal(run.collection)) return null;
    rememberResearchRun(store, run);
    store.cancellations.set(run.run_id, '取消结果待核对；只查询原响应，不重复 POST。');
    setBusy(true);
    try {
      const value = researchOutcome(await requests.get<unknown>(`${topicPath(topicId)}/research-runs/${run.run_id}/cancel`, {}), run.response_id, run, topicId);
      if (!value) throw new ApiError(502, 'invalid_response');
      rememberResearchRun(store, value);
      store.cancellations.set(run.run_id, '已收到取消回执；后续仅查询原响应核对任务状态。未用请求预留不退还。');
      return value;
    } catch (cause) {
      if (!aborted(cause)) store.cancellations.set(run.run_id, `${unavailable(cause)} 取消未确认；只查询原响应，不重复 POST。`);
      return null;
    } finally { setBusy(false); redraw(value => value + 1); }
  }
  return { cancel, busy, store };
}
function RunView({ run, cancellation, busy, onCancel, onRefresh }: { run: ResearchRun; cancellation?: string; busy: boolean; onCancel: () => void; onRefresh?: () => void }) {
  const collection = run.collection;
  return <article className="research-run" aria-label={`补采决定 ${run.run_id}`}>
    <p className="mono break-word">决定 {run.run_id}<br />原响应 {run.response_id}</p>
    <p className="field-help">授权版本 {run.policy_revision} · {run.created_at}</p>
    {run.decision === 'stopped' ? <Notice>停止原因：{researchReasons[run.reason!]}</Notice> : collection && <>
      {collection.supplement && <p>本轮补采问题：{collection.supplement.question}</p>}
      <p><strong>{phases[collection.phase]}</strong> · 实际网页请求 {collection.request_count}{collection.supplement ? ` / ${collection.supplement.request_limit}` : ''}</p>
      <p className="field-help mono break-word">原采集任务 {collection.task_id}{collection.index && <><br />子索引任务 {collection.index.task_id}</>}</p>
      {collection.error_code && <Notice error>{sourceError(new ApiError(422, collection.error_code))}</Notice>}
      {collection.index?.error_code && <Notice error>子索引未完成：{collection.index.error_code}</Notice>}
      {collection.phase === 'complete' && <Notice>资料索引已可用。默认请显式再次提问以使用新资料。</Notice>}
      {collection.phase === 'no_new_information' && <Notice>文字版本未变化，本轮到此停止。</Notice>}
      {!collectionTerminal(collection) && <button className="button-danger" disabled={busy || !!cancellation} onClick={onCancel}>取消此自动补采</button>}
    </>}
    {cancellation && <Notice>{cancellation}</Notice>}
    {onRefresh && <button disabled={busy} onClick={onRefresh}>仅查询原响应的补采决定</button>}
  </article>;
}

function useIndexedNotice(onIndexed?: () => void) {
  const callback = useRef(onIndexed); callback.current = onIndexed;
  const notified = useRef(new Set<string>());
  return (runs: ResearchRun[]) => {
    const fresh = runs.filter(run => run.collection?.phase === 'complete' && !notified.current.has(run.run_id));
    fresh.forEach(run => notified.current.add(run.run_id));
    if (fresh.length) callback.current?.();
  };
}

type ResearchPanelProps = {
  api: Api; topicId: string; onIndexed?: () => void; policyRefreshVersion?: number;
  refreshedSourcePolicyVersion?: number | null; refreshedSourcePolicy?: CollectionPolicy | null;
  onRefreshSourcePolicy?: () => void;
};
export function ResearchPanel({ api, topicId, onIndexed, policyRefreshVersion = 0, refreshedSourcePolicyVersion = null, refreshedSourcePolicy = null, onRefreshSourcePolicy }: ResearchPanelProps) {
  return <ConnectedResearchPanel key={`${researchSession(api, topicId).id}:${topicId}`} api={api} topicId={topicId} onIndexed={onIndexed} policyRefreshVersion={policyRefreshVersion} refreshedSourcePolicyVersion={refreshedSourcePolicyVersion} refreshedSourcePolicy={refreshedSourcePolicy} onRefreshSourcePolicy={onRefreshSourcePolicy} />;
}
function ConnectedResearchPanel({ api, topicId, onIndexed, policyRefreshVersion, refreshedSourcePolicyVersion, refreshedSourcePolicy, onRefreshSourcePolicy }: Required<Omit<ResearchPanelProps, 'onIndexed' | 'onRefreshSourcePolicy'>> & Pick<ResearchPanelProps, 'onIndexed' | 'onRefreshSourcePolicy'>) {
  const indexed = useIndexedNotice(onIndexed);
  const policyReads = useRequests(api);
  const runReads = useRequests(api);
  const { cancel, busy: cancelling, store } = useRunCancel(api, topicId);
  const [pageHidden, setPageHidden] = useState(document.hidden);
  const [readPaused, setReadPaused] = useState(document.hidden || store.readRecovery.required);
  const saveController = useRef<AbortController | null>(null);
  const [policy, setPolicy] = useState<ResearchPolicy | null>(null);
  const [loadedNetwork, setLoadedNetwork] = useState<CollectionPolicy | null>(null);
  const policyRefreshVersionRef = useRef(policyRefreshVersion);
  policyRefreshVersionRef.current = policyRefreshVersion;
  const network = policyRefreshVersion === 0 ? loadedNetwork
    : refreshedSourcePolicyVersion === policyRefreshVersion ? refreshedSourcePolicy
      : onRefreshSourcePolicy ? null : loadedNetwork;
  const [loading, setLoading] = useState(!document.hidden && !store.readRecovery.required);
  const [saving, setSaving] = useState(false);
  const [notice, setNotice] = useState('');
  const [locked, setLocked] = useState(!!store.policyAttempt);
  const [enabled, setEnabled] = useState(false);
  const [partialAnswersEnabled, setPartialAnswersEnabled] = useState(false);
  const [urls, setUrls] = useState('');
  const [maxRuns, setMaxRuns] = useState('1');
  const [perRun, setPerRun] = useState('3');
  const [total, setTotal] = useState('6');
  const [seconds, setSeconds] = useState('120');
  const [ttl, setTtl] = useState('3600');
  const [expiryTick, tick] = useState(0);
  const handledExpiredAt = useRef('');
  const [runs, setRuns] = useState<ResearchRun[]>([]);
  const [hasMore, setHasMore] = useState(false);
  const [runsBusy, setRunsBusy] = useState(false);
  const [runsError, setRunsError] = useState('');
  const path = topicPath(topicId);
  function completeManualRead(kind: 'policy' | 'runs') {
    if (!store.readRecovery.required) return;
    store.readRecovery[kind] = true;
    if (store.readRecovery.policy && store.readRecovery.runs) {
      store.readRecovery.required = false;
      setReadPaused(false);
    }
  }
  function fill(value: ResearchPolicy) {
    setPolicy(value); setEnabled(value.enabled); setPartialAnswersEnabled(value.trigger === 'no_candidates_or_partially_answered'); setUrls(value.urls.join('\n'));
    setMaxRuns(String(value.max_runs || 1)); setPerRun(String(value.per_run_request_limit || 3));
    setTotal(String(value.total_request_limit || 6)); setSeconds(String(value.run_seconds || 120));
  }
  async function loadPolicy(readSource = true, explicit = false) {
    if (saving) return false;
    if (document.hidden || store.readRecovery.required && !explicit) {
      if (document.hidden) { store.readRecovery.required = true; store.readRecovery.policy = false; store.readRecovery.runs = false; }
      setReadPaused(true); setLoading(false); return false;
    }
    policyReads.cancel(); const requestVersion = policyReads.revision; const sourceVersion = policyRefreshVersionRef.current;
    setLoading(true); setNotice(''); setPolicy(null);
    if (readSource) setLoadedNetwork(null);
    try {
      const [raw, source] = await Promise.all([
        policyReads.get<unknown>(`${path}/research-policy`),
        readSource ? policyReads.get<unknown>(`${path}/collection-policy`) : Promise.resolve(undefined),
      ]);
      const value = researchPolicy(raw);
      const authorization = source === undefined ? null : envelope(source, 'policy', isPolicy);
      if (store.policyAttempt) {
        if (value.revision < store.policyAttempt.expected_revision) throw new ApiError(502, 'invalid_response');
        if (value.revision > store.policyAttempt.expected_revision) {
          store.policyAttempt = null; setLocked(false);
          setNotice('已只读核对更新后的授权版本。请核对当前策略；不会重发上次保存。');
        } else setNotice('保存结果仍未知：当前读取未显示版本推进。继续锁定写入，只能 GET 核对，不重发 PUT。');
      }
      fill(value);
      if (authorization && sourceVersion === policyRefreshVersionRef.current) setLoadedNetwork(authorization);
      if (explicit) completeManualRead('policy');
      return true;
    } catch (cause) {
      if (!aborted(cause)) setNotice(unavailable(cause));
      return false;
    }
    finally { if (requestVersion === policyReads.revision) setLoading(false); }
  }
  function refreshPolicy() {
    if (document.hidden) return;
    if (onRefreshSourcePolicy) {
      onRefreshSourcePolicy();
      void loadPolicy(false, true);
    } else void loadPolicy(true, true);
  }
  async function loadRuns(explicit = false) {
    if (document.hidden || store.readRecovery.required && !explicit) {
      if (document.hidden) { store.readRecovery.required = true; store.readRecovery.policy = false; store.readRecovery.runs = false; }
      setReadPaused(true); setRunsBusy(false); return false;
    }
    runReads.cancel(); const version = runReads.revision; setRunsBusy(true); setRunsError(''); setRuns([]); setHasMore(false);
    try {
      const value = researchRuns(await runReads.get<unknown>(`${path}/research-runs`), topicId);
      value.runs.forEach(run => rememberResearchRun(store, run));
      setRuns(value.runs); setHasMore(value.has_more); indexed(value.runs);
      if (explicit) completeManualRead('runs');
      return true;
    } catch (cause) { if (!aborted(cause)) setRunsError(unavailable(cause)); return false; }
    finally { if (version === runReads.revision) setRunsBusy(false); }
  }
  async function refreshRun(run: ResearchRun) {
    if (runsBusy || document.hidden || store.readRecovery.required) return;
    const version = runReads.revision;
    setRunsBusy(true); setRunsError('');
    try {
      const value = researchOutcome(await runReads.get<unknown>(`${path}/responses/${run.response_id}/research`), run.response_id, run, topicId);
      if (!value) throw new ApiError(502, 'invalid_response');
      rememberResearchRun(store, value); setRuns(previous => previous.map(item => item.run_id === run.run_id ? value : item)); indexed([value]);
    } catch (cause) {
      if (!aborted(cause)) { setRuns(previous => previous.filter(item => item.run_id !== run.run_id)); setRunsError(`${unavailable(cause)} 请刷新最近决定，保留原响应身份。`); }
    } finally { if (version === runReads.revision) setRunsBusy(false); }
  }
  useEffect(() => {
    const visibility = () => {
      setPageHidden(document.hidden);
      if (!document.hidden) return;
      store.readRecovery.required = true; store.readRecovery.policy = false; store.readRecovery.runs = false;
      policyReads.cancel(); runReads.cancel();
      setReadPaused(true); setLoading(false); setRunsBusy(false); setRuns([]); setHasMore(false); setRunsError('');
    };
    document.addEventListener('visibilitychange', visibility);
    if (document.hidden) visibility();
    else { void loadPolicy(policyRefreshVersion === 0); void loadRuns(); }
    return () => { saveController.current?.abort(); policyReads.cancel(); runReads.cancel(); document.removeEventListener('visibilitychange', visibility); };
  }, []);
  useEffect(() => {
    const dates = [network?.expires_at, policy?.expires_at].filter((date): date is string => !!date).map(Date.parse).filter(Number.isFinite);
    if (!dates.length) { handledExpiredAt.current = ''; return; }
    const now = Date.now();
    const expired = dates.filter(date => date <= now).sort((a, b) => a - b);
    const expiredKey = expired.join(',');
    if (expired.length && handledExpiredAt.current !== expiredKey) {
      handledExpiredAt.current = expiredKey;
      const timeout = setTimeout(() => tick(value => value + 1), 1);
      return () => clearTimeout(timeout);
    }
    const future = dates.filter(date => date > now);
    if (!future.length) return;
    const deadline = Math.min(...future);
    const timeout = setTimeout(() => {
      const crossed = dates.filter(date => date <= Date.now()).sort((a, b) => a - b);
      if (crossed.length) handledExpiredAt.current = crossed.join(',');
      tick(value => value + 1);
    }, Math.min(2_147_483_647, Math.max(1, deadline - now + 1)));
    return () => clearTimeout(timeout);
  }, [network, policy, expiryTick]);
  const parsed = parseSupplementUrls(urls);
  const input: ResearchPolicyInput = {
    enabled, partial_answers_enabled: enabled && partialAnswersEnabled, expected_revision: policy?.revision ?? 0, urls: enabled ? parsed ?? [] : [], max_runs: enabled ? Number(maxRuns) : 0,
    per_run_request_limit: enabled ? Number(perRun) : 0, total_request_limit: enabled ? Number(total) : 0,
    run_seconds: enabled ? Number(seconds) : 0, ttl_seconds: enabled ? Number(ttl) : 0,
  };
  const authorized = networkIsAuthorized(network);
  const hostsAllowed = !!parsed && !!network && parsed.every(url => network.allowed_hosts.includes(new URL(url).hostname));
  const valid = isResearchPolicyInput(input) && (!enabled || authorized && hostsAllowed);
  async function save(event: FormEvent) {
    event.preventDefault();
    if (!policy || loading || saving || locked || readPaused || store.readRecovery.required || store.policyAttempt || !valid || enabled && !networkIsAuthorized(network)) return;
    policyReads.cancel();
    const controller = new AbortController(); saveController.current = controller;
    const submitted = input;
    store.policyAttempt = submitted; setLocked(true); setSaving(true); setNotice('正在保存新授权；未知结果将锁定写入，直到只读核对。');
    try {
      const value = researchPolicy(await api.request<unknown>(`${path}/research-policy`, controller.signal, submitted, 'PUT'), submitted);
      if (controller.signal.aborted) return;
      store.policyAttempt = null; setLocked(false); fill(value);
      setNotice(value.enabled ? '已保存新的明确授权，额度从本版本重新计算。' : '自动补采已停用，仅取消此功能关联的在途采集与子索引。');
      void loadRuns();
    } catch (cause) {
      if (aborted(cause)) return;
      if (!outcomeUnknown(cause)) { store.policyAttempt = null; setLocked(false); }
      setPolicy(null);
      setNotice(`${unavailable(cause)} ${store.policyAttempt ? '保存结果未知，写入已锁定。请只读核对原主题策略，不重发 PUT。' : '保存未获接受。请刷新策略核对版本，再明确保存；不会自动重发。'}`);
    } finally { if (!controller.signal.aborted) setSaving(false); }
  }
  return <section className="panel research-panel" aria-label="自动补采设置"><div className="section-heading"><div><p className="eyebrow">BOUNDED RESEARCH</p><h2>自动补采</h2></div><button disabled={loading || saving || pageHidden} onClick={refreshPolicy}>只读刷新补采策略</button></div>
    <p>自动补采默认仅在零候选回答时按原问题补采。你可以另行勾选部分回答补采；每轮只针对答案中明确列出的缺答子问题。</p>
    <p className="field-help">问题仅保存在本机，补采的模型调用次数为 0。索引完成后默认手动提问，也可在对应回答下单独授权一次付费重答。</p>
    {loading && <Notice>正在核对当前补采与来源授权…</Notice>}
    {readPaused && <Notice>页面处于后台暂停状态；回到前台后请分别刷新策略与最近决定，再继续修改。</Notice>}
    {notice && <Notice>{notice}</Notice>}
    {locked && <Notice>原主题策略保存待核对，写入锁定；离开或切换标签不会解除。只能只读刷新补采策略。</Notice>}
    {network && !authorized && <Notice>来源网络授权未开放或已到期，自动补采不可用。请在“资料与检索”明确授权，页面不会静默启用。</Notice>}
    {policy && <div className="research-budget"><strong>当前授权版本 {policy.revision} · {policy.enabled ? policy.live && !!policy.expires_at && Date.parse(policy.expires_at) > Date.now() ? '有效' : '当前不可运行' : '未启用'}</strong><p>已安排 {policy.started_runs} / {policy.max_runs} 次；已分配请求预留 {policy.allocated_requests} / {policy.total_request_limit}。</p>{policy.expires_at && <p className="field-help">到期 {policy.expires_at}</p>}<ul className="mono break-word">{policy.urls.map(url => <li key={url}>{url}</li>)}</ul></div>}
    <form onSubmit={event => void save(event)}><fieldset disabled={loading || saving || locked || readPaused || !policy}>
      <label className="checkbox-label"><input type="checkbox" checked={enabled} onChange={event => { const checked = event.target.checked; setEnabled(checked); if (!checked) setPartialAnswersEnabled(false); }} />启用已登记网址的自动补采</label>
      <label className="checkbox-label"><input type="checkbox" checked={enabled && partialAnswersEnabled} disabled={!enabled} onChange={event => setPartialAnswersEnabled(event.target.checked)} />另行授权对部分回答的明确缺答项自动补采</label>
      <label htmlFor="research-urls">精确 HTTPS 网址（每行一个，1–5 个）</label><textarea id="research-urls" value={urls} maxLength={10300} disabled={!enabled} onChange={event => setUrls(event.target.value)} placeholder="https://docs.example.org/chosen-page" />
      <p className="field-help">只使用你登记的路径与查询参数，网址主机须在现行来源授权内。不会替你选择网址或供应商。</p>
      <div className="research-limits">{[
        { id: 'research-runs', label: '最多自动补采次数（1–5）', value: maxRuns, setter: setMaxRuns, min: 1, max: 5 },
        { id: 'research-per-run', label: '每轮请求预留（1–20，至少为网址数）', value: perRun, setter: setPerRun, min: 1, max: 20 },
        { id: 'research-total', label: '本版本请求总预留上限（1–20）', value: total, setter: setTotal, min: 1, max: 20 },
        { id: 'research-seconds', label: '每轮耗时上限（30–600 秒）', value: seconds, setter: setSeconds, min: 30, max: 600 },
        { id: 'research-ttl', label: '新授权有效期（1–86400 秒）', value: ttl, setter: setTtl, min: 1, max: 86400 },
      ].map(({ id, label, value, setter, min, max }) => <div key={id}><label htmlFor={id}>{label}</label><input id={id} type="number" min={min} max={max} step="1" disabled={!enabled} value={value} onChange={event => setter(event.target.value)} /></div>)}</div>
      <div className="research-preview" aria-label="新授权预览"><strong>保存即明确替换授权</strong><p>{enabled ? `将登记 ${parsed?.length ?? 0} 个精确网址，最多 ${maxRuns || '0'} 次；每轮完整预占 ${perRun || '0'} 个请求，总预留不超过 ${total || '0'}，每轮 ${seconds || '0'} 秒，新授权 ${ttl || '0'} 秒到期。` : '将停用自动补采。'}</p><p>预留是分配的请求上限，不是实际请求数。每次创建任务完整预占每轮额度，未用额度与未知结果均不退还；总额不足一轮时停止。</p><p>替换策略会产生新版本并重新授予额度、期限，同时仅取消此功能关联的在途自动采集与子索引，人工采集不受影响。不会自动再答或产生额外模型调用。</p></div>
      {enabled && !valid && <Notice>请填写有效的网址与整数限额：每轮至少覆盖网址数，总预留至少为每轮预留，且所有主机已获有效来源授权。</Notice>}
      <button className="button-primary" disabled={!valid}>{enabled ? '确认保存新的补采授权' : '确认停用自动补采'}</button>
    </fieldset></form>
    <div className="section-heading"><h3>最近 20 条补采决定</h3><button disabled={runsBusy || cancelling || pageHidden} onClick={() => void loadRuns(true)}>刷新最近补采决定</button></div>
    {runsBusy && <Notice>正在读取补采决定…</Notice>}{runsError && <Notice error>{runsError}</Notice>}
    {!readPaused && !runsBusy && !runsError && runs.length === 0 && <p>暂无已绑定的自动补采决定。</p>}
    {hasMore && <p className="field-help">仅展示最近 20 条，还有更早记录；这不是完整历史。</p>}
    {runs.map(run => <RunView key={run.run_id} run={run} busy={runsBusy || cancelling} cancellation={store.cancellations.get(run.run_id)} onRefresh={() => void refreshRun(run)} onCancel={() => void cancel(run).then(value => { if (value) { setRuns(previous => previous.map(item => item.run_id === value.run_id ? value : item)); indexed([value]); } })} />)}
  </section>;
}

type OutcomeProps = { api: Api; topicId: string; responseId: string; responseState?: string; question?: string; missingEvidence?: boolean; onOpenPolicy?: () => void; onOpenSupplement?: (question: string, gap?: 'conflicting_evidence' | 'missing_evidence') => void; onIndexed?: () => void; onRestoreQuestion?: (question: string, responseId: string) => void; onRestoreQuestionInvalidated?: (responseId: string) => void; restoreDisabled?: boolean; onReanswer?: (grant: number, network: number) => void };
export function ResearchOutcome(props: OutcomeProps) {
  const { api, topicId, responseId } = props;
  return <ConnectedResearchOutcome key={`${researchSession(api, topicId).id}:${topicId}:${responseId}`} {...props} />;
}
function ConnectedResearchOutcome({ api, topicId, responseId, responseState, question, missingEvidence, onOpenPolicy, onOpenSupplement, onIndexed, onRestoreQuestion, onRestoreQuestionInvalidated, restoreDisabled, onReanswer }: OutcomeProps) {
  const [watching, setWatching] = useState(false);
  const [stopReason, setStopReason] = useState('');
  const checks = useRequests(api);
  const requests = useRequests(api);
  const indexed = useIndexedNotice(onIndexed);
  const { cancel, busy: cancelling, store } = useRunCancel(api, topicId);
  const [pageHidden, setPageHidden] = useState(document.hidden);
  const [readPaused, setReadPaused] = useState(document.hidden || store.outcomeRefreshRequired.has(responseId));
  const [run, setRun] = useState<ResearchRun | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [readConfirmed, setReadConfirmed] = useState(false);
  async function load(explicit = false) {
    onRestoreQuestionInvalidated?.(responseId);
    if (document.hidden || store.outcomeRefreshRequired.has(responseId) && !explicit) {
      if (document.hidden) store.outcomeRefreshRequired.add(responseId);
      setBusy(false); setRun(null); setReadConfirmed(false); setReadPaused(true); return;
    }
    requests.cancel(); const version = requests.revision; setBusy(true); setError(''); setRun(null); setReadConfirmed(false);
    try {
      if (!researchUuid(responseId)) throw new ApiError(502, 'invalid_response');
      const expected = [...store.known.values()].find(item => item.response_id === responseId);
      const value = researchOutcome(await requests.get<unknown>(`${topicPath(topicId)}/responses/${responseId}/research`), responseId, expected, topicId);
      if (value) rememberResearchRun(store, value);
      setRun(value); setReadConfirmed(true); if (value) indexed([value]);
      if (explicit) store.outcomeRefreshRequired.delete(responseId);
      setReadPaused(store.outcomeRefreshRequired.has(responseId));
    } catch (cause) { setReadConfirmed(false); if (!aborted(cause)) setError(unavailable(cause)); }
    finally { if (version === requests.revision) setBusy(false); }
  }
  useEffect(() => {
    const visibility = () => {
      setPageHidden(document.hidden);
      if (!document.hidden) return;
      onRestoreQuestionInvalidated?.(responseId);
      store.outcomeRefreshRequired.add(responseId);
      requests.cancel(); setBusy(false); setRun(null); setError(''); setReadConfirmed(false); setReadPaused(true);
    };
    document.addEventListener('visibilitychange', visibility);
    void load();
    return () => { requests.cancel(); document.removeEventListener('visibilitychange', visibility); };
  }, [responseState]);
  const eligible = !!onReanswer && !restoreDisabled && !pageHidden && !busy && !cancelling && responseState === 'succeeded'
    && run?.collection && (!missingEvidence || run.collection.supplement?.question === question?.trim().replace(/\s+/gu, ' ')) && !store.cancellations.has(run.run_id)
    && (!collectionTerminal(run.collection) || run.collection.phase === 'complete');
  useLayoutEffect(() => {
    if (!watching) return;
    if (!eligible || !run || !onReanswer) { setWatching(false); return; }
    const path = topicPath(topicId);
    let expected = run;
    let timer: ReturnType<typeof setTimeout>;
    let authorization: string | undefined;
    const deadline = Date.now() + 15 * 60_000;
    const version = checks.revision;
    const active = () => version === checks.revision && !document.hidden;
    function stop() { checks.cancel(); clearTimeout(timer); setWatching(false); }
    async function check() {
      if (!active()) return;
      try {
        const next = researchOutcome(await checks.get(`${path}/responses/${responseId}/research`), responseId, expected, topicId);
        if (!active()) return;
        if (!next?.collection || store.cancellations.has(next.run_id)) throw new Error();
        expected = rememberResearchRun(store, next);
        setRun(next);
        if (collectionTerminal(next.collection) && next.collection.phase !== 'complete') {
          stop(); setStopReason('索引未成功，已停止自动重答。'); return;
        }
        const [raw, source, model, config] = await Promise.all([
          checks.get(`${path}/research-policy`), checks.get(`${path}/collection-policy`),
          checks.get<PolicySummary>(`${path}/model-policy`), checks.get<ModelConfig>('/v1/chat/config'),
        ]);
        if (!active()) return;
        const policy = researchPolicy(raw);
        const network = envelope(source, 'policy', isPolicy);
        const grant = model.grant;
        const binding = JSON.stringify([network.revision, grant?.version, config.provider, config.model_id]);
        if (store.policyAttempt || !policy.enabled || !policy.live || policy.revision !== next.policy_revision || !(Date.parse(policy.expires_at!) > Date.now())
          || !networkIsAuthorized(network) || !policy.urls.every(url => network.allowed_hosts.includes(new URL(url).hostname))
          || model.frozen !== false || grant?.active !== true || !Number.isSafeInteger(grant.version) || grant.version < 1 || !(Date.parse(grant.spec.expires_at) > Date.now())
          || config.enabled !== true || config.configured !== true || config.provider !== grant.spec.provider || config.model_id !== grant.spec.model_id
          || (authorization && authorization !== binding) || Date.now() >= deadline) throw new Error();
        authorization = binding;
        if (next.collection.phase === 'complete') {
          stop(); indexed([next]); onReanswer?.(grant.version, network.revision);
        } else timer = setTimeout(check, 3000);
      } catch {
        if (active()) { stop(); setStopReason('无法确认索引或授权，或等待已超时。已停止自动重答，未发送问题。'); }
      }
    }
    document.addEventListener('visibilitychange', stop);
    void check();
    return () => { checks.cancel(); clearTimeout(timer); document.removeEventListener('visibilitychange', stop); };
  }, [watching, eligible, question, responseId]);
  const restorableQuestion = run?.collection?.phase === 'complete' ? run.collection.supplement?.question : null;
  return <section className="research-outcome" aria-label="此响应的自动补采"><div className="section-heading"><h3>此响应的自动补采</h3><button disabled={watching || busy || cancelling || pageHidden} onClick={() => void load(true)}>刷新此响应补采</button></div>
    {readPaused && <Notice>页面处于后台暂停状态；回到前台后请手动刷新此响应的补采决定。</Notice>}
    {busy && <Notice>正在只读查询原响应的补采决定…</Notice>}{error && <Notice error>{error}</Notice>}
    {!readPaused && readConfirmed && !busy && !error && !run && <p>此响应暂无已绑定的补采决定。查询不会触发采集，也不会自动重新提问。</p>}
    {!readPaused && readConfirmed && !busy && !error && !run && responseState === 'succeeded' && missingEvidence && question && onOpenSupplement && <>
      <button disabled={restoreDisabled || cancelling || pageHidden} onClick={() => onOpenSupplement(question, 'missing_evidence')}>把原问题带入问题补采</button>
      <p className="field-help">问题会作为草稿带入。请自行填写网址并核对授权和限额后提交；不会自动发现网址、授权或启动采集。</p>
    </>}
    {run && <RunView run={run} busy={busy || cancelling} cancellation={store.cancellations.get(run.run_id)} onCancel={() => { onRestoreQuestionInvalidated?.(responseId); void cancel(run).then(value => { if (value) { setRun(value); indexed([value]); } }); }} />}
    {eligible && <>
      <p>原问题：{question}</p>
      <button onClick={() => { setStopReason(''); setWatching(!watching); }}>{watching ? '停止等待自动重答' : '同意额外一次模型费用，索引成功后自动重答原问题'}</button>
      <p className="field-help">只对本条回答生效，最多等待 15 分钟。切换会话或隐藏页面即停止等待。已提交的请求可能计费。</p>
    </>}
    {stopReason && <Notice>{stopReason}</Notice>}
    {restorableQuestion && onRestoreQuestion && <>
      <button disabled={busy || cancelling || readPaused || restoreDisabled} onClick={() => onRestoreQuestion(restorableQuestion, responseId)}>带入补采问题（不发送）</button>
      <p className="field-help">只把已保存的问题恢复为聊天草稿并定位输入框；核对后由你手动发送。</p>
    </>}
    {onOpenPolicy && <button onClick={onOpenPolicy}>查看自动补采授权</button>}
  </section>;
}
