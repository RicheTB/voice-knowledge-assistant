import { afterEach, expect, test, vi } from 'vitest';
import { prepareSourceUpload, UPLOAD_READ_TIMEOUT_MS } from './upload-file';

const NativeReader = FileReader;
afterEach(() => { vi.unstubAllGlobals(); vi.useRealTimers(); });

function bytes(blob: Blob): Promise<number[]> {
  return new Promise((resolve, reject) => {
    const reader = new NativeReader();
    reader.onload = () => resolve([...new Uint8Array(reader.result as ArrayBuffer)]);
    reader.onerror = reject;
    reader.readAsArrayBuffer(blob);
  });
}
test.each(['text/plain', 'text/markdown', 'text/html', 'application/pdf'])('prepares exact binary bytes with %s media and no filename', async media => {
  const original = new File([new Uint8Array([0, 255, 13, 10, 37, 80])], 'private-name.pdf');
  const ready = await prepareSourceUpload(original, media, new AbortController().signal);
  expect(ready).not.toBe(original);
  expect(ready.type).toBe(media);
  expect('name' in ready).toBe(false);
  expect(await bytes(ready)).toEqual([0, 255, 13, 10, 37, 80]);
});

class ControlledReader {
  static LOADING = 1;
  static current: ControlledReader;
  readyState = 1;
  result: ArrayBuffer | string | null = null;
  error = new Error('private path and details');
  onload: (() => void) | null = null;
  onerror: (() => void) | null = null;
  onabort: (() => void) | null = null;
  abort = vi.fn(() => this.onabort?.());
  constructor() { ControlledReader.current = this; }
  readAsArrayBuffer() {}
}
function controlled() { vi.stubGlobal('FileReader', ControlledReader); return new Blob(['abc']); }

test('timeout aborts the reader, ignores saved late load, and reports only a static code', async () => {
  vi.useFakeTimers();
  const promise = prepareSourceUpload(controlled(), 'text/plain', new AbortController().signal).catch(error => error);
  const reader = ControlledReader.current;
  const late = reader.onload!;
  await vi.advanceTimersByTimeAsync(UPLOAD_READ_TIMEOUT_MS);
  const error = await promise;
  expect(error.code).toBe('file_read_timeout');
  expect(error.message).toBe('file_read_timeout');
  expect(reader.abort).toHaveBeenCalledTimes(1);
  reader.result = new ArrayBuffer(3); late();
  expect(reader.onload).toBeNull();
  expect(vi.getTimerCount()).toBe(0);
});

test('scope cancellation aborts the read and prevents late success', async () => {
  const controller = new AbortController();
  const promise = prepareSourceUpload(controlled(), 'text/plain', controller.signal).catch(error => error);
  const reader = ControlledReader.current, late = reader.onload!;
  controller.abort(); reader.result = new ArrayBuffer(3); late();
  expect((await promise).name).toBe('AbortError');
  expect(reader.abort).toHaveBeenCalledTimes(1);
});

test.each(['monotonic', 'wall'] as const)('rejects expired bytes before a delayed timer runs using %s time', async clock => {
  vi.useFakeTimers();
  const start = clock === 'monotonic' ? performance.now() : Date.now();
  const promise = prepareSourceUpload(controlled(), 'text/plain', new AbortController().signal).catch(error => error);
  const reader = ControlledReader.current;
  if (clock === 'monotonic') vi.spyOn(performance, 'now').mockReturnValue(start + UPLOAD_READ_TIMEOUT_MS);
  else vi.setSystemTime(start + UPLOAD_READ_TIMEOUT_MS);
  // Do not advance timers: the load callback beats the scheduled timeout.
  reader.result = new ArrayBuffer(3); reader.onload!();
  expect((await promise).code).toBe('file_read_timeout');
  expect(vi.getTimerCount()).toBe(0);
});

test.each(['error', 'wrong-size', 'wrong-type'])('rejects %s without exposing file or native error', async kind => {
  const promise = prepareSourceUpload(controlled(), 'text/plain', new AbortController().signal).catch(error => error);
  const reader = ControlledReader.current;
  if (kind === 'error') reader.onerror!();
  else { reader.result = kind === 'wrong-size' ? new ArrayBuffer(2) : 'abc'; reader.onload!(); }
  expect((await promise).message).toBe('file_unreadable');
});

test('invalid size or type and already cancelled calls never construct a reader', async () => {
  const constructor = vi.fn(); vi.stubGlobal('FileReader', constructor);
  for (const [size, media] of [[0, 'text/plain'], [20 * 1024 * 1024 + 1, 'text/plain'], [3, 'application/json']] as const) {
    const file = new Blob(['abc']); Object.defineProperty(file, 'size', { value: size });
    await expect(prepareSourceUpload(file, media, new AbortController().signal)).rejects.toMatchObject({ code: 'invalid_source' });
  }
  const controller = new AbortController(); controller.abort();
  await expect(prepareSourceUpload(new Blob(['abc']), 'text/plain', controller.signal)).rejects.toMatchObject({ name: 'AbortError' });
  expect(constructor).not.toHaveBeenCalled();
});

test('synchronous native read failure is static and detaches its timer', async () => {
  vi.useFakeTimers(); controlled();
  vi.spyOn(ControlledReader.prototype, 'readAsArrayBuffer').mockImplementationOnce(() => { throw new Error('private filename'); });
  await expect(prepareSourceUpload(new Blob(['abc']), 'text/plain', new AbortController().signal)).rejects.toMatchObject({ message: 'file_unreadable' });
  expect(vi.getTimerCount()).toBe(0);
});
