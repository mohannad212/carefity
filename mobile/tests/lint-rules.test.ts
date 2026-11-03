/**
 * @jest-environment node
 */
// The two lint rules with a reason behind them (prd/08 U8, U9) really fire: literal text in
// JSX, and a colour value outside src/theme. Positive controls show clean code passes.
import { spawnSync } from 'child_process';
import path from 'path';

const root = path.resolve(__dirname, '..');

// ESLint's flat config loads through a dynamic import, which Jest's sandbox can't run, so the
// rules are checked with the real CLI, exactly as `npm run lint` runs them.
async function messages(code: string, file: string): Promise<string[]> {
  const run = spawnSync(
    process.execPath,
    [path.join(root, 'node_modules', 'eslint', 'bin', 'eslint.js'), '--stdin', '--stdin-filename', file, '--format', 'json'],
    { cwd: root, input: code, encoding: 'utf8' },
  );
  const [result] = JSON.parse(run.stdout) as { messages: { ruleId: string | null; message: string }[] }[];
  return (result?.messages ?? []).map((m) => m.ruleId ?? m.message);
}

const header = "import { Text } from 'react-native';\n";

describe('lint rules', () => {
  it('rejects literal text in JSX', async () => {
    const code = `${header}export const SaveButton = () => <Text>Save meal</Text>;\n`;
    expect(await messages(code, 'src/features/x/A.tsx')).toContain('i18next/no-literal-string');
  });

  it('rejects a colour value outside the theme', async () => {
    const code = `${header}export const s = { color: '#FF0000' };\n`;
    expect(await messages(code, 'src/features/x/B.tsx')).toContain('no-restricted-syntax');
  });

  it('allows colours in the theme and translated text anywhere', async () => {
    expect(await messages("export const red = '#FF0000';\n", 'src/theme/c.ts')).toEqual([]);
    const code = `${header}export const SaveLabel = ({ t }: { t: (k: string) => string }) => <Text>{t('a.b')}</Text>;\n`;
    expect(await messages(code, 'src/features/x/C.tsx')).toEqual([]);
  });
});
