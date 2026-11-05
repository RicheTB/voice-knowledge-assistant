import { useEffect, useMemo, useRef, useState } from 'react';
import type { FormEvent } from 'react';
import { Api, ApiError, Requests, aborted } from './api';
import { identifier, topicPath } from './contracts';
import type { Job } from './contracts';
import { cancelledResponse, canonicalHost, collectionTerminal, envelope, fileMedia, isCollectionJob, isPolicy, isProvenance, parseTargets, sourceError, specifiedUrl, uploadLimit } from './source-contracts';
import type { CollectionJob, CollectionPolicy, Provenance } from './source-contracts';
import { Notice } from './ui';

type Props = { api: Api; topicId: string; onFactsChanged: () => void };
export function SourcePanel(props: Props) {
  return <SourceSession key={props.topicId} {...props} />;
}
const phases: Record<CollectionJob['phase'], string> = {
  queued: '采集排队中', running: '正在采集与提取', failed: '采集失败', cancelled: '采集已取消',
  index_queued: '采集完成，索引排队中（尚不可检索）', index_running: '采集完成，索引构建中（尚不可检索）',
  index_failed: '索引失败，资料尚不可检索', index_cancelled: '索引已取消，未发布本次结果',
  index_stale: '索引结果已过期，请刷新当前资料', complete: '索引已完成，可检索本次资料',
};
function useSourceRequests(api: Api) {
  const requests = useMemo(() => new Requests(api), [api]);
  useEffect(() => () => requests.cancel(), [requests]);
  return requests;
}
function SourceSession({ api, topicId, onFactsChanged }: Props) {
  const policyRequests = useSourceRequests(api);
  const actions = useSourceRequests(api);
  const polls = useSourceRequests(api);
  const path = topicPath(topicId);
  const [policy, setPolicy] = useState<CollectionPolicy | null>(null);
  const [policyError, setPolicyError] = useState('');
  const [unconfigured, setUnconfigured] = useState(false);
  const [policyBusy, setPolicyBusy] = useState(false);
  const [policyLocked, setPolicyLocked] = useState(false);
  const policyInFlight = useRef(false);
  const [mode, setMode] = useState<'local_only' | 'progressive'>('local_only');
  const [hosts, setHosts] = useState('');
  const [ttl, setTtl] = useState('');
  const [consent, setConsent] = useState(false);
  const [, tick] = useState(0);
  const [kind, setKind] = useState<'upload' | 'urls'>('upload');
  const [file, setFile] = useState<File | null>(null);
  const [sourceId, setSourceId] = useState('');
  const [urls, setUrls] = useState('');
  const [pendingKey, setPendingKey] = useState(() => api.collectionKeys.get(topicId) ?? '');
  const pendingRef = useRef(pendingKey);
  const [lastKey, setLastKey] = useState(pendingKey);
  const [manualKey, setManualKey] = useState('');
  const [busy, setBusy] = useState(false);
  const inFlight = useRef(false);
  const [job, setJob] = useState<CollectionJob | null>(null);
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');
  const [watch, setWatch] = useState<{ key: string; id: string } | null>(null);
  const stopPoll = useRef<() => void>(() => {});
  const notified = useRef(new Set<string>());
  const callback = useRef(onFactsChanged);
  callback.current = onFactsChanged;

  function remember(key: string) {
    pendingRef.current = key;
    setPendingKey(key);
    if (key) { api.collectionKeys.set(topicId, key); setLastKey(key); }
    else api.collectionKeys.delete(topicId);
  }
  async function loadPolicy() {
    if (policyInFlight.current) return;
    policyInFlight.current = true; setPolicyBusy(true); setPolicyError(''); setPolicy(null); setUnconfigured(false);
    try {
      const value = envelope(await policyRequests.get<unknown>(`${path}/collection-policy`), 'policy', isPolicy);
      setPolicy(value); setPolicyLocked(false);
    } catch (cause) {
      if (aborted(cause)) return;
      if (cause instanceof ApiError && cause.status === 404) setUnconfigured(true);
      else setPolicyError(sourceError(cause));
    }
    policyInFlight.current = false; setPolicyBusy(false);
  }
  useEffect(() => { void loadPolicy(); }, [policyRequests]);
  useEffect(() => {
    if (!policy?.expires_at) return;
    const remaining = Date.parse(policy.expires_at) - Date.now();
    if (remaining <= 0) return;
    const timer = setTimeout(() => tick(value => value + 1), remaining + 1);
    return () => clearTimeout(timer);
  }, [policy]);

  const hostLines = hosts.trim() ? hosts.trim().split(/\r?\n/).map(line => canonicalHost(line.trim())) : [];
  const validHosts = hostLines.length >= 1 && hostLines.length <= 20 && hostLines.every(host => host !== null) && new Set(hostLines).size === hostLines.length;
  const validTtl = /^[1-9]\d{0,4}$/.test(ttl) && Number(ttl) <= 86400;
  const canSavePolicy = !!policy && !policyBusy && !policyLocked && (mode === 'local_only' || (validHosts && validTtl && consent));
  async function savePolicy(event: FormEvent) {
    event.preventDefault();
    if (!canSavePolicy || policyInFlight.current) return;
    policyInFlight.current = true; setPolicyBusy(true); setPolicyError('');
    // Clear the displayed authorization before a write whose outcome can be unknown.
    setPolicy(null);
    try {
      const value = envelope(await policyRequests.get<unknown>(`${path}/collection-policy`, {
        mode, allowed_hosts: mode === 'local_only' ? [] : hostLines,
        ttl_seconds: mode === 'local_only' ? 0 : Number(ttl),
      }), 'policy', isPolicy);
      setPolicy(value); setConsent(false);
    } catch (cause) {
      if (aborted(cause)) return;
      setPolicyLocked(true); setPolicyError(`${sourceError(cause)} 授权结果尚未确认，请先读取当前授权；不会自动重复提交。`);
    }
    policyInFlight.current = false; setPolicyBusy(false);
  }

  function accept(value: CollectionJob, key: string, expectedId?: string) {
    if ((expectedId && value.task_id !== expectedId) || (value.index && value.index.scope_id !== topicId)) throw new ApiError(502, 'invalid_response');
    // A historical response can never release a different unresolved key.
    if (pendingRef.current && pendingRef.current !== key) return;
    // Recovery clears the displayed job; the session remains the identity authority.
    api.rememberCollectionTask(topicId, key, value.task_id);
    setJob(value);
    if (collectionTerminal(value)) {
      api.finishCollectionTask(topicId, key, value.task_id);
      if (pendingRef.current === key && api.collectionKeys.get(topicId) === key) remember('');
      setWatch(null);
      if (value.phase === 'complete' && !notified.current.has(value.task_id)) {
        notified.current.add(value.task_id); callback.current();
      }
    } else setWatch(current => current?.id === value.task_id && current.key === key ? current : { key, id: value.task_id });
  }
  const receive = useRef(accept);
  receive.current = accept;
  useEffect(() => {
    if (!watch) return;
    let stopped = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let failures = 0;
    let count = 0;
    const stop = () => { stopped = true; clearTimeout(timer); polls.cancel(); };
    stopPoll.current = stop;
    async function poll() {
      if (stopped) return;
      try {
        const value = envelope(await polls.get<unknown>(`${path}/collections/${encodeURIComponent(watch!.id)}`), 'job', isCollectionJob);
        if (stopped) return;
        receive.current(value, watch!.key, watch!.id);
        failures = 0; setError('');
        if (collectionTerminal(value)) return;
      } catch (cause) {
        if (stopped || aborted(cause)) return;
        failures++;
        const stop = failures >= 5 || cause instanceof ApiError && (cause.status === 404 || cause.code === 'invalid_response');
        setError(`${sourceError(cause)} ${stop ? '自动查询已停止，请按原 key 手动查询。' : '仅重查任务状态，不重发提交。'}`);
        if (stop) return;
      }
      if (++count >= 300) { setMessage('自动查询已达上限，请按原 key 手动查询；不会自动重新提交。'); return; }
      // Schedule only after the previous GET settles; delay is capped at 30 seconds.
      timer = setTimeout(() => void poll(), Math.min(30_000, 2000 * 2 ** failures));
    }
    timer = setTimeout(() => void poll(), 2000);
    return stop;
  }, [watch, polls, path]);
  function pausePolling() { stopPoll.current(); setWatch(null); }

  const targets = parseTargets(urls);
  const networkLive = !!policy && !policyBusy && !policyLocked && policy.mode === 'progressive' && policy.network_authorized && !!policy.expires_at && Date.parse(policy.expires_at) > Date.now();
  const allowedTargets = networkLive && !!targets && targets.every(target => policy!.allowed_hosts.includes(specifiedUrl(target.url)!));
  const fileValid = !!file && file.size > 0 && file.size <= uploadLimit && !!fileMedia(file) && identifier.test(sourceId);
  const canSubmit = !!policy && !policyBusy && !policyLocked && !busy && !pendingKey && (kind === 'upload' ? fileValid : allowedTargets);
  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!canSubmit || inFlight.current || pendingRef.current || api.collectionKeys.has(topicId)) return;
    if (kind === 'urls' && (!policy?.expires_at || Date.parse(policy.expires_at) <= Date.now())) return;
    const key = `source-${crypto.randomUUID()}`;
    remember(key); pausePolling(); inFlight.current = true; setBusy(true); setJob(null); setError(''); setMessage('');
    try {
      const result = kind === 'upload' && file
        ? await actions.upload<unknown>(`${path}/source-uploads/${encodeURIComponent(sourceId)}/${encodeURIComponent(key)}`, file, fileMedia(file)!)
        : await actions.get<unknown>(`${path}/collections`, { key, sources: targets });
      const value = envelope(result, 'job', isCollectionJob);
      const expectedSources = kind === 'upload' ? [sourceId] : targets!.map(target => target.source_id);
      if (value.source_ids.length !== expectedSources.length || !expectedSources.every(source => value.source_ids.includes(source))) throw new ApiError(502, 'invalid_response');
      accept(value, key);
      setFile(null); setMessage('任务已受理。采集完成后仍须等待索引发布；排队不代表 Worker 健康。');
    } catch (cause) {
      if (aborted(cause)) return;
      setError(`${sourceError(cause)} 提交未确认，未自动重发；请仅查询原恢复 key，确认任务终态前不能新提交。`);
    }
    inFlight.current = false; setBusy(false);
  }
  async function recover(event: FormEvent) {
    event.preventDefault();
    const key = pendingRef.current || manualKey.trim();
    if (inFlight.current || !identifier.test(key)) return;
    remember(key); pausePolling(); inFlight.current = true; setBusy(true); setJob(null); setError(''); setMessage('');
    try {
      const value = envelope(await actions.get<unknown>(`${path}/collections/by-key/${encodeURIComponent(key)}`), 'job', isCollectionJob);
      accept(value, key); setMessage('已按原 key 找回采集任务。'); setManualKey('');
    } catch (cause) {
      if (aborted(cause)) return;
      setError(`${sourceError(cause)} 恢复键已保留，404 也不能证明原提交未发生；新提交仍已停用。`);
    }
    inFlight.current = false; setBusy(false);
  }
  async function cancel() {
    if (!job || collectionTerminal(job) || inFlight.current) return;
    const key = pendingRef.current || lastKey;
    if (!api.beginCollectionCancel(topicId, key, job.task_id)) return;
    pausePolling(); inFlight.current = true; setBusy(true); setError(''); setMessage('');
    try {
      const cancelled = cancelledResponse(await actions.get<unknown>(`${path}/collections/${encodeURIComponent(job.task_id)}/cancel`, undefined, 'POST'));
      setMessage(cancelled ? '已请求取消采集及未完成的子索引；请以查询到的终态为准。' : '取消未生效，任务可能已结束；正在查询状态。');
      setWatch({ key, id: job.task_id });
    } catch (cause) {
      if (aborted(cause)) return;
      setError(`${sourceError(cause)} 取消结果未知，未自动重发，请仅查询原任务。`);
    }
    inFlight.current = false; setBusy(false);
  }
  return <section className="panel source-panel" aria-labelledby="collection-title">
    <div className="section-heading"><div><p className="eyebrow">COLLECT / SOURCES</p><h2 id="collection-title">采集资料</h2></div></div>
    <p className="field-help">添加或更新指定来源。TXT / Markdown 须为 UTF-8；HTML 只提取静态内容，不执行脚本；PDF 仅提取文字，无 OCR（最多 200 页）。单文件最多 20 MiB。</p>
    <Notice>整个主题索引仍限 64 KiB / 64 块，合并已有资料后可能被拒绝；不会截断后报成功。搜索服务未配置，不自动搜索、授权或切换供应商。</Notice>
    {unconfigured && <Notice>采集路由未启用，当前未配置。不会自动写入或授权；原 TXT 完整快照入口仍可使用。</Notice>}
    {!policy && !unconfigured && !policyBusy && <p className="field-help">采集授权尚未确认，请展开下方授权设置，读取当前状态后再提交。</p>}
    <details className="source-policy"><summary>网页采集授权（默认仅本地）</summary>
      <button type="button" disabled={policyBusy} onClick={() => void loadPolicy()}>读取当前采集授权</button>
      {policyBusy && <Notice>正在核对采集授权…</Notice>}{policyError && <Notice error>{policyError}</Notice>}
      {policy && <div className="notice"><p>{networkLive ? '当前允许指定主机的网页采集' : '当前仅本地或网页授权已到期'} · 授权版本 {policy.revision}</p><p>精确主机：{policy.allowed_hosts.join('、') || '无'}</p><p>到期：{policy.expires_at || '无网页授权'}；每次最多 5 个来源 / 20 次请求（含重定向）/ 10 分钟。</p></div>}
      <form onSubmit={savePolicy}><fieldset disabled={!policy || policyBusy || policyLocked}><legend>明确设置采集范围</legend>
        <label htmlFor="collection-mode">采集模式</label><select id="collection-mode" value={mode} onChange={event => { setMode(event.target.value === 'progressive' ? 'progressive' : 'local_only'); setConsent(false); }}><option value="local_only">仅本地文件</option><option value="progressive">允许指定 HTTPS 主机</option></select>
        {mode === 'progressive' && <><label htmlFor="collection-hosts">精确主机（每行一个，1–20 个）</label><textarea id="collection-hosts" value={hosts} maxLength={6000} onChange={event => { setHosts(event.target.value); setConsent(false); }} placeholder="docs.example.org" /><p className="field-help">不含协议、路径、端口或通配符；子域和重定向到的主机也须逐个明确授权，不会自动添加。</p>
          <label htmlFor="collection-ttl">授权有效秒数（1–86400，必选）</label><input id="collection-ttl" inputMode="numeric" value={ttl} maxLength={5} onChange={event => { setTtl(event.target.value); setConsent(false); }} placeholder="例如 600" />
          <label className="source-consent"><input type="checkbox" checked={consent} onChange={event => setConsent(event.target.checked)} />我明确同意在上述期限内连接这些主机，读取我指定的公开网址</label></>}
      </fieldset><button className="button-outline" disabled={!canSavePolicy}>{mode === 'local_only' ? '保存仅本地（撤销网页授权）' : '保存明确的网页采集授权'}</button></form>
    </details>
    <div className="source-kind" role="group" aria-label="采集来源类型"><button aria-pressed={kind === 'upload'} disabled={busy || !!pendingKey} onClick={() => setKind('upload')}>本地文件</button><button aria-pressed={kind === 'urls'} disabled={busy || !!pendingKey} onClick={() => setKind('urls')}>指定 HTTPS 网址</button></div>
    <form onSubmit={submit}><fieldset disabled={busy || !!pendingKey}>
      {kind === 'upload' ? <><label htmlFor="source-file">选择采集文件</label><input id="source-file" type="file" accept=".txt,.md,.markdown,.html,.htm,.pdf,text/plain,text/markdown,text/html,application/pdf" onChange={event => { setFile(event.target.files?.[0] ?? null); setError(''); }} />
        {file && <p className="field-help">{file.name} · {file.size.toLocaleString()} 字节{!fileMedia(file) ? ' · 不支持此格式' : file.size > uploadLimit ? ' · 超过 20 MiB' : file.size === 0 ? ' · 文件为空' : ''}</p>}
        <label htmlFor="collection-source-id">文件来源 ID</label><input id="collection-source-id" value={sourceId} maxLength={128} autoCapitalize="off" spellCheck={false} onChange={event => setSourceId(event.target.value)} placeholder="my-source-01" />
      </> : <><label htmlFor="collection-urls">指定网址（每行：来源 ID 空格 HTTPS URL，1–5 行）</label><textarea id="collection-urls" value={urls} maxLength={11000} onChange={event => setUrls(event.target.value)} placeholder="guide-01 https://docs.example.org/guide" />
        <p className="field-help">网址保持为你填写的目标，不追加搜索参数。仅支持公开静态网页和文件，不登录、不读取浏览器 cookie。每次请求与每次重定向都重新核对精确主机及有效期限。</p>{urls && !targets && <Notice error>每行须有一个有效且不重复的来源 ID 和公开 HTTPS 网址，共 1–5 行。</Notice>}{targets && !allowedTargets && <Notice>请先明确授权全部目标主机，并核对到期时间。</Notice>}
      </>}
      <p className="field-help">来源 ID 用于识别资料；替换同一来源请保留原 ID。允许字母、数字、点、下划线、短横线，须以字母或数字开头。</p>
    </fieldset><button className="button-primary full" disabled={!canSubmit}>{busy ? '请求处理中…' : '提交采集资料'}</button></form>
    {pendingKey && <Notice>此主题有待确认任务，确认终态前已停用新提交。请记下恢复 key（仅在本次登录内存保留）：<code className="recovery-key">{pendingKey}</code>切换主题或关闭面板会停止查询，不会取消服务端任务。</Notice>}
    {error && <Notice error>{error}</Notice>}{message && <Notice>{message}</Notice>}
    {job && <div className="source-result"><h3>{phases[job.phase]}</h3><p className="field-help mono">任务 {job.task_id} · 已发出 {job.request_count} / 20 次网页请求</p><p className="field-help">来源：{job.source_ids.join(' / ')}</p>
      {(job.error_code || job.index?.error_code) && <Notice error>{sourceError(new ApiError(422, job.error_code || job.index!.error_code!))}</Notice>}
      {!collectionTerminal(job) && <button className="button-danger" disabled={busy || !!api.collectionTask(topicId, pendingKey || lastKey)?.cancelRequested} onClick={() => void cancel()}>取消采集及未完成索引</button>}
      {job.index && <SourceProvenance key={job.task_id} api={api} topicId={topicId} inputs={job.index.inputs} />}
    </div>}
    <details className="recovery-details" open={!!pendingKey}><summary>按恢复 key 查询采集</summary><p className="field-help">只查询原任务，不会重复提交。刷新或重新登录后可粘贴此前记下的 key；404 不会解除未知提交锁。</p><form onSubmit={recover}>
      <label htmlFor="collection-key">采集恢复 key</label><input id="collection-key" value={pendingKey || manualKey} onChange={event => setManualKey(event.target.value)} disabled={busy || !!pendingKey} maxLength={128} autoCapitalize="off" spellCheck={false} placeholder="source-…" />
      <button className="button-outline" disabled={busy || !identifier.test(pendingKey || manualKey.trim())}>仅查询原采集任务</button></form>{lastKey && !pendingKey && <p className="field-help">最近采集恢复 key：<code>{lastKey}</code></p>}
    </details>
  </section>;
}

function SourceProvenance({ api, topicId, inputs }: { api: Api; topicId: string; inputs: Job['inputs'] }) {
  const requests = useSourceRequests(api);
  const [value, setValue] = useState<Provenance | null>(null);
  const [selected, setSelected] = useState('');
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(false);
  async function load(input: Job['inputs'][number]) {
    requests.cancel(); setValue(null); setSelected(input.source_id); setError(''); setLoading(true);
    try {
      const item = envelope(await requests.get<unknown>(`${topicPath(topicId)}/sources/${encodeURIComponent(input.source_id)}/provenance?version_sha256=${encodeURIComponent(input.version_sha256)}`), 'provenance', isProvenance);
      if (item.version_sha256 !== input.version_sha256) throw new ApiError(502, 'invalid_response');
      setValue(item); setLoading(false);
    } catch (cause) {
      if (aborted(cause)) return;
      setValue(null); setLoading(false); setError(cause instanceof ApiError && cause.status === 404 ? '该来源版本已不可用，旧溯源信息已清除。旧 TXT 快照也可能没有原始来源记录。' : sourceError(cause));
    }
  }
  useEffect(() => { requests.cancel(); setValue(null); setSelected(''); setError(''); setLoading(false); }, [inputs, requests]);
  return <div className="source-provenance"><h4>索引输入与原始来源</h4><p className="field-help">仅查看原始来源信息，不下载原文；网址作为文本显示，不自动打开或执行。索引完成前可能暂无记录。</p>
    <ul>{inputs.map(input => <li key={`${input.source_id}-${input.version_sha256}`}><button onClick={() => void load(input)}>查看原始来源 · {input.source_id}</button><code>{input.version_sha256}</code></li>)}</ul>
    {loading && <Notice>正在核对 {selected} 的来源版本…</Notice>}{error && <Notice error>{error}</Notice>}
    {value && <dl><dt>来源 ID</dt><dd>{selected}</dd><dt>标题</dt><dd>{value.title || '无标题'}</dd><dt>原始地址</dt><dd>{value.original_uri}</dd><dt>最终地址</dt><dd>{value.resolved_uri}</dd><dt>采集时间</dt><dd>{value.fetched_at}</dd><dt>文件类型 / 原始大小</dt><dd>{value.media_type} / {value.raw_size.toLocaleString()} 字节</dd><dt>PDF 页数</dt><dd>{value.page_count ?? '不适用'}</dd><dt>原始文件 SHA-256</dt><dd>{value.raw_sha256}</dd><dt>来源版本 SHA-256</dt><dd>{value.version_sha256}</dd><dt>解析器版本</dt><dd>{value.parser_version}</dd></dl>}
  </div>;
}
