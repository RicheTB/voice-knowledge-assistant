const assert = require('node:assert/strict');
const { loadApp, scenario, wire, reply, click, screen, act, dom } = require('./reviewer-ui.cjs');
const { fireEvent } = require('node:module').createRequire(require('node:path').resolve('apps/client/package.json'))('@testing-library/react');
const plan = wire.normal;
const id = plan.response.response_id;
const controls = ['核验当前响应', '重连 / 重取快照'];
const button = name => screen.getByRole('button', { name });
function checkLock(locked) {
  for (const name of controls) assert.equal(button(name).disabled, locked, name);
}
async function run() {
  const App = await loadApp();
  for (const which of controls) {
    let resolve, signal, overlap = false;
    const attemptedReads = [];
    const second = new Promise(done => { resolve = done; });
    await scenario(App, plan, () => second, '选择适用范围', async () => {
      checkLock(true);
      overlap = true;
      await click(which);
      assert.deepEqual(attemptedReads, []);
      assert.equal(signal.aborted, false);
      await act(async () => resolve(reply({ error: { code: 'authorization_changed' } }, 409)));
      assert.equal(document.querySelectorAll('.evidence-card,.chat-history li').length, 0);
      assert.equal(screen.queryByLabelText('待补充证据的问题'), null);
    }, (url, init) => {
      if (url.endsWith('/supplement-plan')) signal = init.signal;
      if (overlap) attemptedReads.push(url);
    });
    console.log(which + ': disabled during pending selection; no competing GET; 409 cleared current data');
  }
  for (const kind of ['completed-ok', 'completed-error', 'hidden', 'view-change']) {
    let resolve, signal, fetches = 0;
    const second = new Promise(done => { resolve = done; });
    await scenario(App, plan, () => second, '选择生效日期', async () => {
      checkLock(true);
      if (kind === 'completed-ok') {
        await act(async () => resolve(reply(plan)));
        const field = await screen.findByLabelText('待补充证据的问题');
        assert.equal(field.value, plan.steps[0].question);
        await click('会话与聊天');
        await click('复核预约');
        await click('核验响应 ' + id);
        await screen.findByRole('button', { name: '读取核对建议' });
        checkLock(false);
      } else if (kind === 'completed-error') {
        await act(async () => resolve(reply({ error: { code: 'operation_failed' } }, 503)));
        checkLock(false);
      } else {
        if (kind === 'hidden') {
          Object.defineProperty(document, 'hidden', { configurable: true, value: true });
          act(() => document.dispatchEvent(new dom.window.Event('visibilitychange')));
          Object.defineProperty(document, 'hidden', { configurable: true, value: false });
          act(() => document.dispatchEvent(new dom.window.Event('visibilitychange')));
        } else {
          await click('问题补采');
          assert.equal((await screen.findByLabelText('待补充证据的问题')).value, '');
          await click('会话与聊天');
          await click('复核预约');
        }
        assert.equal(signal.aborted, true);
        const fromHistory = await screen.findByRole('button', { name: '核验响应 ' + id });
        assert.equal(fromHistory.disabled, false);
        fireEvent.click(fromHistory);
        await screen.findByRole('button', { name: '核验当前响应' });
        checkLock(false);
        await act(async () => resolve(reply(plan)));
        assert.equal(screen.queryByLabelText('待补充证据的问题'), null);
        checkLock(false);
      }
      const before = fetches;
      await click('核验当前响应');
      await screen.findByRole('button', { name: '读取核对建议' });
      assert.equal(fetches, before + 1);
      checkLock(false);
    }, (url, init) => {
      if (url.endsWith('/supplement-plan')) signal = init.signal;
      if (url.endsWith('/responses/' + id)) fetches++;
    });
    console.log(kind + ': controls released; an explicit current-response GET succeeded');
  }
}
run().catch(err => { console.error(err); process.exitCode = 1; }).finally(() => dom.window.close());
