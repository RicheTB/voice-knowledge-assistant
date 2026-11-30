import { useEffect, useRef, useState } from 'react';
import type { ChangeEvent, FormEvent } from 'react';
import { Api, aborted, errorMessage, outcomeUnknown } from './api';
import { identifier, topicPath } from './contracts';
import type { Job, Source } from './contracts';
import { filterObsidianVaultFiles, prepareFiles, validateBatch, vaultRelativePath, vaultSourceId } from './files';
import type { PreparedFile } from './files';
import { Notice, shortHash, useRequests } from './ui';

type Props = {
  api: Api; topicId: string; sources: Source[]; sourcesReady: boolean; hasMore: boolean;
  recoveryKey: string; rememberKey: (key: string) => void; onJob: () => void;
};
async function findRequiredVaultSources(files: File[], sources: Source[], isCurrent: () => boolean) {
  const possible = new Set(sources.map(source => source.source_id).filter(id => /^vault-[a-f0-9]{64}$/.test(id)));
  const unmatchedNonVault = sources.length - possible.size;
  const required = new Set<number>();
  for (let index = 0; index < files.length && possible.size; index++) {
    if (!isCurrent()) return null;
    const sourceId = await vaultSourceId(vaultRelativePath(files[index]));
    if (!isCurrent()) return null;
    if (possible.delete(sourceId)) required.add(index);
  }
  return { required, unmatched: unmatchedNonVault + possible.size };
}
export function ImportPanel({ api, topicId, sources, sourcesReady, hasMore, recoveryKey, rememberKey, onJob }: Props) {
  const requests = useRequests(api);
  const recoveryReads = useRequests(api);
  const reads = useRef(0);
  const recoveryGeneration = useRef(0);
  const recoveryInFlight = useRef(false);
  const [pageHidden, setPageHidden] = useState(document.hidden);
  const [recoveryPaused, setRecoveryPaused] = useState(false);
  const [files, setFiles] = useState<PreparedFile[]>([]);
  const [vaultPreviewSourceKey, setVaultPreviewSourceKey] = useState<string | null>(null);
  const [vaultCandidates, setVaultCandidates] = useState<File[]>([]);
  const [selectedVaultIndexes, setSelectedVaultIndexes] = useState<Set<number>>(new Set());
  const [requiredVaultIndexes, setRequiredVaultIndexes] = useState<Set<number>>(new Set());
  const [unmatchedVaultSources, setUnmatchedVaultSources] = useState(0);
  const [matchingVaultSources, setMatchingVaultSources] = useState(false);
  const [matchedVaultSourceKey, setMatchedVaultSourceKey] = useState('');
  const [vaultFilter, setVaultFilter] = useState('');
  const [ignoredVaultFiles, setIgnoredVaultFiles] = useState(0);
  const [reading, setReading] = useState(false);
  const [working, setWorking] = useState(false);
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');
  const [manualKey, setManualKey] = useState('');
  const [lastKey, setLastKey] = useState('');
  const vaultPicker = useRef<HTMLInputElement>(null);
  const previewHeading = useRef<HTMLHeadingElement>(null);
  const focusVaultPreview = useRef(false);
  const sourceIdsKey = sources.map(source => source.source_id).sort().join('\0');
  const sourceVersionsKey = JSON.stringify(sources.map(source => [source.source_id, source.version_sha256]).sort(([leftId, leftVersion], [rightId, rightVersion]) => leftId.localeCompare(rightId) || leftVersion.localeCompare(rightVersion)));
  const sourceStateKey = `${sourceVersionsKey}\0${sourcesReady ? 'ready' : 'loading'}\0${hasMore ? 'truncated' : 'complete'}`;
  const sourceGeneration = useRef({ key: sourceStateKey, revision: 0 });
  if (sourceGeneration.current.key !== sourceStateKey) {
    sourceGeneration.current = { key: sourceStateKey, revision: sourceGeneration.current.revision + 1 };
  }
  const sourceSnapshotKey = `${sourceGeneration.current.revision}\0${sourceStateKey}`;
  const latestSourceState = useRef({ snapshotKey: sourceSnapshotKey, ready: sourcesReady, hasMore });
  latestSourceState.current = { snapshotKey: sourceSnapshotKey, ready: sourcesReady, hasMore };
  function clearVaultCandidates() {
    setVaultCandidates([]); setSelectedVaultIndexes(new Set()); setRequiredVaultIndexes(new Set());
    setUnmatchedVaultSources(0); setMatchingVaultSources(false); setMatchedVaultSourceKey(''); setVaultFilter('');
  }
  useEffect(() => {
    if (!vaultCandidates.length || !sourcesReady) return;
    let current = true;
    const revision = reads.current;
    setMatchingVaultSources(true);
    void findRequiredVaultSources(vaultCandidates, sources, () => current && reads.current === revision).then(match => {
      if (!match || !current) return;
      setRequiredVaultIndexes(match.required);
      setUnmatchedVaultSources(match.unmatched);
      setMatchedVaultSourceKey(sourceIdsKey);
      setMatchingVaultSources(false);
    }).catch(() => {
      if (current) { setMatchingVaultSources(false); setError('无法核对当前主题的 vault 来源，请重新选择文件夹。'); }
    });
    return () => { current = false; };
  }, [vaultCandidates, sourceIdsKey, sourcesReady]);
  useEffect(() => {
    if (files.length && focusVaultPreview.current) {
      focusVaultPreview.current = false;
      previewHeading.current?.focus();
    }
  }, [files]);
  useEffect(() => () => { reads.current++; }, []);
  useEffect(() => { vaultPicker.current?.setAttribute('webkitdirectory', ''); }, []);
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
  async function choose(event: ChangeEvent<HTMLInputElement>, vaultFolder = false) {
    const selection = Array.from(event.target.files ?? []);
    event.target.value = '';
    const revision = ++reads.current;
    focusVaultPreview.current = false;
    setFiles([]); setVaultPreviewSourceKey(null); clearVaultCandidates(); setError(''); setMessage(''); setIgnoredVaultFiles(0);
    if (!selection.length) { setReading(false); return; }
    const filtered = vaultFolder ? filterObsidianVaultFiles(selection) : { files: selection, ignoredCount: 0 };
    setIgnoredVaultFiles(filtered.ignoredCount);
    if (!filtered.files.length) {
      setReading(false);
      setError(vaultFolder ? '所选文件夹中没有可导入的 Markdown 笔记。' : '请选择 TXT / Markdown 文件。');
      return;
    }
    if (vaultFolder) {
      setVaultCandidates(filtered.files);
      setReading(false);
      return;
    }
    await prepareSelection(filtered.files, vaultFolder, revision);
  }
  async function prepareSelection(selection: File[], vaultFolder: boolean, revision = reads.current, sourceKey = sourceIdsKey) {
    setFiles([]); setVaultPreviewSourceKey(null); setError(''); setMessage('');
    setReading(true);
    try {
      const result = await prepareFiles(selection, { vaultRelativePaths: vaultFolder });
      if (reads.current !== revision) return;
      if (vaultFolder && (latestSourceState.current.snapshotKey !== sourceKey || !latestSourceState.current.ready || latestSourceState.current.hasMore)) {
        setError('来源列表在预览期间发生变化；当前选择已保留，请等待来源核对完成后重试。'); setReading(false);
        return;
      }
      if (vaultFolder) {
        setVaultPreviewSourceKey(sourceKey);
        focusVaultPreview.current = true;
        setMessage(`${result.length} 篇笔记已完成本地预览，请核对来源 ID 和完整批次后再提交。`);
      } else {
        setVaultPreviewSourceKey(null);
      }
      setFiles(result); setReading(false);
    } catch (cause) {
      if (reads.current !== revision) return;
      setError(cause instanceof Error ? cause.message : '文件读取失败。'); setReading(false);
    }
  }
  async function confirmVaultSelection() {
    const selected = [...selectedVaultIndexes, ...requiredVaultIndexes].filter((index, position, indexes) => indexes.indexOf(index) === position).sort((a, b) => a - b).map(index => vaultCandidates[index]).filter((file): file is File => !!file);
    if (!selected.length) return;
    await prepareSelection(selected, true, reads.current, sourceSnapshotKey);
  }
  const batchError = validateBatch(files, sources.map(source => source.source_id));
  const vaultPreviewStale = vaultPreviewSourceKey !== null && (vaultPreviewSourceKey !== sourceSnapshotKey || !sourcesReady || hasMore);
  const showVaultSelection = vaultCandidates.length > 0 && (!files.length || vaultPreviewStale);
  const showPreview = files.length > 0 && !vaultPreviewStale;
  async function submit(event: FormEvent) {
    event.preventDefault();
    if (working || reading || batchError || !sourcesReady || hasMore || recoveryKey) return;
    if (vaultPreviewStale) {
      setError('来源列表在预览后发生变化；当前批次未提交，请重新预览选中的笔记。');
      return;
    }
    const key = `import-${crypto.randomUUID()}`;
    // Preserve before network IO: switching topic during POST must not lose the key.
    rememberKey(key); setLastKey(key); setWorking(true); setError(''); setMessage('');
    try {
      const result = await requests.get<{ job: Job }>(`${topicPath(topicId)}/imports`, {
        key, documents: files.map(({ source_id, filename, content_base64 }) => ({ source_id, filename, content_base64 })),
      });
      if (!result.job?.task_id) throw new Error('invalid receipt');
      rememberKey(''); setFiles([]); setVaultPreviewSourceKey(null); clearVaultCandidates(); setIgnoredVaultFiles(0); setWorking(false);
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
      reads.current++;
      setRecoveryPaused(false); rememberKey(''); setFiles([]); setVaultPreviewSourceKey(null); clearVaultCandidates(); setIgnoredVaultFiles(0); setReading(false); setManualKey(''); setWorking(false);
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
  const selectedVaultIndexesAll = new Set([...selectedVaultIndexes, ...requiredVaultIndexes]);
  const selectedVaultFiles = [...selectedVaultIndexesAll].map(index => vaultCandidates[index]).filter((file): file is File => !!file);
  const selectedVaultBytes = selectedVaultFiles.reduce((sum, file) => sum + file.size, 0);
  const visibleVaultCandidates = vaultCandidates.map((file, index) => ({ file, index, path: vaultRelativePath(file) }))
    .filter(candidate => candidate.path.toLowerCase().includes(vaultFilter.trim().toLowerCase()));
  return <>
    <div className="batch-guide"><strong>完整批次，不是增量追加</strong><p>每批 1–16 个 UTF-8 TXT / Markdown；原始/归一化总和各 ≤64 KiB，最多 64 块。必须包含当前全部来源，遗漏不会删除资料。</p></div>
    {sourcesReady && <details className="source-details" open={sources.length > 0}><summary>当前来源 · {sources.length}{hasMore ? '+' : ''} 个</summary>{sources.length ? <ul className="sources">{sources.map(source => <li key={source.source_id}><strong className="mono">{source.source_id}</strong><span>{source.char_count} 字 · <abbr title={source.version_sha256}>{shortHash(source.version_sha256)}</abbr></span></li>)}</ul> : <p className="muted">暂无来源，可以开始第一批导入。</p>}</details>}
    {hasMore && <Notice error>当前来源超过目录展示上限，无法确认完整批次；此页面已停用上传。</Notice>}
    {sources.length > 16 && <Notice error>当前主题超过 16 个来源，已超出本机批次上限；请先在受控管理工具中处理。</Notice>}
    <form onSubmit={submit}><label className="file-label" htmlFor="txt-files"><span className="upload-symbol" aria-hidden="true">↥</span><strong>{reading ? '正在校验文件…' : '选择 TXT / Markdown 文件批次'}</strong><span>文件仅在提交时发送至本机 API</span></label><input id="txt-files" className="file-input" type="file" accept=".txt,.md,.markdown,text/plain,text/markdown" multiple onChange={event => void choose(event)} disabled={working || !!recoveryKey} aria-describedby="source-id-help" />
      <label className="file-label" htmlFor="vault-folder"><span className="upload-symbol" aria-hidden="true">▱</span><strong>选择 Obsidian vault 文件夹</strong><span>{!sourcesReady ? '当前来源列表尚未核对，请刷新来源后再选择。' : hasMore ? '当前来源目录超出展示上限，无法核对完整批次。' : '仅导入 Markdown 笔记；不上传绝对路径、附件或 Obsidian 配置'}</span></label><input id="vault-folder" ref={vaultPicker} className="file-input" type="file" accept=".md,.markdown,text/markdown" multiple onChange={event => void choose(event, true)} disabled={working || !!recoveryKey || !sourcesReady || hasMore} aria-describedby="vault-import-help" />
      <p id="source-id-help" className="field-help">来源 ID 根据文件名生成，可编辑为已有 ID。vault 导入使用相对路径并去除 vault 根目录，重命名根目录后 ID 保持不变。替换同一来源请保留原 ID。</p>
      <p id="vault-import-help" className="field-help">仅保留 `.md` / `.markdown`，自动忽略 `.obsidian`、`.trash` 和其他附件。双链、Frontmatter 与嵌入语法按 Markdown 原文保存，不解析；单批上限 16 篇 / 64 KiB / 64 块。绝对本机路径不会上传。</p>
      {ignoredVaultFiles > 0 && <p className="field-help">文件夹选择中已忽略 {ignoredVaultFiles} 个配置、回收站或非 Markdown 文件。</p>}
      {showVaultSelection && <section className="vault-subset" aria-labelledby="vault-subset-title">
        <h3 id="vault-subset-title">选择本次要导入的 Markdown 笔记</h3>
        <p className="field-help">已筛出 {vaultCandidates.length} 篇笔记。最多选择 16 篇且原始文件合计不超过 64 KiB；只会读取并提交勾选的笔记正文。导入仍是完整快照，必须包含当前主题已有的所有来源。</p>
        {unmatchedVaultSources > 0 && <Notice error>当前主题有 {unmatchedVaultSources} 个来源无法按 vault 路径自动匹配。它们必须包含在完整批次中；预览后可手动把来源 ID 改为已有 ID。</Notice>}
        <label htmlFor="vault-subset-filter">筛选相对路径</label>
        <input id="vault-subset-filter" type="search" value={vaultFilter} onChange={event => setVaultFilter(event.target.value)} disabled={reading || working || !!recoveryKey} placeholder="输入文件名或子目录" autoCapitalize="off" spellCheck={false} />
        <p className="field-help">{!sourcesReady ? '当前来源列表未就绪，请刷新后再预览。' : matchingVaultSources || matchedVaultSourceKey !== sourceIdsKey ? '正在核对当前主题已有来源…' : `已选 ${selectedVaultFiles.length} 篇 / ${selectedVaultBytes.toLocaleString()} B`} · 显示 {visibleVaultCandidates.length} 篇</p>
        <div className="vault-subset-list">{visibleVaultCandidates.map(({ file, index, path }) => <label className="vault-subset-row" key={index}>
          <input type="checkbox" checked={selectedVaultIndexesAll.has(index)} disabled={reading || !sourcesReady || matchedVaultSourceKey !== sourceIdsKey || matchingVaultSources || working || !!recoveryKey || requiredVaultIndexes.has(index)} onChange={event => setSelectedVaultIndexes(current => {
            const next = new Set(current);
            if (event.target.checked) next.add(index); else next.delete(index);
            return next;
          })} />
          <span><strong>{path}</strong><small>{file.size.toLocaleString()} B{requiredVaultIndexes.has(index) ? ' · 当前主题已有来源，必须包含' : ''}</small></span>
        </label>)}</div>
        {visibleVaultCandidates.length === 0 && <p className="muted">没有匹配的笔记路径。</p>}
        {selectedVaultFiles.length > 16 && <Notice error>最多选择 16 篇笔记。</Notice>}
        {selectedVaultBytes > 65536 && <Notice error>已选文件超过 64 KiB，请取消部分选择。</Notice>}
        <button type="button" className="button-outline full" onClick={() => void confirmVaultSelection()} disabled={reading || !sourcesReady || hasMore || matchedVaultSourceKey !== sourceIdsKey || matchingVaultSources || working || !!recoveryKey || selectedVaultFiles.length === 0 || selectedVaultFiles.length > 16 || selectedVaultBytes > 65536}>{reading ? '正在校验选中笔记…' : '预览选中笔记'}</button>
      </section>}
      {showPreview && <h3 ref={previewHeading} tabIndex={-1} className="import-preview-heading">已选资料预览</h3>}
      {showPreview && <div className="file-list">{files.map((file, index) => <div className="file-row" key={`${file.filename}-${index}`}><div className="file-title"><strong>{file.displayPath}</strong><span>{file.rawSize} B · {file.chunks} 块</span></div><label htmlFor={`source-${index}`}>来源 ID · {index + 1}</label><input id={`source-${index}`} value={file.source_id} maxLength={128} spellCheck={false} autoCapitalize="off" disabled={working || !!recoveryKey} onChange={event => setFiles(current => current.map((item, number) => number === index ? { ...item, source_id: event.target.value } : item))} /></div>)}<p className="field-help">已选 {files.length} 个文件 / {files.reduce((sum, file) => sum + file.rawSize, 0).toLocaleString()} B</p></div>}
      {showPreview && batchError && <Notice error>{batchError}</Notice>}
      {vaultPreviewStale && <Notice error>来源列表已变化；请重新预览选中的笔记后再提交。</Notice>}
      <button className="button-primary full" disabled={working || reading || !!batchError || !sourcesReady || hasMore || !!recoveryKey || vaultPreviewStale}>{working ? '请求处理中…' : '提交完整批次'}</button>
    </form>
    {recoveryKey && <Notice>有一笔待确认的提交。请按原 key 查询；确认前已停用新批次提交。<code className="recovery-key">{recoveryKey}</code>该 key 只保留在本次页面内存；刷新前请自行记下。</Notice>}
    {recoveryPaused && <Notice>页面切到后台时已暂停本次导入任务核对；恢复键已保留，请使用相同 key 显式重查。</Notice>}
      {error && <Notice error>{error}</Notice>}{message && !vaultPreviewStale && <Notice>{message}</Notice>}
    {lastKey && !recoveryKey && <p className="field-help">最近恢复键：<code className="break-word">{lastKey}</code></p>}
    <details className="recovery-details" open={!!recoveryKey}><summary>按 key 找回提交</summary><p className="field-help">回执丢失时无需重新选择文件。刷新后也可查看下面的最近任务。</p><form onSubmit={recover}><label htmlFor="recover-key">原提交 key</label><input id="recover-key" className="mono" value={recoveryKey || manualKey} onChange={event => setManualKey(event.target.value)} disabled={pageHidden || working || !!recoveryKey} placeholder="import-…" maxLength={128} autoCapitalize="off" spellCheck={false} /><button className="button-outline full" disabled={pageHidden || working || !identifier.test(recoveryKey || manualKey.trim())}>{working ? '查询中…' : '仅查询原任务'}</button></form></details>
  </>;
}
