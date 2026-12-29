import { resolve } from 'node:path'
import { defineConfig } from 'vitest/config'

export default defineConfig({
  resolve: {
    alias: {
      '@shared': resolve('src/shared')
    }
  },
  test: {
    include: ['tests/**/*.test.{ts,tsx}'],
    setupFiles: process.env.STUDYGAZE_TEST_TRANSPORT === 'memory' ? ['tests/transport.ts'] : [],
    environment: 'node',
    // The first start of StudyTrace's Python takes a while on a new machine.
    testTimeout: 20_000
  }
})
