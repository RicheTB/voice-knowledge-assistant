import { act, fireEvent, render, screen } from '@testing-library/react';
import { expect, test, vi } from 'vitest';
import { Api } from '../../../apps/client/src/api';
import { ChatSettings } from '../../../apps/client/src/ChatSettings';
import { config, summary } from '../../../apps/client/src/chat-test-utils';
import { installFetch, response } from '../../../apps/client/src/test-utils';
const now = Date.parse('2026-11-01T05:30:32Z');
const expiryLabel = '授权到期时间（本地时间，31 天内）';
const flush = async () => { await act(async () => {}); };
const field = () => screen.getByLabelText(expiryLabel) as HTMLInputElement;
const save = () => screen.getByRole('button', { name: '保存明确授权' }) as HTMLButtonElement;
async function setup() {
  vi.useFakeTimers(); vi.setSystemTime(now);
  const fetcher = installFetch(path => path === '/v1/chat/config' ? response(config)
    : path.endsWith('/model-policy') ? response(summary)
    : path.endsWith('/model-operations') ? response({ operations: [], next_after: null }) : undefined);
  render(<ChatSettings api={new Api('synthetic', vi.fn())} topicId="topic-a" onChanged={vi.fn()} />);
  await flush();
  return { posts: () => fetcher.mock.calls.filter(([, init]) => init.method === 'POST') };
}
function authorizeInputs() {
  for (const [label, value] of [['跨主题月度预算 USD', '1.000001'], ['本主题预算 USD', '0.500001'], ['单次预算 USD', '0.100001']]) {
    fireEvent.change(screen.getByLabelText(label), { target: { value } });
  }
  fireEvent.click(screen.getByLabelText('当前问题'));
  fireEvent.click(screen.getByLabelText(/我同意向上述端点/));
}
test.each([[1, '1 小时'], [24, '24 小时'], [168, '7 天']] as const)('fix1 %s hours: valid save uses absolute minute instant, shortcut alone never posts', async (hours, label) => {
  const s = await setup(); authorizeInputs();
  fireEvent.click(screen.getByRole('button', { name: label })); await flush();
  const expected = Math.floor((now + hours * 3600000) / 60000) * 60000;
  expect(save().disabled).toBe(false); expect(s.posts()).toHaveLength(0);
  const shown = screen.getByText(/^实际到期：/).textContent!;
  const zone = new Intl.DateTimeFormat('zh-CN', { timeZoneName: 'short' }).formatToParts(expected).find(p => p.type === 'timeZoneName')!.value;
  expect(shown).toContain(zone);
  expect(shown).toContain(new Date(expected).toLocaleString('zh-CN', { timeZoneName: 'short' }));
  if (process.env.TZ === 'America/New_York' && hours === 1) {
    expect(field().value).toBe('2026-11-01T01:30'); // Native datetime-local intentionally carries no offset.
    expect(new Date(field().value).getTime()).toBeLessThan(now); // The old regression's precondition still holds.
    expect(expected).toBe(Date.parse('2026-11-01T06:30:00Z'));
  }
  expect((screen.getByLabelText('个人记忆') as HTMLInputElement).checked).toBe(false);
  fireEvent.click(save()); await flush();
  expect(s.posts()).toHaveLength(1);
  expect(JSON.parse(String(s.posts()[0][1].body))).toEqual({
    expected_owner_version: 0, expected_grant_version: 0,
    spec: { ...config.profile, provider: 'deepseek', model_id: config.model_id, output_token_limit: 1024,
      monthly_limit_microusd: 1000001, topic_limit_microusd: 500001, call_limit_microusd: 100001,
      allowed_data: ['question'], expires_at: new Date(expected).toISOString() },
  });
});
test('fix1 shortcuts on empty form leave budget, every data checkbox and consent empty', async () => {
  const s = await setup();
  for (const label of ['1 小时', '24 小时', '7 天']) {
    fireEvent.click(screen.getByRole('button', { name: label })); await flush();
    expect(save().disabled).toBe(true); expect(s.posts()).toHaveLength(0);
    for (const label of ['跨主题月度预算 USD', '本主题预算 USD', '单次预算 USD']) expect((screen.getByLabelText(label) as HTMLInputElement).value).toBe('');
    for (const checkbox of screen.getAllByRole('checkbox')) expect((checkbox as HTMLInputElement).checked).toBe(false);
  }
});
test('fix1 manual edit replaces saved shortcut instant in payload', async () => {
  const s = await setup(); authorizeInputs();
  fireEvent.click(screen.getByRole('button', { name: '1 小时' }));
  const edited = '2026-11-02T12:45';
  fireEvent.change(field(), { target: { value: edited } }); await flush();
  expect(screen.queryByText(/^实际到期：/)).toBeNull();
  expect(save().disabled).toBe(false); expect(s.posts()).toHaveLength(0);
  fireEvent.click(save()); await flush();
  expect(s.posts()).toHaveLength(1);
  expect(JSON.parse(String(s.posts()[0][1].body)).spec.expires_at).toBe(new Date(edited).toISOString());
});
test.each(['', '2026-10-31T12:00'])('fix1 clearing or past manual edit %j invalidates old instant even on form submit', async edited => {
  const s = await setup(); authorizeInputs();
  fireEvent.click(screen.getByRole('button', { name: '1 小时' }));
  expect(save().disabled).toBe(false);
  fireEvent.change(field(), { target: { value: edited } }); await flush();
  expect(save().disabled).toBe(true); expect(screen.queryByText(/^实际到期：/)).toBeNull();
  fireEvent.submit(field().closest('form')!); await flush();
  expect(s.posts()).toHaveLength(0);
});
