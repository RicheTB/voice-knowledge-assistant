import base from '../../apps/client/vite.config.ts';
import { fileURLToPath } from 'node:url';

const path = name => fileURLToPath(new URL(name, import.meta.url));
export default {
  ...base,
  root: path('../../apps/client'),
  cacheDir: path('./reviewer-vite-cache'),
  resolve: { alias: Object.fromEntries(['react', 'vitest', '@testing-library/react'].map(name =>
    [name, path('../../apps/client/node_modules/' + name)])) },
  test: {
    ...base.test,
    setupFiles: [path('../../apps/client/src/test-setup.ts')],
    include: ['../../evals/topic-relations-v1/reviewer-ui.test.tsx'],
  },
};
