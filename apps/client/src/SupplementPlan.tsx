import { useEffect, useRef, useState } from 'react';
import { Api, ApiError, aborted, errorMessage } from './api';
import { isChatResponse, type ChatResponse } from './chat-contracts';
import { topicPath } from './contracts';
import { trimSupplementQuestion, validSupplementQuestion } from './source-contracts';
import { Notice, useRequests } from './ui';

type Step = { kind: 'effective_date' | 'applicability' | 'missing_evidence'; question: string };
type Plan = { response: ChatResponse; steps: Step[] };
const object = (value: unknown): value is Record<string, unknown> => !!value && typeof value === 'object' && !Array.isArray(value);
const exact = (value: Record<string, unknown>, keys: string[]) => Object.keys(value).length === keys.length && keys.every(key => Object.hasOwn(value, key));

// Compare all displayed evidence fields, independently of JSON property ordering.
function identity(response: ChatResponse) {
  const result = response.result!;
  const snapshot = result.snapshot!;
  return JSON.stringify([response.topic_id, response.conversation_id, response.response_id, response.question,
    result.status, result.answer, result.unanswered_questions ?? [],
    result.evidence_assessment?.outcome ?? null, result.evidence_assessment?.provided_count ?? null,
    result.context_limited,
    snapshot.generation_id, snapshot.index_revision, snapshot.data_revision, result.context_revision,
    result.citations.map(c => [c.chunk_id, c.quote, c.source_id, c.version_sha256, c.start, c.end])]);
}
export function decodeSupplementPlan(value: unknown, expected: ChatResponse): Plan {
  if (!object(value) || !exact(value, ['response', 'steps']) || !isChatResponse(expected) || !isChatResponse(value.response)
      || expected.state !== 'succeeded' || !expected.result
      || value.response.state !== 'succeeded' || !value.response.result
      || !Array.isArray(value.steps)
      || value.steps.length < 1 || value.steps.length > 5) throw new ApiError(502, 'invalid_response');
  const status = expected.result.status;
  const returned = value.response.result;
  const validAssessment = status === 'conflicting_evidence'
    ? expected.result.evidence_assessment?.outcome === 'possible_conflict'
    : status === 'partially_answered' && expected.result.evidence_assessment?.outcome === 'citations_validated';
  if (!validAssessment || returned.status !== status || !expected.result.snapshot || !returned.snapshot
      || expected.result.context_revision < 0 || returned.context_revision < 0
      || identity(value.response) !== identity(expected)) throw new ApiError(502, 'invalid_response');
  const unanswered = expected.result.unanswered_questions ?? [];
  const validSteps = status === 'conflicting_evidence'
    ? value.steps.length === 2 && object(value.steps[0]) && object(value.steps[1])
      && value.steps[0].kind === 'effective_date' && value.steps[1].kind === 'applicability'
    : status === 'partially_answered' && value.steps.length === unanswered.length && value.steps.every((step, index) =>
      object(step) && step.kind === 'missing_evidence' && step.question === unanswered[index]);
  if (!validSteps || !value.steps.every(step => object(step) && exact(step, ['kind', 'question'])
      && typeof step.question === 'string' && step.question === trimSupplementQuestion(step.question) && validSupplementQuestion(step.question))) throw new ApiError(502, 'invalid_response');
  return value as Plan;
}
function invalidatesAnswer(cause: unknown): boolean {
  if (!(cause instanceof ApiError)) return false;
  return [401, 403, 404, 410].includes(cause.status)
    || (cause.status === 409 && cause.code !== 'plan_changed')
    || cause.code === 'invalid_response';
}

type Props = {
  api: Api;
  response: ChatResponse;
  onSelect: (question: string, gap: 'conflicting_evidence' | 'missing_evidence') => void;
  onInvalidated?: (cause: ApiError) => void;
  onReadingChange?: (reading: boolean) => void;
};

export function SupplementPlan({ api, response, onSelect, onInvalidated, onReadingChange }: Props) {
  const requests = useRequests(api);
  const [plan, setPlan] = useState<Plan | null>(null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');
  const active = useRef(false);
  const sequence = useRef(0);
  useEffect(() => {
    function stopReading() {
      requests.cancel();
      sequence.current++;
      if (active.current) onReadingChange?.(false);
      active.current = false;
    }
    const hide = () => {
      if (!document.hidden) return;
      stopReading();
      setBusy(false);
      setPlan(null);
      setMessage('页面已暂停，请重新读取核对建议。');
    };
    document.addEventListener('visibilitychange', hide);
    return () => {
      document.removeEventListener('visibilitychange', hide);
      stopReading();
    };
  }, [requests, onReadingChange]);
  async function read(selected?: Step) {
    if (active.current) return;
    active.current = true;
    const requestId = ++sequence.current;
    onReadingChange?.(true);
    setBusy(true);
    setMessage('');
    const previous = plan;
    setPlan(null);
    try {
      const value = decodeSupplementPlan(await requests.get<unknown>(`${topicPath(response.topic_id)}/responses/${encodeURIComponent(response.response_id)}/supplement-plan`), response);
      if (sequence.current !== requestId) return;
      if (selected) {
        if (!previous || value.steps.length !== previous.steps.length
            || value.steps.some((step, i) => step.kind !== previous.steps[i].kind || step.question !== previous.steps[i].question)) {
          throw new ApiError(409, 'plan_changed');
        }
        onSelect(selected.question, selected.kind === 'missing_evidence' ? 'missing_evidence' : 'conflicting_evidence');
      } else {
        setPlan(value);
      }
    } catch (cause) {
      if (sequence.current !== requestId || aborted(cause)) return;
      if (cause instanceof ApiError && invalidatesAnswer(cause)) onInvalidated?.(cause);
      setMessage(`核对建议不可用或已变化，请重新读取。${errorMessage(cause)}`);
    } finally {
      if (sequence.current === requestId) {
        active.current = false;
        onReadingChange?.(false);
        setBusy(false);
      }
    }
  }
  const partial = response.result?.status === 'partially_answered';
  return <section aria-label={partial ? '未答问题补采建议' : '分歧核对建议'}><h4>{partial ? '逐项补齐未答问题' : '定向核对分歧'}</h4>
    <p className="field-help">读取只读建议后，可选择一项进入手动补采草稿；网址、授权和提交均由你决定。</p>
    <button type="button" disabled={busy} onClick={() => void read()}>{partial ? '读取未答问题' : '读取核对建议'}</button>
    {message && <Notice error>{message}</Notice>}
    {plan && <ul>{plan.steps.map((step, index) => { const label = step.kind === 'effective_date' ? '生效日期' : step.kind === 'applicability' ? '适用范围' : `未答问题 ${index + 1}`; const action = step.kind === 'effective_date' ? '选择生效日期' : step.kind === 'applicability' ? '选择适用范围' : '选择此问题'; return <li key={`${step.kind}:${index}`}><strong>{label}</strong><p>{step.question}</p><button type="button" disabled={busy} onClick={() => void read(step)}>{action}</button></li>; })}</ul>}
  </section>;
}
