import { act, fireEvent, render, screen } from '@testing-library/react';
import { test, expect, vi } from 'vitest';
import { Api } from '../../../apps/client/src/api';
import { ChatSettings } from '../../../apps/client/src/ChatSettings';
import { config, summary } from '../../../apps/client/src/chat-test-utils';
import { installFetch, response } from '../../../apps/client/src/test-utils';
test('one hour shortcut remains future through local DST repeated hour',async()=>{
  vi.useFakeTimers();vi.setSystemTime(new Date('2026-11-01T05:30:32Z'));
  const f=installFetch(path=>path==='/v1/chat/config'?response(config):path.endsWith('/model-policy')?response(summary):path.endsWith('/model-operations')?response({operations:[],next_after:null}):undefined);
  render(<ChatSettings api={new Api('synthetic',vi.fn())} topicId="topic-a" onChanged={vi.fn()}/>);
  await act(async()=>{});fireEvent.click(screen.getByRole('button',{name:'1 小时'}));
  const value=(screen.getByLabelText('授权到期时间（本地时间，31 天内）') as HTMLInputElement).value;
  expect(f.mock.calls.filter(([,i])=>i.method==='POST')).toHaveLength(0);
  expect(new Date(value).getTime()-Date.now(),`TZ=${process.env.TZ}, field=${value}`).toBeGreaterThanOrEqual(3540000);
});
