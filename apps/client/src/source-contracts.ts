import { ApiError, errorMessage } from './api';
import { identifier } from './contracts';
import type { Job } from './contracts';

export const uploadLimit = 20 * 1024 * 1024;
export const mediaTypes = ['text/plain', 'text/markdown', 'text/html', 'application/pdf'] as const;
export type MediaType = typeof mediaTypes[number];
export const collectionErrorCodes = [
  'invalid_source', 'unsupported_media', 'no_text', 'encrypted_pdf', 'page_limit', 'content_limit',
  'parse_failed', 'invalid_url', 'host_denied', 'address_denied', 'redirect_limit', 'attempt_limit',
  'byte_limit', 'timeout', 'fetch_failed', 'resource_limit', 'monitor_failed', 'snapshot_stale',
  'authorization_required', 'cancelled', 'lease_expired',
] as const;
export type CollectionErrorCode = typeof collectionErrorCodes[number];
export type CollectionPolicy = {
  mode: 'local_only' | 'progressive'; allowed_hosts: string[]; revision: number;
  expires_at: string | null; network_authorized: boolean; max_sources: 5; max_requests: 20;
  run_seconds: 600; search_provider: 'not_configured';
};
export const gapKinds = {
  missing_evidence: '缺少相关证据', stale_evidence: '资料可能过时', conflicting_evidence: '资料存在冲突',
} as const;
export type Supplement = {
  question: string; gap_kind: keyof typeof gapKinds; request_limit: number; run_seconds: number;
};
export type CollectionJob = {
  task_id: string; state: Job['state'];
  phase: 'queued' | 'running' | 'failed' | 'cancelled' | 'index_queued' | 'index_running' | 'index_failed' | 'index_cancelled' | 'index_stale' | 'complete' | 'no_new_information';
  request_count: number; error_code: CollectionErrorCode | null; source_ids: string[]; index: Job | null;
  supplement?: Supplement | null;
};
export type Provenance = {
  raw_sha256: string; raw_size: number; media_type: MediaType; original_uri: string; resolved_uri: string;
  fetched_at: string; title: string; page_count: number | null; parser_version: string; version_sha256: string;
};
type ObjectValue = Record<string, unknown>;
const object = (value: unknown): value is ObjectValue => !!value && typeof value === 'object' && !Array.isArray(value);
const exact = (value: ObjectValue, keys: string[]) => Object.keys(value).length === keys.length && keys.every(key => Object.hasOwn(value, key));
const text = (value: unknown, limit: number): value is string => typeof value === 'string' && value.length <= limit;
const id = (value: unknown): value is string => typeof value === 'string' && identifier.test(value);
const uuid = (value: unknown): value is string => typeof value === 'string' && /^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(value);
const hash = (value: unknown): value is string => typeof value === 'string' && /^[0-9a-f]{64}$/.test(value);
const integer = (value: unknown, min = 0, max = Number.MAX_SAFE_INTEGER): value is number => typeof value === 'number' && Number.isSafeInteger(value) && value >= min && value <= max;
const date = (value: unknown): value is string => text(value, 64) && /^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?(?:Z|[+-]\d\d:\d\d)$/.test(value) && Number.isFinite(Date.parse(value));
const importCodes = ['encoding_failed', 'resource_limit', 'monitor_failed', 'snapshot_stale', 'input_invalid', 'index_failed', 'cancelled', 'retry_exhausted'] as const;
export type ImportJobErrorCode = typeof importCodes[number];
const code = (value: unknown) => value === null || typeof value === 'string' && /^[a-z][a-z0-9_]{0,63}$/.test(value);
const collectionCode = (value: unknown) => value === null || typeof value === 'string' && (collectionErrorCodes as readonly string[]).includes(value);
const states = ['queued', 'running', 'succeeded', 'failed', 'cancelled'];
const list = <T,>(value: unknown, check: (v: unknown) => v is T, min: number, max: number): value is T[] => Array.isArray(value) && value.length >= min && value.length <= max && value.every(check);

/** Canonical exact host only, never a URL, wildcard, port or IP literal. */
function normalizeHost(value: string, requireDomainDot: boolean): string | null {
  if (!value || value !== value.trim() || /[\s/:?#@\\*%\x00-\x1f\x7f]/.test(value)) return null;
  try {
    const host = new URL(`https://${value}`).hostname;
    if (host.length > 253 || (requireDomainDot && !host.includes('.')) || host === 'localhost' || host.endsWith('.') || host.endsWith('.localhost') || /^\d+$/.test(host.split('.').pop()!) || !host.split('.').every(label => /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/.test(label))) return null;
    return host;
  } catch { return null; }
}
export function canonicalHost(value: string): string | null { return normalizeHost(value, true); }
// Read older API-created policies with a single-label host so users can inspect and revoke them.
function decodePunycode(value: string): string | null {
  const output: number[] = [];
  const delimiter = value.lastIndexOf('-');
  let index = 0;
  if (delimiter >= 0) {
    for (const char of value.slice(0, delimiter)) {
      if (char.codePointAt(0)! >= 0x80) return null;
      output.push(char.codePointAt(0)!);
    }
    index = delimiter + 1;
  }
  let n = 128; let insertion = 0; let bias = 72;
  const digit = (code: number) => code >= 97 && code <= 122 ? code - 97 : code >= 48 && code <= 57 ? code - 22 : -1;
  while (index < value.length) {
    const oldInsertion = insertion; let weight = 1;
    for (let k = 36; ; k += 36) {
      if (index >= value.length) return null;
      const decodedDigit = digit(value.charCodeAt(index++));
      if (decodedDigit < 0 || decodedDigit > Math.floor((Number.MAX_SAFE_INTEGER - insertion) / weight)) return null;
      insertion += decodedDigit * weight;
      const threshold = k <= bias ? 1 : k >= bias + 26 ? 26 : k - bias;
      if (decodedDigit < threshold) break;
      const factor = 36 - threshold;
      if (weight > Math.floor(Number.MAX_SAFE_INTEGER / factor)) return null;
      weight *= factor;
    }
    const points = output.length + 1;
    let delta = Math.floor((insertion - oldInsertion) / (oldInsertion === 0 ? 700 : 2));
    delta += Math.floor(delta / points);
    let k = 0;
    while (delta > 455) { delta = Math.floor(delta / 35); k += 36; }
    bias = k + Math.floor(36 * delta / (delta + 38));
    n += Math.floor(insertion / points);
    insertion %= points;
    if (n > 0x10ffff || n >= 0xd800 && n <= 0xdfff) return null;
    output.splice(insertion, 0, n);
    insertion++;
  }
  try { return String.fromCodePoint(...output); } catch { return null; }
}
function encodePunycode(value: string): string | null {
  const input = Array.from(value, char => char.codePointAt(0)!);
  const output = input.filter(point => point < 0x80).map(point => String.fromCodePoint(point));
  const basic = output.length;
  let handled = basic;
  if (basic && handled < input.length) output.push('-');
  let n = 128; let delta = 0; let bias = 72;
  const digit = (value: number) => String.fromCharCode(value < 26 ? value + 97 : value - 26 + 48);
  const adapt = (initial: number, points: number, first: boolean) => {
    let value = Math.floor(initial / (first ? 700 : 2));
    value += Math.floor(value / points);
    let k = 0;
    while (value > 455) { value = Math.floor(value / 35); k += 36; }
    return k + Math.floor(36 * value / (value + 38));
  };
  while (handled < input.length) {
    const next = Math.min(...input.filter(point => point >= n));
    const step = next - n;
    if (!Number.isFinite(next) || step > Math.floor((Number.MAX_SAFE_INTEGER - delta) / (handled + 1))) return null;
    delta += step * (handled + 1); n = next;
    for (const point of input) {
      if (point < n) {
        if (delta === Number.MAX_SAFE_INTEGER) return null;
        delta++;
      }
      if (point !== n) continue;
      let quotient = delta;
      for (let k = 36; ; k += 36) {
        const threshold = k <= bias ? 1 : k >= bias + 26 ? 26 : k - bias;
        if (quotient < threshold) break;
        const radix = 36 - threshold;
        output.push(digit(threshold + (quotient - threshold) % radix));
        quotient = Math.floor((quotient - threshold) / radix);
      }
      output.push(digit(quotient));
      bias = adapt(delta, handled + 1, handled === basic);
      delta = 0; handled++;
    }
    if (delta === Number.MAX_SAFE_INTEGER || n === 0x10ffff) return null;
    delta++; n++;
  }
  return output.join('');
}
const canonicalPolicyHost = (value: string) => {
  // Stored policies are already canonical ASCII DNS names. Avoid WHATWG URL
  // parsing here: it treats numeric-looking labels such as 0xface as IPv4.
  if (!value || value !== value.toLowerCase() || value.length > 253 || value.endsWith('.') ||
      value === 'localhost' || value.endsWith('.localhost') || /[\s/:?#@\\*%\x00-\x1f\x7f-\x9f]/.test(value)) return null;
  const labels = value.split('.');
  if (!labels.every(label => /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/.test(label)) || /^\d+$/.test(labels.at(-1)!)) return null;
  for (const label of labels) {
    if (!label.startsWith('xn--')) continue;
    try {
      const decoded = decodePunycode(label.slice(4));
      if (!decoded) return null;
      // Match Python's built-in IDNA2003 round trip used by the API. In
      // particular, it maps sharp-s/final-sigma and removes nameprep B.1 chars.
      const idna2003 = decoded.replace(/[\u00ad\u034f\u1806\u180b-\u180d\u200b-\u200d\u2060\ufe00-\ufe0f\ufeff\u{e0100}-\u{e01ef}]/gu, '')
        .normalize('NFKC').toLowerCase().replace(/ß/g, 'ss').replace(/ς/g, 'σ');
      if (!idna2003 || idna2003.includes('.') || /[\p{Cc}\p{Cf}\p{Cn}\p{Co}\p{Cs}\p{Zl}\p{Zp}]/u.test(idna2003)) return null;
      const codePoints = Array.from(idna2003, char => char.codePointAt(0)!);
      const roundTrip = codePoints.every(point => point < 0x80) ? idna2003 : `xn--${encodePunycode(idna2003) ?? ''}`;
      if (roundTrip !== label || roundTrip.length > 63) return null;
    } catch { return null; }
  }
  return value;
};
export function parseAllowedHosts(value: string): string[] | null {
  const lines = value.trim() ? value.trim().split(/\r?\n/).map(line => canonicalHost(line.trim())) : [];
  if (lines.length < 1 || lines.length > 20 || !lines.every((host): host is string => host !== null) || new Set(lines).size !== lines.length) return null;
  return lines;
}
export function specifiedUrl(value: string): string | null {
  if (value.length > 2048 || !/^https:\/\//i.test(value) || /[\s\\\x00-\x1f\x7f-\x9f]/.test(value) || /[:@]/.test(value.slice(8).split(/[/?#]/)[0])) return null;
  try {
    const url = new URL(value);
    if (url.protocol !== 'https:' || url.username || url.password || value.includes('#') || url.port || !canonicalHost(url.hostname)) return null;
    return url.hostname;
  } catch { return null; }
}
export function parseTargets(value: string): { source_id: string; url: string }[] | null {
  const lines = value.trim().split(/\r?\n/);
  if (lines.length < 1 || lines.length > 5) return null;
  const targets = lines.map(line => line.trim().split(/\s+/));
  if (!targets.every(parts => parts.length === 2 && identifier.test(parts[0]) && specifiedUrl(parts[1]))) return null;
  if (new Set(targets.map(parts => parts[0])).size !== targets.length) return null;
  return targets.map(([source_id, url]) => ({ source_id, url }));
}
// Match Python's Unicode whitespace trim; JS trim also removes the non-space BOM.
export const trimSupplementQuestion = (value: string) => value.replace(/^\p{White_Space}+|\p{White_Space}+$/gu, '');
export function validSupplementQuestion(value: string): boolean {
  const trimmed = trimSupplementQuestion(value);
  return trimmed.length > 0 && Array.from(trimmed).length <= 2000 && new TextEncoder().encode(trimmed).length <= 8192 && !/[\p{Cc}\p{Cs}]/u.test(value);
}
/** Match the server's URL spelling without WHATWG path/dot-segment rewriting. */
export function canonicalSupplementUrl(value: string): string | null {
  if (!specifiedUrl(value) || /%(?![\da-f]{2})/i.test(value) || /\p{Cs}/u.test(value)) return null;
  const parts = /^https:\/\/([^/?]+)([^?]*)(?:\?(.*))?$/i.exec(value);
  if (!parts) return null;
  const quote = (part: string, query = false) => Array.from(part, char =>
    /^[A-Za-z0-9/%:@!$&'()*+,;=._~-]$/.test(char) || query && char === '?' ? char : encodeURIComponent(char)).join('');
  const query = parts[3] ? `?${quote(parts[3], true)}` : '';
  const canonical = `https://${specifiedUrl(value)}${quote(parts[2] || '/')}${query}`;
  return canonical.length <= 2048 ? canonical : null;
}
export function parseSupplementUrls(value: string): string[] | null {
  const lines = value.trim().split(/\r?\n/);
  if (lines.length < 1 || lines.length > 5) return null;
  const urls = lines.map(line => canonicalSupplementUrl(line.trim()));
  return urls.every((url): url is string => url !== null) && new Set(urls).size === urls.length ? urls : null;
}
export function isSupplement(value: unknown): value is Supplement {
  return object(value) && exact(value, ['question', 'gap_kind', 'request_limit', 'run_seconds']) &&
    typeof value.question === 'string' && value.question === trimSupplementQuestion(value.question) && validSupplementQuestion(value.question) &&
    typeof value.gap_kind === 'string' && Object.hasOwn(gapKinds, value.gap_kind) &&
    integer(value.request_limit, 1, 20) && integer(value.run_seconds, 30, 600);
}
export function fileMedia(file: File): MediaType | null {
  const extension = file.name.split('.').pop()?.toLowerCase();
  return ({ txt: 'text/plain', md: 'text/markdown', markdown: 'text/markdown', html: 'text/html', htm: 'text/html', pdf: 'application/pdf' } as Record<string, MediaType>)[extension ?? ''] ?? null;
}
export function isPolicy(value: unknown): value is CollectionPolicy {
  if (!object(value) || !exact(value, ['mode', 'allowed_hosts', 'revision', 'expires_at', 'network_authorized', 'max_sources', 'max_requests', 'run_seconds', 'search_provider'])) return false;
  if (!integer(value.revision, 1) || typeof value.network_authorized !== 'boolean' || value.max_sources !== 5 || value.max_requests !== 20 || value.run_seconds !== 600 || value.search_provider !== 'not_configured') return false;
  if (!list(value.allowed_hosts, (v): v is string => typeof v === 'string' && canonicalPolicyHost(v) === v, 0, 20) || new Set(value.allowed_hosts).size !== value.allowed_hosts.length) return false;
  if (value.mode === 'local_only') return value.allowed_hosts.length === 0 && value.expires_at === null && value.network_authorized === false;
  return value.mode === 'progressive' && value.allowed_hosts.length >= 1 && date(value.expires_at);
}
function isInput(value: unknown): value is Job['inputs'][number] {
  return object(value) && exact(value, ['source_id', 'raw_sha256', 'raw_size', 'version_sha256']) && id(value.source_id) && hash(value.raw_sha256) && integer(value.raw_size, 1, 65536) && hash(value.version_sha256);
}
export function isImportJob(value: unknown): value is Job {
  if (!object(value) || !exact(value, ['task_id', 'state', 'attempts', 'owner_id', 'scope_id', 'profile_id', 'base_data_revision', 'base_index_revision', 'result_generation_id', 'result_index_revision', 'result_current', 'error_code', 'inputs'])) return false;
  if (!uuid(value.task_id) || typeof value.state !== 'string' || !states.includes(value.state) || !integer(value.attempts) || !id(value.owner_id) || !id(value.scope_id) || !text(value.profile_id, 512) || !value.profile_id || !integer(value.base_data_revision) || !integer(value.base_index_revision)) return false;
  if (!(value.result_generation_id === null || uuid(value.result_generation_id)) || !(value.result_index_revision === null || integer(value.result_index_revision)) || typeof value.result_current !== 'boolean' || !code(value.error_code) || !list(value.inputs, isInput, 1, 16)) return false;
  if (new Set(value.inputs.map(input => input.source_id)).size !== value.inputs.length) return false;
  if (value.state === 'succeeded') return uuid(value.result_generation_id) && integer(value.result_index_revision);
  return !value.result_current && value.result_generation_id === null && value.result_index_revision === null;
}
export function isCollectionJob(value: unknown): value is CollectionJob {
  if (!object(value) || !exact(value, ['task_id', 'state', 'phase', 'request_count', 'error_code', 'source_ids', 'index', ...(Object.hasOwn(value, 'supplement') ? ['supplement'] : [])]) || !uuid(value.task_id) || typeof value.state !== 'string' || !states.includes(value.state) || !integer(value.request_count, 0, 20) || !collectionCode(value.error_code) || !list(value.source_ids, id, 1, 5) || new Set(value.source_ids).size !== value.source_ids.length) return false;
  if (Object.hasOwn(value, 'supplement') && value.supplement !== null && !isSupplement(value.supplement)) return false;
  const supplement = value.supplement;
  if (supplement != null && (!isSupplement(supplement) || value.request_count > supplement.request_limit || value.source_ids.length > supplement.request_limit || !value.source_ids.every(source => /^web-[0-9a-f]{64}$/.test(source)))) return false;
  if (value.index === null) {
    if (value.phase === 'no_new_information' || value.phase === 'index_stale') return supplement != null && value.state === 'succeeded' && value.error_code === null;
    return value.state !== 'succeeded' && value.phase === value.state;
  }
  const index = value.index;
  if (value.state !== 'succeeded' || !isImportJob(index)) return false;
  const phase = index.state === 'succeeded' ? (index.result_current ? 'complete' : 'index_stale') : `index_${index.state}`;
  return value.phase === phase && value.source_ids.every(source => index.inputs.some(input => input.source_id === source));
}
export function collectionTerminal(job: CollectionJob) {
  return ['failed', 'cancelled', 'index_failed', 'index_cancelled', 'index_stale', 'complete', 'no_new_information'].includes(job.phase);
}
export function isProvenance(value: unknown): value is Provenance {
  if (!object(value) || !exact(value, ['raw_sha256', 'raw_size', 'media_type', 'original_uri', 'resolved_uri', 'fetched_at', 'title', 'page_count', 'parser_version', 'version_sha256'])) return false;
  const uri = (v: unknown) => text(v, 2048) && (/^upload:[A-Za-z0-9][A-Za-z0-9._-]{0,127}$/.test(v) || !!specifiedUrl(v));
  return hash(value.raw_sha256) && integer(value.raw_size, 1, uploadLimit) && typeof value.media_type === 'string' && (mediaTypes as readonly string[]).includes(value.media_type) && uri(value.original_uri) && uri(value.resolved_uri) && date(value.fetched_at) && text(value.title, 400) && Array.from(value.title).length <= 200 && (value.page_count === null || integer(value.page_count, 1, 200)) && text(value.parser_version, 128) && /^[!-~]+$/.test(value.parser_version) && hash(value.version_sha256);
}
export function envelope<T>(value: unknown, name: string, check: (v: unknown) => v is T): T {
  if (!object(value) || !exact(value, [name]) || !check(value[name])) throw new ApiError(502, 'invalid_response');
  return value[name];
}
export function cancelledResponse(value: unknown): boolean {
  if (!object(value) || !exact(value, ['cancelled']) || typeof value.cancelled !== 'boolean') throw new ApiError(502, 'invalid_response');
  return value.cancelled;
}
const sourceMessages: Record<string, string> = {
  invalid_source: '文件或来源 ID 无效；请选择非空的受支持文件，并检查来源 ID。',
  unsupported_media: '仅支持 UTF-8 TXT、Markdown、静态 HTML 和文本 PDF。',
  no_text: '未提取到文字。扫描 PDF 不支持 OCR，请改用有可复制文字的文件。',
  encrypted_pdf: '加密 PDF 无法读取，请先在本机解除加密。',
  page_limit: 'PDF 超过 200 页，请在本机拆分后再选择。',
  content_limit: '内容超出容量：整个主题索引总计最多 64 KiB / 64 块，原始资料累计最多 200 MiB；请精简资料。',
  byte_limit: '来源超过 20 MiB，已停止采集，请选择较小文件。',
  parse_failed: '资料解析失败，请检查 UTF-8 编码或改用可复制文字的 PDF。',
  invalid_url: '网址无效：请指定公开 HTTPS 网址，不含登录信息、片段或自定义端口。',
  host_denied: '目标或重定向主机未获精确授权。请核对主机后明确授权，不会自动扩大权限。',
  address_denied: '该网址解析到不允许访问的地址；仅支持公开网站。',
  authorization_required: '采集授权未生效、已变更或已到期，请核对授权与期限。',
  authorization_changed: '采集授权已变更或到期，请核对当前授权。',
  attempt_limit: '本次已达到任务的网页请求上限（包含重定向），请核对任务。',
  redirect_limit: '网页重定向次数超过限制，已停止采集。',
  timeout: '采集超时，未自动重试；请查询原任务。',
  fetch_failed: '网页读取失败；仅支持无需登录、无需脚本的公开静态内容。',
  resource_limit: '本机解析或索引资源达到上限，任务已停止。',
  monitor_failed: '本机无法确认处理资源状态，任务已停止。',
  encoding_failed: '本机索引编码失败，请检查本地模型配置。',
  index_failed: '索引构建失败，资料尚不可检索，请核对本机索引服务。',
  input_invalid: '索引输入超出限制或无效，请核对整个主题 64 KiB / 64 块的容量。',
  snapshot_stale: '主题资料已变化，本次采集或索引已过期；请刷新来源后重新核对。',
  lease_expired: '任务运行中断或执行期限已过，已停止处理；未自动重试。',
  cancelled: '任务已取消，未完成的子索引也会停止。',
  upload_busy: '本机已有文件正在上传，请等待后再提交。',
};
export function sourceError(error: unknown) {
  if (error instanceof ApiError) {
    if (sourceMessages[error.code]) return sourceMessages[error.code];
    if (error.status === 413) return '上传最多 20 MiB；网址请求也须遵守输入容量限制。';
  }
  return errorMessage(error);
}

export type ImportJobErrorGuidance = { summary: string; nextStep: string };
export const importJobErrorGuidance: Record<ImportJobErrorCode, ImportJobErrorGuidance> = {
  encoding_failed: {
    summary: '本机向量编码失败，本次新索引未发布。',
    nextStep: '检查本机 Embedding 模型文件和 Worker 状态；确认服务恢复后，再自行决定是否重新提交。不会自动切换供应商或重发任务。',
  },
  resource_limit: {
    summary: '本机资源达到处理上限，任务已停止，本次新索引未发布。',
    nextStep: '检查可用内存、任务规模和本机处理时限；确认任务已停止后，再自行决定是否重新提交。不会自动重试。',
  },
  monitor_failed: {
    summary: '本机无法确认处理进程状态，任务已停止，本次新索引未发布。',
    nextStep: '先检查本机 Worker 状态和任务日志，再核对任务是否已结束；不会自动重发。',
  },
  snapshot_stale: {
    summary: '处理期间资料版本发生变化，本次结果未被接受。',
    nextStep: '刷新来源列表并确认当前资料版本，再自行决定是否重新提交。不会自动重试。',
  },
  input_invalid: {
    summary: '任务输入未通过校验，本次新索引未发布。',
    nextStep: '刷新任务和来源状态，核对所选资料及主题容量；若仍失败，记录任务 ID 并查看本机日志。不会自动重发。',
  },
  index_failed: {
    summary: '本机索引未完成，本次新资料版本未发布到检索。',
    nextStep: '先检查本机 Worker 和索引服务，再刷新任务状态；确认原因后再自行决定是否重新提交。不会自动重试。',
  },
  cancelled: {
    summary: '任务已取消，本次索引未完成。',
    nextStep: '刷新任务和来源状态，确认是否还需要导入；不会自动重新提交。',
  },
  retry_exhausted: {
    summary: '队列已达到自动重试上限，任务仍未完成。',
    nextStep: '先刷新任务状态并检查本机 Worker 与任务日志；确认没有运行中的同一任务后，再自行决定是否重新提交。不会自动重试。',
  },
};

export function importJobErrorHelp(code: string): ImportJobErrorGuidance {
  if (Object.hasOwn(importJobErrorGuidance, code)) return importJobErrorGuidance[code as ImportJobErrorCode];
  return { summary: '任务未能完成。', nextStep: '刷新任务状态并查看本机日志；不会自动重试、重发或切换供应商。' };
}
