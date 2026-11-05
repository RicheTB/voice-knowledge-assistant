import { defineConfig } from 'vitest/config';
import react from '@vitejs/plugin-react';
import { fileURLToPath } from 'node:url';
const root = fileURLToPath(new URL('.', import.meta.url));
export default defineConfig({
  root: fileURLToPath(new URL('../../../', import.meta.url)), plugins: [react()], cacheDir: `${root}cache`,
  test: { environment: 'jsdom', setupFiles: ['apps/client/src/test-setup.ts'], restoreMocks: true, include: ['evals/recovery-bugs-v1/reviewer-independent/*.test.tsx'] },
});
