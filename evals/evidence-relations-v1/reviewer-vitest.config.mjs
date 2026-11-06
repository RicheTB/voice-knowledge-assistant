import base from '../../apps/client/vite.config.ts';
import { fileURLToPath } from 'node:url';

const local = path => fileURLToPath(new URL(path, import.meta.url));
export default {
  ...base,
  root: local('../../apps/client/'),
  cacheDir: local('./reviewer-vite-cache/'),
  resolve: { alias: {
    'react': local('../../apps/client/node_modules/react'),
    'vitest': local('../../apps/client/node_modules/vitest'),
    '@testing-library/react': local('../../apps/client/node_modules/@testing-library/react'),
  } },
  test: {
    ...base.test,
    setupFiles: [local('../../apps/client/src/test-setup.ts')],
    include: ['src/relations.test.tsx', 'src/search.test.tsx', '../../evals/evidence-relations-v1/reviewer-ui.test.tsx'],
  },
};
