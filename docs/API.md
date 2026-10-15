# filedex HTTP API

Everything the web UI does goes through this JSON API, so an app (e.g. an iOS client)
can do the same. All endpoints are also reachable under `/api/v1/...` — app clients
should use that prefix; it stays stable when the unversioned paths evolve.

Base URL: `https://filedex.xm728070.dpdns.org` (nginx → `[::1]:8768`).

## Authentication

| method | how | can do |
|---|---|---|
| Bearer token | `Authorization: Bearer fdx_…` | everything except session-only settings, category/rebalance/fix/reextract and empty-trash operations |
| Browser session | `POST /api/login {"password"}` → `filedex_session` cookie (HttpOnly, SameSite=Strict, 30 days) | everything |
| Signed link | `?id=&exp=&sig=` from `GET /api/link` | one file / its thumbnail, until `exp` |

Create tokens in **设置 → API Token** or `filedex token create iPhone` (shown once;
stored hashed in `~/.config/filedex/tokens.json`). Revoke with `filedex token revoke ID`.

Cookie-authenticated `POST`s are rejected when the `Origin` header is another site.

`GET /api/info` (no auth) is a capability probe:

```json
{"name": "filedex", "version": "0.1.0", "api": 3, "authed": false,
 "auth": ["cookie", "bearer"], "features": ["search", "tags", "rules", "suggestions", "storage",
 "upload", "range", "thumbs", "signed_links", "agent", "views"], "storage": true}
```

Clients should check `api` (bumped on breaking changes) and `features`.

## Conventions

* Requests: JSON bodies (`Content-Type: application/json`), query strings for `GET`.
* Errors: non-2xx with `{"error": "message"}` — 400 invalid input, 401 not logged in,
  403 forbidden (outside storage.root, cross-origin, token not allowed), 404 not found,
  409 another job is running, 413 too large, 415 unsupported type, 429 rate limited,
  507 disk full.
* Times are Unix seconds (float). Sizes are bytes.
* A **file row** (search results, listings):

```json
{"id": 123, "path": "/home/xm666/Storage/Pictures/IMG_0049.JPG", "name": "IMG_0049.JPG",
 "ext": ".jpg", "size": 2345678, "mtime": 1790000000.0, "ctime": 1790000000.0, "is_dir": 0,
 "plugin": "image_llm", "status": "done", "origin": "/mnt/extdisk/Storage/Pictures/iCloud/IMG_0049.JPG",
 "category": "Pictures", "score": 0, "snip": "…[匹配]…",
 "tags": [{"tag": "来源/iCloud相册", "sources": ["import"]}]}
```

`status`: `pending` (not extracted yet) · `done` · `error` · `skip` (no extractor; name/path
only) · `manual` (body edited by hand). `origin`: where the library imported it from.
`tags[].sources`: `manual` · `import` · `llm` · `rule:<id>`.

### Search filters

Shared by `/api/search`, `/api/facets`, `/api/tags/tree`, rule `filters`, bulk tagging:

| param | meaning |
|---|---|
| `q` | terms ANDed, case-insensitive substrings; `-term` excludes; `a\|b` either; `"quoted phrase"` |
| `field` | `all` (default) · `name` · `path` · `content` · `fast` (= name+path) |
| `ext` | `jpg,png` (repeatable); empty value = files without extension |
| `not_ext` | exclude extensions |
| `under` | path prefix (repeatable, OR) |
| `category` | category name, including Inbox (repeatable, OR; below storage.root/category) |
| `trashed` | `1` selects trashed rows; default excludes them |
| `exclude` | path substring to exclude (repeatable) |
| `tag` | has this tag **or a sub-tag** (repeatable, AND) |
| `not_tag` | has neither this tag nor a sub-tag (repeatable) |
| `tagged` | `1` any tag / `0` untagged |
| `after`, `before` | mtime: `2026-01-01`, `2026-01-01 12:00`, or relative `7d` `12h` `30m` `2w` |
| `min_size`, `max_size` | `500k`, `10M`, `1G` |
| `plugin`, `status` | extractor / status (repeatable) |
| `has_content` | `1` / `0` |
| `regex` | Python regex on full path (case-insensitive) |
| `dirs`, `dirs_only` | include directories / only directories |

## Search & files

### `GET /api/search`
Params: filters + `sort` (`rank` · `mtime` · `mtime_asc` · `size` · `size_asc` · `name` ·
`name_desc` · `path` · `ctime`), `limit` (≤500, default 50), `offset`, `count` (cap for the
total; 0 = don't count), `tags=0` (omit tags for speed).
→ `{"rows": [file row…], "total": n}` (`total` only when `count>0`).

### `GET /api/facets`
`by` = `ext` · `dir` (+`depth`) · `plugin` · `status` · `year` · `month` · `tag`, plus filters.
→ `[{"key", "count", "size"}]`.

### `GET /api/show?id=` (or `?path=`)
File row + `trashed` (NULL or Unix seconds), `body` (indexed text), `body_chars`, `exists`, `category` (library folder),
`tags` (with `rules: [{id, name}]` that maintain them), `suggestions` (pending AI tags).

### `GET /api/file?id=` (or `?path=`) `[&inline=1]`
Streams the file. Supports `Range: bytes=…` (206 / 416), `HEAD`, `Last-Modified`,
`Accept-Ranges`. `inline=1` → `Content-Disposition: inline` (HTML/SVG/JS are served as
`text/plain`, with a sandbox CSP). Use this for AVPlayer / QuickLook / downloads.

### `GET /api/link?id=&ttl=`
Signed, auth-free URLs (default TTL 6 h, max 7 d), for consumers that can't add headers:
`{"file": "/api/file?…&inline=1", "download": "/api/file?…", "thumb": "/api/thumb?…", "expires": ts}`.

### `GET /api/thumb?id=&size=`
JPEG thumbnail of an image (incl. HEIC) or video frame (ffmpeg); `size` snaps to
160/320/640/1024. Cached on disk; `Cache-Control: private, max-age=86400`. 415 for other types.

### `GET /api/ls?path=&sort=name|mtime|size&offset=&limit=`
Real directory listing confined to storage.root: `{"path","parent","entries":[{"name",
"path","is_dir","size","mtime","id","status","plugin","tags"}],"total","offset"}`.
The root lists only category folders and Inbox. `.fdx-*` and symlinks are hidden.
`parent` is null at the root; default path is the root. Unindexed entries have null id
and empty tags. Used for browsing dirs-category collections.

### `POST /api/upload?name=a.jpg[&dir=rel/folder][&tag=x&tag=y]`
Raw bytes, Content-Length required; upload limit `storage.upload_max_mb`, disk reserve
`storage.reserve_mb`. Always lands in Inbox, retaining validated relative directory
segments and registering created directories. Collisions suffix ` (2)`. No `organize`
parameter or automatic organization. Wakes extraction.

→ `{"ok":true,"id":5,"path":"/home/x/Storage/Inbox/rel/folder/a.jpg"}`.

### `POST /api/edit {"path", "body"}` · `POST /api/index_file {"path"}`
Replace the indexed text (status `manual`, never overwritten) / re-extract one file now.

## Tags — the virtual folders

Tags are `/`-separated paths; the first segment is a dimension (`人物`, `主题`, `来源`,
`类型`, `项目`, `机构`, `时间`, `合集`, `状态`… — any new one just works). A file tagged
`人物/永雏塔菲/表情` also appears under `人物/永雏塔菲` and `人物`.

### `GET /api/tags/tree?parent=人物` (+ search filters)
One level of the tree, counted against the current search:

```json
{"tag": {"id": 3, "name": "人物", "label": "人物", "color": null, "icon": null, "description": null, "pinned": 0},
 "path": [{"name": "人物", "label": "人物"}],
 "children": [{"id": 5, "name": "人物/永雏塔菲", "label": "永雏塔菲", "count": 2706, "size": 5000000000,
               "has_children": false, "color": null, "icon": null, "description": null, "pinned": 0}],
 "total": 2723, "direct": 0}
```

Without `parent`: dimensions, plus `total` and `untagged`. Files of a folder:
`GET /api/search?tag=人物/永雏塔菲&sort=mtime`. Typical app navigation: tree level →
child folders + `search?tag=` grid with `/api/thumb` → `/api/show` → `/api/file`.

### `GET /api/tags?prefix=&limit=` → `[{"name", "count", "pinned"}]` (autocomplete)
### `GET /api/tags/file?id=` → tags of one file with sources/rules

### Editing

| endpoint | body | |
|---|---|---|
| `POST /api/tags/add` | `{"ids": [..], "tags": [..]}` | manual tags (creates tags + parents) |
| `POST /api/tags/remove` | `{"ids", "tags"}` | removes manual/import/llm links; rule links stay (`kept_by_rules`) |
| `POST /api/tags/set` | `{"id", "tags"}` | make the file's manual tags exactly this list |
| `POST /api/tags/bulk` | `{"q", "filters": {...}, "add": [..], "remove": [..]}` | every match (≤20000) |
| `POST /api/tags/rename` | `{"from", "to"}` | rename/move a subtree; merges into an existing target; rules updated |
| `POST /api/tags/delete` | `{"name"}` | tag + sub-tags removed from all files |
| `POST /api/tags/meta` | `{"name", "color": "#rrggbb", "icon": "🎵", "description", "pinned"}` | display metadata; pinned tags survive without files |
| `GET /api/tags/export` · `POST /api/tags/import` | export JSON | backup/restore of manual links, metadata, rules |

## Rules

A rule = search + filters + tag templates. After every index run (and on save) its tags
are recomputed: new matches gain them, files that stopped matching lose them.

```json
{"name": "周杰伦", "query": "周杰伦", "filters": {"ext": ["m4a"], "under": ["/home/xm666/Storage/Music"]},
 "tags": ["歌手/周杰伦"], "enabled": true}
```

Templates: `{1}`..`{9}` = N-th folder below the first `under`, `{dir}` = the whole relative
folder path, `{parent}` = containing folder, `{name}` `{stem}` `{ext}`, `{year}` `{month}`
(mtime). A tag whose placeholder can't be filled is skipped for that file.

| endpoint | |
|---|---|
| `GET /api/rules` | `{"rules": [{id, name, query, filters, tags, enabled, ord, last_run, last_count, links}], "placeholders", "filters"}` |
| `POST /api/rules/preview` | rule body → `{"count", "sample": [{id, path, tags}]}` (nothing saved) |
| `POST /api/rules/save` | rule body (+`id` to update) → saved and run |
| `POST /api/rules/delete` | `{"id"}` (its tags disappear) |
| `POST /api/rules/order` | `{"ids": [...]}` run order (later rules can filter on earlier rules' tags) |
| `POST /api/rules/run` | `{"ids": [...]}` or `{}` for all |

## AI tag suggestions

| endpoint | |
|---|---|
| `POST /api/suggest/run` | `{"ids": [..]}` · `{"q", "filters", "limit"}` · `{"untagged": true, "limit"}` → background job |
| `GET /api/suggest?limit=&offset=` | `{"total", "files": [{id, path, name, tags: [{tag, exists}], current: [..]}]}` |
| `POST /api/suggest/resolve` | `{"accept": true/false, "file_id"?, "tags"?}` — accepted tags get source `llm` |

The model sees the path, metadata, current tags, indexed text, and the most used existing
tags (to reuse the vocabulary). Model/provider: `suggest` section in settings.

## Managed storage (API v3)

Every route requires authentication; every POST also checks cookie Origin. **Session**
means cookie login only (Bearer tokens get 403). Paths returned are absolute. Ids are
files.id and remain stable across moves/renames/trash/restore. All errors use
`{"error":"..."}` with 4xx; collisions/busy/nonempty category deletion use 409.

### `GET /api/storage`

```json
{"root":"/home/x/Storage","inbox":{"name":"Inbox","files":3,"bytes":123},
 "trash":{"files":2,"bytes":10},"free_bytes":123,"total_bytes":456,
 "categories":[{"name":"Pictures","ext":[".jpg"],"dirs":false,"default":false,
                "files":2900,"bytes":1,"folders":0}]}
```

Counts/bytes are database non-directory rows; live counts exclude trash. `folders`
counts direct child directory rows in dirs categories. Trash counts all trashed files.

### `POST /api/storage/categories` — session

Body `{"categories":[{"name":"Pictures","ext":[".jpg"],"old_name":"Photos"},
{"name":"Projects","dirs":true},{"name":"Others","default":true}]}` is the full
ordered list. `old_name` is optional, used only for a rename and not persisted.
Validation: nonempty names, no slash/leading dot/Inbox name, unique ignoring case;
lowercase dot-prefixed unique extensions, exactly one default, dirs categories have
no ext list. Creates missing folders, relocates renamed rows and journals moves,
refuses to remove categories containing files, saves config and reloads state.

→ `{"ok":true,"misplaced":0}` (full rebalance mismatch count).

### `GET /api/storage/rebalance` · `POST /api/storage/rebalance` — POST session

GET → `{"ops":[{"id":1,"src":"/home/x/Storage/Pictures/a.mp4",
"dst":"/home/x/Storage/Videos/a.mp4","category":"Videos"}],"count":1}`.
Listed ops are capped at 2000; count is full. Only direct files in extension categories
are checked. POST body `{}` starts job kind `rebalance` → `{"ok":true}`.

### `GET /api/inbox?sort=mtime|name|size&offset=0&limit=100`

Direct children, database-backed, default mtime descending. Limit 1–500.

```json
{"total":2,"items":[
 {"id":5,"name":"a.jpg","path":"/home/x/Storage/Inbox/a.jpg","is_dir":false,
  "size":1,"mtime":1.0,"suggested":"Pictures","tags":["x"],"status":"pending"},
 {"id":9,"name":"MyApp","path":"/home/x/Storage/Inbox/MyApp","is_dir":true,
  "size":999,"files":42,"mtime":1.0,"suggested":null,"is_project":true,"tags":[]}]}
```

Folder size/files aggregate descendants; suggested is non-null only if all files map
to one extension category. Project-marker detection is informational.

### `POST /api/inbox/organize`

Body `{"items":[{"id":5,"category":"Pictures"},{"id":9,"category":"Projects"},
{"id":10,"category":"split"}],"tags":["optional"]}`. File category may be omitted
for its suggestion and may explicitly be any category regardless of extension.
Folders require a dirs category or `split`; an extension category gives HTTP 400. Split flattens files by extension and adds their relative Inbox folder path as
manual tags (`旅行/2026`), removes only empty directories. All moved files receive
optional tags. Conflicts suffix names. Successful items continue alongside failures.

→ `{"ok":true,"moved":[{"id":5,"path":"/home/x/Storage/Pictures/a.jpg"}],
"errors":[{"id":10,"error":"..."}],"journal":"/absolute/library-journal/name.jsonl"}`.

### `POST /api/rename`

Body `{"id":5,"name":"new.jpg"}`. Names are single validated segments. Files in flat
categories follow their new extension's category; files inside dirs-category folders
stay in place. Folder renames require a top-level folder in Inbox or a dirs category.
Collision → 409, no suffix. Moves are journaled.

→ `{"ok":true,"id":5,"path":"/home/x/Storage/Pictures/new.jpg","category":"Pictures"}`.

### `POST /api/trash` · `GET /api/trash?offset=0&limit=100`

POST body `{"ids":[1,2]}` → `{"ok":true,"trashed":2}`. Refuses root/Inbox/category
folders. Moves each item into `.fdx-trash/<timestamp>-<random>/<name>` and records
trashed/trash_from on all descendant rows, keeping tags/body/ids.

GET → `{"total":1,"items":[{"id":1,"name":"a.jpg",
"trash_from":"/home/x/Storage/Pictures/a.jpg","trashed":1790000000.0,
"size":123,"is_dir":0}]}`. Only top-level trashed items, default newest first,
limit 1–500. `size` is the indexed row size (directory rows use 0).

### `POST /api/trash/restore`

Body `{"ids":[1,2]}`. Returns top-level items to trash_from with collision suffix;
uses Inbox if the original category was removed. Clears trash flags on descendants.

→ `{"ok":true,"restored":[{"id":1,"path":"/home/x/Storage/Pictures/a.jpg"}]}`.

### `POST /api/trash/empty` — session

Body `{"ids":[1,2]}` or `{"all":true}`. Permanently deletes files and rows.
→ `{"ok":true,"deleted":2}`. Daily purge uses the same implementation for trash
older than storage.trash_days.

### `GET /api/storage/check` · `POST /api/storage/fix` — POST session

GET → `{"problems":[{"path":"/home/x/Storage/stray.txt",
"kind":"stray_root_file","hint":"移入收件箱后整理"}]}` (up to 500).
Kinds: `stray_root_file`, `nested_dir`, `wrong_category`, `unknown_top_dir`.
Wrong-category hint is the suggested category; other hints describe moving to Inbox.

POST body `{"paths":["/home/x/Storage/stray.txt"]}` moves paths in the current check
report into Inbox, retaining folder contents and journaling every move.
→ `{"ok":true,"moved":[{"id":5,"path":"/home/x/Storage/Inbox/stray.txt"}],
"journal":"/absolute/library-journal/name.jsonl"}`.

### Removed routes

`/api/library`, `/api/library/plan`, `/api/library/apply`, `/api/library/undo`,
`/api/roots`, `/api/clear`, `/api/reindex` return 404 (including `/api/v1` aliases).
Migration imports remain available through CLI plan/apply/undo/journals only.
`POST /api/views/export {}` remains available to regenerate views.dir.

## Jobs, status, admin

- `GET /api/status` retains stats, tags/tagged_files/rules/pending_suggestions, running,
  busy, job, last_error and db_bytes. Removes next_scan/scan_interval_minutes and adds
  `{"extract_paused":false,"pending":10,"inbox":3,"trash":2}`. Pending counts live
  non-directory pending rows; Inbox/trash count files, not folders. Busy may be index,
  sync, rebalance, suggest or null. Job retains result/error/progress metadata.
- `POST /api/sync {}` → `{"ok":true}` or 409 if busy. Queues full scan plus extraction
  limited by extract_batch (`filedex.cli index --trace --limit N`).
- `POST /api/extract {"retry_errors":false}` → `{"ok":true}`. Unpauses extraction and
  wakes the scheduler; true also retries live error rows.
- `POST /api/reextract {"scope":"errors"}` or `{"scope":"all"}` — session only.
  Sets live non-directory selected rows pending, preserving manual status and all
  tags/ids. Wakes scheduler. → `{"ok":true}`.
- `POST /api/stop {}` → `{"ok":true}`. Stops the current child batch/in-process job
  and pauses automatic extraction until /api/extract.
- `GET /api/log?since=seq` → `{"seq":1,"lines":[[1,1790000000.0,"message"]]}`.
- `GET /api/errors` and `GET /api/skipped` retain shapes and exclude trash.
- Session-only config, tokens and LLM-test routes retain their shapes:
  `GET/POST /api/config`, `GET /api/tokens`, `POST /api/tokens/create {"name":"..."}`,
  `POST /api/tokens/revoke {"id":"..."}`, `POST /api/llm/test {"provider":"...","model":"..."}`.

## Agent

`POST /api/agent/run {"question", "session"?}` streams NDJSON events: `session`, `stage`,
`reasoning`, `token`, `tool_start`, `tool_result`, `done` (`answer` markdown with
`[[file:ID]]` cards, `cards`), `cancelled`, `error`. Also `GET /api/agent/session`,
`GET /api/agent/files`, `POST /api/agent/cancel`, `POST /api/agent/clear`.

Agent SQL excludes trashed rows. FTS tool queries must directly join live files
(`FROM fts JOIN files f ON f.id=fts.rowid`) and use a single SELECT; unjoined raw FTS
reads are rejected. Other file SQL still supports aggregates and subqueries.

## Swift sketch

```swift
struct Filedex {
    let base = URL(string: "https://filedex.xm728070.dpdns.org/api/v1/")!
    let token: String
    func get<T: Decodable>(_ path: String, _ q: [URLQueryItem] = []) async throws -> T {
        var c = URLComponents(url: base.appending(path: path), resolvingAgainstBaseURL: false)!
        c.queryItems = q.isEmpty ? nil : q
        var r = URLRequest(url: c.url!)
        r.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        let (data, resp) = try await URLSession.shared.data(for: r)
        guard (resp as! HTTPURLResponse).statusCode == 200 else { throw URLError(.badServerResponse) }
        return try JSONDecoder().decode(T.self, from: data)
    }
}
// let level: TagTree = try await fx.get("tags/tree", [.init(name: "parent", value: "人物")])
// let page: SearchPage = try await fx.get("search", [.init(name: "tag", value: "人物/永雏塔菲"),
//                                                   .init(name: "sort", value: "mtime"), .init(name: "count", value: "100000")])
// AVPlayer: request /api/v1/link?id=… and play the returned `file` URL (Range supported).
```
