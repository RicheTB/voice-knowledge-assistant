/* Run the repository App with the actual ASGI wire corpus. Build only in memory. */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const Module = require('node:module');
const root = path.resolve(__dirname, '../../apps/client');
const local = Module.createRequire(path.join(root, 'package.json'));
const { JSDOM } = local('jsdom');
const dom = new JSDOM('<!doctype html><html><body></body></html>', { url: 'http://127.0.0.1/app/', pretendToBeVisual: true });
Object.assign(globalThis, { window: dom.window, document: dom.window.document, HTMLElement: dom.window.HTMLElement });
const React = local('react');
const { render, screen, fireEvent, act, cleanup } = local('@testing-library/react');
const wire = JSON.parse(fs.readFileSync(path.join(__dirname, 'reviewer-wire.json'), 'utf8'));
const reply = (body, status = 200) => new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
const click = async name => fireEvent.click(await screen.findByRole('button', { name }));
const policy = { mode: 'progressive', allowed_hosts: ['example.org'], revision: 1, expires_at: new Date(Date.now() + 600000).toISOString(), network_authorized: true, max_sources: 5, max_requests: 20, run_seconds: 600, search_provider: 'not_configured' };

async function loadApp() {
  const { rolldown } = await import(local.resolve('rolldown'));
  const bundle = await rolldown({ input: path.join(root, 'src/App.tsx'), platform: 'node', external: [/^react(?:\/|$)/], transform: { jsx: { runtime: 'automatic' } } });
  const { output } = await bundle.generate({ format: 'cjs' });
  await bundle.close();
  const filename = path.join(root, 'reviewer-in-memory.cjs');
  const mod = new Module(filename);
  mod.filename = filename;
  mod.paths = Module._nodeModulePaths(root);
  mod._compile(output[0].code, filename);
  return mod.exports.App;
}

async function scenario(App, plan, second, label, action, intercept) {
  const calls = [];
  const { response } = plan;
  const conversation = { conversation_id: response.conversation_id, topic_id: response.topic_id, title: '复核预约', created_at: response.created_at, updated_at: response.updated_at };
  const topics = ['topic-a', 'topic-b'].map(topic_id => ({ topic_id, name: topic_id, source_count: 0, indexed: false }));
  const unknown = [];
  let reads = 0;
  globalThis.fetch = async (url, init) => {
    calls.push([url, init.method]);
    if (intercept) {
      const result = intercept(url, init, conversation);
      if (result !== undefined) return result;
    }
    if (init.method === 'GET') {
      if (url === '/v1/topics') return reply({ topics, next_after: null });
      if (url.endsWith('/sources')) return reply({ sources: [], has_more: false });
      if (url.endsWith('/jobs')) return reply({ jobs: [], has_more: false });
      if (url.endsWith('/collection-policy')) return reply({ policy });
      if (url.endsWith('/config')) return reply({ enabled: true, configured: false });
      if (url.endsWith('/conversations')) return reply({ conversations: [conversation], next_after: null });
      if (url.endsWith('/history')) return reply({ conversation, messages: [{ seq: 1, role: 'user', text: response.question, response_id: response.response_id }], next_after: null });
      const target = '/v1/topics/topic-a/responses/' + response.response_id;
      if (url === target) return reply({ response });
      if (url === target + '/research') return reply({ run: null });
      if (url === target + '/supplement-plan') return ++reads === 1 ? reply(plan) : second();
    }
    unknown.push([url, init.method]);
    throw Error('Unexpected request');
  };
  try {
    render(React.createElement(App));
    fireEvent.change(screen.getByLabelText('访问令牌'), { target: { value: 'synthetic-review' } });
    await click(/进入工作区/);
    await click(/topic-a/);
    await click('会话与聊天');
    await click(conversation.title);
    await click('核验响应 ' + response.response_id);
    assert.equal(reads, 0);
    await click('读取核对建议');
    const before = calls.length;
    await click(label);
    await action();
    assert.deepEqual(unknown, []);
    assert.equal(reads, 2);
    assert(calls.slice(before).every(([_, m]) => m === 'GET'));
  } finally {
    cleanup();
  }
}

async function run() {
  const App = await loadApp();
  if (process.argv.includes('--invalidation')) {
    const failures = [];
    for (const code of ['context_changed', 'snapshot_changed', 'authorization_changed']) {
      const stale = {};
      await scenario(App, wire.normal, () => reply({ error: { code } }, 409), '选择适用范围', async () => {
        await act(async () => {});
        stale.citations = document.querySelectorAll('.evidence-card').length;
        stale.historyRows = document.querySelectorAll('.chat-history li').length;
        stale.legacyEntry = !!screen.queryByRole('button', { name: '为此问题补采指定网址' });
        stale.selectedDraft = !!screen.queryByLabelText('待补充证据的问题');
        if (stale.legacyEntry) {
          await click('为此问题补采指定网址');
          stale.oldQuestionCopied = (await screen.findByLabelText('待补充证据的问题')).value === wire.normal.response.question;
        }
      });
      console.log(code + ': ' + JSON.stringify(stale));
      if (stale.citations || stale.historyRows || stale.legacyEntry || stale.selectedDraft) failures.push(code);
    }
    assert.deepEqual(failures, [], 'authoritative invalidation must clear the displayed response and history');
    return;
  }
  for (const [name, label, i] of [['astral', '选择生效日期', 0], ['newline', '选择适用范围', 1], ['tab', '选择生效日期', 0]]) {
    const plan = wire[name];
    await scenario(App, plan, () => reply(plan), label, async () => {
      const field = await screen.findByLabelText('待补充证据的问题');
      assert.equal(field.value, plan.steps[i].question);
      assert.equal(screen.getByLabelText('你认为的资料缺口').value, 'conflicting_evidence');
      const submit = screen.getByRole('button', { name: '提交本轮问题补采' });
      assert.equal(submit.disabled, true);
      for (const [label, value] of [[/补采网址（/, 'https://example.org/review'], [/本轮网页请求上限（/, '1'], [/本轮总耗时上限（/, '30']]) {
        const input = screen.getByLabelText(label);
        assert.equal(input.value, '');
        fireEvent.change(input, { target: { value } });
      }
      assert.equal(submit.disabled, false);
      fireEvent.change(field, { target: { value: '用户编辑后的问题' } });
      assert.equal(submit.disabled, false);
    });
    console.log(name + ': actual ASGI step opens editable, initially locked form; manual inputs enable submit, zero POST');
  }
  for (const change of ['late-view', 'late-topic']) {
    let resolve;
    const delayed = new Promise(done => { resolve = done; });
    await scenario(App, wire.normal, () => delayed, '选择生效日期', async () => {
      if (change === 'late-topic') await click(/topic-b/);
      await click('问题补采');
      const own = await screen.findByLabelText('待补充证据的问题');
      fireEvent.change(own, { target: { value: '用户自己新起的草稿' } });
      await act(async () => resolve(reply(wire.normal)));
      assert.equal(screen.getByLabelText('待补充证据的问题').value, '用户自己新起的草稿');
      assert.equal(screen.getByLabelText('你认为的资料缺口').value, '');
    });
    console.log(change + ': delayed selection ignored, independently opened draft preserved');
  }
  for (const kind of ['changed-citation', 'expired-memory']) {
    const changed = structuredClone(wire.normal);
    changed.response.result.citations[1].version_sha256 = '1'.repeat(64);
    const second = kind === 'changed-citation' ? () => reply(changed) : () => reply({ error: { code: 'context_changed' } }, 409);
    await scenario(App, wire.normal, second, '选择适用范围', async () => {
      await act(async () => {});
      assert.equal(screen.queryByLabelText('待补充证据的问题'), null);
      assert.equal(screen.queryByRole('button', { name: '选择适用范围' }), null);
    });
    console.log(kind + ': no directed draft after revalidation');
  }
}
module.exports = { loadApp, scenario, wire, reply, click, screen, act, dom };
if (require.main === module) run().catch(cause => { console.error(cause); process.exitCode = 1; }).finally(() => dom.window.close());
