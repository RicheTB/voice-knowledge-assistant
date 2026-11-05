import { ApiError } from './api';
import type { PersistedEvent } from './chat-contracts';
export type StreamPosition = { responseId: string; streamSeq: number; batchSeq: number; text: string; terminal: boolean };
const invalid = () => new ApiError(409, 'stream_gap');
export function position(responseId: string, cursor: string, batchSeq: number, text: string): StreamPosition {
  const prefix = `${responseId}:1:`;
  const sequence = cursor.slice(prefix.length);
  if (!cursor.startsWith(prefix) || !/^(0|[1-9]\d{0,2})$/.test(sequence) || Number(sequence) > 512 || !Number.isSafeInteger(batchSeq) || batchSeq < 0 || batchSeq > Number(sequence) || typeof text !== 'string') throw invalid();
  return { responseId, streamSeq: Number(sequence), batchSeq, text, terminal: false };
}
export function appendEvent(previous: StreamPosition, id: string, event: PersistedEvent): StreamPosition {
  if (!event || event.stream_id !== previous.responseId || event.generation !== 1 || !Number.isSafeInteger(event.stream_seq) || event.stream_seq < 1 || event.stream_seq > 512 || id !== `${previous.responseId}:1:${event.stream_seq}`) throw invalid();
  if (event.stream_seq <= previous.streamSeq) return previous;
  if (previous.terminal || event.stream_seq !== previous.streamSeq + 1) throw invalid();
  if (event.kind === 'text') {
    if (event.batch_seq !== previous.batchSeq + 1 || typeof event.text !== 'string' || new TextEncoder().encode(event.text).length > 1024) throw invalid();
    return { ...previous, streamSeq: event.stream_seq, batchSeq: event.batch_seq, text: previous.text + event.text };
  }
  if (!['started', 'terminal'].includes(event.kind) || event.batch_seq !== null || event.text !== null) throw invalid();
  return { ...previous, streamSeq: event.stream_seq, terminal: event.kind === 'terminal' };
}
/** Streaming UTF-8 decoder, CR/LF, multiline data and comments per SSE. Never treats transport chunks as tokens. */
export async function readEvents(body: ReadableStream<Uint8Array>, signal: AbortSignal, receive: (id: string, event: PersistedEvent) => boolean | void) {
  const reader = body.getReader();
  const decoder = new TextDecoder('utf-8', { fatal: true });
  let buffer = '', id = '', data: string[] = [], stopped = false, eventSize = 0;
  const abort = () => { void reader.cancel().catch(() => {}); };
  signal.addEventListener('abort', abort, { once: true });
  function line(value: string) {
    if (value === '') {
      if (data.length) stopped = receive(id, JSON.parse(data.join('\n')) as PersistedEvent) === true;
      data = []; id = ''; eventSize = 0; return;
    }
    if (value.startsWith(':')) return;
    const split = value.indexOf(':');
    const key = split < 0 ? value : value.slice(0, split);
    const field = split < 0 ? '' : value.slice(split + 1).replace(/^ /, '');
    if (key === 'id') id = field;
    if (key === 'data') { eventSize += field.length; if (eventSize > 2_000_000) throw invalid(); data.push(field); }
  }
  try {
    while (!signal.aborted && !stopped) {
      const chunk = await reader.read();
      if (signal.aborted) break;
      buffer += decoder.decode(chunk.value, { stream: !chunk.done });
      if (buffer.length > 2_000_000) throw invalid();
      let match: RegExpExecArray | null;
      while (!stopped && (match = /\r\n|\r(?!$)|\n/.exec(buffer))) {
        line(buffer.slice(0, match.index)); buffer = buffer.slice(match.index + match[0].length);
      }
      if (chunk.done) { if (buffer === '\r') line(''); break; }
    }
  } finally { signal.removeEventListener('abort', abort); await reader.cancel().catch(() => {}); reader.releaseLock(); }
}
