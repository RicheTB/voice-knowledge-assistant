import { act, fireEvent, render, screen } from '@testing-library/react';
import { expect, test, vi } from 'vitest';
import { Api, Requests, aborted } from '/Users/zyb/Desktop/mcp/voice-knowledge-assistant/apps/client/src/api';
import { SourcePanel } from '/Users/zyb/Desktop/mcp/voice-knowledge-assistant/apps/client/src/SourcePanel';
import { deferred, response, job as child } from '/Users/zyb/Desktop/mcp/voice-knowledge-assistant/apps/client/src/test-utils';
const A='11111111-1111-1111-1111-111111111111',B='22222222-2222-2222-2222-222222222222';
const local={mode:'local_only',allowed_hosts:[],revision:1,expires_at:null,network_authorized:false,max_sources:5,max_requests:20,run_seconds:600,search_provider:'not_configured'};
const queued={task_id:A,state:'queued',phase:'queued',request_count:0,error_code:null,source_ids:['source-one'],index:null};
const complete={...queued,state:'succeeded',phase:'complete',index:{...child,state:'succeeded',result_generation_id:B,result_index_revision:1,result_current:true}};
const button=(name:string)=>screen.getByRole('button',{name}) as HTMLButtonElement;
function select(){fireEvent.change(screen.getByLabelText('选择采集文件'),{target:{files:[new File(['定点复验'],'synthetic.txt')]}});fireEvent.change(screen.getByLabelText('文件来源 ID'),{target:{value:'source-one'}});}
const flush=()=>act(async()=>{});
function panel(api:Api,changed:any){return render(<SourcePanel api={api} topicId="topic-a" onFactsChanged={changed}/>);}

test.each(['true','false','unknown'])('independent: cancel %s persists across remount, rejects wrong terminal, original terminal alone releases',async outcome=>{
 vi.useFakeTimers();let answer:any=queued;const changed=vi.fn();
 const fetcher=vi.fn((p:string,i:RequestInit)=>{
  if(p.endsWith('/collection-policy'))return Promise.resolve(response({policy:local}));
  if(p.includes('/source-uploads/'))return Promise.resolve(response({job:queued}));
  if(p.endsWith('/cancel'))return outcome==='unknown'?Promise.reject(new TypeError('synthetic lost reply')):Promise.resolve(response({cancelled:outcome==='true'}));
  return Promise.resolve(response({job:answer}));
 });vi.stubGlobal('fetch',fetcher);const api=new Api('synthetic',vi.fn());let view=panel(api,changed);await flush();select();fireEvent.click(button('提交采集资料'));await flush();const key=api.collectionKeys.get('topic-a')!;
 fireEvent.click(button('取消采集及未完成索引'));await flush();expect(api.collectionTask('topic-a',key)).toEqual({id:A,cancelRequested:true});
 if(outcome==='false'){
  // The false acknowledgement permits GET polling, never another mutation.
  await act(async()=>{await vi.advanceTimersByTimeAsync(2000)});
  expect(fetcher.mock.calls.some(([p,i])=>p.endsWith(`/collections/${A}`)&&i.method==='GET')).toBe(true);
  expect(api.collectionTask('topic-a',key)?.cancelRequested).toBe(true);
 }
 view.unmount();view=panel(api,changed);await flush();expect(api.collectionKeys.get('topic-a')).toBe(key);
 fireEvent.click(button('仅查询原采集任务'));await flush();expect(button('取消采集及未完成索引').disabled).toBe(true);fireEvent.click(button('取消采集及未完成索引'));
 answer={...complete,task_id:B};fireEvent.click(button('仅查询原采集任务'));await flush();expect(api.collectionKeys.get('topic-a')).toBe(key);expect(api.collectionTask('topic-a',key)).toEqual({id:A,cancelRequested:true});expect(changed).not.toHaveBeenCalled();
 answer=complete;fireEvent.click(button('仅查询原采集任务'));await flush();expect(api.collectionKeys.has('topic-a')).toBe(false);expect(api.collectionTask('topic-a',key)).toEqual({id:A,cancelRequested:false});expect(changed).toHaveBeenCalledTimes(1);
 expect(fetcher.mock.calls.filter(([p])=>p.endsWith('/cancel'))).toHaveLength(1);expect(fetcher.mock.calls.filter(([,i])=>i.method==='POST')).toHaveLength(2);view.unmount();api.dispose();
});

test.each(['dispose','401'])('independent: %s during cancel clears identity and rejects late reply without reviving state',async reason=>{
 const late=deferred<Response>();const changed=vi.fn(),unauthorized=vi.fn();let signal!:AbortSignal;
 vi.stubGlobal('fetch',vi.fn((p:string,i:RequestInit)=>{if(p==='/unauthorized')return Promise.resolve(response({},401));if(p.endsWith('/collection-policy'))return Promise.resolve(response({policy:local}));if(p.endsWith('/cancel')){signal=i.signal!;return late.promise;}return Promise.resolve(response({job:queued}));}));
 const api=new Api('synthetic',unauthorized);const view=panel(api,changed);await flush();select();fireEvent.click(button('提交采集资料'));await flush();const key=api.collectionKeys.get('topic-a')!;fireEvent.click(button('取消采集及未完成索引'));expect(api.collectionTask('topic-a',key)?.cancelRequested).toBe(true);
 if(reason==='401')expect(aborted(await new Requests(api).get('/unauthorized').catch(e=>e))).toBe(true);else api.dispose();
 expect(signal.aborted).toBe(true);expect(api.collectionKeys.size).toBe(0);expect(api.collectionTask('topic-a',key)).toBeUndefined();await act(async()=>late.resolve(response({cancelled:false})));
 expect(api.collectionTask('topic-a',key)).toBeUndefined();expect(changed).not.toHaveBeenCalled();expect(()=>api.beginCollectionCancel('topic-a',key,A)).toThrowError(expect.objectContaining({name:'AbortError'}));expect(()=>api.rememberCollectionTask('topic-a',key,A)).toThrow();expect(()=>api.finishCollectionTask('topic-a',key,A)).toThrow();
 expect(unauthorized).toHaveBeenCalledTimes(reason==='401'?1:0);view.unmount();const next=new Api('new-synthetic',vi.fn());expect(next.collectionTask('topic-a',key)).toBeUndefined();expect(next.beginCollectionCancel('topic-a',key,B)).toBe(true);next.dispose();
});

test('independent: completely unknown initial write remains GET original key through remount/404, then binds first UUID',async()=>{
 let found=false;const changed=vi.fn();const fetcher=vi.fn((p:string)=>{if(p.endsWith('/collection-policy'))return Promise.resolve(response({policy:local}));if(p.includes('/source-uploads/'))return Promise.reject(new TypeError('lost reply'));return Promise.resolve(found?response({job:queued}):response({error:{code:'not_found'}},404));});vi.stubGlobal('fetch',fetcher);
 const api=new Api('synthetic',vi.fn());let view=panel(api,changed);await flush();select();fireEvent.click(button('提交采集资料'));await flush();const key=api.collectionKeys.get('topic-a')!;expect(api.collectionTask('topic-a',key)).toBeUndefined();view.unmount();view=panel(api,changed);await flush();
 fireEvent.click(button('仅查询原采集任务'));await flush();expect(api.collectionKeys.get('topic-a')).toBe(key);expect(api.collectionTask('topic-a',key)).toBeUndefined();expect(button('提交采集资料').disabled).toBe(true);found=true;fireEvent.click(button('仅查询原采集任务'));await flush();expect(api.collectionTask('topic-a',key)).toEqual({id:A,cancelRequested:false});
 expect(fetcher.mock.calls.filter(([p])=>p.includes('/by-key/')).map(([p])=>p)).toEqual([`/v1/topics/topic-a/collections/by-key/${key}`,`/v1/topics/topic-a/collections/by-key/${key}`]);expect(fetcher.mock.calls.filter(([,i])=>i.method==='POST')).toHaveLength(1);view.unmount();api.dispose();
});

test('independent: same topic/key/task identity is isolated from another key and topic',()=>{
 const api=new Api('synthetic',vi.fn());expect(api.beginCollectionCancel('a','key',A)).toBe(true);expect(api.beginCollectionCancel('b','key',A)).toBe(true);expect(api.beginCollectionCancel('a','other',A)).toBe(true);
 expect(api.beginCollectionCancel('a','key',A)).toBe(false);expect(()=>api.finishCollectionTask('a','key',B)).toThrow('invalid_response');expect(api.collectionTask('a','key')?.cancelRequested).toBe(true);
 api.finishCollectionTask('a','key',A);expect(api.collectionTask('a','key')).toEqual({id:A,cancelRequested:false});expect(api.collectionTask('b','key')?.cancelRequested).toBe(true);expect(api.collectionTask('a','other')?.cancelRequested).toBe(true);expect(()=>api.rememberCollectionTask('a','key',B)).toThrow('invalid_response');api.dispose();
});
