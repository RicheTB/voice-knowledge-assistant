import { act, fireEvent, render, screen } from '@testing-library/react';
import { expect, test, vi } from 'vitest';
import { Api } from '../../../apps/client/src/api';
import { Workspace } from '../../../apps/client/src/Workspace';
import { ResearchOutcome, ResearchPanel } from '../../../apps/client/src/ResearchPanel';
import { researchOutcome } from '../../../apps/client/src/research-contracts';
import { answer, chatFetch, conversation, conversationPath } from '../../../apps/client/src/chat-test-utils';
import { deferred, installFetch, job, response, topicA, topicB } from '../../../apps/client/src/test-utils';
const rid='11111111-1111-4111-8111-111111111111', tid='33333333-3333-4333-8333-333333333333';
const collection={task_id:tid,state:'queued',phase:'queued',request_count:0,error_code:null,source_ids:['web-'+ 'a'.repeat(64)],index:null,supplement:{question:'合成问题',gap_kind:'missing_evidence',request_limit:3,run_seconds:120}};
const queued={run_id:rid,response_id:answer.response_id,policy_revision:1,decision:'queued',reason:null,created_at:'2026-11-06T00:00:00.000001Z',collection};
const complete={...queued,collection:{...collection,state:'succeeded',phase:'complete',index:{...job,inputs:[{...job.inputs[0],source_id:'web-'+ 'a'.repeat(64)}],state:'succeeded',result_generation_id:tid,result_index_revision:1,result_current:true}}};
const policy={enabled:false,live:false,revision:0,urls:[],max_runs:0,per_run_request_limit:0,total_request_limit:0,run_seconds:0,expires_at:null,started_runs:0,allocated_requests:0,trigger:'no_candidates',discovery:'registered_urls',max_rounds:1,model_calls:0};
const local={mode:'local_only',allowed_hosts:[],revision:1,expires_at:null,network_authorized:false,max_sources:5,max_requests:20,run_seconds:600,search_provider:'not_configured'};
const flush=async()=>{await act(async()=>{});};
const click=async(name:string)=>{fireEvent.click(screen.getByRole('button',{name}));await flush();};
const api=()=>new Api('synthetic',vi.fn());
function defaults(path:string){return path.endsWith('/collection-policy')?response({policy:local}):path.endsWith('/research-policy')?response(policy):undefined;}
function component(mode:string,connection:Api,topic:string,cb:()=>void){return mode==='panel'?<ResearchPanel api={connection} topicId={topic} onIndexed={cb}/>:<ResearchOutcome api={connection} topicId={topic} responseId={answer.response_id} onIndexed={cb}/>;}
const refresh=(mode:string)=>mode==='panel'?'刷新最近补采决定':'刷新此响应补采';
const payload=(mode:string,run:any)=>mode==='panel'?{runs:[run],has_more:false}:{run};
test.each(['panel','outcome'])('fix2 %s: pending to complete uses latest callback once across rereads',async mode=>{
  let run:any=queued;const f=installFetch(path=>defaults(path)??response(payload(mode,run)));const a=api(), old=vi.fn(), current=vi.fn();
  const view=render(component(mode,a,'topic-a',old));await flush();expect(old).not.toHaveBeenCalled();
  view.rerender(component(mode,a,'topic-a',current));run=complete;await click(refresh(mode));
  expect(current).toHaveBeenCalledTimes(1);expect(old).not.toHaveBeenCalled();
  await click(refresh(mode));await click(refresh(mode));expect(current).toHaveBeenCalledTimes(1);
  expect(f.mock.calls.every(([,i])=>i.method==='GET')).toBe(true);
});
test.each(['panel','outcome'])('fix2 %s: decode pending across topic switch cannot notify either topic',async mode=>{
  const body=deferred<any>();let signal:AbortSignal|undefined;
  installFetch((path,init)=>defaults(path)??(path.includes('/topic-a/')?(signal=init.signal!,{ok:true,status:200,json:()=>body.promise} as Response):response(mode==='panel'?{runs:[],has_more:false}:{run:null})));
  const a=api(), old=vi.fn(), current=vi.fn();const view=render(component(mode,a,'topic-a',old));await flush();
  view.rerender(component(mode,a,'topic-b',current));await flush();expect(signal?.aborted).toBe(true);
  await act(async()=>body.resolve(payload(mode,complete)));expect(old).not.toHaveBeenCalled();expect(current).not.toHaveBeenCalled();expect(screen.queryByText('索引可用')).toBeNull();
});
test.each(['malformed','cross-topic','wrong-response','queued','stale'])('fix2 outcome %s must not notify',async kind=>{
  const value=kind==='malformed'?{...complete,extra:true}:kind==='cross-topic'?{...complete,collection:{...complete.collection,index:{...complete.collection.index,scope_id:'topic-b'}}}:kind==='wrong-response'?{...complete,response_id:tid}:kind==='queued'?queued:{...complete,collection:{...complete.collection,phase:'index_stale',index:{...complete.collection.index,result_current:false}}};
  const cb=vi.fn();installFetch(()=>response({run:value}));render(component('outcome',api(),'topic-a',cb));await flush();expect(cb).not.toHaveBeenCalled();
  if(['malformed','cross-topic','wrong-response'].includes(kind))expect(screen.getByRole('alert')).toBeTruthy();
  else expect(researchOutcome({run:value},answer.response_id,undefined,'topic-a')).toBeTruthy();
});
test.each(['panel','outcome'])('fix2 %s cancellation race returning complete notifies once without retry',async mode=>{
  let run:any=queued;const cb=vi.fn();const f=installFetch((path,init)=>defaults(path)??(path.endsWith('/cancel')?(run=complete,response({run})):response(payload(mode,run))));
  render(component(mode,api(),'topic-a',cb));await flush();await click('取消此自动补采');expect(cb).toHaveBeenCalledTimes(1);await click(refresh(mode));expect(cb).toHaveBeenCalledTimes(1);
  expect(f.mock.calls.filter(([,i])=>i.method==='POST')).toHaveLength(1);
});
test.each(['research','chat'])('fix2 real Workspace %s wiring refreshes sources without read loop or extra paid answer',async mode=>{
  vi.useFakeTimers();const f=chatFetch((path,init)=>defaults(path)??(path.endsWith('/research-runs')?response({runs:[complete],has_more:false}):path.endsWith('/research')?response({run:complete}):path===`${conversationPath}/responses`&&init.method==='POST'?response({response:answer}):undefined));
  const cb=vi.fn();render(<Workspace api={api()} topic={topicA} recoveryKey="" rememberKey={vi.fn()} onFactsChanged={cb}/>);await flush();
  if(mode==='research')await click('自动补采');else {await click('会话与聊天');await click(conversation.title);fireEvent.change(screen.getByLabelText('你的问题'),{target:{value:'合成问题'}});await click('发送问题');}
  expect(cb).toHaveBeenCalledTimes(1);expect(f.mock.calls.filter(([p])=>p.endsWith('/sources'))).toHaveLength(2);
  const count=f.mock.calls.length;await act(async()=>{await vi.advanceTimersByTimeAsync(30000);});expect(f.mock.calls).toHaveLength(count);
  expect(f.mock.calls.filter(([,i])=>i.method==='POST')).toHaveLength(mode==='chat'?1:0);
});
test.each(['grant_scope_denied','PRIVATE_UNKNOWN_CODE'])('fix2 static failure guidance %s never grants or resends',async code=>{
  vi.useFakeTimers();const f=chatFetch((path,init)=>defaults(path)??(path===`${conversationPath}/responses`&&init.method==='POST'?response({response:{...answer,state:'failed',result:null,error_code:code}}):path.endsWith('/research')?response({run:null}):undefined));
  render(<Workspace api={api()} topic={topicA} recoveryKey="" rememberKey={vi.fn()} onFactsChanged={vi.fn()}/>);await flush();await click('会话与聊天');await click(conversation.title);fireEvent.change(screen.getByLabelText('你的问题'),{target:{value:'合成问题'}});await click('发送问题');
  if(code==='grant_scope_denied')expect(screen.getByRole('alert').textContent).toContain('包括新保存的个人或主题记忆');else {expect(screen.getByRole('alert').textContent).toBe('响应失败，请核对当前资料、授权和费用状态。');expect(document.body.textContent).not.toContain(code);}
  await act(async()=>{await vi.advanceTimersByTimeAsync(30000);});expect(f.mock.calls.filter(([,i])=>i.method!=='GET').map(([p])=>p)).toEqual([`${conversationPath}/responses`]);
});
