# filedex

Local file indexer + search ("spotlight for agents"). Python 3.13 stdlib + Pillow/pillow-heif/mutagen in `.venv` (uv). Host is low-spec (1.8 GB RAM, Atom): keep memory small, no heavy deps.

## Layout
- `filedex/config.py` — JSON config at `~/.config/filedex/config.json` (`FILEDEX_CONFIG_DIR` overrides, used for tests). Defaults merged in `DEFAULT`.
- `filedex/db.py` — schema + `search()`. `files` table (metadata/status) + `fts` FTS5 `trigram` table (rowid = files.id, columns name/path/body).
- `filedex/indexer.py` — phase 1 scan (scandir, batched upsert, generation marker `seen`, deletes unseen rows after a complete scan); phase 2 extract (thread pool of `concurrency`, single writer thread commits in batches; resumable via `status='pending'`).
- `filedex/plugins.py` — discovery. `plugins/<name>/plugin.json` + `main.py` with `extract(path, options) -> str|None`, optional `check(options) -> errmsg|None`. Extension routing: plugin priority, then `config.ext_map` overrides (`""` disables).
- `filedex/cli.py` — argparse CLI; `flock` on `<db>.lock` ensures a single indexer (CLI or daemon).
- `filedex/web.py` + `static/index.html` — stdlib HTTP server, HMAC cookie auth, login throttling, scheduler thread for periodic scans.
- Built-in plugins: `text` (docs full text), `text_llm` (code: LLM summary + full text), `pdf` (pypdf), `office` (officecli view text), `audio_tags` (mutagen), `image_llm` (Pillow/HEIC -> vision LLM). LLM plugins share `plugins/_shared/llm.py`; creds read at call time from `config_from` (llm-cli config) unless set explicitly. Folders starting with `_` are not plugins.
- Files with no matching plugin still get name/path/size/mtime indexed (status `skip`).
- `deploy/` — CLI wrapper, user systemd unit, nginx server block. `install.sh` is idempotent.

## Search semantics (do not regress)
Strict case-insensitive substring match, terms ANDed, `"quoted"` keeps spaces. Terms >=3 chars use FTS trigram MATCH; shorter terms (e.g. 1–2 CJK chars) fall back to LIKE so they are never missed. Snippets use `[`/`]` markers.

## Ops
- Service: `systemctl --user {status,restart} filedex`, logs `journalctl --user -u filedex`.
- Web: `[::]:8768`, nginx `searchfile.xm728070.dpdns.org` (block lives in `~/nginx/sites.conf`, copy in `deploy/nginx.conf`). Reload: `sudo nginx -t && sudo systemctl reload nginx`.
- Skill: `SKILL.md` -> `~/.agents/skills/filedex/`, symlinked from `~/.claude/skills/filedex`. Re-run `./install.sh` after editing it.
- Test against a scratch tree: `FILEDEX_CONFIG_DIR=/tmp/x/cfg` with a config whose `roots`/`db_path` point into /tmp; clean up after.
- Changing a file's plugin routing or content re-extracts it; `filedex index --retry-errors` retries failures.
