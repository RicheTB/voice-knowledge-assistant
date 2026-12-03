import { useId, useState } from 'react';
import type { FormEvent } from 'react';
import { Api, ApiError, aborted, errorMessage } from './api';
import { identifier, topicPath } from './contracts';
import { privacyCountNames, privacyManifest, privacyPreview, privacyReceipt, privacySession, privacyUuid } from './privacy-contracts';
import type { PrivacyAttempt, PrivacyPreview } from './privacy-contracts';
import { Notice, useRequests } from './ui';

type Props = { api: Api; topicId: string; onStart: () => void; onPurged: () => void };
export function PrivacyPanel(props: Props) {
  return <PrivacyView key={`${privacySession(props.api).id}:${props.topicId}`} {...props} />;
}
/** Mount in the connected Session, outside topic selection, to recover hidden topics. */
export function PrivacyRecovery({ api, onStart, onPurged }: {
  api: Api; onStart?: (topicId: string) => void; onPurged?: (topicId: string) => void;
}) {
  return <PrivacyView key={privacySession(api).id} api={api} onStart={onStart} onPurged={onPurged} />;
}
const labels = { sources: '来源', conversations: '会话', messages: '消息', memory_versions: '记忆版本', knowledge_proposals: '知识提案', raw_bytes: '原件字节', pending_tasks: '在途任务' };
function PrivacyView({ api, topicId, onStart, onPurged }: { api: Api; topicId?: string; onStart?: (topicId: string) => void; onPurged?: (topicId: string) => void }) {
  const requests = useRequests(api);
  const session = privacySession(api);
  const prefix = useId();
  const [preview, setPreview] = useState<PrivacyPreview | null>(null);
  const [confirm, setConfirm] = useState('');
  const [backups, setBackups] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [attempt, setAttempt] = useState<PrivacyAttempt | null>(() => topicId ? session.attempts.get(topicId) ?? null : null);
  const [restoreTopic, setRestoreTopic] = useState(topicId ?? '');
  const [restoreKey, setRestoreKey] = useState('');
  const [owner, setOwner] = useState(attempt?.ownerId ?? '');
  const [instance, setInstance] = useState(attempt?.instanceId ?? '');
  function save(next: PrivacyAttempt) {
    session.attempts.set(next.topicId, next); setAttempt(next);
  }
  async function loadPreview() {
    if (busy || !topicId || session.attempts.has(topicId)) return;
    requests.cancel(); setPreview(null); setConfirm(''); setBackups(false); setError(''); setBusy(true);
    try { setPreview(privacyPreview(await requests.get<unknown>(`${topicPath(topicId)}/privacy-preview`), topicId)); }
    catch (cause) { if (!aborted(cause)) setError(errorMessage(cause)); }
    finally { setBusy(false); }
  }
  function cancelPreview() {
    requests.cancel(); setPreview(null); setConfirm(''); setBackups(false); setError(''); setBusy(false);
  }
  async function purge(event: FormEvent) {
    event.preventDefault();
    if (busy || !topicId || !preview || preview.purged || confirm !== topicId || !backups || session.attempts.has(topicId)) return;
    // Save identity synchronously before IO. Every outcome after this point is GET-only.
    const original: PrivacyAttempt = { topicId, key: crypto.randomUUID(), expectedSha256: preview.confirmation_sha256,
      receipt: null, ownerId: '', instanceId: '', message: '清除结果待核对；请记下原主题 ID 和恢复键，仅查询原状态。' };
    save(original); setPreview(null); setConfirm(''); setBackups(false); setBusy(true); setError(''); onStart?.(topicId);
    try {
      const value = await requests.get<unknown>(`${topicPath(topicId)}/privacy-purge`, {
        key: original.key, expected_sha256: original.expectedSha256, confirm_topic_id: topicId, acknowledge_backups: true,
      });
      save({ ...original, receipt: privacyReceipt(value, topicId, original.key), message: '' }); onPurged?.(topicId);
    } catch (cause) {
      if (!aborted(cause)) save({ ...original, message: `${errorMessage(cause)} 保留原主题和原恢复键，只读核对；不会自动换预览、换键或重发 POST。` });
    } finally { setBusy(false); }
  }
  async function lookup(original: PrivacyAttempt) {
    if (busy) return;
    requests.cancel(); setPreview(null); setConfirm(''); setBackups(false); setError(''); setBusy(true);
    save(original); onStart?.(original.topicId);
    try {
      const value = await requests.get<unknown>(`${topicPath(original.topicId)}/privacy-purge?key=${encodeURIComponent(original.key)}`);
      const receipt = privacyReceipt(value, original.topicId, original.key, original.receipt);
      save({ ...original, receipt, message: '' });
      onPurged?.(original.topicId);
    } catch (cause) {
      if (!aborted(cause)) save({ ...original, message: `${errorMessage(cause)} 尚不能核实原清除记录；仅可继续 GET 原键，不会重新提交清除。` });
    } finally { setBusy(false); }
  }
  function restore(event: FormEvent) {
    event.preventDefault();
    if (busy || !identifier.test(restoreTopic) || !privacyUuid.test(restoreKey)) return;
    const known = session.attempts.get(restoreTopic);
    if (known && known.key !== restoreKey) { setError('此连接已保留该主题的原恢复键，请使用原键查询。'); return; }
    setOwner(known?.ownerId ?? ''); setInstance(known?.instanceId ?? '');
    void lookup(known ?? { topicId: restoreTopic, key: restoreKey, receipt: null, message: '', ownerId: '', instanceId: '' });
  }
  async function download() {
    const original = attempt;
    if (busy || !original?.receipt || !identifier.test(owner) || instance && !privacyUuid.test(instance)) return;
    if (original.ownerId && original.ownerId !== owner || original.instanceId && original.instanceId !== instance) {
      setError('预期身份与本连接已验证的清单身份不一致。'); return;
    }
    setBusy(true); setError('');
    const revision = requests.revision;
    try {
      const value = await requests.get<unknown>(`${topicPath(original.topicId)}/privacy-manifest`);
      const manifest = await privacyManifest(value, original.receipt, owner, instance || undefined);
      // Digest may finish after unmount or connection/topic replacement.
      if (revision !== requests.revision) return;
      const url = URL.createObjectURL(new Blob([JSON.stringify(manifest, null, 2) + '\n'], { type: 'application/json' }));
      try {
        const link = document.createElement('a'); link.href = url;
        link.download = `privacy-manifest-${manifest.topic_id}-${manifest.key}.json`;
        document.body.append(link); link.click(); link.remove();
      } finally { URL.revokeObjectURL(url); }
      save({ ...original, ownerId: manifest.owner_id, instanceId: manifest.instance_id }); setInstance(manifest.instance_id);
    } catch (cause) {
      if (!aborted(cause) && revision === requests.revision) setError(cause instanceof ApiError ? errorMessage(cause) : '清单校验或下载失败，请检查本机浏览器后显式重试。');
    } finally { if (revision === requests.revision) setBusy(false); }
  }
  return <section className="panel privacy-panel" aria-labelledby={`${prefix}-title`}>
    <p className="eyebrow">PRIVACY / TOPIC</p><h2 id={`${prefix}-title`}>{topicId ? '主题隐私清除' : '恢复隐私清除回执'}</h2>
    <p className="field-help">普通资料移除会保留原件和历史；这里会不可逆地清除整个主题内容，永久封存原主题 ID。</p>
    <p className="field-help">这是应用数据库可查询内容清除。磁盘、WAL、操作系统快照不会安全覆写；外部备份仍须另行清理。缓存候选按配置 TTL 过期，原主题不能再解析旧候选。</p>
    {topicId && !attempt && <button disabled={busy} onClick={() => void loadPreview()}>预览清除范围</button>}
    {preview && <div className="removal-confirm" role="group" aria-label="隐私清除预览">
      <h3>将清除的全部范围</h3><p>原件、规范文本、分块及派生索引、采集 URL、临时与历史载荷、对话正文与事件、主题记忆和标题；取消在途工作，撤销主题外发授权。</p>
      <dl className="settings-summary">{privacyCountNames.map(name => <div className="privacy-count" key={name}><dt>{labels[name]}</dt><dd>{preview.counts[name]}</dd></div>)}</dl>
      <h3>仍然保留</h3><p>费用审计（必要数值、状态和关联 ID，unknown 与预留费用不自动退款）、跨主题个人偏好、最小删除凭据及原 owner/topic 标识、外部备份。</p>
      <p className="mono break-word">原主题 {preview.topic_id}</p><p className="mono break-word">预览摘要 {preview.confirmation_sha256}</p>
      {preview.purged ? <Notice>此主题已封存。请使用原恢复键查询回执；不能再次提交清除。</Notice> : <form onSubmit={purge}>
        <label htmlFor={`${prefix}-confirm`}>输入原主题 ID 确认</label><input id={`${prefix}-confirm`} autoComplete="off" value={confirm} onChange={event => setConfirm(event.target.value)} />
        <label className="check-label"><input type="checkbox" checked={backups} onChange={event => setBackups(event.target.checked)} />我理解外部备份须另行清理，并承担备份清理义务</label>
        <button className="button-danger" disabled={busy || confirm !== topicId || !backups}>不可逆清除整个主题</button>
      </form>}
      <button disabled={busy} onClick={cancelPreview}>取消隐私清除</button>
    </div>}
    {attempt && <div className="recovery-details" aria-label="隐私清除回执">
      <h3>{attempt.receipt ? '主题已清除并永久封存' : '清除结果待核对'}</h3>
      <p className="mono break-word">原主题 ID：{attempt.topicId}</p><p className="mono break-word">原恢复键：{attempt.key}</p>
      {attempt.message && <Notice>{attempt.message}</Notice>}
      {attempt.receipt && <><p>清除时间：{attempt.receipt.purged_at}</p><Notice>仍须清理外部备份。费用审计、跨主题个人偏好与最小删除凭据保留；创建新主题须使用新 ID。</Notice></>}
      <button disabled={busy} onClick={() => void lookup(attempt)}>仅查询原清除状态</button>
      {attempt.receipt && <div>
        <label htmlFor={`${prefix}-owner`}>预期 owner ID（本机服务端配置）</label><input id={`${prefix}-owner`} disabled={busy} autoComplete="off" value={owner} onChange={event => setOwner(event.target.value)} />
        <label htmlFor={`${prefix}-instance`}>预期实例 ID（如已知）</label><input id={`${prefix}-instance`} disabled={busy} autoComplete="off" value={instance} onChange={event => setInstance(event.target.value)} />
        <button disabled={busy || !identifier.test(owner) || !!instance && !privacyUuid.test(instance)} onClick={() => void download()}>下载服务端 privacy-manifest JSON</button>
        <p className="field-help">下载前核对原主题、恢复键、owner、清除时间及已知实例，并在本机复算 SHA-256。清单供恢复旧备份后显式重放，不包含正文或密钥。</p>
      </div>}
    </div>}
    <details className="recovery-details"><summary>手动输入原主题和原恢复键</summary>
      <p className="field-help">恢复身份只留在当前连接的页面内存。刷新或退出前请记下原主题 ID 和恢复键；重新连接后可在此手动输入，包括已从目录隐藏的主题。查询只读，不会发起清除。</p>
      <form onSubmit={restore}>
        <label htmlFor={`${prefix}-topic`}>恢复的原主题 ID</label><input id={`${prefix}-topic`} disabled={busy} value={restoreTopic} onChange={event => setRestoreTopic(event.target.value)} />
        <label htmlFor={`${prefix}-key`}>恢复的原恢复键</label><input id={`${prefix}-key`} disabled={busy} value={restoreKey} onChange={event => setRestoreKey(event.target.value)} />
        <button disabled={busy || !identifier.test(restoreTopic) || !privacyUuid.test(restoreKey)}>按原身份只读恢复回执</button>
      </form>
    </details>
    {busy && <Notice>正在核对本机服务…</Notice>}{error && <Notice error>{error}</Notice>}
  </section>;
}
