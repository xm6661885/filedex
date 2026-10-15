# Managed storage: flat by type, structured by tags

The only indexed location is `storage.root` (default `~/Storage`). Its top level
contains configured categories, Inbox and internal `.fdx-*` directories. Physical
folders carry file type or whole collections; everything else is hierarchical tags.

## Configuration

```json
{"storage": {
  "root": "~/Storage", "inbox": "Inbox",
  "categories": [
    {"name":"Pictures","ext":[".jpg",".png"]},
    {"name":"Documents","ext":[".txt",".pdf"]},
    {"name":"Projects","dirs":true},
    {"name":"Others","default":true}
  ],
  "inbox_poll_seconds":60,"auto_extract":true,"extract_batch":50,
  "trash_days":30,"upload_max_mb":4096,"reserve_mb":2048,
  "project_markers":[".git","package.json","pyproject.toml"]
}}
```

The shipped defaults have more extensions and categories. Extension categories are
flat, including the single default category for unmatched extensions. Lookup is
case-insensitive. An extension can belong to only one category. `dirs:true` categories
accept whole direct-child folders and direct files, and never reorganize their contents.
No extension list is allowed on a dirs category. Names are unique case-insensitively,
nonempty, contain no slash, start with no dot and differ from the Inbox name. Extensions
must start with a dot and be lowercase. Validation raises Chinese ValueError messages.

`config.load` translates legacy `library.root/categories/inbox/upload_max_mb/reserve_mb/
project_markers` in memory to storage. It drops `roots`, `library`, and
`scan_interval_minutes`. Saving writes only the new shape. The next full sync drops
old out-of-scope index rows, without touching their files.

## Inbox and organization

All uploads land in Inbox. `dir=rel/folder` retains a folder upload's relative layout.
Names/segments reject traversal, leading dots, separators, control characters and names
longer than 240 UTF-8 bytes. Collisions become `name (2).ext`.

Nothing leaves Inbox automatically. Inbox lists direct children with ids, metadata,
tags, and extension suggestions. Folder suggestions exist only when all indexed files
map to one extension category; project markers are informational, never auto-routing.

`filedex storage organize ID... [-c CATEGORY|--split]` or `/api/inbox/organize`:

- A file moves into its suggested category, or any explicitly chosen category.
- A folder moves whole only into a dirs category, with all ids/tags/body retained.
- Split sends individual files to their extension category. Their relative folder
  path inside Inbox becomes a manual tag (`Inbox/旅行/2026/a.jpg` → `旅行/2026`).
  Only empty directories are removed; excluded files remain in Inbox.

Optional manual tags attach to all moved files. Moves use rename on the same filesystem,
keep ids and are journaled. Uploads, organize and restore suffix collisions; explicit
rename reports 409. A file renamed inside an extension category follows its new
extension's category. A file inside a dirs-category collection stays there. Whole
folders can be renamed/trashed only when direct children of Inbox or a dirs category.
Folder creation/moving is otherwise restricted to uploads, categories and these whole
collection operations. Tags provide all other organization.

## Categories and layout repair

POST the full ordered category list to `/api/storage/categories`. An item's `old_name`
renames the folder and every indexed descendant in place. A nonempty category cannot
be dropped. Extension changes do not move files immediately: preview
`filedex storage rebalance`, then `filedex storage rebalance --apply`. Plans list at
most 2000 operations but count all mismatches; execution processes bounded batches.

`filedex storage check` reports stray root files, unknown top-level directories,
nested directories inside flat categories and wrong-category files (up to 500).
`/api/storage/fix` accepts paths in that current report and moves them into Inbox,
keeping directory contents intact. Hidden `.fdx-*` internals are excluded.

## Trash and recovery

`filedex storage trash ID...` moves items under
`.fdx-trash/<YYYYmmdd-HHMMSS>-<random>/<name>`, setting `trashed` and `trash_from` on
all indexed descendants. Search, facets, rules, suggestions and stats exclude them;
`trashed=1` explicitly searches trash. Their tags and ids remain attached.

`filedex storage restore ID...` returns top-level trash items to `trash_from`, using a
suffix on collision or Inbox when their old category was removed. The trash listing
contains only top-level items. Session-only `/api/trash/empty` permanently deletes
selected/all items and their index data. Daily purge does the same for items older
than `trash_days`. Scans never delete trashed rows.

## Indexing and CLI

```
filedex storage info
filedex storage categories
filedex storage inbox
filedex storage organize 5 6 -c Pictures
filedex storage organize 9 --split
filedex storage rename 5 new.jpg
filedex storage trash 5
filedex storage restore 5
filedex storage check
filedex storage rebalance [--apply]
filedex index --limit 50
filedex index --no-scan --newest-first --limit 50
```

Only Inbox is periodically polled. Full sync is explicit for outside writers such as
Samba/openlist. `/api/stop` pauses automatic extraction; `/api/extract` resumes it.
Manual body edits survive scanning and reextract. Rules, manual/import/LLM tags and
symlink views remain available. Views never include trashed files.

## Migration imports

`library.py` and `filedex library plan|apply|undo|journals` remain for explicit migration
specs, using storage.root/categories/project_markers/reserve_mb. There are no library
HTTP endpoints, configured sources, Inbox specs or automatic import/organize commands.

```
filedex library plan --spec migration.json
filedex library apply --spec migration.json
filedex library journals
filedex library undo JOURNAL
```

A spec is `{"sources":[spec,...]}`; each entry can have `path`, `mode` (copy or move),
`tags`, `map`, `unmapped`, `names`, `projects`, `detect_projects`, `exclude` and
`settle_minutes` (per-spec migration option, default 0). Folder maps use segment globs
and tag templates (`{1}..{9}`, `{dir}`, `{parent}`, `{name}`, `{stem}`, `{ext}`, `{year}`,
`{month}`). Project detection keeps migration collections whole. Copy imports record
origin for incremental reruns. Byte-identical dedupes merge tags; move duplicates are
parked in Inbox/.fdx-duplicates rather than deleted. Migration apply and undo require
the caller's bulk lock. Undo of a copy retains the previous behavior: it removes only
an unchanged imported copy while its source still exists. Storage move journals use
the same JSONL format and can also be undone. Undoing an upload parks it in trash
rather than deleting it. Journals are read backwards in bounded chunks.

Manual/import/LLM tags and rules can be exported/imported. A daily JSON backup lives
beside the database. No operation here requires changing the live store during tests.
