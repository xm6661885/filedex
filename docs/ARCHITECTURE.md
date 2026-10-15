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
| `db.py` | schema v3, migrations, shared search/facet/tag/rule/bulk predicates |
| `config.py` | new config defaults, one-time in-memory legacy translation, shared Chinese category validation, secret masking |
| `tags.py`, `views.py` | hierarchical tags, rules, suggestions, backups and generated symlink views |
| `cli.py`, `cli_storage.py`, `cli_library.py`, `cli_tags.py` | shared backend commands |
| `web/server.py` | HTTP dispatch, auth, confined paths, child indexing, in-process jobs, Inbox/extraction scheduler |
| `web/api_storage.py`, `api_files.py`, `api_admin.py` | storage, file/search and extraction/settings API; other route modules retain their roles |
| `llm.py`, `plugins.py`, `agent.py`, `tokens.py` | providers/extractors, read-only agent and authentication tokens |

## Data model

`files` has stable integer ids, absolute path/dir/name/ext, metadata, plugin/status,
origin and scan generation. Schema v3 adds `trashed REAL` (NULL means live) and
`trash_from TEXT`. A trashed folder and its indexed descendants retain ids, body and
tags, with paths relocated under `.fdx-trash`. The FTS5 trigram table uses file ids as
rowids. `tags`, `file_tags`, `rules`, `tag_suggestions` and `meta` retain their schemas.

`db._build()` excludes trashed files by default for search, facets, tag tree, rules
and bulk selection; `trashed=True` selects trash instead. Stats and suggestions ignore
trash. Agent SQL reads a live files view; FTS queries must directly join that view
(`FROM fts JOIN files f ON f.id=fts.rowid`), so raw trashed text is not exposed. Shared filters include repeatable `category` (OR; path below root/category)
and `trashed=1`. API search rows include a computed category; show includes trashed.

## Writes and safety

Every public storage mutation takes `util.acquire_lock`, or accepts `locked=True`
when the caller already holds that lock. Web rebalance jobs use `State.start_job`'s
lock; CLI indexing and migration apply/undo also use the bulk lock. SQLite WAL
supports small concurrent tag/manual edits.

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
are preserved. After indexing, rules, daily tag backups and optional views run.

## Scheduler and jobs

The scheduler polls only the Inbox tree every `storage.inbox_poll_seconds`, registering
new/changed entries and dropping vanished Inbox rows; it never organizes them. It
purges expired trash once per day. If `auto_extract` is enabled, pending work exists,
and extraction is not paused or busy, it runs a child process:

```
filedex index --no-scan --limit <extract_batch> --newest-first --trace
```

It continues productive batches immediately and backs off when plugins cannot make
progress. `/api/sync` queues a scan plus one limited extraction batch. `/api/stop`
kills the extraction process group and pauses automatic extraction until `/api/extract`.
Status exposes that pause and live pending/Inbox/trash counts. No periodic full scan,
settling timer, source importer or automatic organizer remains.

API version 3 retains `/api/v1` aliases and existing cookie/Bearer/signed-link auth.
Session-only storage/settings operations are specified in API.md. Frontend static
files are independent of this backend change.

## Tests

`.venv/bin/python -m unittest discover -s tests` uses scratch storage, databases and
config, with a local fake LLM and temporary HTTP servers. No live store is required.
