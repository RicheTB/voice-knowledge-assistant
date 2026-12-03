import { useEffect, useState } from 'react';
import type { FormEvent } from 'react';
import { Api, aborted, errorMessage } from './api';
import { topicPath } from './contracts';
import { microToUsd } from './chat-contracts';
import type { Operation } from './chat-contracts';
import { Notice, useRequests } from './ui';

export function ModelOperations({ api, topicId, onChanged }: { api: Api; topicId: string; onChanged: () => void }) {
  const requests = useRequests(api);
  const [operations, setOperations] = useState<Operation[]>([]);
  const [after, setAfter] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [selected, setSelected] = useState<Operation | null>(null);
  async function load(cursor?: string) {
    requests.cancel(); setBusy(true); setError(''); setSelected(null);
    if (!cursor) { setOperations([]); setAfter(null); }
    try {
      const result = await requests.get<{ operations: Operation[]; next_after: string | null }>(`${topicPath(topicId)}/model-operations${cursor ? `?after=${encodeURIComponent(cursor)}` : ''}`);
      setOperations(previous => cursor ? [...previous.filter(item => !result.operations.some(next => next.operation_id === item.operation_id)), ...result.operations] : result.operations); setAfter(result.next_after);
    } catch (cause) { if (!aborted(cause)) setError(errorMessage(cause)); }
    finally { setBusy(false); }
  }
  useEffect(() => { void load(); }, []);
  return <div className="operations"><div className="section-heading"><h3>模型操作与未知占额</h3><button disabled={busy} onClick={() => void load()}>刷新操作列表</button></div>
    {error && <Notice error>{error}</Notice>}{busy && <Notice>正在读取账本…</Notice>}
    {!busy && !error && operations.length === 0 && <p className="field-help">当前主题暂无模型操作。</p>}
    <ul className="evidence-list">{operations.map(operation => <li className="evidence-card" key={operation.operation_id}>
      <strong>{operation.state}</strong><p className="field-help">操作 <code>{operation.operation_id}</code><br />响应 <code>{operation.response_id}</code><br />归属 UTC 月份 {operation.month} · 授权版本 {operation.grant_version}</p>
      <p>预留 {microToUsd(operation.reserved_microusd)} · 费用上界估算 {operation.actual_microusd === null ? '待核对' : microToUsd(operation.actual_microusd)}</p>
      <p className="field-help">运行时回报的 usage：输入 {operation.input_tokens ?? '未知'} / 输出 {operation.output_tokens ?? '未知'}；预留边界 {operation.input_tokens_bound} / {operation.output_tokens_bound}。模拟试用中的数值为模拟值。</p>
      {operation.overrun && <Notice error>本次运行回报的 usage 超过预留边界，账户已冻结，请人工核对。</Notice>}
      {operation.state === 'unknown' && <><Notice error>派发结果未知，仍保留原月预留。请先核对本次运行记录；若本次确实调用了供应商，再核对供应商记录。不得换 key 重发。</Notice><button onClick={() => setSelected(operation)}>人工核对 {operation.operation_id}</button></>}
      <details><summary>冻结价格与时间</summary><p className="field-help">{operation.spec.model_id} · {operation.spec.price_version}<br />每百万输入 {microToUsd(operation.spec.input_price_microusd_per_million)} / 输出 {microToUsd(operation.spec.output_price_microusd_per_million)}<br />创建 {operation.created_at}<br />更新 {operation.updated_at}<br />期限 {operation.deadline_at}</p></details>
    </li>)}</ul>
    {after && <button disabled={busy} onClick={() => void load(after)}>加载更多操作</button>}
    {selected && <Reconcile key={selected.operation_id} api={api} operation={selected} onClose={() => setSelected(null)} onChanged={() => { onChanged(); void load(); }} />}
  </div>;
}
function Reconcile({ api, operation, onClose, onChanged }: { api: Api; operation: Operation; onClose: () => void; onChanged: () => void }) {
  const requests = useRequests(api);
  const [receipt] = useState(() => crypto.randomUUID());
  const [action, setAction] = useState('settle_usage');
  const [input, setInput] = useState(''); const [output, setOutput] = useState('');
  const [actor, setActor] = useState(''); const [reason, setReason] = useState('');
  const [confirmed, setConfirmed] = useState(false); const [locked, setLocked] = useState(false); const [error, setError] = useState('');
  const count = (value: string) => /^\d+$/.test(value) && Number.isSafeInteger(Number(value));
  const valid = actor.trim() && reason.trim() && confirmed && (action === 'release_proven_unbilled' || (count(input) && count(output)));
  async function submit(event: FormEvent) {
    event.preventDefault(); if (!valid || locked) return; setLocked(true); setError('');
    try {
      await requests.get(`/v1/model-operations/${encodeURIComponent(operation.operation_id)}/reconcile`, { receipt_key: receipt, action, input_tokens: action === 'settle_usage' ? Number(input) : null, output_tokens: action === 'settle_usage' ? Number(output) : null, actor: actor.trim(), reason: reason.trim() });
      onChanged();
    } catch (cause) { if (!aborted(cause)) setError(`${errorMessage(cause)} 请刷新操作列表核对本次回执，勿重复提交。`); }
  }
  return <form onSubmit={submit} className="notice"><h3>明确人工核对</h3><p className="field-help">本机受信操作，不触发模型。仅在查到真实 usage 或有明确未收费证据后提交。回执键 {receipt}</p>
    {error && <Notice error>{error}</Notice>}
    <fieldset disabled={locked}><legend>核对 {operation.operation_id}</legend><label htmlFor="reconcile-action">核对动作</label><select id="reconcile-action" value={action} onChange={event => setAction(event.target.value)}><option value="settle_usage">按已核实 usage 结算</option><option value="release_proven_unbilled">有证据证明未收费，释放预留</option></select>
      {action === 'settle_usage' && <><label htmlFor="usage-input">已核实输入 token 数</label><input id="usage-input" inputMode="numeric" value={input} onChange={event => setInput(event.target.value)} /><label htmlFor="usage-output">已核实输出 token 数</label><input id="usage-output" inputMode="numeric" value={output} onChange={event => setOutput(event.target.value)} /></>}
      <label htmlFor="reconcile-actor">核对人</label><input id="reconcile-actor" maxLength={128} value={actor} onChange={event => setActor(event.target.value)} />
      <label htmlFor="reconcile-reason">依据与原因（释放须明确未收费证据）</label><textarea id="reconcile-reason" maxLength={1024} value={reason} onChange={event => setReason(event.target.value)} />
      <label className="check-label"><input type="checkbox" checked={confirmed} onChange={event => setConfirmed(event.target.checked)} />我已人工核实上述记录，确认此核对动作</label>
    </fieldset><button disabled={locked || !valid}>提交人工核对</button><button type="button" onClick={onClose}>关闭核对</button>
  </form>;
}
