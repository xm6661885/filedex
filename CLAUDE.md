# filedex

Local file indexer + search + tag library ("spotlight for agents"). Python 3.13 stdlib + Pillow/pillow-heif/mutagen/pypdf in `.venv` (uv). Host is low-spec (1.8 GB RAM, Atom): keep memory small, no heavy deps. Design docs: `docs/ARCHITECTURE.md`, `docs/LIBRARY.md`, `docs/API.md` — keep them in sync with code changes.

## Layout
- `filedex/config.py` — JSON config at `~/.config/filedex/config.json` (`FILEDEX_CONFIG_DIR` overrides, used for tests). Defaults merged from `DEFAULT`, except collections in `REPLACE` (`llm.providers`) which replace. `redact()/unredact()` mask secrets (web password, provider api keys, plugin `secrets`) as `__unchanged__`.
- `filedex/db.py` — schema, `_migrate()` (bump `SCHEMA_VERSION`), `search()`, `facets()`, `match_rows()`. Tables: `files` (+`origin`), `fts` FTS5 trigram (rowid = files.id), `tags` (full `/` path name, parent_id), `file_tags` (file, tag, source), `rules`, `tag_suggestions`, `meta`. `TagIndex` = in-memory tag tree; tag filters match the whole subtree.
- `filedex/indexer.py` — scan (scandir, batched upsert, generation `seen`) → move detection (`_match_moves`: name+size+mtime, or unique size+mtime+ext; carries body/status/tags/origin) → delete unseen (`drop_rows`) → extract (thread pool, single writer, resumable via `pending`) → `after_index` (rules, daily `tags-backup.json`, optional views). `register()/relocate()/manual_edit()` write rows outside scans.
- `filedex/tags.py` — tag CRUD/rename(merge)/delete/prune, `tree()` (one level with counts within a search), rules (`save_rule`, `run_rules`, templates `{1}..{9} {dir} {parent} {name} {stem} {ext} {year} {month}` via `render()`), LLM suggestions, export/import.
- `filedex/library.py` — flat-by-type library under `library.root`: `plan(specs)` (pure) → `apply(ops)` (copy/move/tree/dedupe, journal) → `undo(journal)`; Inbox, `library.sources`, `rebalance()`. Categories come from config.
- `filedex/llm.py` — `llm.providers` + per-user `{provider, model}` → `resolve()`; `chat()` with retries; `request()` for streaming (agent).
- `filedex/plugins.py` — `plugins/<name>/plugin.json` + `main.py` `extract(path, options)`, optional `check`. `"llm": true` plugins get `options["llm"]` (resolved provider). Folders starting with `_` are not plugins.
- `filedex/cli.py` (+ `cli_tags.py` tag/rule/suggest, `cli_library.py` library/token/views/llm); `util.py` shared parsing, `search_filters()` (one filter vocabulary for web/rules/bulk), `acquire_lock` (flock on `<db>.lock`: one bulk writer).
- `filedex/web/` — `server.py` (route registry, auth: cookie | Bearer token | signed link; `auth="session"` = browser only; Origin check on cookie POSTs; jobs; scheduler; `/api/v1` alias), `api_*.py` route modules, `static/` (index.html + app.js + app.css, no build).
- `filedex/tokens.py` — API tokens (sha256 in `<config dir>/tokens.json`). `filedex/views.py` — symlink tag tree into `views.dir` (excluded from scans; refuses non-generated dirs).
- Built-in plugins: `text`, `text_llm`, `pdf`, `office`, `audio_tags`, `image_llm`.
- `deploy/` — CLI wrapper, user systemd unit, nginx block. `install.sh` is idempotent. `scripts/migrate/*.json` — library import specs used for real migrations.
- `tests/` — `.venv/bin/python -m unittest discover -s tests` (temp dirs, fake LLM). Run after every change.

## Library model (do not regress)
Folders = file type only (`Pictures/Videos/Music/Documents/Software/Archives/Projects/Others` + `Inbox`), flat; projects (marker files) stay whole. All other structure is hierarchical tags. `file_tags.source`: `manual`/`import`/`llm` are user data (exported, survive), `rule:N` is recomputed and never edited by hand. Library operations must keep file ids (relocate, not delete+insert), never delete user files (move-mode duplicates are parked in `Inbox/.fdx-duplicates`), journal every op, and refuse when the library root isn't indexed. `.fdx-*` names are internal (temp/staging) and never indexed.

## Manual edits / file manager
- `status='manual'`: body set via `/api/edit`; scans keep it, extraction never overwrites it. Rows are still deleted when the file vanishes. `/api/index_file` re-extracts and clears manual.
- Rows written outside a scan use `db.live_generation()` so a concurrent scan won't delete them and a later one still can.
- File APIs (`/api/ls|file|thumb|upload`) are confined to realpaths under configured roots. `/api/file` supports Range; inline HTML/SVG/JS served as text/plain + sandbox CSP.
- Web runs indexing as a child `filedex.cli index --trace` process in its own session; stop = SIGKILL the group. Library/suggest jobs run in-process (`State.start_job`).
- Search `field=fast` (CLI `-F`, web `fast=1`): name+path only.

## Search semantics (do not regress)
Strict case-insensitive substring match, terms ANDed, `"quoted"` keeps spaces. Terms >=3 chars use FTS trigram MATCH; shorter terms (e.g. 1–2 CJK chars) fall back to LIKE so they are never missed. Snippets use `[`/`]` markers. Extra syntax: unquoted `-term` excludes (LIKE NOT), `a|b` OR within a term group (FTS OR if all alts >=3 chars). `db._build()` holds shared filter/WHERE logic for search, facets, tag tree, rules and bulk tagging. `tag=X` matches X and all descendants; an unknown tag matches nothing.

## Ops
- Service: `systemctl --user {status,restart} filedex`, logs `journalctl --user -u filedex`. Restart after code changes.
- Web: `[::]:8768`, nginx `filedex.xm728070.dpdns.org` (block lives in `~/nginx/sites.conf`, copy in `deploy/nginx.conf`). Reload: `sudo nginx -t && sudo systemctl reload nginx`.
- Skill: `SKILL.md` -> `~/.agents/skills/filedex/`, symlinked from `~/.claude/skills/filedex`. Re-run `./install.sh` after editing it.
- Test against a scratch tree: `FILEDEX_CONFIG_DIR=/tmp/x/cfg` with a config whose `roots`/`db_path`/`library.root` point into /tmp; clean up after.
- Changing a file's plugin routing or content re-extracts it; `filedex index --retry-errors` retries failures.
- Data: `~/.local/share/filedex/` — `index.db`, `tags-backup.json`, `library-journal/*.jsonl`, `thumbs/`.

## Status / handoff (update when things change)
Last session 2026-10-15 (commit e764bea):
- Built: hierarchical tags + rules + AI suggestions (`tags.py`), flat library import/undo (`library.py`), unified `llm.providers` (keys migrated as `xm-agent` / `xm-index`; old config backed up at `~/.config/filedex/config.json.bak-20261015`), API tokens, modular `web/` with 浏览/整理 tabs, docs/API.md for a future iOS app, tests.
- Migrated: `/mnt/extdisk/Storage/*` (minus Pictures/地铁打卡) + `~/Agents/collect` **copied** into `~/Storage` with `scripts/migrate/extdisk-2026-10.json` (4023 ops, 74 GB, 0 errors, journal `20261015-113443.jsonl`). Old folder meaning → tags. Music/INDEX playlists → `歌单/*` + rules 歌手/周杰伦, 歌手/陈奕迅, 人物/永雏塔菲 (`scripts/migrate/music_index_tags.py`). Collect notes hand-tagged (`scripts/migrate/collect-tags.json`). `/mnt/extdisk` untouched; Bilirecord not copied.
- Config now: roots = `~/Storage` + `/mnt/extdisk/Bilirecord`; `scan_interval_minutes=0`, `concurrency=2` — the user stopped a big index run because RAM nearly ran out. **Don't start large index/LLM jobs without asking; use small batches** (`filedex index --limit 100`).

TODO (next session):
1. ~1140 files still `pending` extraction (≈600 images/image_llm, ≈390 code/text_llm, ≈240 text). Run in small batches when the user agrees, then re-enable `scan_interval_minutes` (was 60).
2. A code review of the new modules was interrupted (memory); redo it with one small agent when idle and fix findings (+tests).
3. Auto-writers still write to old paths: SCNU WeChat archive (every 2h → /mnt/extdisk/Storage/SCNU), BililiveRecorder (→ /mnt/extdisk/Bilirecord), collect agent (→ ~/Agents/collect). Plan: `library.sources` copy specs + `auto_organize`, or point them at `~/Storage/Inbox`. User said later.
4. Decide the fate of `/mnt/extdisk/Storage` once the experiment is accepted (keep as backup / delete); openlist exposes it as `/Storage` and `~/Storage` as `/SSD`; Music README links into openlist URLs.
5. Optional: more rules (e.g. SCNU docs mentioning 华南师范 without 机构 tag — 26 found), AI suggestions for the ~3100 untagged files (in batches), `views.dir` symlink tree, iOS app.
