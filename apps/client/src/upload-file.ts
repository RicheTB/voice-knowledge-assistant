/** Read a bounded local file before a caller records or sends a mutation. */
export const UPLOAD_READ_TIMEOUT_MS = 15_000;
const MAX_BYTES = 20 * 1024 * 1024;
const mediaTypes = new Set(['text/plain', 'text/markdown', 'text/html', 'application/pdf']);
type ReadCode = 'file_unreadable' | 'file_read_timeout' | 'invalid_source';

export class UploadReadError extends Error {
  constructor(public readonly code: ReadCode) { super(code); }
}

export function prepareSourceUpload(file: Blob, mediaType: string, signal: AbortSignal): Promise<Blob> {
  return new Promise((resolve, reject) => {
    const size = file.size;
    if (!Number.isSafeInteger(size) || size < 1 || size > MAX_BYTES || !mediaTypes.has(mediaType)) {
      reject(new UploadReadError('invalid_source')); return;
    }
    if (signal.aborted) { reject(new DOMException('Local read cancelled', 'AbortError')); return; }
    const started = performance.now();
    const wallStarted = Date.now();
    let reader: FileReader;
    try { reader = new FileReader(); }
    catch { reject(new UploadReadError('file_unreadable')); return; }
    let settled = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    function settle(error?: Error, bytes?: ArrayBuffer) {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      signal.removeEventListener('abort', cancel);
      reader.onload = reader.onerror = reader.onabort = null;
      // Detach callbacks first: abort may dispatch synchronously, and late events
      // must never resolve a timed-out or cancelled preparation.
      if (reader.readyState === FileReader.LOADING) {
        try { reader.abort(); } catch { /* Completion is already fenced. */ }
      }
      if (error) reject(error);
      else {
        try { resolve(new Blob([bytes!], { type: mediaType })); }
        catch { reject(new UploadReadError('file_unreadable')); }
      }
    }
    function cancel() { settle(new DOMException('Local read cancelled', 'AbortError')); }
    reader.onload = () => {
      // A delayed timer can lose the race to the load callback. Recheck both
      // monotonic elapsed time and sleep-aware wall time before accepting bytes.
      if (performance.now() - started >= UPLOAD_READ_TIMEOUT_MS || Date.now() - wallStarted >= UPLOAD_READ_TIMEOUT_MS) {
        settle(new UploadReadError('file_read_timeout')); return;
      }
      const result = reader.result;
      if (!(result instanceof ArrayBuffer) || result.byteLength !== size) {
        settle(new UploadReadError('file_unreadable')); return;
      }
      settle(undefined, result);
    };
    reader.onerror = () => settle(new UploadReadError('file_unreadable'));
    reader.onabort = cancel;
    signal.addEventListener('abort', cancel, { once: true });
    timer = setTimeout(() => settle(new UploadReadError('file_read_timeout')), UPLOAD_READ_TIMEOUT_MS);
    try { reader.readAsArrayBuffer(file); }
    catch { settle(new UploadReadError('file_unreadable')); }
  });
}
