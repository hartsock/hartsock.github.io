import test from 'node:test';
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { readFileSync } from 'node:fs';
import { basename } from 'node:path';

// Editors that round-trip Markdown strip trailing spaces; use a backslash for an intentional line break.
test('tracked content Markdown has no trailing ASCII spaces or tabs', () => {
  // Match prose_rule.py's Markdown scope, including collections and root pages, excluding documentation and scripts.
  const files = execFileSync('git', ['ls-files', '-z', '*.md'], { encoding: 'utf8' })
    .split('\0').filter(file => file && !file.startsWith('scripts/')
      && !['README.md', 'COPYRIGHT.md'].includes(basename(file)));
  const findings = files.flatMap(file => readFileSync(file, 'utf8').split('\n')
    .flatMap((line, index) => /[ \t]$/.test(line) ? [`${file}:${index + 1}`] : []));
  assert.deepEqual(findings, [], `Trailing ASCII spaces or tabs:\n${findings.join('\n')}`);
});
