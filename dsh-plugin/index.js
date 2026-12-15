/**
 * DeepSeek Harness bundle for Context Engine.
 *
 * The engine is a separate Python package (`ctxe`), so this package ships only
 * the launcher. The launcher runs `ctxe mcp` on stdio; the official MCP client
 * is mounted against it and registers the engine's tools on the agent.
 */
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import * as mcpClient from '@deepseek-ai/dsh-mcp-client'

const packageRoot = dirname(fileURLToPath(import.meta.url))
const launcher = join(packageRoot, 'bin', 'dsh-context-engine-mcp.mjs')

export const name = 'context-engine'

/**
 * @param {object} ctx - Cordis context.
 * @param {object} [options] - Profile patch configuration for this row.
 */
export function apply(ctx, options = {}) {
  const config = {
    serverName: options.serverName || 'context-engine',
    transport: 'stdio',
    command: process.execPath,
    args: [launcher],
    env: { ...(options.env ?? {}) },
    cwd: options.cwd || process.cwd(),
    startupTimeoutMs: options.startupTimeoutMs ?? 60000,
    failOnStartupError: options.failOnStartupError ?? true,
  }
  if (options.toolCallTimeoutMs !== undefined) config.toolCallTimeoutMs = options.toolCallTimeoutMs
  ctx.plugin(mcpClient, config)
}
