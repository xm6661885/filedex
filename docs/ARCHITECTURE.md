# filedex architecture

Small, stdlib-first, single-process service for a low-spec host (1.8 GB RAM, Atom CPU).
One SQLite database; the web server, CLI and background jobs share the same modules.

```
            ┌──────────── web/ (HTTP JSON API + static UI) ────────────┐
 browser ── │ server.py  routes, auth (cookie | Bearer | signed link),  │ ── iOS app / scripts
            │            jobs, scheduler                                │
            │ api_files  api_tags  api_library  api_admin  api_agent    │
            └──────────────────────────┬───────────────────────────────┘
 cli.py + cli_tags.py + cli_library.py │        (same functions)
            ┌──────────────────────────┴───────────────────────────────┐
            │ indexer.py   scan → move detection → extract → rules      │
            │ tags.py      tag tree, rules, LLM suggestions, export     │
            │ library.py   flat-by-type storage: plan / apply / undo    │
            │ views.py     symlink tree export                          │
            │ agent.py     read-only SQL search agent                   │
            │ llm.py       providers → OpenAI-compatible chat           │
            │ plugins.py   extractor discovery (plugins/<name>/)        │
            │ db.py        schema, migrations, search/_build, facets    │
            │ config.py  util.py  tokens.py                             │
            └──────────────────────────────────────────────────────────┘
```

## Data model

| table | purpose |
|---|---|
| `files` | one row per path: metadata, extractor `plugin`, `status`, `origin` (import source), `seen` (scan generation) |
| `fts` | FTS5 trigram (`name`, `path`, `body`), `rowid = files.id` |
| `tags` | tag tree; `name` is the full `/` path (unique, case-insensitive), `parent_id`, display metadata, `pinned` |
| `file_tags` | `(file_id, tag_id, source)`; source = `manual` · `import` · `llm` · `rule:<id>` — the same tag can be present for several reasons, removing one reason keeps the others |
| `rules` | saved search (`query` + JSON `filters`) → JSON tag templates, `ord` |
| `tag_suggestions` | LLM proposals `(file_id, tag, state)` |
| `meta` | generation, scan state, `schema_version` |

Migrations live in `db._migrate()` (gated by `schema_version`); `db.init()` runs them once
before read-only connections.

Ids are stable as long as a path is tracked: the library's own moves rename rows in place
(`Indexer.relocate`), and scans pair vanished rows with new ones (`Indexer._match_moves`),
so content, manual edits and tags survive external `mv` too.

## Indexing pipeline (`indexer.py`)

1. **scan** — `os.scandir` walk of `roots` (excludes, hidden, `.fdx-*`, `views.dir`), batched upsert.
   Size/mtime/plugin change → `pending`.
2. **move detection** — pairs vanished vs. new rows; carries body/status/tags/origin.
3. **delete** rows not seen in this generation (complete scans only).
4. **extract** — thread pool, plugins return text; single writer commits in batches; resumable.
5. **after_index** — run rules, daily tag backup, optional symlink views.

Only one bulk writer runs at a time (`flock` on `<db>.lock`): CLI `index`, the web's child
indexer process, library apply/undo. Small edits (tags, manual body) are short transactions
and can run concurrently (SQLite WAL, busy timeout).

## Search (`db._build`)

All filtering is built in one place and reused by search, facets, the tag tree, rules,
bulk tagging and suggestions. Tag filters expand a tag to its subtree (`TagIndex`, an
in-memory snapshot of the small `tags` table) and become `EXISTS` subqueries.
See CLAUDE.md for the substring semantics that must not regress.

## LLM (`llm.py`)

`cfg.llm.providers` holds endpoints (base_url, api_key, default model, timeout, retries,
token-limit parameter, extra body). Every user — `agent`, `suggest`, and plugins whose
manifest says `"llm": true` — stores only `{provider, model}`; `llm.resolve()` merges them.
Plugins receive the resolved settings as `options["llm"]` (`plugins.discover`).

## Web (`web/`)

`server.py` has the request handler, `@route(method, path, auth)` registry, auth
(`auth=True` cookie or token, `"session"` browser login only, `False` public), the
`State` (console, jobs, scheduler) and a `/api/v1/*` alias. Each `api_*.py` registers
its routes on import. Static UI: `static/index.html` + `app.js` + `app.css`, no build step.

Background work: indexing runs as a child process (`filedex.cli index --trace`) so stop
can kill it instantly; library apply/undo and LLM suggestions run as in-process jobs
(`State.start_job`) with progress in the console log.

## Extension points

| want | do |
|---|---|
| new file type → text | add `plugins/<name>/plugin.json` + `main.py` (`extract(path, options)`); route with `ext_map` |
| model-backed plugin | `"llm": true` in plugin.json, read `options["llm"]`, call `filedex.llm.chat` |
| new tag dimension | just use it (`新维度/值`) — no code |
| new library category | add to `library.categories`, then `library apply --rebalance` |
| auto-import a folder | add a spec to `library.sources` (+ `auto_organize`) |
| new API endpoint | add a function with `@route` in the matching `web/api_*.py` |
| new tag source | write `file_tags` with a new `source` string; `tags.NON_RULE_SOURCES` lists the user-editable ones |
| per-tag UI | `tags.color/icon/description` (already in the API) |
| other clients | Bearer tokens + `/api/v1`, signed links for media; see API.md |

## Tests

`tests/` (stdlib `unittest`, temp dirs, fake LLM server):
`.venv/bin/python -m unittest discover -s tests`.
