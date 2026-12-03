import { afterEach, expect, test, vi } from 'vitest';
import { Api, ApiError, Requests, aborted, outcomeUnknown } from './api';

afterEach(() => { vi.unstubAllGlobals(); vi.useRealTimers(); });
function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise=new Promise<T>(r=>{resolve=r;});
  return {promise,resolve};
}

test('late 401 from abandoned topic cannot dispose active session',async()=>{
  const old=deferred<Response>();
  const fetcher=vi.fn().mockImplementationOnce(()=>old.promise)
    .mockResolvedValue(new Response(JSON.stringify({topic:'new'}),{status:200}));
  vi.stubGlobal('fetch',fetcher);
  const unauthorized=vi.fn();
  const api=new Api('synthetic',unauthorized);
  const requests=new Requests(api);
  const previous=requests.get('/v1/topics/old/jobs').catch(e=>e);
  requests.cancel();
  expect(await requests.get('/v1/topics/new/jobs')).toEqual({topic:'new'});
  old.resolve(new Response('{}',{status:401}));
  expect(aborted(await previous)).toBe(true);
  expect(unauthorized).not.toHaveBeenCalled();
  api.dispose();
});

test('logout during slow JSON decoding discards private late body',async()=>{
  const body=deferred<unknown>();
  const decoding=deferred<void>();
  vi.stubGlobal('fetch',vi.fn().mockResolvedValue({status:200,ok:true,json:()=>{decoding.resolve();return body.promise;}}));
  const api=new Api('synthetic',()=>{});
  const pending=new Requests(api).get('/v1/topics/old/jobs').catch(e=>e);
  await decoding.promise;
  api.dispose();
  body.resolve({text:'PRIVATE_SENTINEL'});
  expect(aborted(await pending)).toBe(true);
});

test('timed-out mutation remains unknown and is sent exactly once',async()=>{
  vi.useFakeTimers();
  const fetcher=vi.fn().mockImplementation((_path,options)=>new Promise((_resolve,reject)=>{
    options.signal.addEventListener('abort',()=>reject(new DOMException('aborted','AbortError')),{once:true});
  }));
  vi.stubGlobal('fetch',fetcher);
  const api=new Api('synthetic',()=>{});
  const pending=new Requests(api).get('/v1/topics/t/imports',{key:'original',documents:[]}).catch(e=>e);
  await vi.advanceTimersByTimeAsync(45000);
  const error=await pending;
  expect(outcomeUnknown(error)).toBe(true);
  expect(error).toBeInstanceOf(ApiError);
  expect((error as ApiError).code).toBe('request_timeout');
  await vi.advanceTimersByTimeAsync(180000);
  expect(fetcher).toHaveBeenCalledTimes(1);
  api.dispose();
});

test('timeout while reading a conflict body retains the received HTTP status', async () => {
  vi.useFakeTimers();
  const fetcher = vi.fn().mockImplementation((_path, options) => Promise.resolve({
    status: 410,
    ok: false,
    json: () => new Promise((_resolve, reject) => {
      options.signal.addEventListener('abort', () => reject(new DOMException('aborted', 'AbortError')), { once: true });
    }),
  } as Response));
  vi.stubGlobal('fetch', fetcher);
  const api = new Api('synthetic', vi.fn());
  const pending = new Requests(api).get('/v1/topics/t/evidence/resolve', undefined, undefined, 5).catch(error => error);
  await vi.advanceTimersByTimeAsync(5);
  expect(await pending).toMatchObject({ status: 0, code: 'request_timeout', responseStatus: 410 });
  api.dispose();
});

test('chat explicitly permits the 125-second backend wait, then times out once without reposting',async()=>{
  vi.useFakeTimers();
  const fetcher=vi.fn().mockImplementation((_path,options)=>new Promise((_resolve,reject)=>{
    options.signal.addEventListener('abort',()=>reject(new DOMException('aborted','AbortError')),{once:true});
  }));
  vi.stubGlobal('fetch',fetcher);
  const api=new Api('synthetic',()=>{});
  const pending=new Requests(api).get('/v1/topics/t/conversations/c/responses',{key:'original',question:'中文'},'POST',130000).catch(e=>e);
  await vi.advanceTimersByTimeAsync(125000);
  expect(fetcher.mock.calls[0][1].signal.aborted).toBe(false);
  await vi.advanceTimersByTimeAsync(5000);
  expect(outcomeUnknown(await pending)).toBe(true);
  expect(fetcher).toHaveBeenCalledTimes(1);
  api.dispose();
});

test.each(['text/plain', 'text/markdown', 'text/html', 'application/pdf'])('upload sends unchanged binary bytes with exact %s and session transport protections', async media => {
  const bytes = new Uint8Array([0, 255, 13, 10, 37, 80, 68, 70]);
  const blob = new Blob([bytes], { type: 'application/octet-stream' });
  const fetcher = vi.fn().mockResolvedValue(new Response('{"job":{}}'));
  vi.stubGlobal('fetch', fetcher);
  const api = new Api('synthetic-binary-token', vi.fn());
  await new Requests(api).upload('/v1/topics/topic-a/source-uploads/source-one/source-key', blob, media);
  expect(fetcher).toHaveBeenCalledTimes(1);
  const [path, init] = fetcher.mock.calls[0];
  expect(path).toBe('/v1/topics/topic-a/source-uploads/source-one/source-key');
  expect(init).toMatchObject({ method: 'POST', credentials: 'omit', cache: 'no-store', redirect: 'error', headers: { Authorization: 'Bearer synthetic-binary-token', 'Content-Type': media } });
  expect(init.body).toBe(blob);
  const actual = await new Promise<ArrayBuffer>((resolve, reject) => {
    const reader = new FileReader(); reader.onload = () => resolve(reader.result as ArrayBuffer); reader.onerror = reject; reader.readAsArrayBuffer(init.body);
  });
  expect(new Uint8Array(actual)).toEqual(bytes);
  expect(String(path)).not.toContain('synthetic-binary-token');
  api.dispose();
});

test('binary upload is single-inflight and timeout remains unknown without POST retry', async () => {
  vi.useFakeTimers();
  const fetcher = vi.fn().mockImplementation((_path, options) => new Promise((_resolve, reject) => {
    options.signal.addEventListener('abort', () => reject(new DOMException('aborted', 'AbortError')));
  }));
  vi.stubGlobal('fetch', fetcher);
  const api = new Api('synthetic', vi.fn());
  const requests = new Requests(api);
  const first = requests.upload('/upload', new Blob(['first']), 'text/plain').catch(error => error);
  await expect(new Requests(api).upload('/second', new Blob(['second']), 'text/plain')).rejects.toMatchObject({ status: 429, code: 'upload_busy' });
  await vi.advanceTimersByTimeAsync(35_000);
  const error = await first;
  expect(error).toMatchObject({ code: 'request_timeout' }); expect(outcomeUnknown(error)).toBe(true);
  await vi.advanceTimersByTimeAsync(180_000);
  expect(fetcher).toHaveBeenCalledTimes(1);
  api.dispose();
});

test('binary 401 clears credentials, pending collection keys and all sibling requests', async () => {
  const waiting = deferred<Response>();
  let uploadSignal!: AbortSignal;
  vi.stubGlobal('fetch', vi.fn().mockImplementation((path, options) => {
    if (path === '/upload') { uploadSignal = options.signal; return waiting.promise; }
    return Promise.resolve(new Response('{}', { status: 401 }));
  }));
  const unauthorized = vi.fn(); const api = new Api('synthetic', unauthorized);
  api.collectionKeys.set('topic-a', 'pending-original');
  const upload = new Requests(api).upload('/upload', new Blob(['private']), 'text/plain').catch(error => error);
  expect(aborted(await new Requests(api).get('/read').catch(error => error))).toBe(true);
  expect(uploadSignal.aborted).toBe(true); expect(unauthorized).toHaveBeenCalledTimes(1); expect(api.collectionKeys.size).toBe(0);
  waiting.resolve(new Response('{"private":"late"}'));
  expect(aborted(await upload)).toBe(true);
  await expect(new Requests(api).upload('/again', new Blob(['x']), 'text/plain')).rejects.toMatchObject({ name: 'AbortError' });
});

test('binary abandoned replies cannot log out a new topic; malformed JSON is unknown', async () => {
  const old = deferred<Response>();
  const fetcher = vi.fn().mockImplementationOnce(() => old.promise).mockResolvedValue(new Response('not JSON'));
  vi.stubGlobal('fetch', fetcher);
  const unauthorized = vi.fn(); const api = new Api('synthetic', unauthorized); const requests = new Requests(api);
  const upload = requests.upload('/upload', new Blob(['private']), 'text/plain').catch(error => error);
  requests.cancel(); old.resolve(new Response('{}', { status: 401 }));
  expect(aborted(await upload)).toBe(true); expect(unauthorized).not.toHaveBeenCalled();
  const invalid = await requests.upload('/upload', new Blob(['bytes']), 'text/plain').catch(error => error);
  expect(invalid).toMatchObject({ status: 502, code: 'invalid_response' }); expect(outcomeUnknown(invalid)).toBe(true);
  api.dispose();
});

test('binary preflight rejects unsupported media, empty and oversized bodies without fetch', async () => {
  const fetcher = vi.fn(); vi.stubGlobal('fetch', fetcher);
  const api = new Api('synthetic', vi.fn()); const requests = new Requests(api);
  for (const [blob, media] of [[new Blob(['x']), 'application/json'], [new Blob([]), 'text/plain'], [new Blob([new Uint8Array(20 * 1024 * 1024 + 1)]), 'text/plain']] as const) {
    await expect(requests.upload('/upload', blob, media)).rejects.toMatchObject({ code: 'invalid_source' });
  }
  expect(fetcher).not.toHaveBeenCalled(); api.dispose();
});

test('collection identities and one-shot cancellation are scoped by topic and key', () => {
  const api = new Api('synthetic', vi.fn());
  api.rememberCollectionTask('topic-a', 'same-key', 'task-a');
  api.rememberCollectionTask('topic-b', 'same-key', 'task-b');
  api.rememberCollectionTask('topic-a', 'another-key', 'task-b');
  expect(api.beginCollectionCancel('topic-a', 'same-key', 'task-a')).toBe(true);
  expect(api.beginCollectionCancel('topic-a', 'same-key', 'task-a')).toBe(false);
  expect(api.beginCollectionCancel('topic-b', 'same-key', 'task-b')).toBe(true);
  expect(api.beginCollectionCancel('topic-a', 'another-key', 'task-b')).toBe(true);
  expect(() => api.rememberCollectionTask('topic-a', 'same-key', 'task-b')).toThrow('invalid_response');
  expect(() => api.finishCollectionTask('topic-a', 'same-key', 'task-b')).toThrow('invalid_response');
  expect(api.collectionTask('topic-a', 'same-key')).toEqual({ id: 'task-a', cancelRequested: true });
  api.finishCollectionTask('topic-a', 'same-key', 'task-a');
  expect(api.collectionTask('topic-a', 'same-key')).toEqual({ id: 'task-a', cancelRequested: false });
  expect(() => api.rememberCollectionTask('topic-a', 'same-key', 'task-b')).toThrow('invalid_response');
  expect(api.collectionTask('topic-b', 'same-key')).toEqual({ id: 'task-b', cancelRequested: true });
  expect(api.collectionTask('topic-a', 'another-key')).toEqual({ id: 'task-b', cancelRequested: true });
  api.dispose();
});

test.each(['dispose', '401'] as const)('%s erases collection identity and cancellation state, and late replies cannot restore it', async reason => {
  const late = deferred<Response>();
  const fetcher = vi.fn().mockImplementation((path: string) => path === '/late' ? late.promise : Promise.resolve(new Response('{}', { status: 401 })));
  vi.stubGlobal('fetch', fetcher);
  const unauthorized = vi.fn(); const api = new Api('synthetic', unauthorized);
  api.collectionKeys.set('topic-a', 'same-key');
  api.rememberCollectionTask('topic-a', 'same-key', 'task-a');
  api.beginCollectionCancel('topic-a', 'same-key', 'task-a');
  api.rememberCollectionTask('topic-b', 'same-key', 'task-b');
  const pending = new Requests(api).get('/late').then(() => api.rememberCollectionTask('topic-a', 'same-key', 'late-task')).catch(error => error);
  if (reason === '401') expect(aborted(await new Requests(api).get('/unauthorized').catch(error => error))).toBe(true);
  else api.dispose();
  expect(fetcher.mock.calls[0][1].signal.aborted).toBe(true);
  expect(api.collectionKeys.size).toBe(0);
  expect(api.collectionTask('topic-a', 'same-key')).toBeUndefined();
  expect(api.collectionTask('topic-b', 'same-key')).toBeUndefined();
  late.resolve(new Response('{}'));
  expect(aborted(await pending)).toBe(true);
  expect(api.collectionTask('topic-a', 'same-key')).toBeUndefined();
  for (const mutate of [() => api.rememberCollectionTask('topic-a', 'same-key', 'new-task'), () => api.beginCollectionCancel('topic-a', 'same-key', 'new-task'), () => api.finishCollectionTask('topic-a', 'same-key', 'new-task')]) {
    expect(mutate).toThrowError(expect.objectContaining({ name: 'AbortError' }));
  }
  expect(unauthorized).toHaveBeenCalledTimes(reason === '401' ? 1 : 0);
  const next = new Api('new-session', vi.fn());
  expect(next.collectionTask('topic-a', 'same-key')).toBeUndefined();
  expect(next.beginCollectionCancel('topic-a', 'same-key', 'new-task')).toBe(true);
  expect(next.collectionTask('topic-a', 'same-key')).toEqual({ id: 'new-task', cancelRequested: true });
  next.dispose();
});
