// Lint rules with a reason behind them (prd/08 U8, U9; HANDOFF rule 1):
// - no literal text in JSX: every user-facing string goes through i18next;
// - no colour literal outside src/theme: screens use semantic tokens, so dark mode works.
const js = require('@eslint/js');
const tseslint = require('typescript-eslint');
const reactHooks = require('eslint-plugin-react-hooks');
const i18next = require('eslint-plugin-i18next');

const COLOUR = String.raw`^(#[0-9a-fA-F]{3,8}|rgba?\(|hsla?\()`;

module.exports = tseslint.config(
  { ignores: ['node_modules/**', '.expo/**', 'dist/**', 'src/types/api.gen.ts', 'babel.config.js', 'eslint.config.js', 'metro.config.js', 'plugins/**'] },
  js.configs.recommended,
  ...tseslint.configs.recommended,
  {
    files: ['**/*.{ts,tsx}'],
    plugins: { 'react-hooks': reactHooks, i18next },
    rules: {
      'react-hooks/rules-of-hooks': 'error',
      'react-hooks/exhaustive-deps': 'warn',
      'i18next/no-literal-string': ['error', { mode: 'jsx-text-only' }],
      'no-restricted-syntax': [
        'error',
        { selector: `Literal[value=/${COLOUR}/]`, message: 'Use a theme token (src/theme), not a colour value.' },
      ],
    },
  },
  { files: ['src/theme/**'], rules: { 'no-restricted-syntax': 'off' } },
  { files: ['tests/**', 'app.config.ts'], rules: { 'i18next/no-literal-string': 'off' } },
);
