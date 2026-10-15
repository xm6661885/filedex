# filedex HTTP API

Everything the web UI does goes through this JSON API, so an app (e.g. an iOS client)
can do the same. All endpoints are also reachable under `/api/v1/...` — app clients
should use that prefix; it stays stable when the unversioned paths evolve.

Base URL: `https://filedex.xm728070.dpdns.org` (nginx → `[::1]:8768`).

## Authentication

| method | how | can do |
|---|---|---|
| Bearer token | `Authorization: Bearer fdx_…` | everything except settings, tokens, `library/apply`, `library/undo`, `clear` |
| Browser session | `POST /api/login {"password"}` → `filedex_session` cookie (HttpOnly, SameSite=Strict, 30 days) | everything |
| Signed link | `?id=&exp=&sig=` from `GET /api/link` | one file / its thumbnail, until `exp` |

Create tokens in **设置 → API Token** or `filedex token create iPhone` (shown once;
stored hashed in `~/.config/filedex/tokens.json`). Revoke with `filedex token revoke ID`.

Cookie-authenticated `POST`s are rejected when the `Origin` header is another site.

`GET /api/info` (no auth) is a capability probe:

```json
{"name": "filedex", "version": "0.1.0", "api": 2, "authed": false,
 "auth": ["cookie", "bearer"], "features": ["search", "tags", "rules", "suggestions", "library",
 "upload", "range", "thumbs", "signed_links", "agent", "views"], "library": true}
```

Clients should check `api` (bumped on breaking changes) and `features`.

## Conventions

* Requests: JSON bodies (`Content-Type: application/json`), query strings for `GET`.
* Errors: non-2xx with `{"error": "message"}` — 400 invalid input, 401 not logged in,
  403 forbidden (outside roots, cross-origin, token not allowed), 404 not found,
  409 another job is running, 413 too large, 415 unsupported type, 429 rate limited,
  507 disk full.
* Times are Unix seconds (float). Sizes are bytes.
* A **file row** (search results, listings):

```json
{"id": 123, "path": "/home/xm666/Storage/Pictures/IMG_0049.JPG", "name": "IMG_0049.JPG",
 "ext": ".jpg", "size": 2345678, "mtime": 1790000000.0, "ctime": 1790000000.0, "is_dir": 0,
 "plugin": "image_llm", "status": "done", "origin": "/mnt/extdisk/Storage/Pictures/iCloud/IMG_0049.JPG",
 "score": 0, "snip": "…[匹配]…",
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
File row + `body` (indexed text), `body_chars`, `exists`, `category` (library folder),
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

### `GET /api/roots`
`{"roots": [{"path", "exists"}], "library": [category…]}`.

### `GET /api/ls?path=&sort=name|mtime|size&offset=&limit=`
Real directory listing (confined to roots): `{"path", "parent", "entries": [{name, path,
is_dir, size, mtime, id, status, plugin, tags}], "total", "offset"}`.

### `POST /api/upload?name=IMG_1.HEIC[&tag=…][&organize=1]`
Raw request body (no multipart), `Content-Length` required, limit `library.upload_max_mb`.
Lands in the library Inbox and is indexed; `organize=1` files it by type immediately.
→ `{"ok", "id", "path", "organized"}`.

```sh
curl -H "Authorization: Bearer $T" --data-binary @IMG_1.HEIC \
  "$BASE/api/v1/upload?name=IMG_1.HEIC&organize=1&tag=$(python3 -c 'import urllib.parse;print(urllib.parse.quote("来源/iPhone"))')"
```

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

## Library

| endpoint | auth | |
|---|---|---|
| `GET /api/library` | any | root, inbox, categories with counts, sources, journals |
| `POST /api/library/plan` | any | `{}` Inbox · `{"auto": true}` Inbox+sources · `{"specs": [...]}` · `{"rebalance": true}` → `{"summary", "ops", "more"}` |
| `POST /api/library/apply` | session | same body, runs as a background job |
| `POST /api/library/undo` | session | `{"journal": "20261015-113400.jsonl"}` |
| `POST /api/views/export` | any | regenerate the symlink tree (`views.dir`) |

See [LIBRARY.md](LIBRARY.md) for specs.

## Jobs, status, admin

* `GET /api/status` — index stats, `tags`, `tagged_files`, `rules`, `pending_suggestions`,
  `running`, `busy` (`index` · `library` · `suggest` · `undo` · null), `job` (last background
  job with `result`/`error`), `next_scan`.
* `GET /api/log?since=seq` — console lines `[[seq, ts, text]]`.
* `POST /api/reindex {"retry_errors"}` · `POST /api/stop` · `GET /api/errors` · `GET /api/skipped`.
* Session only: `GET/POST /api/config` (secrets masked as `__unchanged__`), `GET /api/tokens`,
  `POST /api/tokens/create {"name"}`, `POST /api/tokens/revoke {"id"}`, `POST /api/llm/test
  {"provider", "model"}`, `POST /api/clear`.

## Agent

`POST /api/agent/run {"question", "session"?}` streams NDJSON events: `session`, `stage`,
`reasoning`, `token`, `tool_start`, `tool_result`, `done` (`answer` markdown with
`[[file:ID]]` cards, `cards`), `cancelled`, `error`. Also `GET /api/agent/session`,
`GET /api/agent/files`, `POST /api/agent/cancel`, `POST /api/agent/clear`.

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
