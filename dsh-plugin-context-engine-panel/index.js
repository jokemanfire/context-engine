/**
 * Host half of the Context Engine panel bundle.
 *
 * It lazily starts `ctxe serve` on loopback for the configured workspace and
 * exposes one authenticated fetch route that forwards a small, allow-listed
 * subset of the engine HTTP API to the Web client. The child process is owned
 * by this plugin and stopped when the plugin is disposed.
 *
 * @module @local/dsh-plugin-context-engine-panel
 */

import { spawn } from 'node:child_process'
import { existsSync } from 'node:fs'
import net from 'node:net'
import os from 'node:os'
import path from 'node:path'

export const name = 'context-engine-panel'

const RPC_PATH = '/api/context-engine/proxy'

const GET_PATHS = [
  /^\/v1\/stats$/,
  /^\/v1\/retrievers$/,
  /^\/v1\/sources$/,
  /^\/v1\/chunks(?:\/[^/]+)?$/,
  /^\/v1\/archive(?:\/[^/]+)?$/,
  /^\/v1\/cache$/,
  /^\/v1\/search$/,
]
const POST_PATHS = [/^\/v1\/reindex$/, /^\/v1\/search$/, /^\/v1\/assemble$/, /^\/v1\/compress$/]

function expandHome(value) {
  if (typeof value !== 'string') return value
  if (value === '~') return os.homedir()
  if (value.startsWith('~/')) return path.join(os.homedir(), value.slice(2))
  return value
}

function normalizeConfig(raw) {
  const config = raw && typeof raw === 'object' ? raw : {}
  const rawRoot = config.root || process.env.DSH_CONTEXT_ENGINE_ROOT || process.cwd()
  const root = path.resolve(expandHome(String(rawRoot)))
  const rawLauncher = config.launcher ? expandHome(String(config.launcher)) : path.join(root, '.ctxe', 'bin', 'ctxe')
  const launcher = path.isAbsolute(rawLauncher) ? rawLauncher : path.resolve(root, rawLauncher)
  const rawPort = Number(config.port)
  const port = Number.isInteger(rawPort) && rawPort > 0 && rawPort < 65536 ? rawPort : 8787
  const rawSpan = Number(config.portSpan)
  const portSpan = Number.isInteger(rawSpan) && rawSpan > 0 && rawSpan <= 50 ? rawSpan : 5
  const rawTimeout = Number(config.startupTimeoutMs)
  return {
    root,
    launcher,
    port,
    portSpan,
    token: typeof config.token === 'string' ? config.token : '',
    startupTimeoutMs: Number.isFinite(rawTimeout) && rawTimeout > 0 ? rawTimeout : 45_000,
    env: config.env && typeof config.env === 'object' ? config.env : {},
  }
}

function sleep(ms) {
  return new Promise(resolve => setTimeout(resolve, ms))
}

function canBind(port) {
  return new Promise((resolve) => {
    const server = net.createServer()
    server.unref()
    server.once('error', () => resolve(false))
    server.listen({ host: '127.0.0.1', port, exclusive: true }, () => {
      server.close(() => resolve(true))
    })
  })
}

function jsonResponse(payload, status = 200) {
  return new Response(JSON.stringify(payload), {
    status,
    headers: {
      'content-type': 'application/json; charset=utf-8',
      'cache-control': 'no-store',
    },
  })
}

function allowedMethod(method, pathname) {
  if (method === 'GET') return GET_PATHS.some(pattern => pattern.test(pathname))
  if (method === 'POST') return POST_PATHS.some(pattern => pattern.test(pathname))
  return false
}

function createState() {
  return {
    child: null,
    port: null,
    starting: null,
    disposed: false,
  }
}

function stopChild(state) {
  const child = state.child
  const port = state.port
  state.child = null
  state.port = null
  if (!child || child.exitCode !== null) return
  try {
    child.kill('SIGTERM')
  } catch {
    return
  }
  const timer = setTimeout(() => {
    try {
      if (child.exitCode === null) child.kill('SIGKILL')
    } catch {
      /* already gone */
    }
  }, 3000)
  timer.unref?.()
  // Keep the old port value referenced for readability in the `finally`.
  void port
}

async function startServer(config, state) {
  if (state.disposed) throw new Error('plugin has been disposed')
  if (!existsSync(config.launcher)) {
    throw new Error(`context-engine launcher not found: ${config.launcher}`)
  }

  let port = null
  for (let offset = 0; offset < config.portSpan; offset++) {
    const candidate = config.port + offset
    if (candidate > 65535) break
    if (await canBind(candidate)) {
      port = candidate
      break
    }
  }
  if (port === null) {
    throw new Error(`no free loopback port in ${config.port}-${config.port + config.portSpan - 1}`)
  }

  const args = ['serve', '--port', String(port), '--host', '127.0.0.1']
  if (config.token) args.push('--token', config.token)

  let child
  try {
    child = spawn(config.launcher, args, {
      cwd: config.root,
      env: { ...process.env, ...config.env },
      stdio: ['ignore', 'pipe', 'pipe'],
    })
  } catch (error) {
    throw new Error(`could not start ${config.launcher}: ${error instanceof Error ? error.message : String(error)}`)
  }

  state.child = child
  state.port = null

  const logs = []
  const addLog = (chunk) => {
    for (const line of String(chunk).split(/\r?\n/)) {
      const trimmed = line.trim()
      if (!trimmed) continue
      logs.push(trimmed)
      if (logs.length > 40) logs.splice(0, logs.length - 40)
    }
  }
  child.stdout?.setEncoding('utf8')
  child.stderr?.setEncoding('utf8')
  child.stdout?.on('data', addLog)
  child.stderr?.on('data', addLog)

  let exit = null
  child.once('error', (error) => {
    addLog(`spawn error: ${error instanceof Error ? error.message : String(error)}`)
    exit = { error }
  })
  child.once('exit', (code, signal) => {
    exit = { code, signal }
    if (state.child === child) {
      state.child = null
      state.port = null
    }
  })

  const describeExit = () => {
    if (!exit) return 'unknown'
    if (exit.error) return exit.error.message
    if (exit.signal) return `signal ${exit.signal}`
    return `exit code ${exit.code}`
  }
  const tail = () => (logs.length ? ` (${logs.slice(-5).join(' | ')})` : '')

  const deadline = Date.now() + config.startupTimeoutMs
  try {
    while (Date.now() < deadline) {
      if (state.disposed) throw new Error('plugin has been disposed')
      if (exit) throw new Error(`context-engine exited during startup: ${describeExit()}${tail()}`)
      try {
        const response = await fetch(`http://127.0.0.1:${port}/healthz`, { signal: AbortSignal.timeout(1000) })
        const payload = await response.json().catch(() => null)
        if (response.ok && payload && payload.status === 'ok') return port
      } catch {
        /* still starting */
      }
      await sleep(250)
    }
    throw new Error(`context-engine did not become ready within ${Math.round(config.startupTimeoutMs / 1000)}s${tail()}`)
  } catch (error) {
    stopChild(state)
    throw error
  }
}

function proxyHandler(config, state) {
  return async function handleProxy(request) {
    if (request.method !== 'POST') {
      return jsonResponse({ error: 'method not allowed' }, 405)
    }

    let payload
    try {
      payload = await request.json()
    } catch {
      return jsonResponse({ error: 'request body must be a JSON object' }, 400)
    }
    if (!payload || typeof payload !== 'object') {
      return jsonResponse({ error: 'request body must be a JSON object' }, 400)
    }

    const method = payload.method === 'POST' ? 'POST' : payload.method === 'GET' ? 'GET' : ''
    const pathname = typeof payload.path === 'string' ? payload.path : ''
    if (!method || !allowedMethod(method, pathname)) {
      return jsonResponse({ error: `unsupported context-engine operation: ${method || '?'} ${pathname || '?'}` }, 400)
    }

    let port
    try {
      if (state.port !== null && state.child && state.child.exitCode === null) {
        port = state.port
      } else {
        if (!state.starting) {
          state.starting = startServer(config, state)
            .then((startedPort) => {
              if (state.disposed) throw new Error('plugin has been disposed')
              state.port = startedPort
              return startedPort
            })
            .finally(() => {
              state.starting = null
            })
        }
        port = await state.starting
      }
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error)
      return jsonResponse({ error: message }, 503)
    }

    if (state.disposed) return jsonResponse({ error: 'plugin has been disposed' }, 503)

    let url
    try {
      url = new URL(`http://127.0.0.1:${port}${pathname}`)
      const query = payload.query && typeof payload.query === 'object' ? payload.query : null
      if (query) {
        for (const [key, value] of Object.entries(query)) {
          if (value === undefined || value === null || value === '') continue
          url.searchParams.set(key, String(value))
        }
      }
    } catch {
      return jsonResponse({ error: 'invalid context-engine path' }, 400)
    }

    const headers = { accept: 'application/json' }
    if (config.token) headers.authorization = `Bearer ${config.token}`
    let body
    if (method === 'POST') {
      headers['content-type'] = 'application/json'
      body = JSON.stringify(payload.body && typeof payload.body === 'object' ? payload.body : {})
    }

    let response
    try {
      response = await fetch(url, {
        method,
        headers,
        body,
        signal: AbortSignal.timeout(120_000),
      })
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error)
      return jsonResponse({ error: `context-engine request failed: ${message}` }, 502)
    }

    const text = await response.text()
    let forwarded
    try {
      forwarded = JSON.parse(text)
    } catch {
      forwarded = { error: text || `context-engine returned HTTP ${response.status}` }
    }
    if (!response.ok) {
      const message = forwarded && typeof forwarded === 'object' && typeof forwarded.error === 'string'
        ? forwarded.error
        : `context-engine returned HTTP ${response.status}`
      return jsonResponse({ error: message, engine_status: response.status }, response.status)
    }
    return jsonResponse(forwarded, response.status)
  }
}

/**
 * Apply the Context Engine panel host plugin.
 * @param {import('@deepseek-ai/cordis').Context} ctx
 * @param {object} rawConfig
 */
export function apply(ctx, rawConfig) {
  const config = normalizeConfig(rawConfig)
  const state = createState()

  ctx.effect(() => () => {
    state.disposed = true
    stopChild(state)
  }, 'context-engine-panel: server')

  ctx.inject(['connection'], (scope) => {
    scope.effect(() => scope.connection.fetch.register({
      path: RPC_PATH,
      methods: ['POST'],
      requestBody: 'buffered',
      fetch: proxyHandler(config, state),
    }), `context-engine-panel: ${RPC_PATH}`)
  })
}
