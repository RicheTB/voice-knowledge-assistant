import { writeFileSync } from 'node:fs';
import { act, fireEvent, render, screen } from '@testing-library/react';
import { expect, test, vi } from 'vitest';
import { Api, Requests, aborted } from '/Users/zyb/Desktop/mcp/voice-knowledge-assistant/apps/client/src/api';
import { SourcePanel } from '/Users/zyb/Desktop/mcp/voice-knowledge-assistant/apps/client/src/SourcePanel';
import { isCollectionJob, isPolicy, isProvenance, parseTargets } from '/Users/zyb/Desktop/mcp/voice-knowledge-assistant/apps/client/src/source-contracts';
import { deferred, response, job as child, digest } from '/Users/zyb/Desktop/mcp/voice-knowledge-assistant/apps/client/src/test-utils';
const id='11111111-1111-1111-1111-111111111111', other='22222222-2222-2222-2222-222222222222';
const local={mode:'local_only',allowed_hosts:[],revision:1,expires_at:null,network_authorized:false,max_sources:5,max_requests:20,run_seconds:600,search_provider:'not_configured'};
const queued={task_id:id,state:'queued',phase:'queued',request_count:0,error_code:null,source_ids:['source-one'],index:null};
const complete={...queued,state:'succeeded',phase:'complete',index:{...child,state:'succeeded',result_generation_id:other,result_index_revision:1,result_current:true}};
const button=(name:string)=>screen.getByRole('button',{name}) as HTMLButtonElement;
async function mount(extra:(p:string,i:RequestInit)=>any=()=>undefined,api=new Api('independent-synthetic',vi.fn())){
 const fetcher=vi.fn((p:string,i:RequestInit)=>Promise.resolve(extra(p,i)??(p.endsWith('/collection-policy')?response({policy:local}):response({job:queued}))));vi.stubGlobal('fetch',fetcher);
 const changed=vi.fn();const view=render(<SourcePanel api={api} topicId="topic-a" onFactsChanged={changed}/>);await act(async()=>{});return {api,fetcher,changed,...view};
}
function select(){fireEvent.change(screen.getByLabelText('选择采集文件'),{target:{files:[new File(['独立合成资料'],'test.txt')]}});fireEvent.change(screen.getByLabelText('文件来源 ID'),{target:{value:'source-one'}});}
async function submit(){select();fireEvent.click(button('提交采集资料'));await act(async()=>{});}
const evidence=(name:string,data:any)=>writeFileSync(`/private/tmp/vka-dev014-review-ui/retest-f1f2/${name}.json`,JSON.stringify(data,null,2)+'\n');
const cancels=(f:any)=>f.mock.calls.filter(([p]:[string])=>p.endsWith('/cancel')).length;

test('R1 unknown cancellation must prevent a second manual cancel POST',async()=>{
 const {api,fetcher}=await mount(p=>p.endsWith('/cancel')?Promise.reject(new TypeError('synthetic lost reply')):undefined);
 await submit();fireEvent.click(button('取消采集及未完成索引'));await act(async()=>{});
 expect(screen.getByRole('alert').textContent).toContain('取消结果未知');expect(api.collectionKeys.has('topic-a')).toBe(true);
 fireEvent.click(button('取消采集及未完成索引'));await act(async()=>{});
 evidence('R1',{cancelRequests:fetcher.mock.calls.filter(([p])=>p.endsWith('/cancel')).map(([p,i])=>({path:p,method:i.method,emptyBody:i.body===undefined})),pendingKey:api.collectionKeys.get('topic-a'),buttonEnabled:!button('取消采集及未完成索引').disabled,feedback:screen.getByRole('alert').textContent});
 expect(cancels(fetcher),'cancel count after repeated manual click with unknown outcome').toBe(1);
});
test('R2 acknowledged cancellation awaiting terminal must prevent another cancel POST',async()=>{
 const {fetcher}=await mount(p=>p.endsWith('/cancel')?response({cancelled:true}):undefined);
 await submit();fireEvent.click(button('取消采集及未完成索引'));await act(async()=>{});
 expect(screen.getByText(/已请求取消采集及未完成的子索引/)).toBeTruthy();
 fireEvent.click(button('取消采集及未完成索引'));await act(async()=>{});
 evidence('R2',{cancelCount:cancels(fetcher),buttonEnabled:!button('取消采集及未完成索引').disabled,message:screen.getByText(/已请求取消采集及未完成的子索引/).textContent});
 expect(cancels(fetcher),'cancel count before terminal GET').toBe(1);
});
test('R3 by-key recovery of known task must reject unrelated historical terminal',async()=>{
 const {api,changed}=await mount(p=>p.includes('/by-key/')?response({job:{...complete,task_id:other}}):undefined);
 await submit();const original=api.collectionKeys.get('topic-a');expect(original).toBeTruthy();
 fireEvent.click(button('仅查询原采集任务'));await act(async()=>{});
 select();evidence('R3',{knownTask:id,responseTask:other,originalKey:original,retainedKey:api.collectionKeys.get('topic-a')??null,factsChanged:changed.mock.calls.length,searchableHeading:!!screen.queryByText('索引已完成，可检索本次资料'),newSubmitEnabled:!button('提交采集资料').disabled});
 expect(api.collectionKeys.get('topic-a'),'unrelated terminal must not unlock known task').toBe(original);
 expect(changed).not.toHaveBeenCalled();
});
test('double synchronous submit emits one upload only',async()=>{
 const d=deferred<Response>();const {fetcher}=await mount(p=>p.includes('/source-uploads/')?d.promise:undefined);
 select();const form=button('提交采集资料').closest('form')!;fireEvent.submit(form);fireEvent.submit(form);
 expect(fetcher.mock.calls.filter(([p])=>p.includes('/source-uploads/'))).toHaveLength(1);
 await act(async()=>d.resolve(response({job:queued})));
});
test('cancel aborts in-flight poll and ignores late complete',async()=>{
 vi.useFakeTimers();const late=deferred<Response>();let signal!:AbortSignal;
 const {api,changed,fetcher}=await mount((p,i)=>{if(p.endsWith(`/collections/${id}`)){signal=i.signal!;return late.promise;}if(p.endsWith('/cancel'))return Promise.reject(new TypeError('lost'));});
 await submit();await act(async()=>{await vi.advanceTimersByTimeAsync(2000)});expect(signal.aborted).toBe(false);
 fireEvent.click(button('取消采集及未完成索引'));await act(async()=>{});expect(signal.aborted).toBe(true);
 await act(async()=>late.resolve(response({job:complete})));expect(changed).not.toHaveBeenCalled();expect(api.collectionKeys.has('topic-a')).toBe(true);
 await act(async()=>{await vi.advanceTimersByTimeAsync(600000)});expect(cancels(fetcher)).toBe(1);
});
test('unknown key survives panel remount and historical manual input is ignored',async()=>{
 const api=new Api('synthetic',vi.fn());api.collectionKeys.set('topic-a','source-original');
 const {unmount}=await mount(p=>p.includes('/by-key/')?response({error:{code:'not_found'}},404):undefined,api);
 fireEvent.change(screen.getByLabelText('采集恢复 key'),{target:{value:'old-success'}});fireEvent.click(button('仅查询原采集任务'));await act(async()=>{});
 expect(api.collectionKeys.get('topic-a')).toBe('source-original');unmount();
 await mount(undefined,api);expect((screen.getByLabelText('采集恢复 key') as HTMLInputElement).value).toBe('source-original');
});
test('cross-topic late terminal cannot unlock either topic pending key',async()=>{
 const late=deferred<Response>();const api=new Api('synthetic',vi.fn());
 const {rerender,changed}=await mount(p=>p.includes('/source-uploads/')?late.promise:undefined,api);
 select();fireEvent.click(button('提交采集资料'));const key=api.collectionKeys.get('topic-a');api.collectionKeys.set('topic-b','b-unknown');
 rerender(<SourcePanel api={api} topicId="topic-b" onFactsChanged={changed}/>);await act(async()=>late.resolve(response({job:complete})));
 expect(api.collectionKeys.get('topic-a')).toBe(key);expect(api.collectionKeys.get('topic-b')).toBe('b-unknown');expect(changed).not.toHaveBeenCalled();
});
test('valid complete for wrong index scope is rejected without unlocking',async()=>{
 const {api,changed}=await mount(p=>p.includes('/source-uploads/')?response({job:{...complete,index:{...complete.index,scope_id:'topic-b'}}}):undefined);
 await submit();expect(api.collectionKeys.has('topic-a')).toBe(true);expect(changed).not.toHaveBeenCalled();expect(screen.getByRole('alert').textContent).toContain('响应格式不可用');
});
test.each(['queued','running','failed','cancelled'])('collection succeeded plus index %s does not notify searchable',async state=>{
 const {changed}=await mount(p=>p.includes('/source-uploads/')?response({job:{...queued,state:'succeeded',phase:`index_${state}`,index:{...child,state}}}):undefined);
 await submit();expect(changed).not.toHaveBeenCalled();expect(screen.queryByText('索引已完成，可检索本次资料')).toBe(null);
});
test('poll count caps at 300 while holding original key and never repeats POST',async()=>{
 vi.useFakeTimers();const {api,fetcher}=await mount();await submit();await act(async()=>{await vi.advanceTimersByTimeAsync(610000)});
 expect(fetcher.mock.calls.filter(([p])=>p.endsWith(`/collections/${id}`))).toHaveLength(300);
 expect(api.collectionKeys.has('topic-a')).toBe(true);expect(fetcher.mock.calls.filter(([,i])=>i.method==='POST')).toHaveLength(1);
});
test('logout during binary JSON decode aborts late private response',async()=>{
 const d=deferred<any>(),started=deferred<void>();vi.stubGlobal('fetch',vi.fn().mockResolvedValue({status:200,ok:true,json:()=>{started.resolve();return d.promise}}));
 const api=new Api('synthetic',vi.fn());const p=new Requests(api).upload('/upload',new Blob(['秘密']),'text/plain').catch(e=>e);
 await started.promise;api.dispose();d.resolve({private:'late'});expect(aborted(await p)).toBe(true);expect(api.collectionKeys.size).toBe(0);
});
test.each([{...queued,request_count:NaN},{...queued,request_count:Infinity},{...queued,source_ids:['bad/id']},{...complete,index:{...complete.index,inputs:[]}},{...complete,phase:'index_queued'},{...queued,index:{...child}},{...queued,extra:true}])('reject malformed hostile collection %#',v=>expect(isCollectionJob(v)).toBe(false));
test.each(['https://example.org:443','https://example.org#','https://example.org\\@evil.org','https://user@example.org','https://[::1]','https://0177.0.0.1','https://example.org\u0000/a'])('reject hostile URL %s',url=>expect(parseTargets(`a ${url}`)).toBe(null));
test('policy with false authorization cannot enable URLs despite future expiry',async()=>{
 const p={...local,mode:'progressive',allowed_hosts:['docs.example.org'],expires_at:new Date(Date.now()+600000).toISOString(),network_authorized:false};
 await mount(path=>path.endsWith('/collection-policy')?response({policy:p}):undefined);fireEvent.click(button('指定 HTTPS 网址'));
 fireEvent.change(screen.getByLabelText(/指定网址（每行/),{target:{value:'one https://docs.example.org/a'}});expect(button('提交采集资料').disabled).toBe(true);
});
test('noncanonical duplicate hosts and invalid metadata extra fields rejected',()=>{
 expect(isPolicy({...local,mode:'progressive',allowed_hosts:['Example.org','example.org'],expires_at:new Date().toISOString()})).toBe(false);
 expect(isProvenance({raw_sha256:digest,raw_size:2,media_type:'text/plain',original_uri:'upload:a',resolved_uri:'upload:a',fetched_at:new Date().toISOString(),title:'合成',page_count:null,parser_version:'v1',version_sha256:digest,raw:'leak'})).toBe(false);
});
test('a wrong source list on initial POST cannot release pending key',async()=>{
 const {api,changed}=await mount(p=>p.includes('/source-uploads/')?response({job:{...complete,source_ids:['another-source'],index:{...complete.index,inputs:[{...child.inputs[0],source_id:'another-source'}]}}}):undefined);
 await submit();expect(api.collectionKeys.has('topic-a')).toBe(true);expect(changed).not.toHaveBeenCalled();expect(screen.getByRole('alert').textContent).toContain('响应格式不可用');
});
test('unknown policy write followed by GET404 cannot unlock collection or replay policy POST',async()=>{
 let wrote=false;const {fetcher}=await mount((p,i)=>{if(!p.endsWith('/collection-policy'))return;if(i.method==='POST'){wrote=true;return Promise.reject(new TypeError('lost'));}return wrote?response({error:{code:'not_found'}},404):response({policy:local});});
 fireEvent.click(screen.getByText('网页采集授权（默认仅本地）'));fireEvent.click(button('保存仅本地（撤销网页授权）'));await act(async()=>{});
 fireEvent.click(button('读取当前采集授权'));await act(async()=>{});select();expect(button('提交采集资料').disabled).toBe(true);
 expect(fetcher.mock.calls.filter(([,i])=>i.method==='POST')).toHaveLength(1);
});
test('synchronous double cancel while request still in flight is serialized',async()=>{
 const d=deferred<Response>();const {fetcher}=await mount(p=>p.endsWith('/cancel')?d.promise:undefined);await submit();const b=button('取消采集及未完成索引');fireEvent.click(b);fireEvent.click(b);expect(cancels(fetcher)).toBe(1);await act(async()=>d.resolve(response({cancelled:true})));
});
test('provenance old-version 404 and wrong version clear metadata; malicious title stays text',async()=>{
 const prov={raw_sha256:digest,raw_size:12,media_type:'text/html',original_uri:'https://example.org/a',resolved_uri:'https://example.org/b',fetched_at:'2026-11-05T00:00:00Z',title:'<img src=x onerror=evil()>中文标题',page_count:null,parser_version:'independent-v1',version_sha256:digest};
 let count=0;await mount(p=>{if(p.includes('/by-key/'))return response({job:complete});if(p.includes('/provenance?'))return ++count===1?response({provenance:prov}):count===2?response({error:{code:'not_found'}},404):response({provenance:{...prov,version_sha256:'b'.repeat(64)}});});
 fireEvent.click(screen.getByText('按恢复 key 查询采集'));fireEvent.change(screen.getByLabelText('采集恢复 key'),{target:{value:'history'}});fireEvent.click(button('仅查询原采集任务'));await act(async()=>{});
 fireEvent.click(button('查看原始来源 · source-one'));await act(async()=>{});expect(screen.getByText(prov.title)).toBeTruthy();expect(document.querySelector('.source-provenance img')).toBe(null);
 fireEvent.click(button('查看原始来源 · source-one'));await act(async()=>{});expect(screen.queryByText(prov.title)).toBe(null);expect(screen.getByText(/旧溯源信息已清除/)).toBeTruthy();
 fireEvent.click(button('查看原始来源 · source-one'));await act(async()=>{});expect(screen.queryByText(prov.title)).toBe(null);expect(screen.getByRole('alert').textContent).toContain('响应格式不可用');
});
