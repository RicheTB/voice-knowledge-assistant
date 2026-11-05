import { execFileSync } from 'node:child_process';
import { resolve } from 'node:path';
import { expect, test } from '../../../apps/client/node_modules/vitest/dist/index.js';
import { canonicalSupplementUrl, isCollectionJob, validSupplementQuestion } from '../../../apps/client/src/source-contracts';

const python = resolve(process.cwd(), '../../.venv/bin/python');
const env = Object.fromEntries(Object.entries(process.env).filter(([key]) => !key.toUpperCase().startsWith('VKA_')));
const canonical = (url: string) => JSON.parse(execFileSync(python, ['-c',
  'import json,sys; from vka_core.source_fetch import _canonical; print(json.dumps(_canonical(json.loads(sys.stdin.read()))[0]))',
], { input: JSON.stringify(url), encoding: 'utf8', env: { ...env, PYTHONDONTWRITEBYTECODE: '1' } }));

test.each([
  'HTTPS://EXAMPLE.ORG', 'https://example.org/?', 'https://example.org/文?chosen=值?ok',
  "https://example.org/a/../b/%2f?x=[y]&z=!$'()*+,;:@/", 'https://例子.测试/路径',
  'https://example.org/é', 'https://example.org/e\u0301', 'https://example.org/%e6%96%87',
])('selected URL spelling matches actual server canonicalizer: %s', url => {
  expect(canonicalSupplementUrl(url)).toBe(canonical(url));
});

test('question/codepoint boundaries match actual server acceptance', () => {
  for (const question of ['\ufeffQuestion', '  问题  ', '😀'.repeat(2000), '😀'.repeat(2001), '\nQuestion', '\u0085Question']) {
    const server = JSON.parse(execFileSync(python, ['-c',
      "import json,sys; from vka_core.source_jobs import supplement_spec\ntry:\n supplement_spec(['https://example.org/'],question=json.loads(sys.stdin.read()),gap_kind='missing_evidence',request_limit=1,run_seconds=30); print('true')\nexcept ValueError: print('false')",
    ], { input: JSON.stringify(question), encoding: 'utf8', env: { ...env, PYTHONDONTWRITEBYTECODE: '1' } }));
    expect(validSupplementQuestion(question)).toBe(server);
  }
});

test('complete requires an actual child generation; unchanged cannot carry a child', () => {
  const source = 'web-' + 'a'.repeat(64);
  const parent = { task_id: '11111111-1111-4111-8111-111111111111', state: 'succeeded',
    phase: 'complete', request_count: 1, error_code: null, source_ids: [source],
    supplement: { question: 'Synthetic?', gap_kind: 'missing_evidence', request_limit: 1, run_seconds: 30 },
    index: { task_id: '22222222-2222-4222-8222-222222222222', state: 'succeeded', attempts: 1,
      owner_id: 'review', scope_id: 'topic', profile_id: 'synthetic', base_data_revision: 0,
      base_index_revision: 0, result_generation_id: null, result_index_revision: null,
      result_current: true, error_code: null,
      inputs: [{ source_id: source, raw_sha256: 'a'.repeat(64), version_sha256: 'a'.repeat(64), raw_size: 1 }] } };
  expect(isCollectionJob(parent)).toBe(false);
  expect(isCollectionJob({ ...parent, phase: 'no_new_information' })).toBe(false);
});
