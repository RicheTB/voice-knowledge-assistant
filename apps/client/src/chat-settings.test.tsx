import { act, fireEvent, screen, waitFor } from '@testing-library/react';
import { expect, test } from 'vitest';
import { chatFetch, config, operation, spec, summary, workspace } from './chat-test-utils';
import { microToUsd, usdToMicro } from './chat-contracts';
import { response } from './test-utils';
import { applyIfCurrent } from './ChatSettings';

async function settings() { await workspace(); fireEvent.click(screen.getByRole('button', { name: '模型与授权' })); await screen.findByText(/尚未授权/); }
function change(label: string, value: string) { fireEvent.change(screen.getByLabelText(label), { target: { value } }); }

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((done, fail) => { resolve = done; reject = fail; });
  return { promise, resolve, reject };
}

test('a late settings result cannot replace the latest config and policy', async () => {
  const revision = { current: 0 };
  let visible = { provider: 'initial', month: '2026-10' };
  const stale = deferred<typeof visible>(); const current = deferred<typeof visible>();
  const commit = (operation: number, result: Promise<typeof visible>) => result.then(value => {
    applyIfCurrent(revision, operation, () => { visible = value; });
  });
  const staleCompletion = commit(0, stale.promise);
  revision.current = 1;
  const currentCompletion = commit(1, current.promise);
  current.resolve({ provider: 'current-provider', month: '2026-11' });
  await currentCompletion;
  stale.resolve({ provider: 'stale-provider', month: '2099-01' });
  await staleCompletion;
  expect(visible).toEqual({ provider: 'current-provider', month: '2026-11' });
});

test('a superseded settings load cannot clear the current refresh busy state', async () => {
  const firstConfig = deferred<Response>(); const secondConfig = deferred<Response>();
  const firstPolicy = deferred<Response>(); const secondPolicy = deferred<Response>();
  let configCalls = 0; let policyCalls = 0; let operationCalls = 0;
  const fetcher = chatFetch((path, init) => {
    if (path === '/v1/chat/config') return (++configCalls === 1 ? firstConfig.promise : secondConfig.promise);
    if (path.endsWith('/model-policy')) return (++policyCalls === 1 ? firstPolicy.promise : secondPolicy.promise);
    if (path.endsWith('/model-operations')) return response({ operations: operationCalls++ === 0 ? [operation] : [], next_after: null });
    if (path.endsWith('/reconcile') && init.method === 'POST') return response({ operation: { ...operation, state: 'settled' } });
  });
  await workspace(); fireEvent.click(screen.getByRole('button', { name: '模型与授权' }));
  fireEvent.click(await screen.findByRole('button', { name: `人工核对 ${operation.operation_id}` }));
  fireEvent.change(screen.getByLabelText('核对动作'), { target: { value: 'release_proven_unbilled' } });
  change('核对人', '本机测试核对人'); change('依据与原因（释放须明确未收费证据）', '合成供应商记录明确未收费');
  fireEvent.click(screen.getByLabelText(/我已人工核实上述记录/));
  fireEvent.click(screen.getByRole('button', { name: '提交人工核对' }));
  await waitFor(() => { expect(configCalls).toBe(2); expect(policyCalls).toBe(2); });

  await act(async () => {
    firstConfig.resolve(response({ ...config, provider: 'stale-provider' }));
    firstPolicy.resolve(response({ ...summary, month: '2099-01' }));
  });
  expect((screen.getByRole('button', { name: '刷新配置与用量' }) as HTMLButtonElement).disabled).toBe(true);
  expect(fetcher.mock.calls.filter(([path]) => path === '/v1/chat/config')).toHaveLength(2);

  await act(async () => {
    secondConfig.resolve(response({ ...config, provider: 'current-provider' }));
    secondPolicy.resolve(response({ ...summary, month: '2026-11' }));
  });
  await waitFor(() => expect((screen.getByRole('button', { name: '刷新配置与用量' }) as HTMLButtonElement).disabled).toBe(false));
  expect(document.body.textContent).toContain('current-provider');
  expect(document.body.textContent).not.toContain('stale-provider');
  expect(document.body.textContent).toContain('2026-11');
  expect(document.body.textContent).not.toContain('2099-01');
});

test('background cancels pending settings reads and waits for explicit refresh', async () => {
  const firstConfig = deferred<Response>(); const firstPolicy = deferred<Response>();
  let configCalls = 0; let policyCalls = 0;
  const readSignals: (AbortSignal | null | undefined)[] = [];
  chatFetch((path, init) => {
    if (path === '/v1/chat/config') {
      readSignals.push(init.signal);
      return ++configCalls === 1 ? firstConfig.promise : response({ ...config, provider: 'visible-provider' });
    }
    if (path.endsWith('/model-policy')) {
      readSignals.push(init.signal);
      return ++policyCalls === 1 ? firstPolicy.promise : response({ ...summary, month: '2026-12' });
    }
    if (path.includes('/model-operations')) return response({ operations: [], next_after: null });
  });
  await workspace();
  act(() => {
    Object.defineProperty(document, 'hidden', { configurable: true, value: true });
    document.dispatchEvent(new Event('visibilitychange'));
  });
  fireEvent.click(screen.getByRole('button', { name: '模型与授权' }));
  expect(screen.getByText('页面处于后台，配置与授权读取尚未启动；返回后请显式刷新。')).toBeTruthy();
  expect(configCalls).toBe(0); expect(policyCalls).toBe(0);
  act(() => {
    Object.defineProperty(document, 'hidden', { configurable: true, value: false });
    document.dispatchEvent(new Event('visibilitychange'));
  });
  expect(configCalls).toBe(0); expect(policyCalls).toBe(0);
  fireEvent.click(screen.getByRole('button', { name: '刷新配置与用量' }));
  await waitFor(() => { expect(configCalls).toBe(1); expect(policyCalls).toBe(1); });

  act(() => {
    Object.defineProperty(document, 'hidden', { configurable: true, value: true });
    document.dispatchEvent(new Event('visibilitychange'));
  });
  expect(readSignals).toHaveLength(2);
  expect(readSignals.every(signal => signal?.aborted)).toBe(true);
  expect((screen.getByRole('button', { name: '刷新配置与用量' }) as HTMLButtonElement).disabled).toBe(false);
  expect(screen.getByText('配置与授权读取已暂停；返回后请显式刷新。')).toBeTruthy();

  await act(async () => {
    firstConfig.resolve(response({ ...config, provider: 'stale-provider' }));
    firstPolicy.resolve(response({ ...summary, month: '2099-01' }));
  });
  expect(document.body.textContent).not.toContain('stale-provider');
  expect(document.body.textContent).not.toContain('2099-01');

  act(() => {
    Object.defineProperty(document, 'hidden', { configurable: true, value: false });
    document.dispatchEvent(new Event('visibilitychange'));
  });
  expect(configCalls).toBe(1); expect(policyCalls).toBe(1);
  fireEvent.click(screen.getByRole('button', { name: '刷新配置与用量' }));
  await screen.findByText(/当前模型：visible-provider/);
  expect(document.body.textContent).toContain('2026-12');
  expect(document.body.textContent).not.toContain('stale-provider');
  expect(configCalls).toBe(2); expect(policyCalls).toBe(2);
});

test('a queued settings refresh waits for explicit refresh after a hidden write', async () => {
  const revokeResponse = deferred<Response>(); const reloadPolicy = deferred<Response>();
  const granted = { ...summary, owner_version: 3, grant: { version: 4, active: true, spec } };
  let policyReads = 0; let operationReads = 0;
  let revokeSignal: AbortSignal | null | undefined;
  const fetcher = chatFetch((path, init) => {
    if (path.endsWith('/model-policy/revoke') && init.method === 'POST') { revokeSignal = init.signal; return revokeResponse.promise; }
    if (path.endsWith('/model-policy')) return ++policyReads === 1 ? response(granted) : reloadPolicy.promise;
    if (path.endsWith('/model-operations')) return response({ operations: operationReads++ === 0 ? [operation] : [], next_after: null });
    if (path.endsWith('/reconcile') && init.method === 'POST') return response({ operation: { ...operation, state: 'settled' } });
  });
  await workspace(); fireEvent.click(screen.getByRole('button', { name: '模型与授权' }));
  fireEvent.click(await screen.findByRole('button', { name: '撤销当前授权' }));
  fireEvent.click(await screen.findByRole('button', { name: `人工核对 ${operation.operation_id}` }));
  fireEvent.change(screen.getByLabelText('核对动作'), { target: { value: 'release_proven_unbilled' } });
  change('核对人', '本机测试核对人'); change('依据与原因（释放须明确未收费证据）', '合成供应商记录明确未收费');
  fireEvent.click(screen.getByLabelText(/我已人工核实上述记录/));
  fireEvent.click(screen.getByRole('button', { name: '提交人工核对' }));
  await waitFor(() => expect(fetcher.mock.calls.some(([path, init]) => String(path).endsWith('/reconcile') && init.method === 'POST')).toBe(true));
  expect(policyReads).toBe(1);
  expect((screen.getByRole('button', { name: '刷新配置与用量' }) as HTMLButtonElement).disabled).toBe(true);

  act(() => {
    Object.defineProperty(document, 'hidden', { configurable: true, value: true });
    document.dispatchEvent(new Event('visibilitychange'));
  });
  expect(revokeSignal?.aborted).toBe(false);
  expect(screen.getByText('配置与授权读取已暂停；返回后请显式刷新。')).toBeTruthy();
  expect((screen.getByRole('button', { name: '刷新配置与用量' }) as HTMLButtonElement).disabled).toBe(true);
  act(() => {
    Object.defineProperty(document, 'hidden', { configurable: true, value: false });
    document.dispatchEvent(new Event('visibilitychange'));
  });
  expect(policyReads).toBe(1);

  await act(async () => { revokeResponse.resolve(response({ ...granted, grant: { ...granted.grant, active: false } })); });
  expect(policyReads).toBe(1);
  expect(screen.getByText(/当前授权版本 4 · 已撤销/)).toBeTruthy();
  expect((screen.getByRole('button', { name: '刷新配置与用量' }) as HTMLButtonElement).disabled).toBe(false);
  fireEvent.click(screen.getByRole('button', { name: '刷新配置与用量' }));
  await waitFor(() => expect(policyReads).toBe(2));
  expect((screen.getByRole('button', { name: '刷新配置与用量' }) as HTMLButtonElement).disabled).toBe(true);

  await act(async () => { reloadPolicy.resolve(response(granted)); });
  await waitFor(() => expect((screen.getByRole('button', { name: '刷新配置与用量' }) as HTMLButtonElement).disabled).toBe(false));
  expect(screen.getByText(/当前授权版本 4 · 已到期/)).toBeTruthy();
  expect(screen.queryByText(/当前授权版本 4 · 已撤销/)).toBe(null);
});

test('a queued settings refresh cannot erase an uncertain write receipt warning', async () => {
  const revokeResponse = deferred<Response>();
  const granted = { ...summary, owner_version: 3, grant: { version: 4, active: true, spec } };
  let policyReads = 0; let operationReads = 0;
  const fetcher = chatFetch((path, init) => {
    if (path.endsWith('/model-policy/revoke') && init.method === 'POST') return revokeResponse.promise;
    if (path.endsWith('/model-policy')) return ++policyReads === 1 ? response(granted) : response(summary);
    if (path.endsWith('/model-operations')) return response({ operations: operationReads++ === 0 ? [operation] : [], next_after: null });
    if (path.endsWith('/reconcile') && init.method === 'POST') return response({ operation: { ...operation, state: 'settled' } });
  });
  await workspace(); fireEvent.click(screen.getByRole('button', { name: '模型与授权' }));
  fireEvent.click(await screen.findByRole('button', { name: '撤销当前授权' }));
  fireEvent.click(await screen.findByRole('button', { name: `人工核对 ${operation.operation_id}` }));
  fireEvent.change(screen.getByLabelText('核对动作'), { target: { value: 'release_proven_unbilled' } });
  change('核对人', '本机测试核对人'); change('依据与原因（释放须明确未收费证据）', '合成供应商记录明确未收费');
  fireEvent.click(screen.getByLabelText(/我已人工核实上述记录/));
  fireEvent.click(screen.getByRole('button', { name: '提交人工核对' }));
  await waitFor(() => expect(fetcher.mock.calls.some(([path, init]) => String(path).endsWith('/reconcile') && init.method === 'POST')).toBe(true));
  expect(policyReads).toBe(1);

  await act(async () => { revokeResponse.reject(new TypeError('synthetic lost receipt')); });
  await screen.findByText(/请刷新授权核对，勿重复撤权/);
  expect(policyReads).toBe(1);
  expect((screen.getByRole('button', { name: '撤销当前授权' }) as HTMLButtonElement).disabled).toBe(true);
  expect(fetcher.mock.calls.filter(([path, init]) => String(path).endsWith('/model-policy/revoke') && init.method === 'POST')).toHaveLength(1);

  fireEvent.click(screen.getByRole('button', { name: '刷新配置与用量' }));
  await screen.findByText('尚未授权。默认没有正预算，也不会自动发送资料或个人记忆。');
  expect(policyReads).toBe(2);
  expect(screen.queryByText(/请刷新授权核对，勿重复撤权/)).toBe(null);
  expect(fetcher.mock.calls.filter(([path, init]) => String(path).endsWith('/model-policy/revoke') && init.method === 'POST')).toHaveLength(1);
});

test('a late reconciliation cannot auto-refresh past an uncertain write warning', async () => {
  const revokeResponse = deferred<Response>(); const reconcileResponse = deferred<Response>();
  const granted = { ...summary, owner_version: 3, grant: { version: 4, active: true, spec } };
  let policyReads = 0; let operationReads = 0;
  const fetcher = chatFetch((path, init) => {
    if (path.endsWith('/model-policy/revoke') && init.method === 'POST') return revokeResponse.promise;
    if (path.endsWith('/model-policy')) return ++policyReads === 1 ? response(granted) : response(summary);
    if (path.endsWith('/model-operations')) return response({ operations: operationReads++ === 0 ? [operation] : [], next_after: null });
    if (path.endsWith('/reconcile') && init.method === 'POST') return reconcileResponse.promise;
  });
  await workspace(); fireEvent.click(screen.getByRole('button', { name: '模型与授权' }));
  fireEvent.click(await screen.findByRole('button', { name: '撤销当前授权' }));
  fireEvent.click(await screen.findByRole('button', { name: `人工核对 ${operation.operation_id}` }));
  fireEvent.change(screen.getByLabelText('核对动作'), { target: { value: 'release_proven_unbilled' } });
  change('核对人', '本机测试核对人'); change('依据与原因（释放须明确未收费证据）', '合成供应商记录明确未收费');
  fireEvent.click(screen.getByLabelText(/我已人工核实上述记录/));
  fireEvent.click(screen.getByRole('button', { name: '提交人工核对' }));
  await waitFor(() => expect(fetcher.mock.calls.some(([path, init]) => String(path).endsWith('/reconcile') && init.method === 'POST')).toBe(true));

  await act(async () => { revokeResponse.reject(new TypeError('synthetic lost receipt')); });
  await screen.findByText(/请刷新授权核对，勿重复撤权/);
  expect(policyReads).toBe(1);

  await act(async () => {
    reconcileResponse.resolve(response({ operation: { ...operation, state: 'settled' } }));
    await new Promise(resolve => setTimeout(resolve, 0));
  });
  expect(policyReads).toBe(1);
  expect(screen.getByText(/请刷新授权核对，勿重复撤权/)).toBeTruthy();
  expect((screen.getByRole('button', { name: '撤销当前授权' }) as HTMLButtonElement).disabled).toBe(true);

  fireEvent.click(screen.getByRole('button', { name: '刷新配置与用量' }));
  await screen.findByText('尚未授权。默认没有正预算，也不会自动发送资料或个人记忆。');
  expect(policyReads).toBe(2);
  expect(screen.queryByText(/请刷新授权核对，勿重复撤权/)).toBe(null);
});

test('explicit authorization defaults empty and converts six decimal USD exactly to microUSD', async () => {
  const fetcher = chatFetch(); await settings();
  expect((screen.getByLabelText('个人记忆') as HTMLInputElement).checked).toBe(false);
  expect((screen.getByLabelText('跨主题月度预算 USD') as HTMLInputElement).value).toBe('');
  expect((screen.getByRole('button', { name: '保存明确授权' }) as HTMLButtonElement).disabled).toBe(true);
  change('跨主题月度预算 USD', '1.000001'); change('本主题预算 USD', '0.500001'); change('单次预算 USD', '0.400001');
  const future = new Date(Date.now() + 86400000);
  const local = new Date(future.getTime() - future.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
  change('授权到期时间（本地时间，31 天内）', local);
  fireEvent.click(screen.getByLabelText('当前问题')); fireEvent.click(screen.getByLabelText('资料证据'));
  expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(0);
  fireEvent.click(screen.getByLabelText(/我同意向上述端点/));
  fireEvent.click(screen.getByRole('button', { name: '保存明确授权' }));
  await waitFor(() => expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(1));
  const body = JSON.parse(String(fetcher.mock.calls.find(([, init]) => init.method === 'POST')![1].body));
  expect(body).toEqual({ expected_owner_version: 0, expected_grant_version: 0, spec: { ...config.profile, provider: 'deepseek', model_id: config.model_id, output_token_limit: 1024, monthly_limit_microusd: 1000001, topic_limit_microusd: 500001, call_limit_microusd: 400001, allowed_data: ['question', 'evidence'], expires_at: new Date(local).toISOString() } });
  expect(body.spec.allowed_data).not.toContain('profile_memory');
});

test('authorization save keeps settings controls locked until the response settles', async () => {
  const saveResponse = deferred<Response>();
  const fetcher = chatFetch((path, init) => path.endsWith('/model-policy') && init.method === 'POST' ? saveResponse.promise : undefined);
  await settings();
  change('跨主题月度预算 USD', '1'); change('本主题预算 USD', '1'); change('单次预算 USD', '1');
  const future = new Date(Date.now() + 86400000);
  const local = new Date(future.getTime() - future.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
  change('授权到期时间（本地时间，31 天内）', local);
  fireEvent.click(screen.getByLabelText('当前问题')); fireEvent.click(screen.getByLabelText('资料证据'));
  fireEvent.click(screen.getByLabelText(/我同意向上述端点/));
  fireEvent.click(screen.getByRole('button', { name: '保存明确授权' }));

  await waitFor(() => expect(fetcher.mock.calls.filter(([path, init]) => String(path).endsWith('/model-policy') && init.method === 'POST')).toHaveLength(1));
  const refresh = screen.getByRole('button', { name: '刷新配置与用量' }) as HTMLButtonElement;
  const save = screen.getByRole('button', { name: '保存明确授权' }) as HTMLButtonElement;
  expect(refresh.disabled).toBe(true);
  expect(save.disabled).toBe(true);
  expect(screen.getByLabelText('跨主题月度预算 USD').matches(':disabled')).toBe(true);
  expect(screen.getByLabelText(/我同意向上述端点/).matches(':disabled')).toBe(true);
  expect(screen.getByText('正在核对配置与授权…')).toBeTruthy();
  fireEvent.click(refresh);
  expect(fetcher.mock.calls.filter(([path]) => path === '/v1/chat/config')).toHaveLength(1);

  const grantSpec = { ...config.profile, provider: 'deepseek', model_id: config.model_id, output_token_limit: 1024, monthly_limit_microusd: 1000000, topic_limit_microusd: 1000000, call_limit_microusd: 1000000, allowed_data: ['question', 'evidence'], expires_at: new Date(local).toISOString() };
  await act(async () => saveResponse.resolve(response({ ...summary, owner_version: 1, grant: { version: 1, active: true, spec: grantSpec } })));
  await waitFor(() => expect(refresh.disabled).toBe(false));
  expect(screen.getByText(/当前授权版本 1/)).toBeTruthy();
});

test.each(['', '0', '0.0000001', '1e-6', '-1', '1.0000001', '1000000.000001', 'NaN', ' 1', '.1'])('USD input %j cannot authorize or silently round', value => { expect(usdToMicro(value)).toBe(null); });
test('decimal conversion retains exact smallest unit and maximum supported budget', () => {
  expect(usdToMicro('0.000001')).toBe(1); expect(usdToMicro('1000000')).toBe(1000000000000);
  expect(microToUsd(1000001)).toBe('1.000001 USD'); expect(microToUsd(null)).toBe('未配置');
});

test('unsafe integer monetary values are unavailable rather than rounded USD', () => {
  for (const amount of [9007199254740992, Infinity, NaN, 1.1, -1]) expect(microToUsd(amount)).toBe('不可用');
  expect(microToUsd(Number.MAX_SAFE_INTEGER)).toBe('9007199254.740991 USD');
});

test('unregistered router config404 is explicit even when policy request also returns404', async () => {
  const fetcher = chatFetch(path => path === '/v1/chat/config' || path.endsWith('/model-policy') || path.endsWith('/model-operations') ? response({ detail: 'Not Found' }, 404) : undefined);
  await workspace(); fireEvent.click(screen.getByRole('button', { name: '模型与授权' }));
  await screen.findByText('聊天尚未启用，请在本机服务端配置后重新连接。');
  expect(screen.queryByRole('button', { name: '保存明确授权' })).toBe(null);
  expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(0);
});

test('a grant with active marker but past deadline is labelled expired on settings read', async () => {
  const fetcher = chatFetch(path => path.endsWith('/model-policy') ? response({ ...summary, grant: { version: 1, active: true, spec: { ...spec, expires_at: new Date(Date.now() - 60_000).toISOString() } } }) : undefined);
  await workspace(); fireEvent.click(screen.getByRole('button', { name: '模型与授权' }));
  await screen.findByText(/当前授权版本 1 · 已到期/);
  expect((screen.getByRole('button', { name: '保存明确授权' }) as HTMLButtonElement).disabled).toBe(true);
  expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(0);
});

test('extreme overrun unsafe JSON numbers render unavailable in summary and operation costs', async () => {
  chatFetch(path => {
    if (path.endsWith('/model-policy')) return response({ ...summary, spent: Number.MAX_SAFE_INTEGER + 1, topic_spent: Number.MAX_SAFE_INTEGER + 1, frozen: true });
    if (path.endsWith('/model-operations')) {
      const raw = JSON.stringify({ operations: [{ ...operation, state: 'settled', overrun: true, actual_microusd: 'UNSAFE_LITERAL' }], next_after: null }).replace('"UNSAFE_LITERAL"', '9007199254740993');
      return new Response(raw, { headers: { 'Content-Type': 'application/json' } });
    }
  });
  await settings();
  await screen.findByText(/预留 .*费用上界估算 不可用/);
  expect(screen.getAllByText('不可用').length).toBeGreaterThan(0);
  expect(document.body.textContent).not.toContain('9007199254.740992');
  expect(screen.getByText(/实际 usage 超过预留边界，账户已冻结/)).toBeTruthy();
});

test('policy revoke sends exact grant version, uncertain receipt requires refresh', async () => {
  const fetcher = chatFetch((path, init) => {
    if (String(path).endsWith('/model-policy')) return response({ ...summary, owner_version: 3, grant: { version: 4, active: true, spec } });
    if (String(path).endsWith('/revoke') && init.method === 'POST') return Promise.reject(new TypeError('synthetic loss'));
  });
  await workspace(); fireEvent.click(screen.getByRole('button', { name: '模型与授权' }));
  fireEvent.click(await screen.findByRole('button', { name: '撤销当前授权' }));
  await screen.findByText(/请刷新授权核对，勿重复撤权/);
  expect((screen.getByRole('button', { name: '撤销当前授权' }) as HTMLButtonElement).disabled).toBe(true);
  const posts = fetcher.mock.calls.filter(([, init]) => init.method === 'POST');
  expect(posts).toHaveLength(1); expect(JSON.parse(String(posts[0][1].body))).toEqual({ expected_grant_version: 4 });
});

test('unknown operation shows reserved estimate labels, excludes private extras and reconciles only explicitly', async () => {
  const fetcher = chatFetch((path, init) => {
    if (String(path).endsWith('/model-operations')) return response({ operations: [{ ...operation, dispatch_token: 'DO_NOT_RENDER_TOKEN', payload: 'DO_NOT_RENDER_PAYLOAD' }], next_after: null });
    if (String(path).endsWith('/reconcile') && init.method === 'POST') return response({ operation: { ...operation, state: 'released' } });
  });
  await settings();
  await screen.findByText(/派发结果未知，仍保留原月预留/);
  expect(document.body.textContent).not.toContain('DO_NOT_RENDER');
  expect(screen.getByText(/费用上界估算 待核对/)).toBeTruthy();
  expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(0);
  fireEvent.click(screen.getByRole('button', { name: `人工核对 ${operation.operation_id}` }));
  change('核对动作', 'release_proven_unbilled'); change('核对人', '本机测试核对人'); change('依据与原因（释放须明确未收费证据）', '合成供应商记录明确未收费');
  expect((screen.getByRole('button', { name: '提交人工核对' }) as HTMLButtonElement).disabled).toBe(true);
  fireEvent.click(screen.getByLabelText(/我已人工核实上述记录/)); fireEvent.click(screen.getByRole('button', { name: '提交人工核对' }));
  await waitFor(() => expect(fetcher.mock.calls.some(([path]) => String(path).endsWith('/reconcile'))).toBe(true));
  const body = JSON.parse(String(fetcher.mock.calls.find(([path]) => String(path).endsWith('/reconcile'))![1].body));
  expect(body).toMatchObject({ action: 'release_proven_unbilled', input_tokens: null, output_tokens: null, actor: '本机测试核对人', reason: '合成供应商记录明确未收费' });
  expect(body.receipt_key).toMatch(/^[a-f\d-]{36}$/);
});

test('settle usage requires real integer counts and uncertain reconcile never repeats', async () => {
  const fetcher = chatFetch((path, init) => {
    if (path.endsWith('/model-operations')) return response({ operations: [operation], next_after: null });
    if (path.endsWith('/reconcile') && init.method === 'POST') return Promise.reject(new TypeError('lost reconciliation receipt'));
  });
  await settings(); fireEvent.click(await screen.findByRole('button', { name: `人工核对 ${operation.operation_id}` }));
  change('核对人', '测试核对人'); change('依据与原因（释放须明确未收费证据）', '真实 usage 的合成核验回执');
  fireEvent.click(screen.getByLabelText(/我已人工核实上述记录/));
  change('已核实输入 token 数', '1.5'); change('已核实输出 token 数', '0');
  expect((screen.getByRole('button', { name: '提交人工核对' }) as HTMLButtonElement).disabled).toBe(true);
  change('已核实输入 token 数', '12'); change('已核实输出 token 数', '5');
  fireEvent.click(screen.getByRole('button', { name: '提交人工核对' }));
  await screen.findByText(/请刷新操作列表核对本次回执/);
  expect((screen.getByRole('button', { name: '提交人工核对' }) as HTMLButtonElement).disabled).toBe(true);
  const posts = fetcher.mock.calls.filter(([, init]) => init.method === 'POST');
  expect(posts).toHaveLength(1);
  expect(JSON.parse(String(posts[0][1].body))).toMatchObject({ action: 'settle_usage', input_tokens: 12, output_tokens: 5 });
});

test.each([[1, '1 小时'], [24, '24 小时'], [168, '7 天']] as const)('expiry shortcut %s hours fills a local minute without authorizing', async (hours, label) => {
  const fetcher = chatFetch(); await settings();
  const field = screen.getByLabelText('授权到期时间（本地时间，31 天内）') as HTMLInputElement;
  expect(field.value).toBe('');
  const before = Date.now(); fireEvent.click(screen.getByRole('button', { name: label }));
  const elapsed = new Date(field.value).getTime() - before;
  expect(elapsed).toBeGreaterThanOrEqual(hours * 3600_000 - 60_000);
  expect(elapsed).toBeLessThanOrEqual(hours * 3600_000 + 1000);
  expect(fetcher.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(0);
  expect((screen.getByRole('button', { name: '保存明确授权' }) as HTMLButtonElement).disabled).toBe(true);
  expect((screen.getByLabelText('当前问题') as HTMLInputElement).checked).toBe(false);
});
