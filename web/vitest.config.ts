import { defineConfig } from 'vitest/config';

export default defineConfig({
  test: {
    // tests/unit: implementer's suite; src/**/verify_*.test.ts: independent verification (verify/web)
    include: ['tests/unit/**/*.test.ts', 'src/**/verify_*.test.ts'],
    environment: 'node',
  },
});
