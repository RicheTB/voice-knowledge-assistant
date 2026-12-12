import { WebDiscovery } from './WebDiscovery';
import { useEffect, useMemo, useRef, useState } from 'react';
import type { FormEvent } from 'react';
import { Api, ApiError, Requests, aborted } from './api';
import { identifier, topicPath } from './contracts';
import type { Job } from './contracts';
import { cancelledResponse, collectionTerminal, envelope, fileMedia, gapKinds, isCollectionJob, isPolicy, isProvenance, parseAllowedHosts, parseSupplementUrls, parseTargets, sourceError, specifiedUrl, trimSupplementQuestion, uploadLimit, validSupplementQuestion } from './source-contracts';
import type { CollectionJob, CollectionPolicy, Provenance, Supplement } from './source-contracts';
import { Notice } from './ui';
import { prepareSourceUpload, UploadReadError } from './upload-file';
import { appendTrialSupplementUrl, appendTrialTarget, TrialDiscovery } from './TrialDiscovery';

type Props = { api: Api; topicId: string; onFactsChanged: () => void; policyRefreshVersion?: number; initialKind?: 'supplement' | 'urls'; topicName?: string; initialSupplementUrl?: string; initialQuestion?: string; initialGapKind?: Supplement['gap_kind']; initialUrls?: string; initialCollectionTaskKey?: string; onInitialCollectionSubmitted?: (key: string) => void; onOpenChat?: () => void; onPrepareOverview?: () => void };
export function SourcePanel(props: Props) {
  return <SourceSession key={props.topicId} {...props} />;
}
const phases: Record<CollectionJob['phase'], string> = {
  queued: '采集排队中', running: '正在采集与提取', failed: '采集失败', cancelled: '采集已取消',
  index_queued: '采集完成，索引排队中（尚不可检索）', index_running: '采集完成，索引构建中（尚不可检索）',
  index_failed: '索引失败，资料尚不可检索', index_cancelled: '索引已取消，未发布本次结果',
  index_stale: '索引结果已过期，请刷新当前资料', complete: '索引已完成，可检索本次资料',
  no_new_information: '指定网址的文字版本未变化，已停止补采',
};
function useSourceRequests(api: Api) {
  const requests = useMemo(() => new Requests(api), [api]);
  useEffect(() => () => requests.cancel(), [requests]);
  return requests;
}
function SourceSession({ api, topicId, onFactsChanged, policyRefreshVersion = 0, initialKind, topicName, initialSupplementUrl, initialQuestion, initialGapKind, initialUrls, initialCollectionTaskKey, onInitialCollectionSubmitted, onOpenChat, onPrepareOverview }: Props) {
  const policyReads = useSourceRequests(api);
  const policyWrites = useSourceRequests(api);
  const actions = useSourceRequests(api);
  const manualRecoveryReads = useSourceRequests(api);
  const initialRestoration = useSourceRequests(api);
  const polls = useSourceRequests(api);
  const path = topicPath(topicId);
  const [policy, setPolicy] = useState<CollectionPolicy | null>(null);
  const [policyError, setPolicyError] = useState('');
  const [unconfigured, setUnconfigured] = useState(false);
  const [policyBusy, setPolicyBusy] = useState(false);
  const [policyLocked, setPolicyLocked] = useState(false);
  const policyInFlight = useRef(false);
  const policyReadInFlight = useRef(false);
  const policyReadGeneration = useRef(0);
  const policyRefreshPending = useRef(false);
  const policyRequiresExplicitRead = useRef(document.hidden);
  const [mode, setMode] = useState<'local_only' | 'progressive'>('local_only');
  const [hosts, setHosts] = useState('');
  const [ttl, setTtl] = useState('');
  const [consent, setConsent] = useState(false);
  const [, tick] = useState(0);
  const [kind, setKind] = useState<'upload' | 'urls' | 'supplement'>(initialKind ?? 'upload');
  const [initialCollectionPending, setInitialCollectionPending] = useState(!!initialUrls);
  const [submittedInitialKey, setSubmittedInitialKey] = useState('');
  const initialRestoreAttempted = useRef(false);
  const initialRestoreGeneration = useRef(0);
  const initialRestoreInFlight = useRef(false);
  const [initialRestoreNeedsManual, setInitialRestoreNeedsManual] = useState(false);
  const [initialRestorePageHidden, setInitialRestorePageHidden] = useState(document.hidden);
  const [file, setFile] = useState<File | null>(null);
  const sourceFileInput = useRef<HTMLInputElement>(null);
  const [sourceId, setSourceId] = useState('');
  const [urls, setUrls] = useState(initialUrls ?? '');
  const [question, setQuestion] = useState(initialQuestion ?? '');
  const [gapKind, setGapKind] = useState<Supplement['gap_kind'] | ''>(initialGapKind ?? '');
  const [supplementUrls, setSupplementUrls] = useState(initialSupplementUrl ?? '');
  const [requestLimit, setRequestLimit] = useState('');
  const [runSeconds, setRunSeconds] = useState('');
  const [pendingKey, setPendingKey] = useState(() => api.collectionKeys.get(topicId) ?? '');
  const pendingRef = useRef(pendingKey);
  const [lastKey, setLastKey] = useState(pendingKey);
  const [manualKey, setManualKey] = useState('');
  const [manualRecoveryPageHidden, setManualRecoveryPageHidden] = useState(document.hidden);
  const [manualRecoveryNeedsManual, setManualRecoveryNeedsManual] = useState(false);
  const manualRecoveryGeneration = useRef(0);
  const manualRecoveryInFlight = useRef(false);
  const [busy, setBusy] = useState(false);
  const inFlight = useRef(false);
  const uploadRead = useRef<AbortController | null>(null);
  const [preparing, setPreparing] = useState(false);
  const [job, setJob] = useState<CollectionJob | null>(null);
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');
  const [watch, setWatch] = useState<{ key: string; id: string } | null>(null);
  const stopPoll = useRef<() => void>(() => {});
  const notified = useRef(new Set<string>());
  const callback = useRef(onFactsChanged);
  callback.current = onFactsChanged;
  function abortUploadPreparation() {
    const current = uploadRead.current;
    if (!current) return false;
    uploadRead.current = null;
    current.abort();
    return true;
  }
  useEffect(() => () => { abortUploadPreparation(); }, [actions]);

  function remember(key: string) {
    pendingRef.current = key;
    setPendingKey(key);
    if (key) { api.collectionKeys.set(topicId, key); setLastKey(key); }
    else api.collectionKeys.delete(topicId);
  }
  function suspendManualRecovery() {
    if (!manualRecoveryInFlight.current) return;
    manualRecoveryGeneration.current++;
    manualRecoveryInFlight.current = false;
    manualRecoveryReads.cancel();
    setJob(null); setError(''); setMessage(''); setManualRecoveryNeedsManual(true);
    inFlight.current = false; setBusy(false);
  }
  function requireManualInitialRead(key: string) {
    initialRestoreAttempted.current = true;
    // Keep a different unknown submission locked while surfacing this original key for later.
    if ((!pendingRef.current || pendingRef.current === key) && !api.collectionTask(topicId, key)) remember(key);
    setManualKey(key);
    setInitialRestoreNeedsManual(true);
  }
  function cancelPolicyRead() {
    if (!policyReadInFlight.current) return;
    policyReadGeneration.current++;
    policyReads.cancel();
    policyReadInFlight.current = false;
    policyInFlight.current = false;
    setPolicyBusy(false);
  }
  function requireExplicitPolicyRead() {
    policyRequiresExplicitRead.current = true;
    policyRefreshPending.current = false;
    cancelPolicyRead();
    setPolicy(null); setPolicyError(''); setUnconfigured(false);
    if (abortUploadPreparation()) {
      inFlight.current = false;
      setPreparing(false); setBusy(false);
      setError('页面切到后台，已停止读取本机文件。文件尚未发送，未创建恢复 key。请读取当前采集授权后重新提交。');
    }
  }
  async function loadPolicy(explicit = false) {
    if (document.hidden) { requireExplicitPolicyRead(); return; }
    if (policyRequiresExplicitRead.current && !explicit) return;
    if (policyInFlight.current && !policyReadInFlight.current) { policyRefreshPending.current = true; return; }
    if (policyReadInFlight.current) policyReads.cancel();
    const generation = ++policyReadGeneration.current;
    policyInFlight.current = true; setPolicyBusy(true); setPolicyError(''); setPolicy(null); setUnconfigured(false);
    policyReadInFlight.current = true;
    try {
      const value = envelope(await policyReads.get<unknown>(`${path}/collection-policy`), 'policy', isPolicy);
      if (generation !== policyReadGeneration.current) return;
      if (document.hidden) { requireExplicitPolicyRead(); return; }
      if (explicit) policyRequiresExplicitRead.current = false;
      setPolicy(value); setPolicyLocked(false);
    } catch (cause) {
      if (generation !== policyReadGeneration.current) return;
      if (document.hidden) { requireExplicitPolicyRead(); return; }
      if (aborted(cause)) return;
      if (cause instanceof ApiError && cause.status === 404) setUnconfigured(true);
      else setPolicyError(sourceError(cause));
    } finally {
      if (generation === policyReadGeneration.current) {
        policyInFlight.current = false; policyReadInFlight.current = false; setPolicyBusy(false);
      }
    }
  }
  useEffect(() => {
    function visibility() { if (document.hidden) requireExplicitPolicyRead(); }
    document.addEventListener('visibilitychange', visibility);
    return () => {
      document.removeEventListener('visibilitychange', visibility);
      policyReadGeneration.current++;
    };
  }, [policyReads]);
  useEffect(() => {
    // A parent invalidation during explicit recovery also invalidates that snapshot.
    if (policyRequiresExplicitRead.current) cancelPolicyRead();
    void loadPolicy();
  }, [policyReads, policyRefreshVersion]);
  useEffect(() => {
    if (!initialUrls) return;
    setKind('urls'); setUrls(initialUrls); setInitialCollectionPending(true);
  }, [initialUrls]);
  useEffect(() => {
    if (!policy?.expires_at) return;
    const remaining = Date.parse(policy.expires_at) - Date.now();
    const timer = setTimeout(() => tick(value => value + 1), Math.max(1, remaining + 1));
    return () => clearTimeout(timer);
  }, [policy]);

  const hostLines = parseAllowedHosts(hosts);
  const validHosts = hostLines !== null;
  const validTtl = /^[1-9]\d{0,4}$/.test(ttl) && Number(ttl) <= 86400;
  const canSavePolicy = !!policy && !policyBusy && !policyLocked && (mode === 'local_only' || (validHosts && validTtl && consent));
  async function savePolicy(event: FormEvent) {
    event.preventDefault();
    if (!canSavePolicy || policyInFlight.current || policyRequiresExplicitRead.current || document.hidden) return;
    policyInFlight.current = true; setPolicyBusy(true); setPolicyError('');
    // Clear the displayed authorization before a write whose outcome can be unknown.
    setPolicy(null);
    try {
      const value = envelope(await policyWrites.get<unknown>(`${path}/collection-policy`, {
        mode, allowed_hosts: mode === 'local_only' ? [] : hostLines ?? [],
        ttl_seconds: mode === 'local_only' ? 0 : Number(ttl),
      }), 'policy', isPolicy);
      if (document.hidden) requireExplicitPolicyRead();
      else if (!policyRequiresExplicitRead.current) setPolicy(value);
      setConsent(false);
    } catch (cause) {
      if (aborted(cause)) return;
      setPolicyLocked(true); setPolicyError(`${sourceError(cause)} 授权结果尚未确认，请先读取当前授权；不会自动重复提交。`);
    }
    policyInFlight.current = false; setPolicyBusy(false);
    if (policyRefreshPending.current) {
      policyRefreshPending.current = false;
      void loadPolicy();
    }
  }

  function accept(value: CollectionJob, key: string, expectedId?: string): boolean {
    if ((expectedId && value.task_id !== expectedId) || (value.index && value.index.scope_id !== topicId)) throw new ApiError(502, 'invalid_response');
    // A historical response can never release a different unresolved key.
    if (pendingRef.current && pendingRef.current !== key) return false;
    // Recovery clears the displayed job; the session remains the identity authority.
    api.rememberCollectionTask(topicId, key, value.task_id);
    if (!collectionTerminal(value)) remember(key);
    setJob(value);
    if (collectionTerminal(value)) {
      api.finishCollectionTask(topicId, key, value.task_id);
      if (pendingRef.current === key && api.collectionKeys.get(topicId) === key) remember('');
      setWatch(null);
      if (value.phase === 'complete' && !notified.current.has(value.task_id)) {
        notified.current.add(value.task_id); callback.current();
      }
    } else setWatch(current => current?.id === value.task_id && current.key === key ? current : { key, id: value.task_id });
    return true;
  }
  const receive = useRef(accept);
  receive.current = accept;
  useEffect(() => {
    if (!watch) return;
    let stopped = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let failures = 0;
    let count = 0;
    let halted = false;
    let inProgress = false;
    let deadline = Date.now() + 500;
    let generation = 0;
    const stop = () => { stopped = true; clearTimeout(timer); polls.cancel(); };
    stopPoll.current = stop;
    function schedule() {
      if (stopped || halted || document.hidden || inProgress) return;
      clearTimeout(timer);
      timer = setTimeout(() => void poll(), Math.max(0, deadline - Date.now()));
    }
    async function poll() {
      if (stopped || halted || document.hidden || inProgress) return;
      inProgress = true;
      const currentGeneration = generation;
      try {
        const value = envelope(await polls.get<unknown>(`${path}/collections/${encodeURIComponent(watch!.id)}`), 'job', isCollectionJob);
        if (stopped || currentGeneration !== generation) return;
        receive.current(value, watch!.key, watch!.id);
        failures = 0; setError('');
        if (collectionTerminal(value)) { halted = true; return; }
      } catch (cause) {
        if (stopped || currentGeneration !== generation || aborted(cause)) return;
        failures++;
        halted = failures >= 5 || cause instanceof ApiError && (cause.status === 404 || cause.code === 'invalid_response');
        setError(`${sourceError(cause)} ${halted ? '自动查询已停止，请按原 key 手动查询。' : '仅重查任务状态，不重发提交。'}`);
        if (halted) return;
      } finally {
        inProgress = false;
        if (currentGeneration !== generation) schedule();
      }
      if (++count >= 300) { halted = true; setMessage('自动查询已达上限，请按原 key 手动查询；不会自动重新提交。'); return; }
      // Schedule only after the previous GET settles; delay is capped at 30 seconds.
      deadline = Date.now() + Math.min(30_000, 2000 * 2 ** failures);
      schedule();
    }
    function visibility() {
      if (document.hidden) { generation++; clearTimeout(timer); polls.cancel(); }
      else schedule();
    }
    document.addEventListener('visibilitychange', visibility);
    schedule();
    return () => { stop(); document.removeEventListener('visibilitychange', visibility); };
  }, [watch, polls, path]);
  function pausePolling() { stopPoll.current(); setWatch(null); }

  const targets = parseTargets(urls);
  const trialDiscoveryEnabled = !!document.querySelector('.vka-trial-banner[data-vka-discovery="trial_catalog_v1"]');
  const initialKey = initialCollectionTaskKey || submittedInitialKey;
  const initialTask = initialKey ? api.collectionTask(topicId, initialKey) : undefined;
  function addTrialCandidate(candidate: { source_id: string; url: string }) {
    if (inFlight.current || pendingRef.current || api.collectionKeys.has(topicId)) return;
    setUrls(current => appendTrialTarget(current, candidate) ?? current);
  }
  function addTrialSupplementCandidate(candidate: { source_id: string; url: string }) {
    if (inFlight.current || pendingRef.current || api.collectionKeys.has(topicId)) return;
    setSupplementUrls(current => appendTrialSupplementUrl(current, candidate.url) ?? current);
  }
  const supplementTargets = parseSupplementUrls(supplementUrls);
  const networkLive = !!policy && !policyBusy && !policyLocked && policy.mode === 'progressive' && policy.network_authorized && !!policy.expires_at && Date.parse(policy.expires_at) > Date.now();
  const allowedTargets = networkLive && !!targets && (!initialCollectionPending || targets.length <= 3) && targets.every(target => policy!.allowed_hosts.includes(specifiedUrl(target.url)!));
  const allowedSupplementTargets = networkLive && !!supplementTargets && supplementTargets.every(url => policy!.allowed_hosts.includes(specifiedUrl(url)!));
  const validLimits = /^[1-9]\d?$/.test(requestLimit) && Number(requestLimit) <= 20 && Number(requestLimit) >= (supplementTargets?.length ?? 1) && /^\d{2,3}$/.test(runSeconds) && Number(runSeconds) >= 30 && Number(runSeconds) <= 600;
  const supplementValid = validSupplementQuestion(question) && !!gapKind && validLimits && allowedSupplementTargets;
  const fileValid = !!file && file.size > 0 && file.size <= uploadLimit && !!fileMedia(file) && identifier.test(sourceId);
  const canSubmit = !!policy && !policyBusy && !policyLocked && !busy && !pendingKey && (kind === 'upload' ? fileValid : kind === 'urls' ? allowedTargets : supplementValid);
  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!canSubmit || policyRequiresExplicitRead.current || document.hidden || inFlight.current || pendingRef.current || api.collectionKeys.has(topicId)) return;
    if (kind !== 'upload' && (!policy?.expires_at || Date.parse(policy.expires_at) <= Date.now())) return;
    const supplement: Supplement | null = kind === 'supplement' && gapKind ? { question: trimSupplementQuestion(question), gap_kind: gapKind, request_limit: Number(requestLimit), run_seconds: Number(runSeconds) } : null;
    inFlight.current = true; setBusy(true); setError(''); setMessage('');
    let prepared: Blob | null = null;
    const mediaType = file ? fileMedia(file) : null;
    if (kind === 'upload' && file && mediaType) {
      const controller = new AbortController();
      uploadRead.current = controller; setPreparing(true);
      try {
        prepared = await prepareSourceUpload(file, mediaType, controller.signal);
      } catch (cause) {
        if (uploadRead.current !== controller || controller.signal.aborted) return;
        uploadRead.current = null; setPreparing(false); inFlight.current = false; setBusy(false);
        if (aborted(cause)) return;
        const detail = cause instanceof UploadReadError && cause.code === 'file_read_timeout'
          ? '读取本机文件超时'
          : cause instanceof UploadReadError && cause.code === 'invalid_source' ? '文件大小或格式不可用' : '无法读取本机文件';
        setError(`${detail}，尚未发送，未创建恢复 key。请重新选择文件后提交。`);
        return;
      }
      // A reader (or mock) may complete after abort; only this live preparation may send.
      if (uploadRead.current !== controller || controller.signal.aborted) return;
      if (document.hidden) { requireExplicitPolicyRead(); return; }
      uploadRead.current = null; setPreparing(false);
    }
    const key = `source-${crypto.randomUUID()}`;
    if (kind === 'urls' && initialCollectionPending) {
      setInitialCollectionPending(false);
      initialRestoreAttempted.current = true;
      setSubmittedInitialKey(key);
      onInitialCollectionSubmitted?.(key);
    }
    remember(key); pausePolling(); setJob(null);
    try {
      const result = kind === 'upload' && prepared
        ? await actions.upload<unknown>(`${path}/source-uploads/${encodeURIComponent(sourceId)}/${encodeURIComponent(key)}`, prepared, mediaType!)
        : supplement ? await actions.get<unknown>(`${path}/supplements`, { key, ...supplement, urls: supplementTargets })
        : await actions.get<unknown>(`${path}/collections`, { key, sources: targets });
      const value = envelope(result, 'job', isCollectionJob);
      if (supplement) {
        if (!value.supplement || value.source_ids.length !== supplementTargets!.length || (Object.keys(supplement) as (keyof Supplement)[]).some(field => value.supplement![field] !== supplement[field])) throw new ApiError(502, 'invalid_response');
      } else {
        const expectedSources = kind === 'upload' ? [sourceId] : targets!.map(target => target.source_id);
        if (value.supplement != null || value.source_ids.length !== expectedSources.length || !expectedSources.every(source => value.source_ids.includes(source))) throw new ApiError(502, 'invalid_response');
      }
      accept(value, key);
      if (!supplement && kind === 'urls' && initialCollectionPending) setInitialCollectionPending(false);
      if (kind === 'upload' && sourceFileInput.current) sourceFileInput.current.value = '';
      setFile(null); setMessage(supplement ? '补采任务已受理。文字版本未变化时停止；有变化仍须等待索引发布。不会自动重试采集或再次提问。' : '任务已受理。采集完成后仍须等待索引发布；排队不代表 Worker 健康。');
    } catch (cause) {
      if (aborted(cause)) return;
      setError(`${sourceError(cause)} 提交未确认，未自动重发；请仅查询原恢复 key，确认任务终态前不能新提交。`);
    }
    inFlight.current = false; setBusy(false);
  }
  async function recover(event: FormEvent) {
    event.preventDefault();
    const key = pendingRef.current || manualKey.trim();
    if (document.hidden || manualRecoveryPageHidden || inFlight.current || !identifier.test(key)) return;
    const initialKeyLookup = key === initialKey;
    const initialFallback = initialKeyLookup && initialRestoreNeedsManual;
    const expectedId = key === initialKey ? api.collectionTask(topicId, key)?.id : undefined;
    if (!pendingRef.current && (!initialFallback || !expectedId)) remember(key);
    pausePolling(); inFlight.current = true; setBusy(true); setJob(null); setError(''); setMessage('');
    const current = ++manualRecoveryGeneration.current;
    manualRecoveryInFlight.current = true;
    try {
      const raw = await manualRecoveryReads.get<unknown>(`${path}/collections/by-key/${encodeURIComponent(key)}`);
      if (current !== manualRecoveryGeneration.current) return;
      if (document.hidden) { suspendManualRecovery(); return; }
      const value = envelope(raw, 'job', isCollectionJob);
      if (accept(value, key, expectedId)) {
        setMessage('已按原 key 找回采集任务。');
        setManualRecoveryNeedsManual(false);
        if (initialKeyLookup) { setManualKey(''); setInitialRestoreNeedsManual(false); }
        else if (manualKey.trim() === key) setManualKey('');
      }
    } catch (cause) {
      if (current !== manualRecoveryGeneration.current) return;
      if (document.hidden) { suspendManualRecovery(); return; }
      if (aborted(cause)) return;
      const lockRetained = pendingRef.current === key || api.collectionKeys.get(topicId) === key;
      setError(`${sourceError(cause)} ${lockRetained ? '恢复键已保留，404 也不能证明原提交未发生；新提交仍已停用。' : '当前没有该 key 的待确认锁，响应身份未能核验；请确认 key 后重试。'}`);
    } finally {
      if (current === manualRecoveryGeneration.current) {
        manualRecoveryInFlight.current = false;
        inFlight.current = false; setBusy(false);
      }
    }
  }
  useEffect(() => {
    if (!initialKey) return;
    function visibility() {
      const hidden = document.hidden;
      setInitialRestorePageHidden(hidden);
      if (!hidden) return;
      if (initialRestoreInFlight.current) {
        initialRestoreInFlight.current = false;
        initialRestoreGeneration.current++;
        initialRestoration.cancel();
        setJob(null); setError(''); setMessage('');
        requireManualInitialRead(initialKey);
      } else if (!initialRestoreAttempted.current) requireManualInitialRead(initialKey);
    }
    document.addEventListener('visibilitychange', visibility);
    visibility();
    return () => document.removeEventListener('visibilitychange', visibility);
  }, [initialKey, initialRestoration]);
  useEffect(() => {
    if (!initialKey) return;
    if (busy || (pendingKey && pendingKey !== initialKey) || initialRestoreAttempted.current) return;
    const task = api.collectionTask(topicId, initialKey);
    if (task && job?.task_id === task.id) { initialRestoreAttempted.current = true; return; }
    initialRestoreAttempted.current = true;
    let live = true;
    if (document.hidden) {
      requireManualInitialRead(initialKey);
      return () => { live = false; };
    }
    const current = ++initialRestoreGeneration.current;
    initialRestoreInFlight.current = true;
    void initialRestoration.get<unknown>(`${path}/collections/by-key/${encodeURIComponent(initialKey)}`).then(raw => {
      if (!live || current !== initialRestoreGeneration.current || document.hidden) return;
      initialRestoreInFlight.current = false;
      const value = envelope(raw, 'job', isCollectionJob);
      if (!receive.current(value, initialKey, task?.id)) return;
      setError(''); setInitialRestoreNeedsManual(false);
    }).catch(cause => {
      if (!live || current !== initialRestoreGeneration.current || aborted(cause)) return;
      initialRestoreInFlight.current = false;
      requireManualInitialRead(initialKey);
      setError(`${sourceError(cause)} 已保存的首次采集任务未能恢复；可按原 key 显式查询。`);
    });
    return () => {
      live = false;
      if (current === initialRestoreGeneration.current) {
        initialRestoreInFlight.current = false;
        initialRestoreGeneration.current++;
        initialRestoration.cancel();
      }
    };
  }, [api, busy, initialKey, initialRestoration, job?.task_id, path, pendingKey, topicId]);
  useEffect(() => {
    function visibility() {
      setManualRecoveryPageHidden(document.hidden);
      if (document.hidden) suspendManualRecovery();
    }
    document.addEventListener('visibilitychange', visibility);
    visibility();
    return () => {
      document.removeEventListener('visibilitychange', visibility);
      manualRecoveryGeneration.current++;
      manualRecoveryInFlight.current = false;
      manualRecoveryReads.cancel();
    };
  }, [manualRecoveryReads]);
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
    <div className="section-heading"><div><p className="eyebrow">COLLECT / SOURCES</p><h2 id="collection-title">{kind === 'supplement' ? '围绕问题补采指定网址' : '采集资料'}</h2></div></div>
    <p className="field-help">{kind === 'supplement' ? '说明问题与资料缺口，指定相关网址，并明确本轮请求和时间上限。沿用当前主题的网页采集授权，有效范围内无需按问题重复授权。' : '添加或更新指定来源。TXT / Markdown 须为 UTF-8；HTML 只提取静态内容，不执行脚本；PDF 仅提取文字，无 OCR（最多 200 页）。单文件最多 20 MiB。'}</p>
    <Notice>整个主题索引仍限 64 KiB / 64 块，合并已有资料后可能被拒绝；不会截断后报成功。不会自动搜索、授权或切换供应商。</Notice>
    {unconfigured && <Notice>采集路由未启用，当前未配置。不会自动写入或授权；原 TXT 完整快照入口仍可使用。</Notice>}
    {!policy && !unconfigured && !policyBusy && <p className="field-help">采集授权尚未确认，请展开下方授权设置，读取当前状态后再提交。</p>}
    {policyBusy && <Notice>正在核对当前主题的已保存采集授权…</Notice>}{policyError && <Notice error>{policyError}</Notice>}
    {policy && <div role="status" className="notice" aria-label="当前采集授权"><p>{policy.mode === 'local_only' ? '当前仅使用本机资料' : networkLive ? '当前渐进式网页授权有效' : '网页授权已到期或已撤销'} · 授权版本 {policy.revision}</p><p>精确主机：{policy.allowed_hosts.join('、') || '无'}</p><p>到期：{policy.expires_at || '无网页授权'}；每次最多 5 个来源 / 20 次请求（含重定向）/ 10 分钟。</p></div>}
    {initialCollectionPending && <Notice>首次浅采集目标已预填，尚未访问网址。请复核下方网址并点击“开始首次浅采集”；只访问列出的最多 3 个页面，不搜索或跟随页面链接，仍受每次 20 次请求 / 10 分钟上限约束。</Notice>}
    <details className="source-policy"><summary>网页采集授权（默认仅本地）</summary>
      <button type="button" disabled={policyBusy} onClick={() => void loadPolicy(true)}>读取当前采集授权</button>
      <form onSubmit={savePolicy}><fieldset disabled={!policy || policyBusy || policyLocked}><legend>明确设置采集范围</legend>
        <label htmlFor="collection-mode">采集模式</label><select id="collection-mode" value={mode} onChange={event => { setMode(event.target.value === 'progressive' ? 'progressive' : 'local_only'); setConsent(false); }}><option value="local_only">仅本地文件</option><option value="progressive">允许指定 HTTPS 主机</option></select>
        {mode === 'progressive' && <><label htmlFor="collection-hosts">精确主机（每行一个，1–20 个）</label><textarea id="collection-hosts" value={hosts} maxLength={6000} onChange={event => { setHosts(event.target.value); setConsent(false); }} placeholder="docs.example.org" /><p className="field-help">不含协议、路径、端口或通配符；子域和重定向到的主机也须逐个明确授权，不会自动添加。</p>
          <label htmlFor="collection-ttl">授权有效秒数（1–86400，必选）</label><input id="collection-ttl" inputMode="numeric" value={ttl} maxLength={5} onChange={event => { setTtl(event.target.value); setConsent(false); }} placeholder="例如 600" />
          <label className="source-consent"><input type="checkbox" checked={consent} onChange={event => setConsent(event.target.checked)} />我明确同意在上述期限内连接这些主机，读取我指定的公开网址</label></>}
      </fieldset><button className="button-outline" disabled={!canSavePolicy}>{mode === 'local_only' ? '保存仅本地（撤销网页授权）' : '保存明确的网页采集授权'}</button></form>
    </details>
    <div className="source-kind" role="group" aria-label="采集来源类型"><button aria-pressed={kind === 'upload'} disabled={busy || !!pendingKey} onClick={() => setKind('upload')}>本地文件</button><button aria-pressed={kind === 'urls'} disabled={busy || !!pendingKey} onClick={() => setKind('urls')}>指定 HTTPS 网址</button><button aria-pressed={kind === 'supplement'} disabled={busy || !!pendingKey} onClick={() => setKind('supplement')}>围绕问题补采</button></div>
    {kind === 'urls' && !trialDiscoveryEnabled && !initialCollectionPending &&
      <WebDiscovery initialTopic={topicName} key={topicId} topicId={topicId} api={api} disabled={busy || !!pendingKey || document.hidden} urls={urls} onAdd={addTrialCandidate} />}
    <form onSubmit={submit}><fieldset disabled={busy || !!pendingKey}>
      {kind === 'upload' ? <><label htmlFor="source-file">选择采集文件</label><input ref={sourceFileInput} id="source-file" type="file" accept=".txt,.md,.markdown,.html,.htm,.pdf,text/plain,text/markdown,text/html,application/pdf" onChange={event => { setFile(event.target.files?.[0] ?? null); setError(''); }} />
        {file && <p className="field-help">{file.name} · {file.size.toLocaleString()} 字节{!fileMedia(file) ? ' · 不支持此格式' : file.size > uploadLimit ? ' · 超过 20 MiB' : file.size === 0 ? ' · 文件为空' : ''}</p>}
        <label htmlFor="collection-source-id">文件来源 ID</label><input id="collection-source-id" value={sourceId} maxLength={128} autoCapitalize="off" spellCheck={false} onChange={event => setSourceId(event.target.value)} placeholder="my-source-01" />
      </> : kind === 'urls' ? <><label htmlFor="collection-urls">指定网址（每行：来源 ID 空格 HTTPS URL，{initialCollectionPending ? '首次最多 3 行' : '1–5 行'}）</label><textarea id="collection-urls" value={urls} maxLength={11000} onChange={event => setUrls(event.target.value)} placeholder="guide-01 https://docs.example.org/guide" />
        <p className="field-help">网址保持为你填写的目标，不追加搜索参数。仅支持公开静态网页和文件，不登录、不读取浏览器 cookie。每次请求与每次重定向都重新核对精确主机及有效期限。</p>{urls && !targets && <Notice error>每行须有一个有效且不重复的来源 ID 和 HTTPS 网址，共 1–5 行。</Notice>}{initialCollectionPending && targets && targets.length > 3 && <Notice error>首次浅采集最多指定 3 个网址；更多资料请在首轮之后另行提交。</Notice>}{targets && !allowedTargets && targets.length <= 3 && <Notice>请先明确授权全部目标主机，并核对到期时间。</Notice>}
        {trialDiscoveryEnabled && <TrialDiscovery api={api} disabled={busy || !!pendingKey} urls={urls} onAdd={addTrialCandidate} />}
      </> : <>
        <label htmlFor="supplement-question">待补充证据的问题</label><textarea id="supplement-question" value={question} onChange={event => setQuestion(event.target.value)} placeholder="例如：这项政策在 2026 年的适用范围是什么？" />
        <p className="field-help">去除首尾空格后 1–2000 个 Unicode 字符 / 最多 8192 UTF-8 字节，不含控制字符（包括换行和制表）。问题仅在本机保存，不拼入网址或发给搜索服务。</p>
        {question && !validSupplementQuestion(question) && <Notice error>请填写有效的问题，并核对长度与控制字符。</Notice>}
        <label htmlFor="supplement-gap">你认为的资料缺口</label><select id="supplement-gap" value={gapKind} onChange={event => setGapKind(event.target.value as Supplement['gap_kind'] | '')}><option value="">请选择缺口类型</option>{Object.entries(gapKinds).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select>
        <p className="field-help">缺口类型是你的说明，系统尚未验证这个判断。</p>
        <label htmlFor="supplement-urls">补采网址（每行一个 HTTPS URL，1–5 个）</label><textarea id="supplement-urls" value={supplementUrls} maxLength={11000} onChange={event => setSupplementUrls(event.target.value)} placeholder="https://docs.example.org/policy" />
        <p className="field-help">仅访问你指定的公开静态网页或文件，不登录。{trialDiscoveryEnabled ? '模拟目录只提供本机候选预览，不会自动提交；' : '不会自动发现网址；'}无需填写来源 ID；系统按规范网址识别来源，同一网址继续更新同一来源。</p>
        {trialDiscoveryEnabled && <TrialDiscovery api={api} disabled={busy || !!pendingKey} mode="supplement" urls={supplementUrls} suggestedQuery={question} onAdd={addTrialSupplementCandidate} />}
        {supplementUrls && !supplementTargets && <Notice error>请填写 1–5 个不同的有效 HTTPS 网址；规范化后也不能重复。</Notice>}
        {supplementTargets && !allowedSupplementTargets && <Notice>请核对现有网页采集授权：所有目标须匹配精确主机且在有效期内；子域和重定向主机也须授权。不会为每个问题重复授权或自动扩大范围。</Notice>}
        <label htmlFor="supplement-limit">本轮网页请求上限（1–20，至少为网址数）</label><input id="supplement-limit" inputMode="numeric" value={requestLimit} maxLength={2} onChange={event => setRequestLimit(event.target.value)} placeholder="例如 3" />
        <label htmlFor="supplement-seconds">本轮总耗时上限（30–600 秒）</label><input id="supplement-seconds" inputMode="numeric" value={runSeconds} maxLength={3} onChange={event => setRunSeconds(event.target.value)} placeholder="例如 120" />
        <p className="field-help">请求次数包含重定向；总耗时包含排队、采集和索引。请明确填写，两项额度不会自动增大。本轮仅尝试一次，不自动重试；未使用模型或搜索 API，请求上限不代表完整研究费用预算。</p>
      </>}
      {kind !== 'supplement' && <p className="field-help">来源 ID 用于识别资料；替换同一来源请保留原 ID。允许字母、数字、点、下划线、短横线，须以字母或数字开头。</p>}
    </fieldset><button className="button-primary full" disabled={!canSubmit}>{preparing ? '正在读取文件…' : busy ? '请求处理中…' : kind === 'supplement' ? '提交本轮问题补采' : initialCollectionPending && kind === 'urls' ? '开始首次浅采集' : '提交采集资料'}</button></form>
    {preparing && <Notice>正在读取本机文件，尚未发送。超过 15 秒将放弃读取；页面暂停时提示会延后。</Notice>}
    {pendingKey && <Notice>此主题有待确认任务，确认终态前已停用新提交。请记下恢复 key（仅在本次登录内存保留）：<code className="recovery-key">{pendingKey}</code>切换主题或关闭面板会停止查询，不会取消服务端任务。</Notice>}
    {initialRestoreNeedsManual && !initialRestorePageHidden && <Notice>{pendingKey && pendingKey !== manualKey ? '当前主题另有待确认任务。请先用当前 key 查询到终态，再按预填 key 查询首次采集；不会重新提交采集。' : '首次采集状态尚未确认。请用原 key 点击“仅查询原采集任务”确认状态；不会重新提交采集。'}</Notice>}
    {manualRecoveryNeedsManual && !manualRecoveryPageHidden && !initialRestoreNeedsManual && <Notice>页面切到后台时已暂停本次恢复查询；原 key 已保留。请点击“仅查询原采集任务”显式核对，不会自动重查或重新提交。</Notice>}
    {error && <Notice error>{error}</Notice>}{message && <Notice>{message}</Notice>}
    {job && <div className="source-result"><h3>{phases[job.phase]}</h3><p className="field-help mono">任务 {job.task_id} · 已发出 {job.request_count} / {job.supplement?.request_limit ?? 20} 次网页请求</p><p className="field-help">来源：{job.source_ids.join(' / ')}</p>
      {job.supplement && <><p className="evidence-text">补采问题：{job.supplement.question}</p><p className="field-help">用户说明：{gapKinds[job.supplement.gap_kind]} · 本轮总耗时上限 {job.supplement.run_seconds} 秒。</p>
        {job.phase === 'no_new_information' && <Notice>本轮指定的全部网址在当前主题中的规范化文字版本均未变化，未重复构建索引。这只比较相同网址的文字版本，不证明语义知识没有增益，也不证明问题已回答。</Notice>}
      </>}
      {job.phase === 'index_stale' && <Notice>资料事实版本已变化，本轮结果已过期。请刷新当前资料；不能据此认为索引已完成或问题已解决。</Notice>}
      {job.phase === 'complete' && <Notice>本次资料的索引已完成。这不证明资料已足以回答问题；不会自动发起模型调用或收费重答。{initialTask?.id === job.task_id && onPrepareOverview
        ? <button type="button" onClick={onPrepareOverview}>准备主题概览问题</button>
        : onOpenChat && <button type="button" onClick={onOpenChat}>返回会话，手动重新提问</button>}</Notice>}
      {(job.error_code || job.index?.error_code) && <Notice error>{sourceError(new ApiError(422, job.error_code || job.index!.error_code!))}</Notice>}
      {!collectionTerminal(job) && <button className="button-danger" disabled={busy || !!api.collectionTask(topicId, pendingKey || lastKey)?.cancelRequested} onClick={() => void cancel()}>取消采集及未完成索引</button>}
      {job.index && <SourceProvenance key={job.task_id} api={api} topicId={topicId} inputs={job.index.inputs} />}
    </div>}
    <details className="recovery-details" open={!!pendingKey}><summary>按恢复 key 查询采集</summary><p className="field-help">只查询原任务，不会重复提交。刷新或重新登录后可粘贴此前记下的 key；404 不会解除未知提交锁。</p><form onSubmit={recover}>
      <label htmlFor="collection-key">采集恢复 key</label><input id="collection-key" value={pendingKey || manualKey} onChange={event => setManualKey(event.target.value)} disabled={busy || manualRecoveryPageHidden || !!pendingKey} maxLength={128} autoCapitalize="off" spellCheck={false} placeholder="source-…" />
      <button className="button-outline" disabled={busy || manualRecoveryPageHidden || !identifier.test(pendingKey || manualKey.trim())}>仅查询原采集任务</button></form>{lastKey && !pendingKey && <p className="field-help">最近采集恢复 key：<code>{lastKey}</code></p>}
    </details>
  </section>;
}

function SourceProvenance({ api, topicId, inputs }: { api: Api; topicId: string; inputs: Job['inputs'] }) {
  const requests = useSourceRequests(api);
  const [value, setValue] = useState<Provenance | null>(null);
  const [selected, setSelected] = useState('');
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(false);
  const [pageHidden, setPageHidden] = useState(document.hidden);
  const [requiresManualRead, setRequiresManualRead] = useState(document.hidden);
  const generation = useRef(0);
  async function load(input: Job['inputs'][number]) {
    if (document.hidden) {
      setPageHidden(true); setRequiresManualRead(true);
      return;
    }
    requests.cancel();
    const current = ++generation.current;
    setRequiresManualRead(false); setValue(null); setSelected(input.source_id); setError(''); setLoading(true);
    try {
      const item = envelope(await requests.get<unknown>(`${topicPath(topicId)}/sources/${encodeURIComponent(input.source_id)}/provenance?version_sha256=${encodeURIComponent(input.version_sha256)}`), 'provenance', isProvenance);
      if (item.version_sha256 !== input.version_sha256) throw new ApiError(502, 'invalid_response');
      if (current !== generation.current || document.hidden) return;
      setValue(item); setLoading(false);
    } catch (cause) {
      if (current !== generation.current || document.hidden) return;
      if (aborted(cause)) return;
      setValue(null); setLoading(false); setError(cause instanceof ApiError && cause.status === 404 ? '该来源版本已不可用，旧溯源信息已清除。旧 TXT 快照也可能没有原始来源记录。' : sourceError(cause));
    }
  }
  useEffect(() => {
    function visibility() {
      const hidden = document.hidden;
      setPageHidden(hidden);
      if (!hidden) return;
      generation.current++;
      requests.cancel();
      setValue(null); setSelected(''); setError(''); setLoading(false); setRequiresManualRead(true);
    }
    document.addEventListener('visibilitychange', visibility);
    visibility();
    return () => {
      document.removeEventListener('visibilitychange', visibility);
      generation.current++;
      requests.cancel();
    };
  }, [requests]);
  useEffect(() => {
    generation.current++;
    requests.cancel(); setValue(null); setSelected(''); setError(''); setLoading(false);
    if (document.hidden) setRequiresManualRead(true);
  }, [inputs, requests]);
  return <div className="source-provenance"><h4>索引输入与原始来源</h4><p className="field-help">仅查看原始来源信息，不下载原文；网址作为文本显示，不自动打开或执行。索引完成前可能暂无记录。</p>
    <ul>{inputs.map(input => <li key={`${input.source_id}-${input.version_sha256}`}><button onClick={() => void load(input)}>查看原始来源 · {input.source_id}</button><code>{input.version_sha256}</code></li>)}</ul>
    {requiresManualRead && !pageHidden && <Notice>页面已恢复，来源信息已清除。请再次点击“查看原始来源”以重新读取。</Notice>}
    {loading && <Notice>正在核对 {selected} 的来源版本…</Notice>}{error && <Notice error>{error}</Notice>}
    {value && <dl><dt>来源 ID</dt><dd>{selected}</dd><dt>标题</dt><dd>{value.title || '无标题'}</dd><dt>原始地址</dt><dd>{value.original_uri}</dd><dt>最终地址</dt><dd>{value.resolved_uri}</dd><dt>采集时间</dt><dd>{value.fetched_at}</dd><dt>文件类型 / 原始大小</dt><dd>{value.media_type} / {value.raw_size.toLocaleString()} 字节</dd><dt>PDF 页数</dt><dd>{value.page_count ?? '不适用'}</dd><dt>原始文件 SHA-256</dt><dd>{value.raw_sha256}</dd><dt>来源版本 SHA-256</dt><dd>{value.version_sha256}</dd><dt>解析器版本</dt><dd>{value.parser_version}</dd></dl>}
  </div>;
}
