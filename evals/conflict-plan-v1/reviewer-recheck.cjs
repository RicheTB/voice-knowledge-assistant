// Targeted invalidation recheck; run only after the replacement UI is frozen.
const assert = require('node:assert/strict');
const { loadApp, scenario, wire, reply, click, screen, act, dom } = require('./reviewer-ui.cjs');
const plan = wire.normal;
const r = plan.response;
const faults = [];
function cleared(name) {
  const visible = {
    citations: document.querySelectorAll('.evidence-card').length,
    history: document.querySelectorAll('.chat-history li').length,
    shortcut: !!screen.queryByRole('button', { name: '为此问题补采指定网址' }),
    draft: !!screen.queryByLabelText('待补充证据的问题'),
  };
  console.log(name, JSON.stringify(visible));
  if (Object.values(visible).some(Boolean)) faults.push(name);
}
async function run() {
  const App = await loadApp();
  const trace = process.argv.includes('--trace-overlap');
  if (!trace) for (const [status, code] of [[409, 'context_changed'], [409, 'snapshot_changed'], [409, 'authorization_changed'], [410, 'topic_purged'], [404, 'not_found']]) {
    await scenario(App, plan, () => reply({ error: { code } }, status), '选择生效日期', async () => {
      await act(async () => {});
      cleared(status + ' ' + code);
    });
  }
  for (const button of (trace ? ['核验当前响应', '重连 / 重取快照'] : ['刷新历史', '核验当前响应', '重连 / 重取快照'])) {
    let failSelection, finishOther;
    const denial = new Promise(done => { failSelection = done; });
    let overlap = false;
    let selectionSignal;
    await scenario(App, plan, () => denial, '选择适用范围', async () => {
      overlap = true;
      await click(button);
      console.log(button + ': plan signal aborted before 409 = ' + selectionSignal.aborted);
      await act(async () => failSelection(reply({ error: { code: 'authorization_changed' } }, 409)));
      if (finishOther) await act(async () => finishOther());
      cleared(button + (finishOther ? ': delayed other 200' : ': no overlap dispatched'));
    }, (url, init, conversation) => {
      if (url.endsWith('/supplement-plan')) selectionSignal = init.signal;
      if (!overlap) return;
      const history = { conversation, messages: [{ seq: 1, role: 'assistant', text: '合成旧审计正文', response_id: r.response_id }], next_after: null };
      const snapshot = { response: r, cursor: r.response_id + ':1:3', batch_seq: 1, text: r.result.answer };
      const base = '/v1/topics/topic-a/responses/' + r.response_id;
      const body = url.endsWith('/history') ? history : url === base ? { response: r } : url === base + '/snapshot' ? snapshot : undefined;
      if (body) return new Promise(done => { finishOther = () => done(reply(body)); });
    });
  }
  assert.deepEqual(faults, [], 'invalidated content survived or reappeared');
}
run().catch(err => { console.error(err); process.exitCode = 1; }).finally(() => dom.window.close());
