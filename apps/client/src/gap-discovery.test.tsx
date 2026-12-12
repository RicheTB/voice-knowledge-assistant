import { act, fireEvent, screen } from '@testing-library/react';
import { expect, test } from 'vitest';
import { answer, chatFetch, conversationPath, openChat } from './chat-test-utils';
import { deferred, response } from './test-utils';

const missing = { ...answer, result: { ...answer.result!, status: 'insufficient_evidence', citations: [], snapshot: null,
  evidence_assessment: { outcome: 'no_candidates', provided_count: 0 }, model_id: null, usage: { input_tokens: 0, output_tokens: 0 } } };

test.each(['missing', 'answered', 'no consent', 'edit'] as const)('缺口联网授权及草稿 %s', async mode => {
  const calls: unknown[] = [];
  chatFetch((path, init) => {
    if (path === conversationPath + '/responses') return response({ response: mode === 'answered' ? answer : missing });
    if (path.endsWith('/research')) return response({run: null});
    if (path.endsWith('/discovery/search')) {
      calls.push(JSON.parse(String(init.body)));
      return response({provider:'tavily', candidates:['keep', 'ad', 'review'].map(status => ({
        title: status, status, excerpt: '玩家评价', reasons:['社区'], url:'https://forum.example.org/' + status,
      }))});
    }
  });
  await openChat();
  fireEvent.change(screen.getByLabelText('你的问题'), {target:{value:answer.question}});
  fireEvent.click(screen.getByText('资料不足时搜索一次（可选）'));
  fireEvent.change(screen.getByLabelText('公开主题或实体'), {target:{value:'星海'}});
  const consent = screen.getByLabelText(/仅本次提问缺答时/);
  if (mode !== 'no consent') fireEvent.click(consent);
  if (mode === 'edit') fireEvent.change(screen.getByLabelText('缺口搜索词'), {target:{value:'星海 公告'}});
  fireEvent.click(screen.getByRole('button',{name:'发送问题'}));
  await screen.findByText(/持久保存；引用仅在此次查询时点有效/);
  if (mode !== 'missing') { expect(calls).toEqual([]); return; }
  const add = await screen.findByRole('button', {name:'加入补采草稿 · keep'});
  expect(screen.queryAllByRole('button',{name:/加入补采草稿 ·/})).toHaveLength(1);
  expect(calls).toEqual([{scope:'topic-a',topic:'星海',query:'星海',intent:'general',language:'auto',consent:true}]);
  expect((screen.getByLabelText(/仅本次提问缺答时/) as HTMLInputElement).checked).toBe(false);
  fireEvent.click(add);
  expect((await screen.findByLabelText(/补采网址（每行/) as HTMLTextAreaElement).value).toBe('https://forum.example.org/keep');
});

test('等待回答期间撤销联网授权，迟到的缺答不得外发', async () => {
  const reply = deferred<Response>();
  const sent: string[] = [];
  chatFetch(path => {
    if (path === conversationPath + '/responses') return reply.promise;
    if (path.endsWith('/research')) return response({run:null});
    if (path.endsWith('/discovery/search')) sent.push(path);
  });
  await openChat();
  fireEvent.change(screen.getByLabelText('你的问题'), {target:{value:answer.question}});
  fireEvent.click(screen.getByText('资料不足时搜索一次（可选）'));
  fireEvent.change(screen.getByLabelText('公开主题或实体'), {target:{value:'星海'}});
  fireEvent.click(screen.getByLabelText(/仅本次提问缺答时/));
  fireEvent.click(screen.getByRole('button',{name:'发送问题'}));
  fireEvent.click(await screen.findByRole('button',{name:'撤销待执行搜索'}));
  await act(async () => { reply.resolve(response({response:missing})); });
  expect(sent).toEqual([]);
});
