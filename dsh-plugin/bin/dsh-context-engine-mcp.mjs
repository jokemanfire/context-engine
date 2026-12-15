#!/usr/bin/env node
// Spawns the Context Engine MCP server (`ctxe mcp`) on stdio, forwarding the
// parent's stdio so DSH's mcp-client talks to it directly.
//
// Environment:
//   CTXE_BIN      executable to run            (default: ctxe)
//   CTXE_CONFIG   context-engine.toml to load  (default: context-engine.toml)
//   CTXE_ARGS     extra arguments appended to `mcp`, whitespace separated (optional)
import { spawn } from 'node:child_process';

const bin = process.env.CTXE_BIN?.trim() || 'ctxe';
const config = process.env.CTXE_CONFIG?.trim() || 'context-engine.toml';
const extra = (process.env.CTXE_ARGS ?? '')
  .split(/\s+/)
  .filter(Boolean);
const args = ['mcp', '-c', config, ...extra];

const child = spawn(bin, args, { stdio: 'inherit', env: process.env });

child.on('error', (error) => {
  const reason =
    error && error.code === 'ENOENT'
      ? `'${bin}' was not found on PATH. Install Context Engine from its repository: pipx install git+https://github.com/jokemanfire/context-engine (the PyPI package name context-engine belongs to a different project), or set CTXE_BIN.`
      : String(error?.message ?? error);
  process.stderr.write(`dsh-plugin-context-engine: cannot start ${bin}: ${reason}\n`);
  process.exit(127);
});

for (const signal of ['SIGTERM', 'SIGINT']) {
  process.on(signal, () => {
    if (!child.killed) child.kill(signal);
  });
}

child.on('exit', (code, signal) => {
  if (signal) process.kill(process.pid, signal);
  else process.exit(code ?? 0);
});
