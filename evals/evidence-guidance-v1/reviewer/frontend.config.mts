import config from '../../../apps/client/vite.config.ts';

// Preserve application configuration; keep review-only generated caches in write scope.
export default { ...config, cacheDir: new URL('./frontend-cache', import.meta.url).pathname };
