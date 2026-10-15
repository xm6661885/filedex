# filedex

Local file indexer + search + tag library ("spotlight for agents"). Python 3.13 stdlib + Pillow/pillow-heif/mutagen/pypdf in `.venv` (uv). Host is low-spec (1.8 GB RAM, Atom): keep memory small, no heavy deps. Design docs: `docs/ARCHITECTURE.md`, `docs/LIBRARY.md`, `docs/API.md` — keep them in sync with code changes.

## Layout
- `filedex/config.py` — JSON config (`FILEDEX_CONFIG_DIR` overrides). Single `storage` section; `load()` translates legacy library keys in memory and drops old roots. `save()` validates categories and writes the new shape. Secrets use `redact()/unredact()`.
- `filedex/storage.py` — managed root, category routing/settings, Inbox upload publication/poll/list/organize/split, rename, trash/restore/empty/purge, check/fix and batched rebalance. Mutations take the bulk lock or require `locked=True`; moves preserve ids and use migration-compatible journals.
- `filedex/db.py` — schema v3 (`files.trashed`, `trash_from`), migrations, search/facets/shared `_build`; live rows by default, `trashed=True` for trash. Tables: files, fts, tags, file_tags, rules, tag_suggestions, meta.
- `filedex/indexer.py` — storage-root-only scandir scan, SQL move matching with stable ids, batched removal of unseen live rows, bounded extraction (`order="new"`), rules/backups/views. Internal `.fdx-*` paths always skipped. `register()/register_dir()/relocate()/manual_edit()` support writes outside scans.
- `filedex/library.py` — migration specs only: plan/apply/undo/journals/summary; uses storage settings. No Inbox specs, auto sources, status or rebalance.
- `filedex/tags.py` — hierarchical tags, shared-filter tree/counts, rules/templates, suggestions and export/import. Trashed files are excluded from live operations.
- `filedex/cli.py`, `cli_storage.py`, `cli_tags.py`, `cli_library.py` — index/search, storage commands, tag/rule/suggest and migration/token/views/llm commands. `util.py` holds parsing, category/trash search filters and flock bulk locks.
- `filedex/web/server.py` — routes, cookie/Bearer/signed-link auth, `/api/v1` aliases, path confinement, child extraction/jobs; scheduler polls Inbox only, purges daily and extracts bounded newest-first batches. `/api/sync` is the only web full-scan trigger; stop pauses auto extraction.
- `filedex/web/api_storage.py` — storage/categories/rebalance, Inbox organize, rename, trash/restore/empty, check/fix and views export. `api_files.py` handles search/files/upload; `api_admin.py` handles status/sync/extract/reextract/config. Other tag/auth/agent/token routes retain their roles. `web/static/` — no-build frontend: `app.js` (helpers, router, modal/toasts, uploads incl. folder drops), `files.js` (sidebar, grid/list, selection, Inbox, trash, detail drawer), `agent.js`, `manage.js` (tags/suggestions/rules), `settings.js`; every file is listed in `server.STATIC_FILES`. UI text is English.
- `filedex/llm.py`, `plugins.py`, `tokens.py`, `views.py`, `agent.py` — shared providers, extractors, hashed API tokens, generated symlink tag views and read-only search agent.
- Built-in plugins: text, text_llm, pdf, office, audio_tags, image_llm. No new dependencies.
- `deploy/` — CLI wrapper/systemd/nginx; `scripts/migrate/` — explicit migration specs. `tests/` — unittest scratch stores/config/DB and fake LLM/HTTP servers.

## Library model (do not regress)
One managed `storage.root` with Inbox, configured flat extension categories, dirs categories
(whole direct-child folders kept intact), and internal `.fdx-*` directories. Nothing leaves
Inbox automatically. All other structure is tags. Moves/renames keep ids/body/tags, use
same-filesystem rename and write library-compatible JSONL journals. Trash retains rows;
only empty/purge permanently delete managed files. See docs/LIBRARY.md and docs/API.md.

## Manual edits / file manager
- `status='manual'`: body set via `/api/edit`; scans keep it, extraction never overwrites it. Rows are still deleted when the file vanishes. `/api/index_file` re-extracts and clears manual.
- Rows written outside a scan use `db.live_generation()` so a concurrent scan won't delete them and a later one still can.
- File APIs (`/api/ls|file|thumb|upload`) are confined to realpaths under storage.root. `/api/file` supports Range; inline HTML/SVG/JS served as text/plain + sandbox CSP.
- Web runs indexing as a child `filedex.cli index --trace` process in its own session; stop = SIGKILL the group. Library/suggest jobs run in-process (`State.start_job`).
- Search `field=fast` (CLI `-F`, web `fast=1`): name+path only.

## Search semantics (do not regress)
Strict case-insensitive substring match, terms ANDed, `"quoted"` keeps spaces. Terms >=3 chars use FTS trigram MATCH; shorter terms (e.g. 1–2 CJK chars) fall back to LIKE so they are never missed. Snippets use `[`/`]` markers. Extra syntax: unquoted `-term` excludes (LIKE NOT), `a|b` OR within a term group (FTS OR if all alts >=3 chars). `db._build()` holds shared filter/WHERE logic for search, facets, tag tree, rules and bulk tagging. `tag=X` matches X and all descendants; an unknown tag matches nothing.

## Ops
- Service: `systemctl --user {status,restart} filedex`, logs `journalctl --user -u filedex`. Restart after code changes.
- Web: `[::]:8768`, nginx `filedex.xm728070.dpdns.org` (block lives in `~/nginx/sites.conf`, copy in `deploy/nginx.conf`). Reload: `sudo nginx -t && sudo systemctl reload nginx`.
- Skill: `SKILL.md` -> `~/.agents/skills/filedex/`, symlinked from `~/.claude/skills/filedex`. Re-run `./install.sh` after editing it.
- Test against a scratch tree: `FILEDEX_CONFIG_DIR=/tmp/x/cfg` with a config whose `storage.root`/`db_path` point into /tmp; clean up after.
- Changing a file's plugin routing or content re-extracts it; `filedex index --retry-errors` retries failures.
- Data: `~/.local/share/filedex/` — `index.db`, `tags-backup.json`, `library-journal/*.jsonl`, `thumbs/`.

## Status / handoff (update when things change)
Session 2026-10-15 (uncommitted on top of 5881b05):
- filedex is now a managed store, not a periodic indexer: one `storage.root` (~/Storage), flat type folders from `storage.categories` (editable in Settings), Inbox uploads stay put until the user organizes them (file → category, folder → whole into a `dirs` category or split with folder names as tags), trash with restore. Backend by codex (storage.py, api_storage.py, cli_storage.py, schema v3); frontend rewritten in English (index.html + app/files/agent/manage/settings.js, no build).
- Live config migrated to the `storage` shape (backup `~/.config/filedex/config.json.bak-20261015-storage`); `/mnt/extdisk/Bilirecord` dropped from the index on purpose (user choice). `storage.auto_extract=false` so nothing heavy starts by itself.
- Tags were wiped by an accidental "clear index" and rebuilt from the import journal with `scripts/migrate/retag_from_journal.py` (104 direct-named tags on 3923 files; export at `~/.local/share/filedex/tags-retag-20261016.json`). Naming is direct (`永雏塔菲/表情包`, `SCNU/Private`, `OS_Images/Windows/早期/XP`, `歌单/*`, `歌手/*`), no dimension prefixes.

TODO:
1. ~2500 files `pending` extraction. Ask before resuming (Settings → Extraction → Resume, or `storage.auto_extract=true`); RAM is tight.
2. Look at the new UI in a real browser (couldn't here) and fix what's off; mobile layout especially.
3. Auto-writers (SCNU WeChat archive, BililiveRecorder, collect agent) still write to old paths; point them at `~/Storage/Inbox` when the user wants.
4. Decide the fate of `/mnt/extdisk/Storage` (backup / delete). Optional: PWA manifest (user suggested looking at ~/next-agent/web), AI tag suggestions in batches, more rules.
