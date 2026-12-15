import { spawn } from 'node:child_process';
import { chmodSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { test } from 'node:test';
import assert from 'node:assert/strict';

const LAUNCHER = fileURLToPath(new URL('../bin/dsh-context-engine-mcp.mjs', import.meta.url));

function run(env) {
  return new Promise((resolve) => {
    const child = spawn(process.execPath, [LAUNCHER], {
      env: { PATH: '/usr/bin:/bin', ...env },
      stdio: ['ignore', 'pipe', 'pipe'],
    });
    let stdout = '';
    let stderr = '';
    child.stdout.on('data', (chunk) => (stdout += chunk));
    child.stderr.on('data', (chunk) => (stderr += chunk));
    child.on('close', (code) => resolve({ code, stdout, stderr }));
  });
}

test('missing ctxe exits 127 with an install hint', async () => {
  const result = await run({ CTXE_BIN: 'ctxe-does-not-exist' });
  assert.equal(result.code, 127);
  assert.match(result.stderr, /was not found on PATH/);
  assert.match(result.stderr, /jokemanfire\/context-engine/);
  assert.match(result.stderr, /different project/);
});

test('forwards `mcp -c <config>` and the child exit code', async () => {
  const dir = mkdtempSync(join(tmpdir(), 'ctxe-fake-'));
  try {
    const fake = join(dir, 'ctxe');
    writeFileSync(fake, '#!/bin/sh\nprintf "%s\\n" "$@"\nexit 7\n');
    chmodSync(fake, 0o755);
    const result = await run({
      PATH: `${dir}:/usr/bin:/bin`,
      CTXE_BIN: 'ctxe',
      CTXE_CONFIG: '/srv/ctxe/context-engine.toml',
    });
    assert.equal(result.code, 7);
    assert.deepEqual(result.stdout.trim().split('\n'), [
      'mcp',
      '-c',
      '/srv/ctxe/context-engine.toml',
    ]);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});
