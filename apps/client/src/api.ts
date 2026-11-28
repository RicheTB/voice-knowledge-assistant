export class ApiError extends Error {
  constructor(public status: number, public code: string, public responseStatus?: number) { super(code); }
}
export const aborted = (error: unknown) => error instanceof DOMException && error.name === 'AbortError';
const abortError = () => new DOMException('Request superseded', 'AbortError');
type CollectionTask = { id: string; cancelRequested: boolean };

/** One session, memory only. Disposal aborts every request and erases the credential. */
export class Api {
  private controllers = new Set<AbortController>();
  private closed = false;
  private uploading = false;
  /** Pending collection keys only; never persisted, shared across topic/view switches. */
  readonly collectionKeys = new Map<string, string>();
  /** Known identities outlive the panel and terminal replies, until session disposal. */
  private collectionTasks = new Map<string, Map<string, CollectionTask>>();
  constructor(private token: string, private unauthorized: () => void) {}
  collectionTask(topic: string, key: string): Readonly<CollectionTask> | undefined {
    return this.collectionTasks.get(topic)?.get(key);
  }
  rememberCollectionTask(topic: string, key: string, id: string) {
    if (this.closed) throw abortError();
    const known = this.collectionTask(topic, key);
    if (known && known.id !== id) throw new ApiError(502, 'invalid_response');
    if (!known) {
      let tasks = this.collectionTasks.get(topic);
      if (!tasks) { tasks = new Map(); this.collectionTasks.set(topic, tasks); }
      tasks.set(key, { id, cancelRequested: false });
    }
  }
  beginCollectionCancel(topic: string, key: string, id: string) {
    this.rememberCollectionTask(topic, key, id);
    const task = this.collectionTasks.get(topic)!.get(key)!;
    if (task.cancelRequested) return false;
    // Mark before sending: true, false, invalid and lost replies all require GET recovery.
    task.cancelRequested = true;
    return true;
  }
  finishCollectionTask(topic: string, key: string, id: string) {
    this.rememberCollectionTask(topic, key, id);
    this.collectionTasks.get(topic)!.get(key)!.cancelRequested = false;
  }
  dispose() {
    this.closed = true;
    this.token = '';
    this.collectionKeys.clear();
    this.collectionTasks.clear();
    for (const controller of this.controllers) controller.abort();
    this.controllers.clear();
  }
  async request<T>(path: string, signal: AbortSignal, body?: unknown, method = body === undefined ? 'GET' : 'POST', timeoutMs = 45_000): Promise<T> {
    return this.transport(path, signal, body, method, response => response.json() as Promise<T>, timeoutMs);
  }
  async upload<T>(path: string, signal: AbortSignal, body: Blob, mediaType: string): Promise<T> {
    if (this.closed || signal.aborted) throw abortError();
    if (!['text/plain', 'text/markdown', 'text/html', 'application/pdf'].includes(mediaType) || body.size < 1 || body.size > 20 * 1024 * 1024) throw new ApiError(422, 'invalid_source');
    if (this.uploading) throw new ApiError(429, 'upload_busy');
    this.uploading = true;
    try {
      return await this.transport(path, signal, body, 'POST', response => response.json() as Promise<T>, 35_000, 'application/json', mediaType);
    } finally { this.uploading = false; }
  }
  async stream(path: string, signal: AbortSignal, consume: (body: ReadableStream<Uint8Array>, signal: AbortSignal) => Promise<void>) {
    return this.transport(path, signal, undefined, 'GET', async (response, live) => {
      if (!response.body || !response.headers.get('content-type')?.startsWith('text/event-stream')) throw new ApiError(502, 'invalid_response');
      await consume(response.body, live);
    }, 45_000, 'text/event-stream');
  }
  private async transport<T>(path: string, signal: AbortSignal, body: unknown, method: string, decode: (response: Response, live: AbortSignal) => Promise<T>, timeoutMs: number, accept = 'application/json', binaryType?: string): Promise<T> {
    if (this.closed || signal.aborted) throw abortError();
    const controller = new AbortController();
    let responseStatus: number | undefined;
    const cancel = () => controller.abort();
    signal.addEventListener('abort', cancel, { once: true });
    this.controllers.add(controller);
    // Search's supervised local model has a 30 second wall-clock limit.
    const timeout = setTimeout(cancel, timeoutMs);
    try {
      const response = await fetch(path, {
        method,
        headers: { Authorization: `Bearer ${this.token}`, ...(accept === 'text/event-stream' ? { Accept: accept } : {}), ...(body === undefined ? {} : { 'Content-Type': binaryType ?? 'application/json' }) },
        body: body === undefined ? undefined : binaryType ? body as Blob : JSON.stringify(body),
        signal: controller.signal, credentials: 'omit', cache: 'no-store', redirect: 'error',
      });
      responseStatus = response.status;
      if (this.closed || signal.aborted) throw abortError();
      if (controller.signal.aborted) throw new ApiError(0, 'request_timeout', responseStatus);
      if (response.status === 401) {
        this.dispose();
        this.unauthorized();
        throw abortError();
      }
      let value: T;
      try {
        if (!response.ok) {
          const error = await response.json() as { error?: { code?: unknown } };
          throw new ApiError(response.status, typeof error?.error?.code === 'string' ? error.error.code : 'operation_failed');
        }
        value = await decode(response, controller.signal);
      } catch (cause) {
        if (cause instanceof ApiError) throw cause;
        throw new ApiError(response.status >= 400 ? response.status : 502, 'invalid_response');
      }
      if (this.closed || signal.aborted) throw abortError();
      if (controller.signal.aborted) throw new ApiError(0, 'request_timeout', responseStatus);
      return value;
    } catch (error) {
      if (this.closed || signal.aborted) throw abortError();
      if (controller.signal.aborted) throw new ApiError(0, 'request_timeout', responseStatus);
      if (error instanceof ApiError) throw error;
      throw new ApiError(0, 'network_unavailable');
    } finally {
      clearTimeout(timeout);
      signal.removeEventListener('abort', cancel);
      this.controllers.delete(controller);
    }
  }
}

/** A topic/query lifetime; ignores late replies even if a fetch mock ignores abort. */
export class Requests {
  private controllers = new Set<AbortController>();
  private version = 0;
  constructor(private api: Api) {}
  get revision() { return this.version; }
  cancel() {
    this.version++;
    for (const controller of this.controllers) controller.abort();
    this.controllers.clear();
  }
  async get<T>(path: string, body?: unknown, method?: 'POST', timeoutMs?: number): Promise<T> {
    const controller = new AbortController();
    const version = this.version;
    this.controllers.add(controller);
    try {
      const value = await this.api.request<T>(path, controller.signal, body, method, timeoutMs);
      if (version !== this.version) throw abortError();
      return value;
    } finally { this.controllers.delete(controller); }
  }
  async stream(path: string, consume: (body: ReadableStream<Uint8Array>, signal: AbortSignal) => Promise<void>) {
    const controller = new AbortController();
    this.controllers.add(controller);
    try { await this.api.stream(path, controller.signal, consume); }
    finally { this.controllers.delete(controller); }
  }
  async upload<T>(path: string, body: Blob, mediaType: string): Promise<T> {
    const controller = new AbortController();
    const version = this.version;
    this.controllers.add(controller);
    try {
      const value = await this.api.upload<T>(path, controller.signal, body, mediaType);
      if (version !== this.version) throw abortError();
      return value;
    } finally { this.controllers.delete(controller); }
  }
}

const messages: Record<string, string> = {
  chat_disabled: '聊天尚未启用，请在本机服务端配置后重新连接。',
  authorization_changed: '授权已变更或自然到期，旧回答与引用已清除；请核对当前授权后重新核验。',
  invalid_cursor: '持久事件游标无效或超前，请显式重取快照恢复。',
  version_conflict: '版本已变化，请刷新并核对当前内容，再明确提交。',
  conversation_busy: '此会话已有响应在运行，请恢复该响应后再发送。',
  response_stale: '当前资料或授权已失效，旧回答和引用已清除。',
  topic_conflict: '该主题 ID 已使用其他名称，请更换 ID 或选择现有主题。',
  not_found: '暂未找到记录；未知提交请保留原恢复键，稍后显式查询。',
  snapshot_stale: '资料已变化，请重新选择当前主题的完整批次。',
  idempotency_conflict: '恢复键与原批次不一致，请先查询原任务。',
  pending_limit: '该主题已有 4 个等待或运行任务，请等待或取消后再提交。',
  snapshot_changed: '证据快照已变化，旧正文已清除，请重新检索。',
  index_not_ready: '索引尚未就绪；请先导入资料并等待任务成功。',
  stale_evidence: '来源内容已变化；请刷新候选并核对最新原文。',
  knowledge_proposal_limit: '当前主题候选数量已达上限；请先清理主题或按需重新评估。',
  profile_mismatch: '当前索引与检索模型不匹配，请检查本机配置。',
  lexical_index_not_ready: '混合检索需要重新构建词法索引。',
  search_busy: '本机已有检索在运行，请稍后显式重试。',
  request_timeout: '请求超时。写入结果可能未知，请查询状态。',
  network_unavailable: '无法连接本机服务，请检查 API 后显式重试。',
  storage_outcome_unknown: '服务端写入结果未知，请查询原恢复键或任务状态。',
  invalid_response: '服务端响应格式不可用；写入结果可能未知，请查询状态。',
};
export function errorMessage(error: unknown) {
  if (!(error instanceof ApiError)) return '操作未完成，请检查输入或本机服务后重试。';
  return messages[error.code] ?? ({
    403: '本机请求被拒绝，请从配置的同源 /app/ 地址访问。',
    404: '未找到当前主题或记录。', 408: '请求未能及时完成，请查询写入状态。',
    409: '数据或索引已变化，请刷新后重试。', 413: '请求过大，请遵守 TXT 批次限制。',
    422: '输入未通过服务端校验，请检查 ID、文本编码与批次限制。',
    429: '本机处理容量已满，请稍后显式重试。', 503: '存储或本机检索暂不可用，请检查服务配置。',
  } as Record<number, string>)[error.status] ?? '本机服务操作失败，请检查服务后显式重试。';
}
export const outcomeUnknown = (error: unknown) => !(error instanceof ApiError) || error.status === 0 || error.status === 408 || error.status >= 500;
