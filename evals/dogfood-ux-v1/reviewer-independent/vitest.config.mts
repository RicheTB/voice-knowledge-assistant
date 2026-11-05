import { defineConfig } from 'vitest/config';
import react from '@vitejs/plugin-react';
export default defineConfig({root: process.cwd(), cacheDir:'evals/dogfood-ux-v1/reviewer-independent/cache', plugins:[react()], test:{environment:'jsdom',setupFiles:['apps/client/src/test-setup.ts'],restoreMocks:true,include:['evals/dogfood-ux-v1/reviewer-independent/*.test.tsx','apps/client/src/{source,source-visibility,workspace-experience,chat-settings,import,search,jobs,session}.test.tsx']}});
