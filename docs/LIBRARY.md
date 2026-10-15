# Library: flat by type, structured by tags

## Why

A folder tree forces one answer to "where does this belong?". A sticker of 永雏塔菲 that
was posted on 小红书 for the 广东城际开通 post belongs in four places at once, so
folders end up duplicated, inconsistent, or forgotten.

filedex splits the two jobs:

* **Folders answer only "what kind of file is this"** — `Pictures/`, `Videos/`, `Music/`,
  `Documents/`, `Software/`, `Archives/`, `Projects/`, `Others/`. They never change
  meaning, so backups, sync rules and scripts can rely on them. Inside a category the files
  are flat.
* **Everything else is a tag** — `人物/永雏塔菲`, `来源/小红书`, `合集/广东城际开通`,
  `机构/华南师范大学`, `时间/2026.09`… A file can have any number of them, and every tag is
  a virtual folder (web **浏览** tab, `/api/tags/tree`, `filedex tag tree`, or the symlink
  view).

Projects are the exception: a code project is a unit (`.git`, build files, relative
imports), so it is kept whole as `Projects/<name>/`.

```
~/Storage/
├── Inbox/        drop zone; "整理" files everything here by type
├── Pictures/     IMG_0049.JPG  1029.gif  证件照_1寸.png …
├── Videos/
├── Music/
├── Documents/    pdf, office, md/txt, ebooks, fonts, design files …
├── Software/     iso, img, wim, dmg, apk, exe …
├── Archives/     zip, 7z, tar.gz …
├── Projects/     CloudShelf/  WhisperDock/ …   (whole folders)
└── Others/       anything without a category
```

## Categories (extensible)

`library.categories` in the config is an ordered list; the first category whose `ext`
list contains the file's extension wins, `"default": true` catches the rest and
`"dirs": true` is where whole project folders go:

```json
{"name": "Ebooks", "ext": [".epub", ".mobi", ".azw3"]}
```

Adding a category is a config change (web: 设置 → 文件库). Put it before the category that
used to claim those extensions, then refile what is already there:

```sh
filedex library plan --rebalance     # preview
filedex library apply --rebalance
```

Moves keep file ids, so tags, AI descriptions and manual edits stay attached.

## Tag dimensions (extensible)

No dimension list is hard-coded. Conventions used so far:

| dimension | for | examples |
|---|---|---|
| 人物 | people, characters, creators | 人物/永雏塔菲, 人物/晴小姐和池池 |
| 主题 | topics, free hierarchy | 主题/地铁, 主题/操作系统/Windows/早期 |
| 类型 | what the content *is* (not the file format) | 类型/表情包, 类型/翻唱, 类型/证件照, 类型/系统镜像 |
| 来源 | where it came from | 来源/iCloud相册, 来源/小红书, 来源/Bilibili, 来源/收藏夹 |
| 合集 | a set made together (a post, a trip, an album) | 合集/广东城际开通, 合集/千灯湖夜市 |
| 项目 | projects | 项目/CloudShelf |
| 机构 | organisations | 机构/华南师范大学 |
| 时间 | periods/events not visible in mtime | 时间/2026.09, 时间/2026秋季学期 |
| 状态 | workflow | 状态/收藏, 状态/待整理 |
| 歌手 / 歌单 | music | 歌手/周杰伦, 歌单/史诗 |

To introduce a new dimension, just use it. To reorganize, rename: `filedex tag mv 收藏
状态/收藏` moves a whole subtree and merges into an existing tag; rules are updated.
Tags can carry `color`, `icon`, `description` (`filedex tag meta 人物/永雏塔菲 --icon 🐱`).

## How tags get there (low-maintenance first)

1. **Import specs** turn the meaning of old folders into tags once, when files are copied
   in (source `import`).
2. **Rules** keep tags in sync forever (source `rule:N`): a saved search plus tag
   templates, recomputed after every scan. Files that stop matching lose the tag.
3. **AI suggestions** (source `llm`): the model reads the indexed description/summary/text
   and proposes tags from the existing vocabulary; you accept or reject (web 整理 tab,
   `filedex suggest`).
4. **Manual** (source `manual`): file dialog, bulk "tag all results", API.

Prefer the first two. A rule is cheaper than tagging 300 files by hand and never goes stale.

## Rules

```sh
# every m4a whose tags/name mention 周杰伦
filedex rule add -N 周杰伦 周杰伦 -e m4a -u ~/Storage/Music --add 歌手/周杰伦
# one tag per project folder
filedex rule add -N 项目目录 -u ~/Storage/Projects --add '项目/{1}'
# rules can build on tags
filedex rule add -N 塔菲视频 -t 人物/永雏塔菲 -e mp4 -e mov --add 类型/视频
filedex rule preview …            # dry run with sample
filedex rule ls | run | disable N | rm N
```

Placeholders: `{1}`..`{9}` folder levels below the first `-u`, `{dir}` the whole relative
folder, `{parent}`, `{name}`, `{stem}`, `{ext}`, `{year}`, `{month}`.

## Import specs

`filedex library plan|apply --spec FILE.json` (web: `POST /api/library/plan|apply`).
A spec file is `{"sources": [spec…]}`:

```json
{"path": "/mnt/extdisk/Storage/Pictures",
 "mode": "copy",
 "tags": ["来源/旧硬盘"],
 "map": {"永雏塔菲表情包": ["人物/永雏塔菲", "类型/表情包"],
         "SCNU/2026.*": ["时间/{1}"],
         "地铁打卡": {"skip": true},
         "设计稿": {"tags": ["主题/设计"], "category": "Documents"}},
 "unmapped": ["合集/{dir}"],
 "names": {"*.ttf": ["类型/字体"]},
 "projects": false,
 "detect_projects": true,
 "exclude": ["README.md", "*.tmp"],
 "settle_minutes": 0}
```

* `mode` — `copy` keeps the source (records `origin`, so re-running only imports new
  files); `move` relocates (Inbox).
* `map` — keys are folder prefixes relative to `path`, one glob per segment. All matching
  keys contribute tags; the most specific one decides `category`/`skip`.
* `unmapped` — tags for files no `map` key matched.
* `projects: true` — every top-level subfolder is a project; `detect_projects` also keeps
  any folder containing a marker (`.git`, `package.json`, `pyproject.toml`, …,
  `library.project_markers`) whole.
* Always skipped: `.DS_Store`, `Thumbs.db`, partial downloads (`*.part`, `*.crdownload`…),
  the global `exclude` patterns, symlinks, files modified less than `settle_minutes` ago.

Name clashes in the flat folder become `name (old folder).ext`, then `name (2).ext`.
Files with **identical bytes** already in the destination are not stored twice — the
new location's tags are merged onto the existing file (`dedupe`; with `move`, the duplicate
is parked in `Inbox/.fdx-duplicates/`, never deleted).

Every apply writes a journal (`~/.local/share/filedex/library-journal/*.jsonl`).
`filedex library undo JOURNAL` reverses it: copies are deleted only if unchanged since
the import; moves go back if the old place is still free.

## Inbox and other writers

* Drop files (or whole folders) into `~/Storage/Inbox/`, upload via `POST /api/upload`, or
  let a program write there. **整理收件箱** (or `filedex library apply --inbox`) moves them
  by type; subfolder names become `合集/<folder>` tags (change via `library.inbox_map`).
* `library.auto_organize: true` does this before every scheduled scan.
* Programs that must keep writing to their own folder (BililiveRecorder, the SCNU
  WeChat archive, the collect agent) can be listed in `library.sources` as specs with
  `mode: copy`; each organize run imports only what is new (by `origin`). Or point them at
  the Inbox directly.

## Symlink views

Set `views.dir` (e.g. `~/Storage-Views`) and run `filedex views` (or `views.auto`) to get
`人物/永雏塔菲/1029.gif -> ~/Storage/Pictures/1029.gif` style trees for Finder, Samba or
openlist. Read-only by convention: it is regenerated from the index every time and is
never scanned.

## Data safety

* Tags live in the index database. A JSON export of everything that can't be recomputed
  (manual/import/llm links, tag metadata, rules) is written at most daily to
  `~/.local/share/filedex/tags-backup.json`, and before `clear`. `filedex tag export`/`import`
  do the same on demand; imports match files by path, then by origin.
* Scans detect moves/renames done outside filedex (same name+size+mtime, or unique
  size+mtime+extension) and carry content and tags over. Ambiguous cases are not guessed.
