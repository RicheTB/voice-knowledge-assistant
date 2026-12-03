import { useEffect, useRef, useState } from 'react';
import { Api, ApiError, aborted, errorMessage } from './api';
import { pending, topicPath } from './contracts';
import type { Job } from './contracts';
import { Empty, Notice, useRequests } from './ui';
import { cancelledResponse, importJobErrorHelp, isImportJob } from './source-contracts';

function jobsResponse(value: unknown, topicId: string): { jobs: Job[]; has_more: boolean } {
  if (!value || typeof value !== 'object' || Array.isArray(value)) throw new ApiError(502, 'invalid_response');
  const result = value as Record<string, unknown>;
  if (Object.keys(result).length !== 2 || !Object.hasOwn(result, 'jobs') || !Object.hasOwn(result, 'has_more') ||
      !Array.isArray(result.jobs) || result.jobs.length > 20 || typeof result.has_more !== 'boolean' ||
      (result.has_more && result.jobs.length !== 20) ||
      !result.jobs.every(job => isImportJob(job) && job.scope_id === topicId) ||
      new Set(result.jobs.map(job => job.task_id)).size !== result.jobs.length) throw new ApiError(502, 'invalid_response');
  return { jobs: result.jobs, has_more: result.has_more };
}

const states: Record<Job['state'], string> = { queued: '排队中', running: '运行中', succeeded: '已成功', failed: '失败', cancelled: '已取消' };
export function Jobs({ api, topicId, refreshVersion, onSuccess }: {
  api: Api; topicId: string; refreshVersion: number; onSuccess: () => void;
}) {
  const requests = useRequests(api);
  const mutations = useRequests(api);
  const [list, setList] = useState<{ topicId: string | null; jobs: Job[]; hasMore: boolean }>({ topicId: null, jobs: [], hasMore: false });
  const currentTopicList = list.topicId === topicId;
  const { jobs, hasMore } = currentTopicList ? list : { jobs: [], hasMore: false };
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');
  const [loading, setLoading] = useState(true);
  const [cancelling, setCancelling] = useState('');
  const [paused, setPaused] = useState(document.hidden);
  const [refresh, setRefresh] = useState(0);
  const stopPoll = useRef<() => void>(() => {});
  const inFlight = useRef<Promise<unknown> | null>(null);
  const cancellingRef = useRef(false);
  const knownSuccess = useRef(new Set<string>());
  const successTopic = useRef(topicId);
  if (successTopic.current !== topicId) { successTopic.current = topicId; knownSuccess.current = new Set(); }
  const successCallback = useRef(onSuccess);
  successCallback.current = onSuccess;
  useEffect(() => {
    setCancelling(''); cancellingRef.current = false; setMessage('');
    return () => { mutations.cancel(); cancellingRef.current = false; };
  }, [mutations, topicId]);
  useEffect(() => {
    let stopped = false;
    let failed = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let busy = false;
    let rerun = false;
    const stop = () => { stopped = true; clearTimeout(timer); requests.cancel(); };
    stopPoll.current = stop;
    async function poll() {
      if (document.hidden || stopped || cancellingRef.current) return;
      if (busy) { rerun = true; return; }
      busy = true;
      setLoading(true); setError('');
      try {
        if (inFlight.current) await inFlight.current.catch(() => {});
        if (stopped || document.hidden || cancellingRef.current) return;
        rerun = false;
        const request = requests.get<unknown>(`${topicPath(topicId)}/jobs`);
        inFlight.current = request;
        let value: unknown;
        try { value = await request; } finally { if (inFlight.current === request) inFlight.current = null; }
        if (stopped) return;
        const result = jobsResponse(value, topicId);
        setList({ topicId, jobs: result.jobs, hasMore: result.has_more }); setLoading(false);
        const newlySucceeded = result.jobs.filter(job => job.state === 'succeeded' && !knownSuccess.current.has(job.task_id));
        for (const job of newlySucceeded) knownSuccess.current.add(job.task_id);
        if (newlySucceeded.length) successCallback.current();
        // Schedule after completion, never setInterval: at most one in-flight poll.
        if (result.jobs.some(pending)) timer = setTimeout(() => void poll(), 2000);
      } catch (cause) {
        if (!aborted(cause) && !stopped) { failed = true; setLoading(false); setError(`${errorMessage(cause)} 自动轮询已停止，请显式刷新。`); }
      } finally {
        busy = false;
        if (rerun && !stopped && !document.hidden && !failed && !cancellingRef.current) { rerun = false; void poll(); }
      }
    }
    function visibility() {
      setPaused(document.hidden); clearTimeout(timer); requests.cancel();
      if (document.hidden) setLoading(false); else if (!failed) void poll();
    }
    document.addEventListener('visibilitychange', visibility);
    if (!document.hidden) void poll(); else setLoading(false);
    return () => { stop(); document.removeEventListener('visibilitychange', visibility); };
  }, [requests, topicId, refreshVersion, refresh]);
  async function cancel(job: Job) {
    if (cancellingRef.current) return;
    cancellingRef.current = true;
    stopPoll.current(); setLoading(false); setCancelling(job.task_id); setError(''); setMessage('');
    try {
      const result = cancelledResponse(await mutations.get<unknown>(`${topicPath(topicId)}/imports/${encodeURIComponent(job.task_id)}/cancel`, undefined, 'POST'));
      setMessage(result ? '已请求取消，请以下次查询的任务状态为准。' : '任务未被取消，可能已结束；正在查询最新状态。');
      cancellingRef.current = false; setCancelling(''); setRefresh(value => value + 1);
    } catch (cause) {
      if (!aborted(cause)) { stopPoll.current(); cancellingRef.current = false; setCancelling(''); setError('取消结果尚未确认，未自动重发。请点击“刷新任务”查询当前状态。'); }
    }
  }
  return <section className="panel" aria-labelledby="jobs-title"><div className="section-heading"><div><p className="eyebrow">02 / PROCESSING</p><h2 id="jobs-title">最近任务</h2></div><button className="button-quiet" disabled={loading || !!cancelling} onClick={() => setRefresh(value => value + 1)}>刷新任务</button></div><p className="field-help">等待或运行时每 2 秒查询；切到后台暂停。排队不代表 Worker 健康。</p>
    {paused && <Notice>页面处于后台，轮询已暂停。</Notice>}{loading && <p className="field-help" role="status">正在查询任务状态…</p>}{error && <Notice error>{error}</Notice>}{message && <Notice>{message}</Notice>}
    {!loading && !error && currentTopicList && jobs.length === 0 && <Empty status>还没有导入任务。提交资料后，任务会出现在这里。</Empty>}
    <ul className="job-list">{jobs.map(job => <li className="job-card" key={job.task_id}><div className="job-topline"><span className={`state state-${job.state}`}>{states[job.state]}</span><span className="muted">{job.inputs.length} 个来源 · 尝试 {job.attempts} 次</span></div><p className="job-id mono">{job.task_id}</p><p className="field-help break-word">{job.inputs.map(input => input.source_id).join(' / ')}</p>{job.state === 'succeeded' && <p className="field-help">{job.result_current ? '结果仍是当前有效索引' : '历史结果已失效，请以当前索引为准'}</p>}{job.error_code && <div className="job-error"><p><strong>未完成原因：</strong>{importJobErrorHelp(job.error_code).summary}</p><p><strong>处理建议：</strong>{importJobErrorHelp(job.error_code).nextStep}</p><p className="job-error-code">诊断代码：<code>{job.error_code}</code></p></div>}{pending(job) && <button className="button-danger" onClick={() => void cancel(job)} disabled={!!cancelling}>{cancelling === job.task_id ? '取消请求中…' : '取消任务'}</button>}</li>)}</ul>
    {hasMore && <p className="field-help">仅展示最近 20 个任务。更早的任务可使用原 key 找回。</p>}
  </section>;
}
