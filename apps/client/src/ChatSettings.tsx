import { useEffect, useRef, useState } from 'react';
import type { FormEvent } from 'react';
import { Api, ApiError, aborted, errorMessage } from './api';
import { topicPath } from './contracts';
import { dataLabels, microToUsd, usdToMicro } from './chat-contracts';
import type { DataKind, ModelConfig, PolicySummary } from './chat-contracts';
import { Notice, useRequests } from './ui';
import { ModelOperations } from './ModelOperations';

export function applyIfCurrent(revision: { current: number }, operation: number, apply: () => void) {
  if (operation !== revision.current) return false;
  apply();
  return true;
}

function grantState(grant: NonNullable<PolicySummary['grant']>) {
  if (!grant.active) return '已撤销';
  const expires = Date.parse(grant.spec.expires_at);
  if (!Number.isFinite(expires)) return '期限不可用，须刷新核对';
  return expires <= Date.now() ? '已到期' : '未撤销（有效性以服务端当前核验为准）';
}

export function ChatSettings({ api, topicId, onChanged }: { api: Api; topicId: string; onChanged: () => void }) {
  const requests = useRequests(api);
  const readRequests = useRequests(api);
  const [config, setConfig] = useState<ModelConfig | null>(null);
  const [summary, setSummary] = useState<PolicySummary | null>(null);
  const [error, setError] = useState('');
  const [readPausedMessage, setReadPausedMessage] = useState('');
  const [busy, setBusy] = useState(false);
  const [locked, setLocked] = useState(false);
  const [revision, setRevision] = useState(0);
  const operationRevision = useRef(0);
  const readRevision = useRef(0);
  const readBusyRef = useRef(false);
  const writeBusyRef = useRef(false);
  const writeVerificationRequiredRef = useRef(false);
  const refreshAfterWrite = useRef(false);
  const path = `${topicPath(topicId)}/model-policy`;
  async function load(manual = false) {
    if (document.hidden) {
      setReadPausedMessage('页面处于后台，配置与授权读取尚未启动；返回后请显式刷新。');
      return;
    }
    if (writeVerificationRequiredRef.current && !manual) return;
    if (writeBusyRef.current) { refreshAfterWrite.current = true; return; }
    const currentOperation = ++operationRevision.current;
    const currentRead = ++readRevision.current;
    readRequests.cancel(); readBusyRef.current = true; setReadPausedMessage(''); setError(''); setConfig(null); setSummary(null); setBusy(true);
    try {
      const [model, policy] = await Promise.allSettled([readRequests.get<ModelConfig>('/v1/chat/config'), readRequests.get<PolicySummary>(path)]);
      if (currentOperation !== operationRevision.current || currentRead !== readRevision.current) return;
      if (model.status === 'rejected') {
        if (model.reason instanceof ApiError && model.reason.status === 404) throw new ApiError(404, 'chat_disabled');
        throw model.reason;
      }
      if (policy.status === 'rejected') throw policy.reason;
      applyIfCurrent(operationRevision, currentOperation, () => {
        setConfig(model.value); setSummary(policy.value); setLocked(false); writeVerificationRequiredRef.current = false; setRevision(value => value + 1);
      });
    } catch (cause) { if (!aborted(cause) && currentRead === readRevision.current) applyIfCurrent(operationRevision, currentOperation, () => setError(errorMessage(cause))); }
    finally { if (currentRead === readRevision.current) applyIfCurrent(operationRevision, currentOperation, () => { readBusyRef.current = false; setBusy(writeBusyRef.current); }); }
  }
  useEffect(() => {
    void load();
    const visibility = () => {
      if (!document.hidden) return;
      const cancelledRead = readBusyRef.current;
      const deferredRefresh = refreshAfterWrite.current;
      if (!cancelledRead && !deferredRefresh) return;
      refreshAfterWrite.current = false;
      if (cancelledRead) {
        readRevision.current++; readRequests.cancel(); readBusyRef.current = false; setBusy(writeBusyRef.current);
      }
      setReadPausedMessage('配置与授权读取已暂停；返回后请显式刷新。');
    };
    document.addEventListener('visibilitychange', visibility);
    return () => { readRequests.cancel(); document.removeEventListener('visibilitychange', visibility); };
  }, []);
  function finishWrite(currentOperation: number) {
    applyIfCurrent(operationRevision, currentOperation, () => {
      writeBusyRef.current = false;
      setBusy(readBusyRef.current);
      if (!refreshAfterWrite.current) return;
      refreshAfterWrite.current = false;
      if (!document.hidden) void load();
      else setReadPausedMessage('页面处于后台，操作后配置与授权尚未刷新；返回后请显式刷新。');
    });
  }
  function beginWrite() {
    readRevision.current++; readRequests.cancel(); readBusyRef.current = false;
    const currentOperation = ++operationRevision.current;
    writeBusyRef.current = true; setBusy(true);
    return currentOperation;
  }
  async function revoke() {
    if (!summary?.grant) return;
    const currentOperation = beginWrite();
    setError(''); onChanged();
    try {
      const nextSummary = await requests.get<PolicySummary>(`${path}/revoke`, { expected_grant_version: summary.grant.version });
      applyIfCurrent(operationRevision, currentOperation, () => { setSummary(nextSummary); setRevision(value => value + 1); });
    } catch (cause) { if (!aborted(cause)) { refreshAfterWrite.current = false; writeVerificationRequiredRef.current = true; applyIfCurrent(operationRevision, currentOperation, () => { setLocked(true); setError(`${errorMessage(cause)} 请刷新授权核对，勿重复撤权。`); }); } }
    finally { finishWrite(currentOperation); }
  }
  return <section className="panel"><div className="section-heading"><div><p className="eyebrow">MODEL / CONSENT / USAGE</p><h2>模型、授权与费用</h2></div><button disabled={busy} onClick={() => void load(true)}>刷新配置与用量</button></div>
    <p className="field-help">网页不接收或保存模型密钥。使用本机 launcher 时，请在数据根目录的 <code>text-model.json</code> 配置已审核的模型与凭据，再重新启动服务；手工启动服务才使用服务端 <code>.env</code> 并显式启用聊天。没有模型 key 仍可使用本机资料检索；聊天服务已启用但模型未配置时，仍可查看历史和记忆。配置密钥后还需在下方逐项明确授权。</p>
    <p className="field-help">聊天路由默认不注册，配置接口 404 表示聊天未启用；启用后模型未配置仍可访问本地历史与记忆。授权自然到期也会使旧成功回答与事件失效，须重新核对。</p>
    {error && <Notice error>{error}</Notice>}{readPausedMessage && <Notice>{readPausedMessage}</Notice>}{busy && <Notice>正在核对配置与授权…</Notice>}
    {config && <Notice>{!config.enabled ? '聊天服务尚未启用。' : !config.configured ? '模型尚未配置，暂不能调用供应商。' : `当前模型：${config.provider} / ${config.model_id}`}</Notice>}
    {summary && <>
      <dl className="settings-summary"><dt>UTC 月份</dt><dd>{summary.month}</dd><dt>月度上限（跨主题共享）</dt><dd>{microToUsd(summary.monthly_limit_microusd)}</dd><dt>月度费用上界估算</dt><dd>{microToUsd(summary.spent)}</dd><dt>月度预留（含 unknown）</dt><dd>{microToUsd(summary.reserved)}</dd><dt>本主题费用上界估算 / 预留</dt><dd>{microToUsd(summary.topic_spent)} / {microToUsd(summary.topic_reserved)}</dd><dt>账户</dt><dd>{summary.frozen ? '已冻结：先核对超额或未知费用' : '未冻结'}</dd></dl>
      <p className="field-help">金额按冻结峰值 / cache-miss 单价和运行时回报的 usage 计算费用上界估算，不是供应商实际账单；模拟试用中的 usage 与费用为模拟值。unknown 不释放预留，跨月仍保留原月占额。取消、撤权都不保证免收费。</p>
      {summary.grant ? <div className="notice"><p>当前授权版本 {summary.grant.version} · {grantState(summary.grant)} · 到期 {summary.grant.spec.expires_at}</p><p>授权模型 {summary.grant.spec.model_id} · {summary.grant.spec.endpoint}</p><p>外发：{summary.grant.spec.allowed_data.map(kind => dataLabels[kind]).join('、')}</p><p>主题上限 {microToUsd(summary.grant.spec.topic_limit_microusd)} · 单次上限 {microToUsd(summary.grant.spec.call_limit_microusd)}</p><button className="button-danger" disabled={busy || locked || !summary.grant.active} onClick={() => void revoke()}>撤销当前授权</button></div> : <Notice>尚未授权。默认没有正预算，也不会自动发送资料或个人记忆。</Notice>}
      {config && <PolicyForm key={revision} config={config} summary={summary} disabled={busy || locked} save={async spec => {
        const currentOperation = beginWrite();
        setError(''); onChanged();
        try {
          const nextSummary = await requests.get<PolicySummary>(path, { spec, expected_owner_version: summary.owner_version, expected_grant_version: summary.grant?.version ?? 0 });
          applyIfCurrent(operationRevision, currentOperation, () => { setSummary(nextSummary); setRevision(value => value + 1); });
        } catch (cause) { if (!aborted(cause)) { refreshAfterWrite.current = false; writeVerificationRequiredRef.current = true; applyIfCurrent(operationRevision, currentOperation, () => { setLocked(true); setError(`${errorMessage(cause)} 请刷新授权核对结果，勿重复提交。`); }); } }
        finally { finishWrite(currentOperation); }
      }} />}
    </>}
    <ModelOperations api={api} topicId={topicId} onChanged={() => { onChanged(); void load(); }} />
  </section>;
}
function PolicyForm({ config, summary, disabled, save }: { config: ModelConfig; summary: PolicySummary; disabled: boolean; save: (spec: unknown) => Promise<void> }) {
  const [monthly, setMonthly] = useState('');
  const [topic, setTopic] = useState('');
  const [call, setCall] = useState('');
  const [expires, setExpires] = useState('');
  const [shortcutExpiry, setShortcutExpiry] = useState<number | null>(null);
  const [allowed, setAllowed] = useState<DataKind[]>([]);
  const [consent, setConsent] = useState(false);
  const profile = config.profile;
  const amounts = [monthly, topic, call].map(usdToMicro);
  const expiry = shortcutExpiry ?? new Date(expires).getTime();
  const validExpiry = Number.isFinite(expiry) && expiry > Date.now() && expiry <= Date.now() + 31 * 86400_000;
  const valid = !!profile && !!config.model_id && config.enabled && config.configured && amounts.every(amount => amount !== null) && validExpiry && allowed.length > 0 && consent && !summary.frozen;
  function chooseExpiry(hours: number) {
    const date = new Date(Math.floor((Date.now() + hours * 3600_000) / 60_000) * 60_000);
    setShortcutExpiry(date.getTime());
    const two = (value: number) => String(value).padStart(2, '0');
    setExpires(`${date.getFullYear()}-${two(date.getMonth() + 1)}-${two(date.getDate())}T${two(date.getHours())}:${two(date.getMinutes())}`);
  }
  function submit(event: FormEvent) {
    event.preventDefault(); if (!valid || !profile || !config.model_id || disabled) return;
    void save({ ...profile, provider: 'deepseek', model_id: config.model_id, output_token_limit: config.max_output_tokens,
      monthly_limit_microusd: amounts[0], topic_limit_microusd: amounts[1], call_limit_microusd: amounts[2],
      allowed_data: allowed, expires_at: new Date(expiry).toISOString() });
  }
  return <form onSubmit={submit} className="policy-form"><h3>明确设置一次授权</h3>
    {profile && <p className="field-help">端点 {profile.endpoint} · 价格版本 {profile.price_version}<br />每百万输入 {microToUsd(profile.input_price_microusd_per_million)} / 输出 {microToUsd(profile.output_price_microusd_per_million)}；保守输入边界 {profile.input_token_limit}，输出边界 {config.max_output_tokens}。预算过低会被拒绝，不自动调高。</p>}
    <fieldset disabled={disabled || !profile || !config.configured || !config.enabled}><legend>授权预算上限（USD，最多六位小数；必填且大于零）</legend>
      <label htmlFor="budget-monthly">跨主题月度预算 USD</label><input id="budget-monthly" inputMode="decimal" value={monthly} onChange={event => setMonthly(event.target.value)} placeholder="未授权" />
      <label htmlFor="budget-topic">本主题预算 USD</label><input id="budget-topic" inputMode="decimal" value={topic} onChange={event => setTopic(event.target.value)} placeholder="未授权" />
      <label htmlFor="budget-call">单次预算 USD</label><input id="budget-call" inputMode="decimal" value={call} onChange={event => setCall(event.target.value)} placeholder="未授权" />
      {[monthly, topic, call].some(value => value !== '' && usdToMicro(value) === null) && <Notice error>预算须为大于零的普通十进制，最多六位小数且不超过 1000000 USD；不做舍入。</Notice>}
      <label htmlFor="grant-expiry">授权到期时间（本地时间，31 天内）</label><input id="grant-expiry" type="datetime-local" value={expires} onChange={event => { setShortcutExpiry(null); setExpires(event.target.value); }} />
      <div className="inline-controls" aria-label="快捷选择授权期限">{[[1, '1 小时'], [24, '24 小时'], [168, '7 天']].map(([hours, label]) => <button type="button" className="button-quiet" key={hours} onClick={() => chooseExpiry(Number(hours))}>{label}</button>)}</div>
      <p className="field-help">快捷选项只填写到期时间；仍须确认数据类别、预算并点击保存。</p>
      {shortcutExpiry !== null && <p className="field-help">实际到期：{new Date(shortcutExpiry).toLocaleString('zh-CN', { timeZoneName: 'short' })}</p>}
      {expires && !validExpiry && <Notice error>请选择未来 31 天内的有效时间。</Notice>}
      <fieldset><legend>允许外发的数据类别（逐项明确选择）</legend>{(Object.keys(dataLabels) as DataKind[]).map(kind => <label className="check-label" key={kind}><input type="checkbox" checked={allowed.includes(kind)} onChange={event => setAllowed(previous => event.target.checked ? [...previous, kind] : previous.filter(value => value !== kind))} />{dataLabels[kind]}</label>)}</fieldset>
      <label className="check-label"><input type="checkbox" checked={consent} onChange={event => setConsent(event.target.checked)} />我同意向上述端点发送勾选数据，并按上述期限与三层预算调用指定模型</label>
    </fieldset><button className="button-primary" disabled={disabled || !valid}>保存明确授权</button>
  </form>;
}
