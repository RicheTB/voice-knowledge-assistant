const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const { stripTypeScriptTypes } = require('node:module');
const source = fs.readFileSync('apps/client/src/upload-file.ts', 'utf8');
const js = stripTypeScriptTypes(source, { mode: 'transform' }).replaceAll('export ', '') + '\nexports.prepareSourceUpload = prepareSourceUpload;';
let mono, wall, instance, timer;
class Reader {
  static LOADING = 1;
  constructor() { instance = this; this.readyState = 1; }
  readAsArrayBuffer() {}
  abort() { this.readyState = 2; }
}
const clockDate = class extends Date { static now() { return wall; } };
const context = { exports: {}, Blob, ArrayBuffer, DOMException, AbortController, FileReader: Reader, performance: { now: () => mono }, Date: clockDate,
  setTimeout: callback => { timer = callback; return 1; }, clearTimeout: () => {} };
vm.runInNewContext(js, context);
const { prepareSourceUpload } = context.exports;
async function check(label, m, w, expected) {
  mono = 100; wall = 100_000;
  const result = prepareSourceUpload(new Blob(['abc']), 'text/plain', new AbortController().signal).then(() => 'ok', e => e.code);
  const load = instance.onload;
  mono = m; wall = w; instance.result = new ArrayBuffer(3); instance.readyState = 2; load();
  assert.equal(await result, expected, label);
  timer(); load();
  assert.equal(await result, expected, `${label} after late callbacks`);
  process.stdout.write(`${label}: ${expected}\n`);
}
(async () => {
  await check('both before deadline', 15_099, 114_999, 'ok');
  await check('monotonic deadline with wall rollback', 15_100, 90_000, 'file_read_timeout');
  await check('wall deadline with stopped monotonic clock', 100, 115_000, 'file_read_timeout');
  await check('wall clock jumps forward before actual deadline', 101, 200_000, 'file_read_timeout');
})().catch(e => { process.stderr.write(`${e.stack}\n`); process.exitCode = 1; });
