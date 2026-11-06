import { defineConfig } from '../../../apps/client/node_modules/vitest/dist/config.js';
import react from '../../../apps/client/node_modules/@vitejs/plugin-react/dist/index.js';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
const here = path.dirname(fileURLToPath(import.meta.url));
const client = path.resolve(here, '../../../apps/client');
export default defineConfig({
  root: path.resolve(here, '../../..'), plugins: [react()],
  resolve: { alias: {
    react: path.join(client, 'node_modules/react'),
    'react-dom': path.join(client, 'node_modules/react-dom'),
    '@testing-library/react': path.join(client, 'node_modules/@testing-library/react'),
    vitest: path.join(client, 'node_modules/vitest'),
  } },
  test: { environment: 'jsdom', setupFiles: [path.join(client, 'src/test-setup.ts')],
    include: ['evals/trial-discovery-v1/reviewer-independent/*.test.tsx',
      'apps/client/src/trial-discovery.test.tsx', 'apps/client/src/source.test.tsx',
      'apps/client/src/supplement.test.tsx'], restoreMocks: true, maxWorkers: 1 },
  cacheDir: path.join(here, 'vite-cache'),
});
