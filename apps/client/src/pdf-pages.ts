import type { Evidence, PDFPageMap } from './contracts';

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

export function hasExactKeys(value: unknown, keys: readonly string[]): value is Record<string, unknown> {
  return isRecord(value) && Object.keys(value).length === keys.length
    && keys.every(key => Object.prototype.hasOwnProperty.call(value, key));
}

export function isNonNegativeSafeInteger(value: unknown, maximum = Number.MAX_SAFE_INTEGER): value is number {
  return typeof value === 'number' && Number.isSafeInteger(value) && value >= 0 && value <= maximum;
}

export function validPDFPageMap(value: unknown): value is PDFPageMap | null {
  if (value === null) return true;
  if (!hasExactKeys(value, ['page_count', 'ranges'])
      || (value.page_count !== null
        && (!isNonNegativeSafeInteger(value.page_count, 200) || value.page_count < 1))) return false;
  if (value.ranges === null) return true;
  if (value.page_count === null) return false;
  if (!Array.isArray(value.ranges) || value.ranges.length !== value.page_count) return false;
  let previousEnd = 0;
  return value.ranges.every((range, index) => {
    if (!hasExactKeys(range, ['page', 'start', 'end'])
        || range.page !== index + 1
        || !isNonNegativeSafeInteger(range.start, 250_000)
        || !isNonNegativeSafeInteger(range.end, 250_000)
        || range.end < range.start || range.start < previousEnd) return false;
    previousEnd = range.end;
    return true;
  });
}

export function pdfPageLabel(pageMap: PDFPageMap | null, citation: Pick<Evidence, 'start' | 'end'>): string | null {
  if (pageMap === null) return null;
  if (pageMap.ranges === null) return 'PDF 页码不可用';
  const pages = pageMap.ranges.filter(range => citation.start < range.end && citation.end > range.start);
  if (pages.length === 0) return 'PDF 页码不可用';
  const first = pages[0].page;
  const last = pages[pages.length - 1].page;
  return first === last ? `PDF 第 ${first} 页` : `PDF 第 ${first}–${last} 页`;
}
