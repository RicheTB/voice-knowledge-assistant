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
