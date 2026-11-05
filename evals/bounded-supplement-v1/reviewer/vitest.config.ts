import original from '../../../apps/client/vite.config';

export default {
  ...original,
  root: new URL('../../../apps/client/', import.meta.url).pathname,
  cacheDir: new URL('./vite-cache/', import.meta.url).pathname,
  test: {
    ...original.test,
    cache: false,
    include: ['src/supplement.test.tsx', '../../evals/bounded-supplement-v1/reviewer/independent.test.ts'],
  },
};
