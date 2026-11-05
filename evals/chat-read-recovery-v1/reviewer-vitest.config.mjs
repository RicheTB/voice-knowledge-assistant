export default {
  root: '/Users/zyb/Desktop/mcp/voice-knowledge-assistant',
  resolve: { alias: {
    'react-dom': '/Users/zyb/Desktop/mcp/voice-knowledge-assistant/apps/client/node_modules/react-dom',
    react: '/Users/zyb/Desktop/mcp/voice-knowledge-assistant/apps/client/node_modules/react',
  } },
  test: {
    environment: 'jsdom',
    setupFiles: ['/Users/zyb/Desktop/mcp/voice-knowledge-assistant/apps/client/src/test-setup.ts'],
    include: ['evals/chat-read-recovery-v1/reviewer-independent.test.tsx'],
    restoreMocks: true,
  },
};
