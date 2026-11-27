# filedex architecture

A managed file store and searchable tag database for a small host (Python stdlib,
SQLite, existing extractor dependencies). One `storage.root`, normally `~/Storage`.
The CLI and HTTP server call the same storage functions; there are no indexed roots
or automatic import sources.

## Modules

| module | responsibility |
|---|---|
| `storage.py` | categories, Inbox publication/listing/polling, organize/split, rename, trash/restore/empty/purge, layout check/fix, rebalance |
| `library.py` | migration import specs: plan/apply/undo, summaries and compatible JSONL journals |
| `indexer.py` | full scan, metadata registration, stable-id relocation, bounded extraction, after-index rules/backups/views |
| `db.py` | schema v6, migrations, shared search/facet/tag/rule/bulk predicates + semantic/hybrid RRF search |
| `keywords.py` | optional LLM keywords from extracted content: batch phase after extraction, manual edits, search/facet helpers |
| `embeddings.py` | optional dense embeddings (`emb` table) via OpenAI-compatible `/embeddings` + lazy `sqlite-vec` cosine ranking |
| `config.py` | new config defaults, one-time in-memory legacy translation, shared Chinese category validation, secret masking |
| `tags.py`, `views.py` | hierarchical tags, rules, suggestions, backups and generated symlink views |
| `cli.py`, `cli_storage.py`, `cli_library.py`, `cli_tags.py` | shared backend commands |
| `web/server.py` | HTTP dispatch, auth, confined paths, child indexing/thumbnail processes, in-process jobs, Inbox/extraction/thumbnail scheduler |
| `web/api_storage.py`, `api_files.py`, `api_admin.py` | storage, file/search and extraction/settings API; other route modules retain their roles |
| `llm.py`, `plugins.py`, `agent.py`, `tokens.py` | providers/extractors, read-only agent and API tokens (read-only/read-write, allow/deny tag scope) |
| `web/api_advanced.py` | read-only SQL query route + LLM that writes the SQL (config `query`) |
| `zipstream.py` | stored ZIP writer with an exact size up front (multi-file download, `/api/zip`) |
| `thumbs.py` | pre-generated thumbnail cache (images via Pillow, video frames via ffmpeg) |
| `web/` (repo root) | frontend: Preact + @preact/signals + Vite + TypeScript in `web/src`, built into `web/dist` |

## Data model

`files` has stable integer ids, absolute path/dir/name/ext, metadata, plugin/status,
origin and scan generation. Schema v3 adds `trashed REAL` (NULL means live) and
`trash_from TEXT`; v4 adds `files.thumb_mtime/thumb_ok` (mtime the cached thumbnail was
made for, and whether it worked) and `tags.ord` (manual sibling order, 0 = by count) and
`tags.hidden` (folded in the sidebar). v5 adds the FTS column `kw` (keywords, one per line;
the v4 table is rebuilt once on upgrade), `files.kw_status/kw_error` (NULL = to do once the
body is non-empty, `done`, `error`, `manual`) and `tags.fav` (favorites position, 0 = none;
favorites survive prune like pinned tags). v6 adds `emb(file_id, chunk, v BLOB) WITHOUT ROWID`
(normalized little-endian float32 vectors) and `files.emb_status/emb_error` (NULL = to do once
body or kw is non-empty, `done`, `error`); `meta.emb_model` (`<model>@<dim>`) identifies the
active model so changing model or dimensions wipes and re-embeds all rows cleanly. A trashed folder and its indexed descendants retain ids, body and
tags, with paths relocated under `.fdx-trash`. The FTS5 trigram table uses file ids as
rowids.

`db._build()` excludes trashed files by default for search, facets, tag tree, rules
and bulk selection; `trashed=True` selects trash instead. Stats and suggestions ignore
trash. Agent SQL reads a live files view; FTS queries must directly join that view
(`FROM fts JOIN files f ON f.id=fts.rowid`), so raw trashed text is not exposed. Shared filters include repeatable `category` (OR; path below root/category)
and `trashed=1`. API search rows include a computed category; show includes trashed.

## Writes and safety

Every public storage mutation takes `util.acquire_lock`, or accepts `locked=True`
when the caller already holds that lock. Web rebalance jobs use `State.start_job`'s
lock; scans and migration apply/undo also use the bulk lock. Extraction takes a separate `extract` lock (keyword and embedding runs take their own `keywords` / `embeddings` locks) (`acquire_lock(kind="extract")`), so only one
extraction runs at a time but uploads, organize, rename and trash proceed alongside it.
That is safe because extraction writes results by file id and only when the row is still
pending with the mtime it read (a move keeps id and mtime; a replaced file is redone; an
error after a move leaves the row pending). `filedex index` with a scan holds both locks
and drops the bulk lock as soon as the scan ends. Uploads receive the body with no lock
and wait up to 20 s for the bulk lock only to publish. SQLite WAL supports small
concurrent tag/manual edits.

Storage moves use same-filesystem `os.rename`, followed by `Indexer.relocate`, never
deleting/reinserting the moved row. Names are checked as single segments. Real paths
must stay inside storage, cannot traverse symlinks, and public operations reject
`.fdx-*` paths. Uploads stream to an internal stage, then publish under Inbox with a
collision suffix. Every move records the migration-compatible JSONL shape (`op`,
`mode`, `src`, `dst`, `tags`, `size`, `mtime`; storage records also capture trash state)
in `<db parent>/library-journal/`. Undo accepts these journals (upload undo parks the file in trash). Empty/purge trash are
the destructive store operations. See LIBRARY.md for migration-copy undo semantics.

## Scanning and extraction

Full scans happen on demand through `/api/sync` or `filedex index`. The only scope is
storage.root. Scandir skips `.fdx-*` at every level and confines followed symlinks.
Metadata upserts are batched. SQL temporary tables match unique vanished/new file
metadata without loading the candidate population into Python; old ids survive.
Unseen live rows (including old out-of-scope roots) are deleted in batches. Trashed
rows are never removed by a scan. `register`/`register_dir`/`relocate` use
`db.live_generation()` for writes outside a scan.

Extraction has a bounded thread pool and a single database writer. `--no-scan`
extracts pending rows only; `--newest-first` orders by descending id. Manual body rows
are preserved. An LLM reply without text raises `llm.EmptyReply` (after one retry with a
doubled token budget when `finish_reason=length`), so the row becomes an error, not an
empty success. Plugins may define `incomplete(body, options)`; `filedex reextract
incomplete` / `POST /api/reextract {"scope":"incomplete"}` re-queues done rows it flags.
Keywords are a separate phase (`keywords.run`: newest first, small LLM pool, single writer;
a result is kept only if the body version — `indexed_at` — is unchanged). CLI `filedex
index` still runs it after extraction when `keywords.enabled`; the web runs it as its own
job (below). Connection failures (DNS, refused, timeout) stop a batch without marking rows. Changing a body resets generated keywords
(`indexer.reset_keywords`) and stored embeddings (`indexer.reset_embeddings`); manual keywords stay.
Embeddings (`embeddings.run`) run sequentially in small chunk batches (`substr`-capped body reads,
client-side Matryoshka truncation + L2 normalization to `dim`, default 512) so child memory stays low.
Semantic/hybrid search (`db.search(mode="semantic"|"hybrid")`) lazily loads `sqlite-vec` scalar
functions (`vec_distance_cosine`) on a plain `emb` join with `db._build(text=False)` (inheriting all
structural filters and token scopes) using a bounded top-N sorter (no `GROUP BY` temp B-tree) and
RRF fusion for `hybrid`. After indexing, rules, daily tag
backups and optional views run.

## Scheduler and jobs

The scheduler polls only the Inbox tree every `storage.inbox_poll_seconds`, registering
new/changed entries and dropping vanished Inbox rows; it never organizes them. It
purges expired trash once per day. If `auto_extract` is enabled, pending work exists,
and extraction is not paused or busy, it runs a child process. Background work (auto
extraction, thumbnails, keywords) only runs when the user has been idle for
`IDLE_SECONDS` (30 s): any write request (upload, tag, organize, …; not the background
controls themselves) kills those children so they never hold the database, and they resume
later. Thumbnails/keywords commit per row so the write lock is never held across slow work:

```
filedex index --no-scan --limit <extract_batch> --newest-first --trace
```

(with `--no-keywords --no-embed --no-thumbs`). It continues productive batches immediately and backs
off when plugins cannot make progress. `/api/sync` queues a scan plus one limited
extraction batch. Thumbnail batches share that slot but yield to any user action.

Keywords and embeddings each have their own thread and child slot (`State.keyword_loop` / `State.embed_loop`,
sharing `_phase_loop`; `filedex keywords run` / `filedex embed run` with `--force --limit`, own locks),
so they run alongside extraction and thumbnails: automatically when enabled, or after "Generate now"
(`/api/keywords/generate`, `/api/embeddings/generate`) until nothing is left. The phase module is imported
lazily so disabled phases add no startup memory. An extraction batch wakes both.

`/api/stop {"kind"}` pauses one of extract | keywords | embeddings | thumbs (killing its child); no kind
pauses all of them and cancels an in-process job.
Status exposes that pause and live pending/Inbox/trash counts. No periodic full scan,
settling timer, source importer or automatic organizer remains.

API version 3 retains `/api/v1` aliases and existing cookie/Bearer/signed-link auth.
Token limits are enforced in `Req._dispatch` before handlers run: `route(..., scoped=, write=)`
declares whether a handler applies `req.scope` and whether it writes (default: POST). Limited
tokens are refused on any route not marked `scoped=True` (deny by default); scoped handlers use
`req.filters()` (search filters + `scope`) for lists and `req.check_ids()` / `db.in_scope()` for
single files. `db._build(scope=(allow, deny))` uses the same tag/folder-tag matching as filters.
Session-only storage/settings operations are specified in API.md.

## Thumbnails

Browsing never decodes originals. `thumbs.run()` makes 320px JPEGs newest first into
`<data>/thumbs/<id%256>/<id>-<size>-<mtime>.jpg` and records `thumb_mtime/thumb_ok`; a
changed mtime makes the file pending again, a failure is not retried until it changes
(or `--force`). The scheduler runs `filedex thumbs --limit <storage.thumb_batch>` as a
child process when `storage.auto_thumbs` is on and nothing else is busy; user jobs and
sync kill that batch (it resumes later). `filedex index` ends with a thumbnail pass
unless `--no-thumbs`. Search/Inbox/ls rows carry `thumb` (cached and current), and the
UI only requests `/api/thumb` for those; larger preview sizes are made on demand by a `filedex thumbs --one` child (the server never loads PIL). `/api/plugins` likewise runs `filedex plugins --json` in a child. SQLite connections use no mmap and a 2–4 MB page cache; the unit sets `MALLOC_ARENA_MAX=2`.

## Frontend

`web/src`: Preact components with signals for shared state (`lib/store.ts`). Mutations
bump `tagsVer`/`filesVer`, and every view that shows that data refetches, so the
sidebar, lists, preview and editor stay in sync. Hash routing (`lib/router.ts`) keeps
filters, page and the open preview/editor (`open=`/`edit=`) in the URL. Build with
`cd web && npm run build` (install.sh does it); the server serves `web/dist` with
immutable caching for hashed `/assets/*` and falls back to `index.html`.

## Tests

`.venv/bin/python -m unittest discover -s tests` uses scratch storage, databases and
config, with a local fake LLM and temporary HTTP servers. No live store is required.
