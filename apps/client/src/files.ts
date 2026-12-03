import { identifier } from './contracts';
import type { UploadDocument } from './contracts';
export type PreparedFile = UploadDocument & { rawSize: number; chunks: number; displayPath: string };

/** Stable ASCII identity from a filename or vault-relative path; never derived from content. */
export function sourceId(identity: string) {
  const normalized = identity.normalize('NFC').replace(/\\/g, '/');
  const stem = normalized.replace(/\.(?:txt|md|markdown)$/i, '').replace(/[^A-Za-z0-9._-]+/g, '-').replace(/^[^A-Za-z0-9]+/, '').slice(0, 96) || 'text';
  let hash = 0xcbf29ce484222325n;
  for (const byte of new TextEncoder().encode(normalized)) hash = BigInt.asUintN(64, (hash ^ BigInt(byte)) * 0x100000001b3n);
  return `${stem}-${hash.toString(16).padStart(16, '0')}`;
}

/** A deterministic ID for vault notes that does not reveal readable path segments. */
export async function vaultSourceId(relativePath: string) {
  const normalized = relativePath.normalize('NFC').replace(/\\/g, '/');
  const digest = await globalThis.crypto.subtle.digest('SHA-256', new TextEncoder().encode(normalized));
  const hex = Array.from(new Uint8Array(digest), byte => byte.toString(16).padStart(2, '0')).join('');
  return `vault-${hex}`;
}

export function vaultRelativePath(file: File) {
  const parts = file.webkitRelativePath.normalize('NFC').split('/');
  if (parts.length < 2 || parts.some(part => !part || part === '.' || part === '..' || part.includes('\\') || /[\u0000-\u001f\u007f-\u009f]/u.test(part))) {
    throw new Error('无法安全识别所选文件的 vault 相对路径。');
  }
  if (parts.at(-1)!.normalize('NFC') !== file.name.normalize('NFC')) throw new Error('所选文件名与 vault 相对路径不匹配。');
  return parts.slice(1).join('/');
}

export function filterObsidianVaultFiles(files: File[]) {
  const accepted: File[] = [];
  for (const file of files) {
    const parts = file.webkitRelativePath.normalize('NFC').split('/');
    const markdown = /\.(?:md|markdown)$/i.test(file.name);
    const safePath = parts.length >= 2 && parts.every(part => part && part !== '.' && part !== '..' && !part.includes('\\') && !/[\u0000-\u001f\u007f-\u009f]/u.test(part)) && parts.at(-1)?.normalize('NFC') === file.name.normalize('NFC');
    const excludedFolder = parts.slice(0, -1).some(part => ['.obsidian', '.trash'].includes(part.toLowerCase()));
    if (markdown && safePath && !excludedFolder) accepted.push(file);
  }
  return { files: accepted, ignoredCount: files.length - accepted.length };
}

export async function prepareFiles(files: File[], options: { vaultRelativePaths?: boolean } = {}): Promise<PreparedFile[]> {
  if (!files.length) throw new Error(options.vaultRelativePaths ? '所选文件夹中没有可导入的 Markdown 笔记。' : '请选择 1–16 个 TXT / Markdown 文件。');
  if (files.length > 16) throw new Error('完整批次最多导入 16 个文件，不能拆成多个增量批次；请缩小本次选择范围，并确保批次包含当前全部来源。');
  if (files.reduce((sum, file) => sum + file.size, 0) > 65536) throw new Error('原始文件总和不能超过 64 KiB。');
  let normalizedBytes = 0;
  let chunks = 0;
  const prepared: PreparedFile[] = [];
  for (const file of files) {
    if (!/^[^/\\\x00-\x1f\x7f-\x9f]+\.(?:txt|md|markdown)$/i.test(file.name) || Array.from(file.name).length > 255 || !file.size) throw new Error('仅支持非空 .txt、.md 或 .markdown 文件；文件名不得包含控制字符且不得超过 255 字。');
    const displayPath = options.vaultRelativePaths ? vaultRelativePath(file) : file.name;
    const bytes = new Uint8Array(await file.arrayBuffer());
    let text: string;
    try { text = new TextDecoder('utf-8', { fatal: true }).decode(bytes).replace(/\r\n?/g, '\n').normalize('NFC'); }
    catch { throw new Error(`${displayPath} 不是有效 UTF-8 文本。`); }
    if (!text.trim() || text.includes('\0')) throw new Error(`${displayPath} 含空正文或 NUL 字符。`);
    normalizedBytes += new TextEncoder().encode(text).length;
    const characters = Array.from(text);
    const count = 1 + Math.max(0, Math.floor((characters.length - 256 + 223) / 224));
    for (let index = 0; index < count; index++) {
      if (!characters.slice(index * 224, index * 224 + 256).join('').trim()) throw new Error(`${displayPath} 含完全空白的分块。`);
    }
    chunks += count;
    if (normalizedBytes > 65536 || chunks > 64) throw new Error('归一化文本总和须 ≤64 KiB，全部文本最多 64 块（256 字/块、32 字重叠）。');
    let binary = '';
    for (const byte of bytes) binary += String.fromCharCode(byte);
    const id = options.vaultRelativePaths ? await vaultSourceId(displayPath) : sourceId(displayPath);
    prepared.push({ filename: file.name, source_id: id, content_base64: btoa(binary), rawSize: bytes.length, chunks: count, displayPath });
  }
  return prepared;
}

export function validateBatch(files: PreparedFile[], required: string[]) {
  if (!files.length) return '请选择当前主题的完整 TXT / Markdown 批次。';
  const ids = files.map(file => file.source_id);
  if (ids.some(id => !identifier.test(id))) return '每个来源 ID 必须符合 ASCII ID 规则（1–128 位）。';
  if (new Set(ids).size !== ids.length) return '来源 ID 不能重复；请编辑重复的 ID。';
  const missing = required.filter(id => !ids.includes(id));
  return missing.length ? `缺少当前来源：${missing.join('、')}。请选入对应文件，并将来源 ID 改为现有 ID。` : '';
}
