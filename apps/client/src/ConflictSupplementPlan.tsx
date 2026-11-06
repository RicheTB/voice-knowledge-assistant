import { useEffect, useRef, useState } from 'react';
import { Api, ApiError, aborted, errorMessage } from './api';
import { isChatResponse, type ChatResponse } from './chat-contracts';
import { topicPath } from './contracts';
import { trimSupplementQuestion, validSupplementQuestion } from './source-contracts';
import { Notice, useRequests } from './ui';

type Step = { kind: 'effective_date' | 'applicability'; question: string };
type Plan = { response: ChatResponse; steps: [Step, Step] };
const object = (value: unknown): value is Record<string, unknown> => !!value && typeof value === 'object' && !Array.isArray(value);
const exact = (value: Record<string, unknown>, keys: string[]) => Object.keys(value).length === keys.length && keys.every(key => Object.hasOwn(value, key));

// Compare all displayed evidence fields, independently of JSON property ordering.
function identity(response: ChatResponse) {
  const result = response.result!;
  const snapshot = result.snapshot!;
  return JSON.stringify([response.topic_id, response.conversation_id, response.response_id, response.question,
    snapshot.generation_id, snapshot.index_revision, snapshot.data_revision, result.context_revision,
    result.citations.map(c => [c.chunk_id, c.quote, c.source_id, c.version_sha256, c.start, c.end])]);
}
export function decodeConflictPlan(value: unknown, expected: ChatResponse): Plan {
  if (!object(value) || !exact(value, ['response', 'steps']) || !isChatResponse(expected) || !isChatResponse(value.response)
      || expected.state !== 'succeeded' || expected.result?.evidence_assessment?.outcome !== 'possible_conflict'
      || value.response.state !== 'succeeded' || value.response.result?.evidence_assessment?.outcome !== 'possible_conflict'
      || expected.result.context_revision < 0 || value.response.result.context_revision < 0
      || identity(value.response) !== identity(expected) || !Array.isArray(value.steps) || value.steps.length !== 2) throw new ApiError(502, 'invalid_response');
  const kinds = ['effective_date', 'applicability'];
  if (!value.steps.every((step, index) => object(step) && exact(step, ['kind', 'question']) && step.kind === kinds[index]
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
  onSelect: (question: string) => void;
  onInvalidated?: (cause: ApiError) => void;
  onReadingChange?: (reading: boolean) => void;
};

export function ConflictSupplementPlan({ api, response, onSelect, onInvalidated, onReadingChange }: Props) {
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
      const value = decodeConflictPlan(await requests.get<unknown>(`${topicPath(response.topic_id)}/responses/${encodeURIComponent(response.response_id)}/supplement-plan`), response);
      if (sequence.current !== requestId) return;
      if (selected) {
        if (!previous || value.steps.some((step, i) => step.question !== previous.steps[i].question)) {
          throw new ApiError(409, 'plan_changed');
        }
        onSelect(selected.question);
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
  return <section aria-label="分歧核对建议"><h4>定向核对分歧</h4>
    <p className="field-help">读取建议后可选择一个问题进入手动补采草稿；网址、授权和提交均由你决定。</p>
    <button type="button" disabled={busy} onClick={() => void read()}>读取核对建议</button>
    {message && <Notice error>{message}</Notice>}
    {plan && <ul>{plan.steps.map(step => <li key={step.kind}><strong>{step.kind === 'effective_date' ? '生效日期' : '适用范围'}</strong><p>{step.question}</p><button type="button" disabled={busy} onClick={() => void read(step)}>选择{step.kind === 'effective_date' ? '生效日期' : '适用范围'}</button></li>)}</ul>}
  </section>;
}
