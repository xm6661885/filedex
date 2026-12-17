# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

# filedex

Local file indexer + search + tag library ("spotlight for agents"). Python 3.13+ stdlib + Pillow/pillow-heif/mutagen/pypdf/sqlite-vec in `.venv` (uv). Keep memory small, no heavy deps. Design docs: `docs/ARCHITECTURE.md`, `docs/LIBRARY.md`, `docs/API.md` — keep them in sync with code changes.


## Commands
- Setup/install (venv via uv, CLI wrapper, skill; service is run by svc-panel; runs tests at the end): `./install.sh`
- All tests: `.venv/bin/python -W ignore -m unittest discover -s tests -q`
- One file / one test: `.venv/bin/python -m unittest tests.test_storage` or `.venv/bin/python -m unittest tests.test_core.ClassName.test_name`
- CLI: `.venv/bin/python -m filedex.cli <index|search|reextract|keywords|storage|tag|...>`
- Frontend: `cd web && npm run build` (dist) / `NODE_OPTIONS=--max-old-space-size=380 npm run typecheck`
- After changes: restart the filedex service in svc-panel

## Layout
- `filedex/config.py` — JSON config (`FILEDEX_CONFIG_DIR` overrides). Single `storage` section; `load()` translates legacy library keys in memory and drops old roots. `save()` validates categories and writes the new shape. Secrets use `redact()/unredact()`.
- `filedex/storage.py` — managed root, category `accept` lists (`fits()`: held by hand, never routed; currently unused) and `move_to` (`/api/move`, `storage move`), category routing/settings, Inbox upload publication/`add_file` (CLI `storage add`, used by autotask scripts)/poll/list/organize/split, rename, trash/restore/empty/purge, check/fix and batched rebalance. Mutations take the bulk lock or require `locked=True`; moves preserve ids.
- `filedex/db.py` — schema v6 (`files.trashed`, `trash_from`, `thumb_mtime/thumb_ok`, `kw_status/kw_error`, `emb_status/emb_error`; `tags.ord/hidden/fav`; FTS columns name/path/body/kw; `emb` table), migrations, search (`mode=text|semantic|hybrid` + RRF)/facets/shared `_build` (`text=False` skips query terms for semantic, `keyword=` exact filter, `field=keywords`); live rows by default, `trashed=True` for trash. Tables: files, fts, emb, tags, file_tags, rules, tag_suggestions, meta.
- `filedex/keywords.py` — optional LLM keywords (`cfg.keywords`): own background job in the web (`State.keyword_loop`, separate slot + `keywords` lock, independent of extraction/thumbs; CLI `index` still runs it after extraction), manual set/regenerate, top/attach helpers. Unreachable endpoint = batch stops, rows not marked. A body change resets generated keywords (`indexer.reset_keywords`); manual ones stay.
- `filedex/embeddings.py` — optional dense embeddings (`cfg.embeddings`, off by default) mirroring `keywords.py`: sequential low-memory chunk batches via `llm.embed` (`/embeddings`), client-side truncation+L2 norm (`pack`), model identity wipe (`meta.emb_model`), lazy `sqlite-vec` cosine ranking (`vec_distance_cosine`, no `vec0` / no `GROUP BY`). Own web slot (`State.embed_loop`, `embeddings` lock), reset on body change (`indexer.reset_embeddings`), hidden from agent/SQL schema.
- `filedex/indexer.py` — storage-root-only scandir scan, SQL move matching with stable ids, batched removal of unseen live rows, bounded extraction (`order="new"`; commits only if still pending with the same mtime), `requeue()` (errors/incomplete/all), rules/backups/views. Internal `.fdx-*` paths always skipped. `register()/register_dir()/relocate()/manual_edit()` support writes outside scans.
- `filedex/library.py` — migration specs only: plan/apply/summary; uses storage settings. No Inbox specs, auto sources, status or rebalance.
- `filedex/tags.py` — hierarchical tags, shared-filter tree/counts, rules/templates, suggestions and export/import. Trashed files are excluded from live operations.
- `filedex/cli.py`, `cli_storage.py`, `cli_tags.py`, `cli_library.py` — index/search/reextract/keywords, storage commands, tag/rule/suggest/fav and migration/token/views/llm commands. `util.py` holds parsing, category/trash search filters and flock locks: the bulk lock (scans, moves, uploads' publish step) and a separate `kind="extract"` lock for extraction runs, so background extraction never blocks uploads/organize.
- `filedex/web/server.py` — routes, cookie/Bearer/signed-link auth, `/api/v1` aliases, path confinement, child extraction/jobs; scheduler polls Inbox only, purges daily and extracts bounded newest-first batches; auto extraction/thumbs/keywords run only after 30 s without user write requests (`S.touch()` kills them). `/api/sync` is the only web full-scan trigger; stop pauses auto extraction.
- `filedex/web/api_storage.py` — storage/categories/rebalance, Inbox organize, rename, trash/restore/empty, check/fix and views export. `api_files.py` handles search/files/upload; `api_admin.py` handles status/sync/extract/reextract/config. Other tag/auth/agent/token routes retain their roles.
- `filedex/web/api_dav.py` — read-only WebDAV at `/dav/` (Basic auth, password = token with `dav`), tag tree as folders, token scope applied; switches `dav_flat`/`dav_extra`.
- `filedex/web/api_preview.py` — `/api/preview/office` (officecli → HTML, cached in `<data>/preview/`, one conversion at a time) and `/api/archive[/entry]` (zip/tar listing + single-member reads, never extracted).
- `filedex/thumbs.py` — pre-generated 320px thumbnail cache; scheduler runs `filedex thumbs` batches as a child process (killed when a user job/sync starts), `filedex index` ends with a pass. The UI only requests thumbs for rows with `thumb=1`. On-demand sizes are rendered by a `thumbs --one` child; `/api/plugins` uses `plugins --json` in a child, so the server never imports PIL/pypdf/mutagen. DB: mmap off, small per-connection cache (memory over speed).
- `web/` (repo root) — frontend: Preact + @preact/signals + Vite + TS (same stack as ~/next-agent). `src/lib` (api, store signals + `tagsVer/filesVer` refetch counters, hash router, uploads queue, tag mutations), `src/components` (ui, icons [SVG only, no emoji], FileGrid, Results, Preview, ImageView [zoom/pan], PdfView [pdf.js, touch screens], Editor, TagEditor [chip tag box used everywhere], BulkModals, TagFacets, UploadPanel), `src/pages` (Search home, Files, Sidebar, Tags, Settings, Agent). Build: `cd web && npm run build` → `web/dist`, served by `server._static` (SPA fallback). Rebuild + restart after frontend edits. `tsc --noEmit` with `NODE_OPTIONS=--max-old-space-size=380`. UI text is English; dark mode follows the system.
- `filedex/llm.py`, `plugins.py`, `tokens.py`, `views.py`, `agent.py` — shared providers, extractors, hashed API tokens, generated symlink tag views and read-only search agent.
- Token access (`tokens.py`): `write` + `allow`/`deny` tags (deny wins, sub-tags + folder tags). `server.route(scoped=, write=)`; limited tokens are refused on routes not marked `scoped=True` (deny by default) — when adding a file-exposing route, mark it scoped only after applying `req.filters()`/`req.check_ids()`.
- `filedex/web/api_advanced.py` — Library → Filters → SQL query (components/SqlPanel; `filters` limit rows to the current tag/category view by their `id`): read-only `/api/query/sql` (ro + query_only connection, 15 s cap) and `/api/query/generate` (config `query`, provider xm-agent, prompt `{schema}`/`{now}`). `filedex/zipstream.py` — exact-size stored ZIP for `/api/zip` (multi-select download).
- Built-in plugins: text, text_llm, pdf, office, audio_tags, image_llm, audio_asr (enabled here; off by default: audio_tags lines + asr-cli transcript, ffmpeg cuts 10-min mono 16k MP3 segments; skips files with embedded lyrics and `skip_paths` (default none); priority 10 so it takes over audio when enabled → all audio re-extracts). No new dependencies.
- `deploy/` — CLI wrapper; `scripts/migrate/` — explicit migration specs. `tests/` — unittest scratch stores/config/DB and fake LLM/HTTP servers.

## Library model (do not regress)
One managed `storage.root` with Inbox, configured flat extension categories, dirs categories
(whole direct-child folders kept intact), and internal `.fdx-*` directories. Nothing leaves
Inbox automatically. All other structure is tags. Moves/renames keep ids/body/tags, use
same-filesystem rename. Trash retains rows;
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
- Service: run by svc-panel (cwd = repo root, `.venv/bin/python -m filedex.cli serve`, port 8768); restart it there after code changes.
- Web: `[::]:8768` (direct local/LAN access; no nginx on macOS).
- Skill: `SKILL.md` -> `~/.agents/skills/filedex/`, symlinked from `~/.claude/skills/filedex`. Re-run `./install.sh` after editing it.
- Test against a scratch tree: `FILEDEX_CONFIG_DIR=/tmp/x/cfg` with a config whose `storage.root`/`db_path` point into /tmp; clean up after.
- Changing a file's plugin routing or content re-extracts it; `filedex reextract errors|incomplete|all` re-queues (incomplete = done rows a plugin's `incomplete()` flags, e.g. image_llm with only EXIF lines). Empty LLM replies raise `llm.EmptyReply` (never stored as success); the `free` model is a reasoning model, so plugin `max_output_tokens` defaults to 2000.
- Data & config: `<repo>/data/` — `config.json`, `tokens.json`, `index.db`, `tags-backup.json`, `thumbs/`, `preview/`.

## Status / handoff (update when things change)
Session 2026-10-15/16 (uncommitted on top of 4be1a00): frontend rewritten in Preact/Vite (old `filedex/web/static` removed); schema v4; thumbnails pre-generated in the background; tag order/hide/move + `direct` filter in DB/API/CLI/SKILL.md.
UI: Search is the home page; Library = file manager (click name → full preview over the content area, pencil → per-file edit page), Google-style pager, sidebar (resizable) with Untagged, "Not in sub-tags", drag tags to nest/reorder, double-click/F2 rename, right-click menu, hidden tags folded; files can be dragged onto a sidebar tag. Upload panel shows per-file progress, speed, ETA, retry; uploads always go to Inbox.
Tag tree: clicking a tag also expands it one level; drag middle 56% of a row = nest, thin edges = reorder, a pill label shows which; hovering a collapsed tag while dragging expands it. Menu + Alt+arrows: Move up/down, Indent/Outdent (only way on touch).
Mobile (<=860px / hover:none): bottom tab bar, sidebar drawer stays open when a tap only expands a tag, long press = context menu (bottom sheet) on tags and = select on files, modals become bottom sheets, no HTML5 drag on touch. Zoom disabled; UI chrome is user-select:none (inputs/content bodies stay selectable, see end of base.css). Responsive rules live at the end of pages.css so they win.

Session 2026-10-16: keywords split into their own job/card (Settings → Extraction has three independent cards with pause + explained auto checkboxes); `suggest.prompt` editable (Settings → Models); LLM plugins no longer declare provider/model options; landing page has no tags; mobile: PDFs via pdf.js (lazy chunk), Office previews scaled to fit, preview header/title + Inbox rows fixed. LLM host `llm.xm728070.dpdns.org` had no DNS from this box on 10-16 (keywords back off; 433 DNS-failed rows were re-queued).

Session 2026-10-15 (2): empty-LLM-reply fix + `reextract incomplete`; extract lock split from the bulk lock (fixed "Server busy" during uploads); favorite tags (Tags → Favorites); LLM keywords (Settings → Models → Keywords, off by default); Inbox wording "File …" + tags in the file-all dialog. DB backup before the v5 migration: `~/.local/share/filedex/index.db.bak-v4` (delete once v5 is trusted).

Session 2026-10-16 (2): folder tags. A tag on a folder applies to everything inside it (`db._build` path ranges via `_tagged_dirs`, tag-tree counts, views); organize/upload with tags tag the folder once (upload: top folder `Inbox/<seg>`); split moves folder tags onto files; search `fold=1` (web tag pages) lists a tagged folder once and clicking it opens the folder browser (Inbox folders too, `?cat=Inbox&dir=`). Folder upload asks for tags first. Folders get no `suggested`; they default to the dirs category. Inbox shows full tag paths. Leftover Chinese messages translated (LLM prompts kept).

Session 2026-10-17: keyword filter in Filters; SVG served as image/svg+xml with sandbox CSP (grid draws SVGs <2 MB directly); full tag paths everywhere; selection bar redesigned (one row, scrolls, bounded by sidebar, × to clear) with ZIP download + "Sub-tag…" on tag pages; editor "Back to preview" only when opened from a preview; TagPicker (tree, search, + creates sub-tags) on editor/bulk/organize/folder-upload/token dialogs; folder upload dialog (counts, hidden skipped, merge warning, After upload: keep / whole folder / split) and grouped folder rows in the upload panel; token access UI. Later that day: SQL moved into Library → Filters (scoped to the view), editor opened from a preview returns to it (`from=preview`), no Tag all in the selection bar, Music category renamed to Audio (all audio incl. the 2 Assets/Audio sound effects; songs are told apart by tags), audio_asr enabled for all audio with no path exclusions (1548 rows re-queued 13:35). Not checked in a real browser yet (see TODO 2).

Session 2026-11-21: tag editing reworked. `TagEditor` (chips + input in one box; panel with favorites/popular, matches while typing, tree via "Browse all tags") replaces the comma text field + Pick button on the edit page, preview details (tags editable there, T focuses it), bulk Tags dialog (chips show n/total; × stages removal, + adds to the rest; nothing saved until Apply, Ctrl/⌘+Enter applies), Inbox file dialog and folder upload. Enter only adds a chip, never submits; IME Enter is ignored in all tag/rename inputs. Modals restore focus with preventScroll (Cancel no longer jumps to the top). Inbox selection bar: File = straight to each item's suggestion, arrow menu = one category or the review dialog. Toasts sit above the selection bar. Image preview zooms (click/double-tap, Ctrl+wheel, pinch, +/-/0) and pans; tall images open at full width. Not checked in a real browser yet.

Session 2026-12-03: unified background scheduler in `server.py` (single sequential loop: Sync/Extraction → Thumbnails → Keywords → Embeddings, never concurrent); `cfg.concurrency` now shared across extraction, keywords, and embeddings; schema v7 composite indexes + query optimizations (`tags.tree` 28x faster, `embeddings.rank` `CROSS JOIN` 10x faster, single-pass `/api/status` & `storage.info`, cached schema init, stopped 3s `filesVer` polling spam); `/api/search?stream=1` NDJSON stage progress + `match` reasons (`name`/`path`/`content`/`keyword`/`semantic`/`visual`) + highlighted excerpts + full-width search list + inline loading state on mode switch; Sidebar folds Storage categories (keeps Inbox/Trash) + new Dashboard (`#dashboard`, `/api/dashboard`); Plugins → Extension→plugin lists all indexed extensions (`/api/extensions`) with Refresh button and auto-syncs `files.plugin` on save; fixed `.sticky-act` Save settings bar & Inbox organize layout; `TagEditor` uses Recent tags (via `last_used`), rolled-up counts in `tags.listing()`, click-to-expand folders with explicit Add button, click-to-edit existing tag chips (`onReplace`), and replaced legacy `TagPicker` in `TokenEdit`.

TODO:
1. 1246 image_llm rows are "done" with only EXIF lines (empty model replies). Queue with Settings → Extraction → "Retry empty AI results" or `filedex reextract incomplete` (auto_extract is on, so they run right away; ~1 LLM call each). Ask before running; then decide whether to enable keywords.
2. Look at the new UI (desktop + phone) in a real browser (couldn't here) and fix what's off.
4. BililiveRecorder and the collect agent still write to old paths. Done: autotask wechat/qq_file_archive (tag `SCNU/Timeline/<yyyy.MM>`) and tafi_short/sing_video (tag `ACG/永雏塔菲/短视频`) now use `filedex storage add` via `~/Automations/scripts/lib/filedex_store.py`.
5. Decide the fate of `/mnt/extdisk/Storage`. Optional: PWA manifest, AI tag suggestions in batches, more rules.
