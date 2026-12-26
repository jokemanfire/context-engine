# Context Engine panel

## Purpose

This bundle makes the local context-engine data visible inside DSH Web without a second browser app or a manually started server. It reuses the engine's own HTTP API for statistics, retrieval, assembly, archive and cache reports.

## Surfaces

| Surface | Slot | What it shows |
| --- | --- | --- |
| Right sidebar tab | `sidebar.right.pane.tab` (type `context-engine`) | Compact dashboard, scrollable, available per session |
| Settings page | `settings.section` id `context-engine`, order 20 | Full-width dashboard under Settings → 上下文引擎 |
| Composer dock | `conversation.composer.dock` | Small **引擎** button that opens the sidebar tab |

The right-sidebar tab also contributes a guide entry so it can be discovered from the sidebar's guide page. It does not auto-open.

## Host protocol

The host starts `<root>/.ctxe/bin/ctxe serve --port <p> --host 127.0.0.1` for the first free port in `port..port+portSpan-1`, polls `/healthz`, and forwards allow-listed calls:

- GET: `/v1/stats`, `/v1/retrievers`, `/v1/sources`, `/v1/chunks`, `/v1/chunks/<id>`, `/v1/archive`, `/v1/archive/<id>`, `/v1/cache`, `/v1/search`
- POST: `/v1/reindex`, `/v1/search`, `/v1/assemble`, `/v1/compress`

A single browser-callable exact route `POST /api/context-engine/proxy` is registered through `ctx.connection.fetch.register`. Its JSON body is `{method, path, query, body}`. The route is authenticated by the normal DSH Web session; the engine port stays on loopback.

Responses pass through with the engine's status. Startup failures return 503, upstream failures 502, invalid operations 400. The child is stopped (SIGTERM, then SIGKILL after 3 s) when the plugin is disposed.

## Engine API additions used by the panel

- `GET /v1/chunks?q=&kind=&scope=&page=1&page_size=50` — paginated summaries (`content` replaced by `preview` and `content_chars`), overall `kind_counts` and `scope_counts`, filters `kind`, `scope`, and a text term over title/content/path/tags.
- `GET /v1/archive?q=&limit=20` — archive stats and metadata (newest first) or archive search results with restored text.
- `GET /v1/archive/<id>` — entry metadata and restored original text.
- `GET /v1/cache?days=14&limit=10` — prompt-cache report from DSH session logs, cached in memory for 300 s per `(days, limit)` pair.

## UI behavior

- **Overview** reuses `/v1/stats` (`source_specs` included) and shows kind distribution as horizontal bars, toggleable between block count and token count.
- **检索与装配** posts to `/v1/search` or `/v1/assemble` (`format: "json"`). Search hits can expand full content and explanation; assembly shows token usage, budget, dropped/truncated notes, warnings, violations, packed text and selected chunks.
- **内容库** loads `/v1/chunks` with server-side paging (30 per page) and opens `/v1/chunks/<id>` for full content + provenance.
- **归档** loads `/v1/archive`, supports keyword search, and opens `/v1/archive/<id>` to show the restored original text and compression metadata.
- **缓存** loads `/v1/cache`; day windows 7/14/30/90 are selectable. The first computation can take a few seconds; subsequent calls are cached by the engine.
- Header **刷新** re-queries every visited tab (stats, chunk list/detail, archive list/detail, cache, and re-runs the last search/assembly request). **重建索引** calls `POST /v1/reindex`, then refreshes.
- All API failures render an inline alert; no automatic retries.

## Styling and localization

The client uses only `--dsw-alias-*` design tokens (plus `--dsw-font-*`), injects one scoped `<style>` tag (`.CTX_` prefix) and removes it on dispose. Text is supplied by `ctx.locale` with inline `zh`/`en` dictionaries; package metadata lives in `locale/zh.json` and `locale/en.json`.

## Files

- `index.js` — host plugin (child-process lifecycle, loopback port selection, proxy route)
- `client.js` — module-loader client (dashboard, sidebar/settings/dock registrations)
- `package.json`, `cordis.patch.yml`, `locale/*.json`, `icon.svg`
