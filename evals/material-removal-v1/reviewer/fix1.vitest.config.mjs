import { defineConfig } from 'vitest/config';
import react from '@vitejs/plugin-react';
export default defineConfig({ root: new URL('../../../', import.meta.url).pathname, plugins: [react()], test: { environment: 'jsdom', include: ['evals/material-removal-v1/reviewer/frontend-fix1.test.tsx'], restoreMocks: true } });
