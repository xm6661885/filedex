---
name: filedex
description: 本机文件索引搜索与标签库（类似 Spotlight + 标签虚拟文件夹）。按文件名/路径/文本内容/音频标签/图片 AI 描述做严格子串搜索，按层级标签（人物/主题/来源/合集…）浏览，并可按后缀、目录、大小、修改时间过滤；也能给文件打标签、写标签规则、把文件放进 ~/Storage 文件库。当需要在本机找文件、找"哪个文件里写了 X"、找某首歌/某张图、按人物或主题找一类文件、给文件分类打标签，或在 grep/find 太慢、范围太大时使用。
---

# filedex

`filedex` 查询本机预先建好的 SQLite 索引（由 svc-panel 托管的 filedex 服务定时增量更新），速度比 find/grep 快得多。项目目录：install.sh 所在目录（见 `~/.local/bin/filedex` 包装脚本），配置与数据位于项目目录下的 `data/`（`data/config.json`）。

文件库 `~/Storage` 按**类型平铺**（Pictures/Videos/Music/Documents/Software/Archives/Projects/Others，Projects 下每个项目保持整个文件夹）；人物、主题、来源、合集等分类全部是**层级标签**（如 `人物/永雏塔菲`、`来源/小红书`、`合集/广东城际开通`），不要按文件夹路径猜分类，用 `-t` 按标签找。设计说明见 `docs/LIBRARY.md`。

## 搜索

```sh
filedex search 关键词                 # 名称+路径+内容+关键词，多个词为 AND，均为大小写不敏感的子串匹配
filedex search "带 空格 的短语"         # 引号内作为一个整体子串（shell 需要再套一层：'"a b"'）
filedex search -f name report         # 仅文件名；-f path / -f content（提取内容+关键词）/ -f keywords
filedex search -k 台风 --show-keywords  # 带有该关键词（整词，大小写不敏感，可重复）的文件；--show-keywords 显示关键词
filedex search -F report              # 快速模式：只匹配文件名+路径，不搜内容（更快，适合按名字找文件）
filedex search -S 报销流程             # 语义向量搜索（需先生成嵌入向量，适合同义/概念搜索）
filedex search --hybrid 报销流程       # 混合搜索（全文 + 语义 RRF 融合，兼顾精确词与语义）
filedex search -e pdf -e md 合同       # 按后缀
filedex search -u ~/Storage --after 7d   # 目录 + 7 天内修改（也支持 2026-01-01、12h）
filedex search --min-size 100M --sort size   # 无关键词时纯按元数据筛选
filedex search 晴天 -e mp3            # 音频标签（标题/艺人/专辑/歌词）
filedex search 猫 -e jpg -e heic      # 图片 AI 描述
filedex search 发票 -e pdf -e docx -e xlsx   # PDF/Office 全文
filedex search -f content 数据库迁移 -e py    # 代码文件含 LLM 概括（【LLM 概括】开头）
filedex search -l ...                 # 只输出路径；--json 结构化；-n 50 --offset 50 翻页
filedex show /path/to/file            # 查看某文件的索引元数据与提取内容
```

### 查询语法与高级过滤

```sh
filedex search 合同 '报价|估价'             # a|b 任一命中；多个词仍为 AND
filedex search 合同 -- -草稿 -模板           # -词 排除；排除词必须放在 `--` 之后（否则被当成选项）
filedex search -u ~/Docs -u ~/Storage 发票   # -u 可重复（OR）
filedex search -x node_modules -x /.git/ config   # -x 排除路径中含该子串的
filedex search -E log -E tmp 错误            # -E 排除后缀
filedex search --regex '/20\d\d-\d\d/.*\.jpg$' -e jpg   # Python 正则（不区分大小写）匹配完整路径，配合其它过滤以缩小范围
filedex search --dirs-only -F 项目           # 只找目录（--dirs 则文件+目录）
filedex search --content no -e pdf          # 没提取出文本的文件（扫描件等）；--content yes 相反
filedex search --status error --plugin pdf  # 按提取状态/插件（可重复）
filedex search --sort mtime_asc ...         # 排序：rank mtime mtime_asc size size_asc name name_desc path ctime
filedex search -c 发票 -e pdf                # 只输出命中数
filedex search --jsonl --fields path,size,mtime_iso,snip 发票   # 每行一个 JSON，字段可选（另有 name ext plugin status score ctime is_dir）
filedex search -l -0 -e log --min-size 1G | xargs -0 ls -l   # NUL 分隔路径
filedex search --snippet-len 60 关键词       # 更长的命中片段
```

### 标签（虚拟文件夹）

```sh
filedex tag tree                      # 所有维度及文件数（-d 2 限深度；可带搜索词/过滤，只统计命中的文件）
filedex tag tree -p 人物              # 某个标签下的子标签
filedex search -t 人物/永雏塔菲 -e gif   # 有该标签或其子标签的文件；-t 可重复（AND），-T 排除
filedex search --tagged no            # 没有任何标签的文件
filedex search --direct 永雏塔菲        # 只打了「永雏塔菲」本身、不在任何子标签里的文件（待细分）
filedex search --show-tags 关键词      # 结果下显示标签（--json 结果里自带 tags 和 keywords）
filedex tag show FILE                 # 某文件的标签及来源（manual/import/llm/规则名）
filedex tag add FILE... -t 主题/旅行 -t 人物/我   # FILE 可为路径或 id
filedex tag rm FILE -t 主题/旅行
filedex tag bulk 发票 -e pdf --add 类型/发票     # 给所有搜索结果加/减标签（--remove）
filedex tag mv 收藏 状态/收藏          # 重命名/移动子树，目标已存在则合并；规则同步更新
filedex tag move 歌手/周杰伦 收藏       # 变成「收藏」的子标签（保留名字和文件）；省略父标签 = 移回顶层
filedex tag order 歌单 歌手 永雏塔菲     # 同层标签手动排序（其余按文件数排在后面）
filedex tag hide 旧标签 ; filedex tag show-tag 旧标签   # 在网页侧边栏折叠到「Hidden」/恢复
filedex tag meta 歌手 --color '#e8a0b0' --description 说明 --pin   # 颜色、悬停说明、无文件也保留
filedex tag fav [--add T] [--remove T] [--set A B C]   # 常用标签（网页打标签时优先显示，按此顺序）
filedex rule ls | rule preview ... | rule add -N 名称 [搜索词与过滤] --add '标签/{1}'   # 规则：保存的搜索，索引后自动同步标签
filedex suggest run -n 20 | suggest ls | suggest accept FILE   # AI 标签建议（需确认才生效）
```

打标签前先 `filedex tag tree` 看已有词汇，优先复用已有标签；批量分类优先写规则（会自动维护），而不是逐个手动打。

### 聚合（先摸清分布再细查）

```sh
filedex facet 发票                    # 按后缀统计命中数/总大小（facet 接受与 search 相同的过滤参数）
filedex facet -b dir --depth 4 -e mp3 # 按目录前 N 级聚合：歌都在哪
filedex facet -b year -e jpg -e heic  # 按年份（-b month 按月）；-b plugin / -b status / -b dir / -b tag / -b keyword
filedex kw top -e pdf                 # 命中文件里最常见的关键词
```

### 查看内容

```sh
filedex show FILE -g 数据库 -C 2      # 只看内容里含该词的行（带行号和上下文），长文件优先用这个
filedex show FILE --start 4000        # 内容分页（默认显示 4000 字符，--max-chars 调整）；--full 全部
```

输出里 `[...]` 内为内容命中片段。没结果时考虑：换更短的子串、去掉过滤条件、`filedex status` 看索引是否最新。

## 维护

- `filedex status`：文件数、上次扫描、是否正在运行。`filedex errors`：提取失败列表。`filedex plugins`：插件及后缀路由。
- 重新提取：`filedex reextract errors|incomplete|all [--plugin P] [-n]`（incomplete = 标记成功但模型其实没返回内容的，如只有 size/EXIF 行的图片；-n 只计数），之后服务会自动跑，或 `filedex index --no-scan`。
- 关键词（`keywords.enabled` 开启后提取完自动生成）：`filedex kw show FILE`、`kw set FILE 词...`（手动，内容变化也保留；不给词 = 恢复自动）、`kw gen FILE`（立即生成一个）、`kw status`、`kw requeue [errors|all]`、`kw run -n 50`（`--force` = 未开启自动时也跑）。
- 语义向量（可选开关 `embeddings.enabled`，默认关闭）：`filedex embed status`、`embed run -n 50 [--force]`、`embed requeue [errors|all]`；`filedex index --no-embed` 跳过。更换模型或维度后会自动清空重建。
- 手动更新：`filedex index`（若服务正在跑会提示；加 `--wait` 等待；结束时顺带生成缩略图，`--no-thumbs` 跳过）。服务会处理 Inbox 和后台批次，一般不必手动。
- 缩略图：`filedex thumbs --status` 看待生成数，`filedex thumbs -n 200` 生成一批，`--force` 全部重做。服务在空闲时自动小批生成（`storage.auto_thumbs`）。
- 手动编辑过的记录状态为 `manual`，扫描/提取不会覆盖（Web UI 的“立即索引”可恢复自动提取）。
- 文件库命令：`filedex storage info|categories|inbox|check`；`storage organize ID... [-c 分类|--split]` 显式整理收件箱（split 把收件箱内相对目录变为手动标签）；`storage add FILE... [-t TAG] [--name N] [--move]` 把本地文件导入收件箱并打标签（脚本/自动任务用，等待运行中的索引任务最多 `--wait` 秒）；`storage rename ID NAME`、`trash ID...`、`restore ID...`；`storage rebalance [--apply]` 预览/执行扩展名归类。迁移导入保留 `filedex library plan|apply --spec FILE`。**移动/删除用户文件前先 plan 给用户确认。**
- 文件在库内移动/改名后，下次扫描会识别并保留标签和 AI 描述。
- 模型服务统一在 `llm.providers`（`filedex llm ls` / `llm test`）。HTTP API 文档：`docs/API.md`（App 用 `filedex token create 名称` 生成 Bearer token）。
- Web UI：https://filedex.xm728070.dpdns.org （密码在配置文件里，不要在聊天中输出 api_key）。
