import type { ChatResponse } from './chat-contracts';
export function ChatResult({ response }: { response: ChatResponse }) {
  const result = response.result;
  if (!result) return null;
  return <section aria-label="已核验回答"><h3>{result.status === 'insufficient_evidence' ? '证据不足' : '已保存的回答'}</h3>
    <p className="evidence-text">{result.answer}</p>
    {result.context_limited && <p className="notice" role="status">上下文已受限：仅采用服务端选定的有限历史与资料，请核对答案覆盖范围。</p>}
    <p className="field-help">模型 {result.model_id ?? '未调用模型'} · 上下文版本 {result.context_revision}。引用只在本次核验时点有效；资料或记忆变化后请重新核验。</p>
    <p className="field-help">真实 usage：输入 {result.usage?.input_tokens ?? '未知'} / 输出 {result.usage?.output_tokens ?? '未知'} token。费用上界估算与占额见“模型与授权”，未知 usage 不作为零。</p>
    <ul className="evidence-list">{result.citations.map((citation, index) => <li className="evidence-card" key={`${citation.chunk_id}:${index}`}><strong className="break-word">引用 {index + 1} · {citation.source_id}</strong><blockquote className="evidence-text">{citation.quote}</blockquote><dl className="evidence-identifiers"><dt>块</dt><dd>{citation.chunk_id}</dd><dt>版本</dt><dd>{citation.version_sha256}</dd><dt>原文位置</dt><dd>{citation.start}–{citation.end}</dd></dl></li>)}</ul>
    {result.snapshot && <details><summary>本次证据快照</summary><p className="field-help break-word">代 {result.snapshot.generation_id} · 索引 {result.snapshot.index_revision} · 资料 {result.snapshot.data_revision}</p></details>}
  </section>;
}
