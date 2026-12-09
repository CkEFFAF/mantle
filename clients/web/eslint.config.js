import js from '@eslint/js'
import globals from 'globals'
import typescript from 'typescript-eslint'

export default typescript.config(
  { ignores: ['dist/**', 'playwright-report/**', 'test-results/**', 'src/api/schema.ts'] },
  js.configs.recommended,
  ...typescript.configs.strict,
  { files: ['src/**/*.{ts,tsx}'], languageOptions: { globals: globals.browser } },
  {
    files: ['*.{ts,js}', 'scripts/*.mjs', 'e2e/*.ts'],
    languageOptions: { globals: globals.node },
  },
  { files: ['e2e/*.ts'], languageOptions: { globals: globals.browser } },
)
