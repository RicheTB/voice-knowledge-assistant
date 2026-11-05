import react from '../../apps/client/node_modules/@vitejs/plugin-react/dist/index.js';
import { resolve } from 'node:path';
export default { root: '../..', plugins: [react()], resolve: { alias: [{ find: /^react\/(.*)$/, replacement: resolve('node_modules/react/$1') }, { find: 'react', replacement: resolve('node_modules/react/index.js') }] }, test: { environment: 'jsdom', setupFiles: ['./apps/client/src/test-setup.ts'], restoreMocks: true } };
