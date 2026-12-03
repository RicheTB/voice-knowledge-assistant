import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, expect, test, vi } from 'vitest';
import { Api } from './api';
import { App } from './App';
import { PrivacyPanel, PrivacyRecovery } from './PrivacyPanel';
import { Workspace } from './Workspace';
import { privacyManifest, privacyPreview, privacyReceipt, privacyRetained, privacySession } from './privacy-contracts';
import type { PrivacyManifest, PrivacyPreview, PrivacyReceipt } from './privacy-contracts';
import { answer, chatFetch, conversation, conversationPath } from './chat-test-utils';
import { connect, deferred, digest, installFetch, response, searchResult, topicA } from './test-utils';

// Node's built-in crypto is used only by these local tests; no @types/node dependency.
const { createHash, webcrypto } = await vi.importActual<{
  webcrypto: Crypto;
  createHash: (algorithm: string) => { update: (text: string, encoding: string) => { digest: (encoding: 'hex') => string } };
}>('node:crypto');

const path = '/v1/topics/topic-a';
const key = '12345678-1234-4234-8234-123456789012';
const instanceId = '22345678-1234-4234-8234-123456789012';
const when = '2026-11-05T00:12:34.123456+00:00';
const preview: PrivacyPreview = { topic_id: 'topic-a', purged: false, confirmation_sha256: digest,
  counts: { sources: 2, conversations: 3, messages: 4, memory_versions: 5, knowledge_proposals: 2, raw_bytes: 1024, pending_tasks: 6 }, retained: privacyRetained };
const receipt = (originalKey = key): PrivacyReceipt => ({ topic_id: 'topic-a', key: originalKey, state: 'purged',
  purged_at: when, retained: privacyRetained, backup_cleanup_required: true });
// Fixed field order is independent of production's generic sorting implementation.
function manifest(originalKey = key, overrides: Partial<PrivacyManifest> = {}): PrivacyManifest {
  const value = { instance_id: instanceId, key: originalKey, owner_id: 'local', purged_at: when,
    schema_version: 1 as const, topic_id: 'topic-a', ...overrides };
  const canonical = { instance_id: value.instance_id, key: value.key, owner_id: value.owner_id,
    purged_at: value.purged_at, schema_version: value.schema_version, topic_id: value.topic_id };
  return { ...canonical, manifest_sha256: createHash('sha256').update(JSON.stringify(canonical), 'utf8').digest('hex') };
}
beforeEach(() => { vi.stubGlobal('crypto', webcrypto); });
const posts = (fetcher: ReturnType<typeof installFetch>) => fetcher.mock.calls.filter(([, init]) => init.method === 'POST');
function mount(api = new Api('synthetic-privacy', () => {}), topicId = 'topic-a') {
  const onStart = vi.fn(), onPurged = vi.fn();
  return { ...render(<PrivacyPanel api={api} topicId={topicId} onStart={onStart} onPurged={onPurged} />), api, onStart, onPurged };
}
async function showPreview() {
  fireEvent.click(screen.getByRole('button', { name: '预览清除范围' }));
  await screen.findByRole('group', { name: '隐私清除预览' });
}
function acknowledge() {
  fireEvent.change(screen.getByLabelText('输入原主题 ID 确认'), { target: { value: 'topic-a' } });
  fireEvent.click(screen.getByLabelText(/我理解外部备份/));
}
async function purge() {
  await showPreview(); acknowledge();
  fireEvent.click(screen.getByRole('button', { name: '不可逆清除整个主题' }));
}
function successfulFetch() {
  return installFetch((url, init) => {
    if (url.endsWith('/privacy-preview')) return response(preview);
    if (url.endsWith('/privacy-purge') && init.method === 'POST') return response(receipt(JSON.parse(String(init.body)).key));
    if (url.includes('/privacy-purge?key=')) return response(receipt(url.split('key=')[1]));
  });
}
function downloads() {
  const create = vi.fn(() => 'blob:synthetic-manifest'), revoke = vi.fn();
  vi.stubGlobal('URL', Object.assign(class extends URL {}, { createObjectURL: create, revokeObjectURL: revoke }));
  const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
  return { create, revoke, click };
}
function recoveryForm(topic = 'topic-a', originalKey = key) {
  fireEvent.click(screen.getByText('手动输入原主题和原恢复键'));
  fireEvent.change(screen.getByLabelText('恢复的原主题 ID'), { target: { value: topic } });
  fireEvent.change(screen.getByLabelText('恢复的原恢复键'), { target: { value: originalKey } });
  fireEvent.click(screen.getByRole('button', { name: '按原身份只读恢复回执' }));
}

test('preview is read-only, shows every purge/retention range, exact topic and backup consent; cancel never posts', async () => {
  const fetcher = successfulFetch(); mount();
  expect(fetcher).not.toHaveBeenCalled(); await showPreview();
  expect(fetcher.mock.calls).toHaveLength(1);
  expect(fetcher.mock.calls[0][0]).toBe(`${path}/privacy-preview`);
  expect(fetcher.mock.calls[0][1].body).toBeUndefined();
  const group = screen.getByRole('group', { name: '隐私清除预览' });
  for (const text of ['原件', '规范文本', '分块', '派生索引', '采集 URL', '临时与历史载荷', '对话正文与事件', '主题记忆和标题',
    '费用审计', '跨主题个人偏好', '最小删除凭据', '外部备份', '原 owner/topic', '1024', '在途任务']) expect(group.textContent).toContain(text);
  const button = screen.getByRole('button', { name: '不可逆清除整个主题' }) as HTMLButtonElement;
  expect(button.disabled).toBe(true);
  fireEvent.change(screen.getByLabelText('输入原主题 ID 确认'), { target: { value: ' topic-a' } });
  fireEvent.click(screen.getByLabelText(/我理解外部备份/)); expect(button.disabled).toBe(true);
  fireEvent.change(screen.getByLabelText('输入原主题 ID 确认'), { target: { value: 'topic-a' } }); expect(button.disabled).toBe(false);
  fireEvent.click(screen.getByLabelText(/我理解外部备份/)); expect(button.disabled).toBe(true);
  fireEvent.click(screen.getByRole('button', { name: '取消隐私清除' }));
  expect(screen.queryByRole('group', { name: '隐私清除预览' })).toBeNull(); expect(posts(fetcher)).toHaveLength(0);
  await showPreview();
  expect((screen.getByLabelText('输入原主题 ID 确认') as HTMLInputElement).value).toBe('');
  expect((screen.getByLabelText(/我理解外部备份/) as HTMLInputElement).checked).toBe(false);
});

test('confirmation records the key before one exact authenticated POST and preserves a content-free receipt across remount', async () => {
  const pending = deferred<Response>();
  const fetcher = installFetch(url => url.endsWith('/privacy-preview') ? response(preview) : pending.promise);
  const mounted = mount(); await purge();
  expect(mounted.onStart).toHaveBeenCalledTimes(1);
  const original = privacySession(mounted.api).attempts.get('topic-a')!;
  expect(screen.getByText(`原恢复键：${original.key}`)).toBeTruthy();
  expect(posts(fetcher)).toHaveLength(1);
  const [url, init] = posts(fetcher)[0];
  expect(url).toBe(`${path}/privacy-purge`);
  expect(JSON.parse(String(init.body))).toEqual({ key: original.key, expected_sha256: digest, confirm_topic_id: 'topic-a', acknowledge_backups: true });
  expect(init.headers).toEqual({ Authorization: 'Bearer synthetic-privacy', 'Content-Type': 'application/json' });
  expect(init.credentials).toBe('omit'); expect(init.redirect).toBe('error'); expect(init.cache).toBe('no-store');
  expect(screen.queryByRole('button', { name: '不可逆清除整个主题' })).toBeNull();
  await act(async () => pending.resolve(response(receipt(original.key))));
  await screen.findByText('主题已清除并永久封存'); expect(mounted.onPurged).toHaveBeenCalledTimes(1);
  mounted.unmount(); mount(mounted.api);
  expect(screen.getByText('主题已清除并永久封存')).toBeTruthy();
  expect(screen.getByRole('button', { name: '下载服务端 privacy-manifest JSON' })).toBeTruthy();
  expect(posts(fetcher)).toHaveLength(1);
});

test.each([0, 404, 409, 502, 503])('outcome %s never replaces preview or POST; explicit remount recovery only GETs the original key', async status => {
  let reads = 0;
  const fetcher = installFetch((url, init) => {
    if (url.endsWith('/privacy-preview')) return response(preview);
    if (init.method === 'POST') {
      if (status === 0) return Promise.reject(new TypeError('offline'));
      if (status === 502) return response({ ...receipt(JSON.parse(String(init.body)).key), topic_id: 'topic-b' });
      return response({ error: { code: status === 409 ? 'version_conflict' : 'not_found' } }, status);
    }
    if (url.includes('/privacy-purge?key=')) {
      reads++; expect(init.body).toBeUndefined();
      return reads === 1 ? response({ error: { code: 'not_found' } }, 404) : response(receipt(url.split('key=')[1]));
    }
  });
  const mounted = mount(); await purge(); await screen.findByText(/保留原主题和原恢复键/);
  const original = JSON.parse(String(posts(fetcher)[0][1].body));
  mounted.unmount(); mount(mounted.api);
  expect(screen.queryByRole('button', { name: '预览清除范围' })).toBeNull();
  expect(fetcher).toHaveBeenCalledTimes(2);
  fireEvent.click(screen.getByRole('button', { name: '仅查询原清除状态' })); await screen.findByText(/尚不能核实原清除记录/);
  expect(screen.queryByRole('button', { name: /下载服务端/ })).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: '仅查询原清除状态' })); await screen.findByText('主题已清除并永久封存');
  expect(posts(fetcher)).toHaveLength(1);
  expect(fetcher.mock.calls.map(([url]) => url)).toEqual([`${path}/privacy-preview`, `${path}/privacy-purge`,
    `${path}/privacy-purge?key=${original.key}`, `${path}/privacy-purge?key=${original.key}`]);
});

test('a timed-out POST keeps identity and does not automatically poll or resubmit', async () => {
  vi.useFakeTimers(); const pending = deferred<Response>();
  const fetcher = installFetch(url => url.endsWith('/privacy-preview') ? response(preview) : pending.promise);
  mount(); fireEvent.click(screen.getByRole('button', { name: '预览清除范围' }));
  await act(async () => {}); acknowledge(); fireEvent.click(screen.getByRole('button', { name: '不可逆清除整个主题' }));
  await act(async () => {
    await vi.advanceTimersByTimeAsync(45_000);
    expect(posts(fetcher)[0][1].signal?.aborted).toBe(true);
    pending.resolve(response(receipt(JSON.parse(String(posts(fetcher)[0][1].body)).key)));
  });
  expect(screen.getByText(/保留原主题和原恢复键/).textContent).toContain('请求超时');
  expect(fetcher).toHaveBeenCalledTimes(2); expect(posts(fetcher)).toHaveLength(1);
});

test.each(['topic', 'connection'])('late POST receipt is isolated across %s changes without relying on a keyed parent', async change => {
  const pending = deferred<Response>();
  const fetcher = installFetch(url => url.endsWith('/privacy-preview') ? response(preview) : pending.promise);
  const mounted = mount(); await purge();
  const originalKey = JSON.parse(String(posts(fetcher)[0][1].body)).key;
  const nextApi = change === 'connection' ? new Api('other-token', () => {}) : mounted.api;
  const onPurged = vi.fn();
  mounted.rerender(<PrivacyPanel api={nextApi} topicId={change === 'topic' ? 'topic-b' : 'topic-a'} onStart={() => {}} onPurged={onPurged} />);
  expect(posts(fetcher)[0][1].signal?.aborted).toBe(true);
  await act(async () => pending.resolve(response(receipt(originalKey))));
  expect(screen.queryByText('主题已清除并永久封存')).toBeNull();
  expect(screen.queryByText(`原恢复键：${originalKey}`)).toBeNull(); expect(onPurged).not.toHaveBeenCalled();
  expect(privacySession(mounted.api).attempts.get('topic-a')?.receipt).toBeNull();
  if (change === 'connection') expect(privacySession(nextApi).attempts.size).toBe(0);
});

test('late preview cannot leak into another topic or retain old confirmation', async () => {
  const pending = deferred<Response>(); const fetcher = installFetch(() => pending.promise);
  const mounted = mount(); fireEvent.click(screen.getByRole('button', { name: '预览清除范围' }));
  mounted.rerender(<PrivacyPanel api={mounted.api} topicId="topic-b" onStart={() => {}} onPurged={() => {}} />);
  expect(fetcher.mock.calls[0][1].signal?.aborted).toBe(true);
  await act(async () => pending.resolve(response(preview)));
  expect(screen.queryByRole('group', { name: '隐私清除预览' })).toBeNull();
  expect((screen.getByLabelText('恢复的原主题 ID') as HTMLInputElement).value).toBe('topic-b');
});

test('fresh connection recovers a hidden topic by manually supplied original identity using GET only', async () => {
  const fetcher = installFetch(url => url === `${path}/privacy-purge?key=${key}` ? response(receipt()) : undefined);
  const onStart = vi.fn(), onPurged = vi.fn();
  render(<PrivacyRecovery api={new Api('fresh-connection', () => {})} onStart={onStart} onPurged={onPurged} />);
  expect(fetcher).not.toHaveBeenCalled(); recoveryForm();
  await screen.findByText('主题已清除并永久封存');
  expect(fetcher).toHaveBeenCalledTimes(1); expect(posts(fetcher)).toHaveLength(0);
  expect(screen.getByText(`原恢复键：${key}`)).toBeTruthy();
  expect(onStart).toHaveBeenCalledExactlyOnceWith('topic-a'); expect(onPurged).toHaveBeenCalledExactlyOnceWith('topic-a');
});

test('download is explicit, follows a valid receipt, verifies real WebCrypto digest and exports the exact server manifest', async () => {
  let originalKey = '';
  const fetcher = installFetch((url, init) => {
    if (url.endsWith('/privacy-preview')) return response(preview);
    if (init.method === 'POST') { originalKey = JSON.parse(String(init.body)).key; return response(receipt(originalKey)); }
    if (url.endsWith('/privacy-manifest')) return response(manifest(originalKey));
  });
  const exported = downloads(); mount();
  expect(screen.queryByRole('button', { name: /下载服务端/ })).toBeNull();
  await purge(); await screen.findByText('主题已清除并永久封存');
  const button = screen.getByRole('button', { name: /下载服务端/ }) as HTMLButtonElement;
  expect(button.disabled).toBe(true); expect(exported.create).not.toHaveBeenCalled();
  fireEvent.change(screen.getByLabelText('预期 owner ID（本机服务端配置）'), { target: { value: 'local' } });
  fireEvent.click(button);
  await waitFor(() => expect(exported.click).toHaveBeenCalledTimes(1));
  expect(exported.create).toHaveBeenCalledTimes(1); expect(exported.revoke).toHaveBeenCalledWith('blob:synthetic-manifest');
  const blob = exported.create.mock.calls[0] as unknown as [Blob];
  const text = await new Promise<string>(resolve => { const reader = new FileReader(); reader.onload = () => resolve(String(reader.result)); reader.readAsText(blob[0]); });
  expect(JSON.parse(text)).toEqual(manifest(originalKey));
  expect((exported.click.mock.instances[0] as HTMLAnchorElement).download).toBe(`privacy-manifest-topic-a-${originalKey}.json`);
  expect(fetcher.mock.calls.map(([url]) => url)).toEqual([`${path}/privacy-preview`, `${path}/privacy-purge`, `${path}/privacy-manifest`]);
});

test.each(['owner', 'topic', 'key', 'instance', 'date', 'digest', 'extra'])('manifest %s mismatch cannot download, even with an otherwise valid signature', async fault => {
  let value = manifest();
  if (fault === 'owner') value = manifest(key, { owner_id: 'other-owner' });
  if (fault === 'topic') value = manifest(key, { topic_id: 'topic-b' });
  if (fault === 'key') value = manifest(instanceId);
  if (fault === 'instance') value = manifest(key, { instance_id: key });
  if (fault === 'date') value = manifest(key, { purged_at: '2026-11-05T00:12:34.123456Z' });
  if (fault === 'digest') value = { ...value, manifest_sha256: digest };
  if (fault === 'extra') value = { ...value, unexpected: 'body' } as PrivacyManifest;
  const exported = downloads();
  const fetcher = installFetch(url => url.endsWith('/privacy-manifest') ? response(value) : response(receipt()));
  render(<PrivacyRecovery api={new Api('synthetic', () => {})} />); recoveryForm();
  await screen.findByText('主题已清除并永久封存');
  fireEvent.change(screen.getByLabelText('预期 owner ID（本机服务端配置）'), { target: { value: 'local' } });
  fireEvent.change(screen.getByLabelText('预期实例 ID（如已知）'), { target: { value: instanceId } });
  fireEvent.click(screen.getByRole('button', { name: /下载服务端/ }));
  await screen.findByRole('alert'); expect(exported.create).not.toHaveBeenCalled(); expect(exported.click).not.toHaveBeenCalled();
  expect(posts(fetcher)).toHaveLength(0);
});

test('invalid recovery receipt never enables manifest fetch or download', async () => {
  const exported = downloads(); const fetcher = installFetch(() => response({ ...receipt(), backup_cleanup_required: false }));
  render(<PrivacyRecovery api={new Api('synthetic', () => {})} />); recoveryForm();
  await screen.findByText(/尚不能核实原清除记录/);
  expect(screen.queryByRole('button', { name: /下载服务端/ })).toBeNull(); expect(exported.create).not.toHaveBeenCalled();
  expect(fetcher).toHaveBeenCalledTimes(1);
});

test('late manifest fetch and digest cannot download into another connection', async () => {
  const pending = deferred<Response>(), exported = downloads();
  const fetcher = installFetch(url => url.endsWith('/privacy-manifest') ? pending.promise : response(receipt()));
  const mounted = render(<PrivacyRecovery api={new Api('old', () => {})} />); recoveryForm();
  await screen.findByText('主题已清除并永久封存');
  fireEvent.change(screen.getByLabelText('预期 owner ID（本机服务端配置）'), { target: { value: 'local' } });
  fireEvent.click(screen.getByRole('button', { name: /下载服务端/ }));
  mounted.rerender(<PrivacyRecovery api={new Api('new', () => {})} />);
  expect(fetcher.mock.calls.at(-1)![1].signal?.aborted).toBe(true);
  await act(async () => pending.resolve(response(manifest())));
  expect(exported.create).not.toHaveBeenCalled(); expect(screen.queryByText('主题已清除并永久封存')).toBeNull();
});

test('a digest completing after topic replacement cannot create a download', async () => {
  const pending = deferred<ArrayBuffer>(), exported = downloads();
  const digestCall = vi.spyOn(webcrypto.subtle, 'digest').mockImplementation(() => pending.promise);
  installFetch(url => url.endsWith('/privacy-manifest') ? response(manifest()) : response(receipt()));
  const api = new Api('synthetic', () => {});
  const mounted = mount(api); recoveryForm(); await screen.findByText('主题已清除并永久封存');
  fireEvent.change(screen.getByLabelText('预期 owner ID（本机服务端配置）'), { target: { value: 'local' } });
  fireEvent.click(screen.getByRole('button', { name: /下载服务端/ }));
  await waitFor(() => expect(digestCall).toHaveBeenCalledTimes(1));
  mounted.rerender(<PrivacyPanel api={api} topicId="topic-b" onStart={() => {}} onPurged={() => {}} />);
  const bytes = new Uint8Array(manifest().manifest_sha256.match(/../g)!.map(value => parseInt(value, 16)));
  await act(async () => pending.resolve(bytes.buffer));
  expect(exported.create).not.toHaveBeenCalled(); expect(exported.click).not.toHaveBeenCalled();
});

test('the current connection never replaces a remembered topic key with a manually entered different key', async () => {
  const fetcher = successfulFetch(); const mounted = mount(); await purge(); await screen.findByText('主题已清除并永久封存');
  const originalKey = privacySession(mounted.api).attempts.get('topic-a')!.key;
  recoveryForm('topic-a', instanceId);
  await screen.findByText('此连接已保留该主题的原恢复键，请使用原键查询。');
  expect(privacySession(mounted.api).attempts.get('topic-a')!.key).toBe(originalKey);
  expect(fetcher).toHaveBeenCalledTimes(2); expect(posts(fetcher)).toHaveLength(1);
});

test('strict response validators reject extra fields, identities, enums, unsafe counts, dates and inconsistent receipts', async () => {
  for (const value of [null, [], { ...preview, extra: 1 }, { ...preview, topic_id: 'topic-b' }, { ...preview, purged: 'false' },
    { ...preview, confirmation_sha256: 'A'.repeat(64) }, { ...preview, retained: [...privacyRetained, 'text'] },
    { ...preview, retained: [...privacyRetained].reverse() }, { ...preview, retained: privacyRetained.slice(1) },
    { ...preview, counts: { ...preview.counts, extra: 0 } }, ...[-1, 1.5, Number.MAX_SAFE_INTEGER + 1, '2', null].map(sources => ({ ...preview, counts: { ...preview.counts, sources } }))]) {
    expect(() => privacyPreview(value, 'topic-a')).toThrow('invalid_response');
  }
  for (const value of [null, { ...receipt(), extra: true }, { ...receipt(), topic_id: 'topic-b' }, { ...receipt(), key: instanceId },
    { ...receipt(), state: 'complete' }, { ...receipt(), backup_cleanup_required: 1 }, { ...receipt(), retained: [] },
    ...['yesterday', '2026-02-30T00:00:00Z', '2026-11-05', '2026-11-05T25:00:00Z'].map(purged_at => ({ ...receipt(), purged_at }))]) {
    expect(() => privacyReceipt(value, 'topic-a', key)).toThrow('invalid_response');
  }
  expect(() => privacyReceipt({ ...receipt(), purged_at: '2026-11-05T00:12:34Z' }, 'topic-a', key, receipt())).toThrow('invalid_response');
  expect(privacyPreview(preview, 'topic-a')).toEqual(preview);
  expect(privacyReceipt(receipt(), 'topic-a', key)).toEqual(receipt());
  expect(await privacyManifest(manifest(), receipt(), 'local', instanceId)).toEqual(manifest());
  for (const value of [{ ...manifest(), schema_version: 2 }, { ...manifest(), instance_id: 'invalid' }, { ...manifest(), manifest_sha256: 'F'.repeat(64) }]) {
    await expect(privacyManifest(value, receipt(), 'local')).rejects.toThrow('invalid_response');
  }
  vi.stubGlobal('crypto', { randomUUID: () => key });
  await expect(privacyManifest(manifest(), receipt(), 'local')).rejects.toThrow('invalid_response');
});

test('an already-purged preview offers only explicit original-key recovery', async () => {
  const fetcher = installFetch(() => response({ ...preview, purged: true })); mount(); await showPreview();
  expect(screen.queryByRole('button', { name: '不可逆清除整个主题' })).toBeNull();
  expect(screen.getByText(/此主题已封存/)).toBeTruthy(); expect(posts(fetcher)).toHaveLength(0);
});

test.each(['search', 'resolve'])('privacy view clears old %s, aborts pending work and keeps receipt reachable after directory hides the topic', async mode => {
  const late = deferred<Response>(); let purgedTopic = false;
  const fetcher = installFetch((url, init) => {
    if (url === '/v1/topics' && purgedTopic) return response({ topics: [], next_after: null });
    if (url.endsWith('/search')) return mode === 'search' ? late.promise : response(searchResult);
    if (url.endsWith('/resolve')) return late.promise;
    if (url.endsWith('/privacy-preview')) return response(preview);
    if (init.method === 'POST' && url.endsWith('/privacy-purge')) { purgedTopic = true; return response(receipt(JSON.parse(String(init.body)).key)); }
  });
  render(<App />); connect(); fireEvent.click(await screen.findByRole('button', { name: /主题甲/ }));
  fireEvent.change(await screen.findByLabelText('检索内容'), { target: { value: '合成问题' } });
  fireEvent.click(screen.getByRole('button', { name: /检索候选/ }));
  if (mode === 'resolve') { await screen.findByText('合成原文'); fireEvent.click(screen.getByRole('button', { name: '核验并选用此证据' })); }
  fireEvent.click(screen.getByRole('button', { name: '主题隐私清除' }));
  expect(screen.queryByText('合成原文')).toBeNull();
  expect(fetcher.mock.calls.find(([url]) => String(url).endsWith(`/${mode}`))![1].signal?.aborted).toBe(true);
  await act(async () => late.resolve(response(searchResult)));
  expect(screen.queryByText('合成原文')).toBeNull();
  await purge(); await screen.findByText('主题已清除并永久封存');
  await waitFor(() => expect(screen.queryByRole('button', { name: /主题甲/ })).toBeNull());
  expect(screen.getByRole('button', { name: /下载服务端/ })).toBeTruthy();
  expect((screen.getByRole('button', { name: '资料与检索' }) as HTMLButtonElement).disabled).toBe(true);
  expect(screen.queryByRole('heading', { name: '主题甲' })).toBeNull();
  expect(posts(fetcher).filter(([url]) => String(url).endsWith('/privacy-purge'))).toHaveLength(1);
});

test('switching to privacy clears displayed conversation content and aborts late history', async () => {
  const late = deferred<Response>(); let history = 0;
  const fetcher = chatFetch(url => {
    if (url.includes('/history')) { history++; return history === 1 ? response({ conversation, messages: Array.from({ length: 50 }, (_, i) =>
      ({ seq: i + 1, response_id: answer.response_id, role: 'assistant', text: i === 0 ? '合成旧会话正文' : `旧正文 ${i + 1}` })),
    next_after: 50 }) : late.promise; }
  });
  render(<App />); connect(); fireEvent.click(await screen.findByRole('button', { name: /主题甲/ }));
  fireEvent.click(screen.getByRole('button', { name: '会话与聊天' }));
  fireEvent.click(await screen.findByRole('button', { name: conversation.title }));
  fireEvent.click(await screen.findByText('会话历史（审计记录，引用未作当前核验）'));
  await screen.findByText('合成旧会话正文');
  fireEvent.click(screen.getByRole('button', { name: '加载更多历史' }));
  expect(screen.getByText('合成旧会话正文')).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: '主题隐私清除' }));
  expect(fetcher.mock.calls.find(([url]) => url === `${conversationPath}/history?after=50`)![1].signal?.aborted).toBe(true);
  await act(async () => late.resolve(response({ conversation, messages: [{ seq: 51, response_id: answer.response_id, role: 'assistant', text: '迟到旧会话正文' }], next_after: null })));
  expect(screen.queryByText('合成旧会话正文')).toBeNull();
  expect(screen.queryByText('迟到旧会话正文')).toBeNull();
  expect(screen.queryByRole('heading', { name: conversation.title })).toBeNull();
});

test('Workspace resets state immediately on topic/token replacement and honors persisted privacy lock', async () => {
  successfulFetch(); const api = new Api('first', () => {}), onFactsChanged = vi.fn();
  const props = { api, topic: topicA, recoveryKey: '', rememberKey: () => {}, onFactsChanged };
  const mounted = render(<Workspace {...props} />);
  fireEvent.click(screen.getByRole('button', { name: '主题隐私清除' })); await purge();
  await screen.findByText('主题已清除并永久封存');
  mounted.rerender(<Workspace {...props} api={new Api('second', () => {})} />);
  expect(screen.queryByText('主题已清除并永久封存')).toBeNull();
  expect(screen.getByLabelText('检索内容')).toBeTruthy();
  mounted.rerender(<Workspace {...props} />);
  expect(screen.getByText('主题已清除并永久封存')).toBeTruthy();
  expect(screen.queryByLabelText('检索内容')).toBeNull();
});
