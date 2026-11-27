import { useEffect, useRef, useState } from 'react';
import type { ChangeEvent, FormEvent } from 'react';
import { Api, aborted, errorMessage, outcomeUnknown } from './api';
import { identifier, topicPath } from './contracts';
import type { Job, Source } from './contracts';
import { prepareFiles, validateBatch } from './files';
import type { PreparedFile } from './files';
import { Notice, shortHash, useRequests } from './ui';

type Props = {
  api: Api; topicId: string; sources: Source[]; sourcesReady: boolean; hasMore: boolean;
  recoveryKey: string; rememberKey: (key: string) => void; onJob: () => void;
};
export function ImportPanel({ api, topicId, sources, sourcesReady, hasMore, recoveryKey, rememberKey, onJob }: Props) {
  const requests = useRequests(api);
  const recoveryReads = useRequests(api);
  const reads = useRef(0);
  const recoveryGeneration = useRef(0);
  const recoveryInFlight = useRef(false);
  const [pageHidden, setPageHidden] = useState(document.hidden);
  const [recoveryPaused, setRecoveryPaused] = useState(false);
  const [files, setFiles] = useState<PreparedFile[]>([]);
  const [reading, setReading] = useState(false);
  const [working, setWorking] = useState(false);
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');
  const [manualKey, setManualKey] = useState('');
  const [lastKey, setLastKey] = useState('');
  useEffect(() => () => { reads.current++; }, []);
  useEffect(() => {
    const visibility = () => {
      setPageHidden(document.hidden);
      if (!document.hidden || !recoveryInFlight.current) return;
      recoveryInFlight.current = false;
      recoveryGeneration.current++;
      recoveryReads.cancel();
      setWorking(false); setError(''); setMessage(''); setRecoveryPaused(true);
    };
    document.addEventListener('visibilitychange', visibility);
    if (document.hidden) visibility();
    return () => {
      document.removeEventListener('visibilitychange', visibility);
      recoveryGeneration.current++;
      recoveryInFlight.current = false;
      recoveryReads.cancel();
    };
  }, [recoveryReads]);
  async function choose(event: ChangeEvent<HTMLInputElement>) {
    const selection = Array.from(event.target.files ?? []);
    event.target.value = '';
    const revision = ++reads.current;
    setFiles([]); setError(''); setMessage('');
    if (!selection.length) { setReading(false); return; }
    setReading(true);
    try {
      const result = await prepareFiles(selection);
      if (reads.current !== revision) return;
      setFiles(result); setReading(false);
    } catch (cause) {
      if (reads.current !== revision) return;
      setError(cause instanceof Error ? cause.message : '文件读取失败。'); setReading(false);
    }
  }
  const batchError = validateBatch(files, sources.map(source => source.source_id));
  async function submit(event: FormEvent) {
    event.preventDefault();
    if (working || reading || batchError || !sourcesReady || hasMore || recoveryKey) return;
    const key = `import-${crypto.randomUUID()}`;
    // Preserve before network IO: switching topic during POST must not lose the key.
    rememberKey(key); setLastKey(key); setWorking(true); setError(''); setMessage('');
    try {
      const result = await requests.get<{ job: Job }>(`${topicPath(topicId)}/imports`, {
        key, documents: files.map(({ source_id, filename, content_base64 }) => ({ source_id, filename, content_base64 })),
      });
      if (!result.job?.task_id) throw new Error('invalid receipt');
      rememberKey(''); setFiles([]); setWorking(false);
      setMessage(`批次已受理，任务 ${result.job.task_id}。排队不表示 Worker 已健康运行。`); onJob();
    } catch (cause) {
      if (aborted(cause)) return;
      if (!outcomeUnknown(cause)) rememberKey('');
      setWorking(false);
      setError(outcomeUnknown(cause) ? '提交结果未知，未自动重发。请保留原恢复键，仅查询原任务；断开页面不会取消服务端写入。' : errorMessage(cause));
    }
  }
  async function recover(event: FormEvent) {
    event.preventDefault();
    const key = recoveryKey || manualKey.trim();
    if (document.hidden || pageHidden || !identifier.test(key) || working) return;
    const generation = ++recoveryGeneration.current;
    const requestRevision = recoveryReads.revision;
    recoveryInFlight.current = true;
    setWorking(true); setError(''); setMessage(''); rememberKey(key); setLastKey(key);
    try {
      const result = await recoveryReads.get<{ job: Job }>(`${topicPath(topicId)}/imports?key=${encodeURIComponent(key)}`);
      if (generation !== recoveryGeneration.current || requestRevision !== recoveryReads.revision) return;
      if (!result.job?.task_id) throw new Error('invalid receipt');
      setRecoveryPaused(false); rememberKey(''); setFiles([]); setManualKey(''); setWorking(false);
      setMessage(`已按原 key 找回任务 ${result.job.task_id}，当前状态见任务列表。`); onJob();
    } catch (cause) {
      if (generation !== recoveryGeneration.current || requestRevision !== recoveryReads.revision || aborted(cause)) return;
      setRecoveryPaused(false); setError(`${errorMessage(cause)} 恢复键已保留，不会发起新提交。`);
    } finally {
      if (generation === recoveryGeneration.current && requestRevision === recoveryReads.revision) {
        recoveryInFlight.current = false;
        setWorking(false);
      }
    }
  }
  return <>
    <div className="batch-guide"><strong>完整批次，不是增量追加</strong><p>每批 1–16 个 UTF-8 TXT；原始/归一化总和各 ≤64 KiB，最多 64 块。必须包含当前全部来源，遗漏不会删除资料。</p></div>
    {sourcesReady && <details className="source-details" open={sources.length > 0}><summary>当前来源 · {sources.length}{hasMore ? '+' : ''} 个</summary>{sources.length ? <ul className="sources">{sources.map(source => <li key={source.source_id}><strong className="mono">{source.source_id}</strong><span>{source.char_count} 字 · <abbr title={source.version_sha256}>{shortHash(source.version_sha256)}</abbr></span></li>)}</ul> : <p className="muted">暂无来源，可以开始第一批导入。</p>}</details>}
    {hasMore && <Notice error>当前来源超过目录展示上限，无法确认完整批次；此页面已停用上传。</Notice>}
    {sources.length > 16 && <Notice error>当前主题超过 16 个来源，已超出本机批次上限；请先在受控管理工具中处理。</Notice>}
    <form onSubmit={submit}><label className="file-label" htmlFor="txt-files"><span className="upload-symbol" aria-hidden="true">↥</span><strong>{reading ? '正在校验文件…' : '选择 TXT 完整批次'}</strong><span>文件仅在提交时发送至本机 API</span></label><input id="txt-files" className="file-input" type="file" accept=".txt,text/plain" multiple onChange={event => void choose(event)} disabled={working || !!recoveryKey} aria-describedby="source-id-help" />
      <p id="source-id-help" className="field-help">来源 ID 根据文件名稳定生成，可编辑为已有 ID。替换同一来源请保留原 ID。</p>
      {files.length > 0 && <div className="file-list">{files.map((file, index) => <div className="file-row" key={`${file.filename}-${index}`}><div className="file-title"><strong>{file.filename}</strong><span>{file.rawSize} B · {file.chunks} 块</span></div><label htmlFor={`source-${index}`}>来源 ID · {index + 1}</label><input id={`source-${index}`} value={file.source_id} maxLength={128} spellCheck={false} autoCapitalize="off" disabled={working || !!recoveryKey} onChange={event => setFiles(current => current.map((item, number) => number === index ? { ...item, source_id: event.target.value } : item))} /></div>)}<p className="field-help">已选 {files.length} 个文件 / {files.reduce((sum, file) => sum + file.rawSize, 0).toLocaleString()} B</p></div>}
      {files.length > 0 && batchError && <Notice error>{batchError}</Notice>}
      <button className="button-primary full" disabled={working || reading || !!batchError || !sourcesReady || hasMore || !!recoveryKey}>{working ? '请求处理中…' : '提交完整批次'}</button>
    </form>
    {recoveryKey && <Notice>有一笔待确认的提交。请按原 key 查询；确认前已停用新批次提交。<code className="recovery-key">{recoveryKey}</code>该 key 只保留在本次页面内存；刷新前请自行记下。</Notice>}
    {recoveryPaused && <Notice>页面切到后台时已暂停本次导入任务核对；恢复键已保留，请使用相同 key 显式重查。</Notice>}
    {error && <Notice error>{error}</Notice>}{message && <Notice>{message}</Notice>}
    {lastKey && !recoveryKey && <p className="field-help">最近恢复键：<code className="break-word">{lastKey}</code></p>}
    <details className="recovery-details" open={!!recoveryKey}><summary>按 key 找回提交</summary><p className="field-help">回执丢失时无需重新选择文件。刷新后也可查看下面的最近任务。</p><form onSubmit={recover}><label htmlFor="recover-key">原提交 key</label><input id="recover-key" className="mono" value={recoveryKey || manualKey} onChange={event => setManualKey(event.target.value)} disabled={pageHidden || working || !!recoveryKey} placeholder="import-…" maxLength={128} autoCapitalize="off" spellCheck={false} /><button className="button-outline full" disabled={pageHidden || working || !identifier.test(recoveryKey || manualKey.trim())}>{working ? '查询中…' : '仅查询原任务'}</button></form></details>
  </>;
}
