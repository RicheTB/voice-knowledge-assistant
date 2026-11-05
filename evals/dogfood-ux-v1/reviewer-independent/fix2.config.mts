import { defineConfig } from 'vitest/config';
import react from '@vitejs/plugin-react';
export default defineConfig({root:process.cwd(),cacheDir:'evals/dogfood-ux-v1/reviewer-independent/cache-fix2',plugins:[react()],test:{environment:'jsdom',setupFiles:['apps/client/src/test-setup.ts'],restoreMocks:true,include:['evals/dogfood-ux-v1/reviewer-independent/research-fix2.test.tsx','apps/client/src/{research,chat,workspace-experience}.test.tsx']}});
