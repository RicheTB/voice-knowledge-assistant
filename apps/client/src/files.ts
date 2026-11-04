import { identifier } from './contracts';
import type { UploadDocument } from './contracts';
export type PreparedFile = UploadDocument & { rawSize: number; chunks: number };

/** Stable ASCII identity from the filename, editable before submission. Not a content hash. */
export function sourceId(filename: string) {
  const normalized = filename.normalize('NFC');
  const stem = normalized.replace(/\.txt$/i, '').replace(/[^A-Za-z0-9._-]+/g, '-').replace(/^[^A-Za-z0-9]+/, '').slice(0, 96) || 'text';
  let hash = 0xcbf29ce484222325n;
  for (const byte of new TextEncoder().encode(normalized)) hash = BigInt.asUintN(64, (hash ^ BigInt(byte)) * 0x100000001b3n);
  return `${stem}-${hash.toString(16).padStart(16, '0')}`;
}
export async function prepareFiles(files: File[]): Promise<PreparedFile[]> {
  if (!files.length || files.length > 16) throw new Error('请选择 1–16 个 TXT 文件。');
  if (files.reduce((sum, file) => sum + file.size, 0) > 65536) throw new Error('原始文件总和不能超过 64 KiB。');
  let normalizedBytes = 0;
  let chunks = 0;
  const prepared: PreparedFile[] = [];
  for (const file of files) {
    if (!/^[^/\\\0]+\.txt$/i.test(file.name) || Array.from(file.name).length > 255 || !file.size) throw new Error('仅支持非空 .txt 文件，文件名不得超过 255 字。');
    const bytes = new Uint8Array(await file.arrayBuffer());
    let text: string;
    try { text = new TextDecoder('utf-8', { fatal: true }).decode(bytes).replace(/\r\n?/g, '\n').normalize('NFC'); }
    catch { throw new Error(`${file.name} 不是有效 UTF-8 文本。`); }
    if (!text.trim() || text.includes('\0')) throw new Error(`${file.name} 含空正文或 NUL 字符。`);
    normalizedBytes += new TextEncoder().encode(text).length;
    const characters = Array.from(text);
    const count = 1 + Math.max(0, Math.floor((characters.length - 256 + 223) / 224));
    for (let index = 0; index < count; index++) {
      if (!characters.slice(index * 224, index * 224 + 256).join('').trim()) throw new Error(`${file.name} 含完全空白的分块。`);
    }
    chunks += count;
    if (normalizedBytes > 65536 || chunks > 64) throw new Error('归一化文本总和须 ≤64 KiB，全部文本最多 64 块（256 字/块、32 字重叠）。');
    let binary = '';
    for (const byte of bytes) binary += String.fromCharCode(byte);
    prepared.push({ filename: file.name, source_id: sourceId(file.name), content_base64: btoa(binary), rawSize: bytes.length, chunks: count });
  }
  return prepared;
}
export function validateBatch(files: PreparedFile[], required: string[]) {
  if (!files.length) return '请选择当前主题的完整 TXT 批次。';
  const ids = files.map(file => file.source_id);
  if (ids.some(id => !identifier.test(id))) return '每个来源 ID 必须符合 ASCII ID 规则（1–128 位）。';
  if (new Set(ids).size !== ids.length) return '来源 ID 不能重复；请编辑重复的 ID。';
  const missing = required.filter(id => !ids.includes(id));
  return missing.length ? `缺少当前来源：${missing.join('、')}。请选入对应 TXT，并将来源 ID 改为现有 ID。` : '';
}
