# Context Engine panel

A DSH Web bundle that shows the local [context-engine](../../) index in the DSH UI.

## What it shows

- **Overview** — chunk/token/source totals, kind distribution (blocks or tokens), sources, retrieval and engine configuration.
- **检索与装配** — run context-engine search or budgeted assembly and inspect scores, explanations, warnings and the assembled text.
- **内容库** — paginated chunk browser with kind/scope/text filters and a full chunk detail view.
- **归档** — reversible archive statistics, archive search, entry metadata and restored original text.
- **缓存** — prompt-cache hit-rate report built from local DSH session logs (read-only, cached for 5 minutes in the engine server).

The same dashboard is available as a right-sidebar tab (all sessions), as a page under **Settings → 上下文引擎**, and via a small **引擎** button in the composer dock.

## How it works

`index.js` (host) starts the workspace's `.ctxe/bin/ctxe serve` process lazily on loopback (ports 8787–8791) and registers one authenticated exact route:

```
POST /api/context-engine/proxy
{ "method": "GET" | "POST", "path": "/v1/...", "query": {...}, "body": {...} }
```

Only allow-listed read operations (plus `reindex`, `search`, `assemble`, `compress`) are forwarded. The browser never talks to the engine port directly; requests use the existing DSH Web session cookie.

`client.js` registers the dashboard as:

- a right-sidebar tab type `context-engine` (body + title slots, guide entry),
- a global settings section `context-engine` (with icon),
- a `conversation.composer.dock` button that opens the sidebar tab.

## Requirements

- The workspace has `.ctxe/bin/ctxe` and `.ctxe/context-engine.toml` (as in the default workspace).
- The local `context-engine` source includes the `GET /v1/chunks` (filters, pagination, `kind_counts`, `scope_counts`), `GET /v1/archive` / `/v1/archive/<id>` and `GET /v1/cache` routes added for this panel.

## Configuration

In `cordis.patch.yml`:

```yaml
- insert:
    - id: context-engine-panel
      name: '@local/dsh-plugin-context-engine-panel'
      config:
        root: '/path/to/workspace'
        # launcher: '/path/to/.ctxe/bin/ctxe'
        # port: 8787
        # portSpan: 5
        # token: ''
        # startupTimeoutMs: 45000
        # env: {}
```

`root` defaults to the DSH process working directory, `launcher` to `<root>/.ctxe/bin/ctxe`. The host owns and stops the child process on plugin disposal. The checked-in `cordis.patch.yml` intentionally leaves `root` unset so the repository does not carry a machine-specific path: set `root` (or `DSH_CONTEXT_ENGINE_ROOT`) to the workspace that contains `.ctxe/`; the host does not guess from the session.

## Installing

Load the bundle in the profile with the plugin manager (or the bundle install UI), make sure the row's `root` points at your workspace, then reload the DSH Web page. No separate HTTP server or tray process is needed.

## Notes

- Data comes from the context-engine HTTP API; the panel is read-only apart from **重建索引** (`POST /v1/reindex`), which calls `engine.refresh(force=True)`.
- The engine server is started on the first panel request and kept for the lifetime of the plugin, so the first load may take a few seconds while the index is loaded.
- Cache statistics are computed from `~/.dsh/sessions/**/*.jsonl.zstd` via `zstd`; the first call for a `(days, limit)` pair may take a couple of seconds, later calls are served from a 5-minute in-memory cache.
