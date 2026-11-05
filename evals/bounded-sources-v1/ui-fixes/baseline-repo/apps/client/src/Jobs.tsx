import { useEffect, useRef, useState } from 'react';
import { Api, aborted, errorMessage } from './api';
import { pending, topicPath } from './contracts';
import type { Job } from './contracts';
import { Empty, Notice, useRequests } from './ui';

const states: Record<Job['state'], string> = { queued: '排队中', running: '运行中', succeeded: '已成功', failed: '失败', cancelled: '已取消' };
export function Jobs({ api, topicId, refreshVersion, onSuccess }: {
  api: Api; topicId: string; refreshVersion: number; onSuccess: () => void;
}) {
  const requests = useRequests(api);
  const mutations = useRequests(api);
  const [jobs, setJobs] = useState<Job[]>([]);
  const [hasMore, setHasMore] = useState(false);
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');
  const [loading, setLoading] = useState(true);
  const [cancelling, setCancelling] = useState('');
  const [paused, setPaused] = useState(document.hidden);
  const [refresh, setRefresh] = useState(0);
  const stopPoll = useRef<() => void>(() => {});
  const knownSuccess = useRef(new Set<string>());
  const successCallback = useRef(onSuccess);
  successCallback.current = onSuccess;
  useEffect(() => {
    let stopped = false;
    let failed = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const stop = () => { stopped = true; clearTimeout(timer); requests.cancel(); };
    stopPoll.current = stop;
    async function poll() {
      if (document.hidden || stopped) return;
      setLoading(true); setError('');
      try {
        const result = await requests.get<{ jobs: Job[]; has_more: boolean }>(`${topicPath(topicId)}/jobs`);
        if (stopped) return;
        setJobs(result.jobs); setHasMore(result.has_more); setLoading(false);
        const newlySucceeded = result.jobs.filter(job => job.state === 'succeeded' && !knownSuccess.current.has(job.task_id));
        for (const job of newlySucceeded) knownSuccess.current.add(job.task_id);
        if (newlySucceeded.length) successCallback.current();
        // Schedule after completion, never setInterval: at most one in-flight poll.
        if (result.jobs.some(pending)) timer = setTimeout(() => void poll(), 2000);
      } catch (cause) {
        if (!aborted(cause) && !stopped) { failed = true; setLoading(false); setError(`${errorMessage(cause)} 自动轮询已停止，请显式刷新。`); }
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
    if (cancelling) return;
    stopPoll.current(); setLoading(false); setCancelling(job.task_id); setError(''); setMessage('');
    try {
      const result = await mutations.get<{ cancelled: boolean }>(`${topicPath(topicId)}/imports/${encodeURIComponent(job.task_id)}/cancel`, undefined, 'POST');
      setMessage(result.cancelled ? '已请求取消，请以下次查询的任务状态为准。' : '任务未被取消，可能已结束；正在查询最新状态。');
      setCancelling(''); setRefresh(value => value + 1);
    } catch (cause) {
      if (!aborted(cause)) { setCancelling(''); setError('取消结果尚未确认，未自动重发。请点击“刷新任务”查询当前状态。'); }
    }
  }
  return <section className="panel" aria-labelledby="jobs-title"><div className="section-heading"><div><p className="eyebrow">02 / PROCESSING</p><h2 id="jobs-title">最近任务</h2></div><button className="button-quiet" disabled={loading || !!cancelling} onClick={() => setRefresh(value => value + 1)}>刷新任务</button></div><p className="field-help">等待或运行时每 2 秒查询；切到后台暂停。排队不代表 Worker 健康。</p>
    {paused && <Notice>页面处于后台，轮询已暂停。</Notice>}{loading && <p className="field-help" role="status">正在查询任务状态…</p>}{error && <Notice error>{error}</Notice>}{message && <Notice>{message}</Notice>}
    {!loading && !error && jobs.length === 0 && <Empty>还没有导入任务。提交资料后，任务会出现在这里。</Empty>}
    <ul className="job-list">{jobs.map(job => <li className="job-card" key={job.task_id}><div className="job-topline"><span className={`state state-${job.state}`}>{states[job.state]}</span><span className="muted">{job.inputs.length} 个来源 · 尝试 {job.attempts} 次</span></div><p className="job-id mono">{job.task_id}</p><p className="field-help break-word">{job.inputs.map(input => input.source_id).join(' / ')}</p>{job.state === 'succeeded' && <p className="field-help">{job.result_current ? '结果仍是当前有效索引' : '历史结果已失效，请以当前索引为准'}</p>}{job.error_code && <p className="job-error">错误：{job.error_code}</p>}{pending(job) && <button className="button-danger" onClick={() => void cancel(job)} disabled={!!cancelling}>{cancelling === job.task_id ? '取消请求中…' : '取消任务'}</button>}</li>)}</ul>
    {hasMore && <p className="field-help">仅展示最近 20 个任务。更早的任务可使用原 key 找回。</p>}
  </section>;
}
