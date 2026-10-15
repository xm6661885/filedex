---
name: filedex
description: 本机文件索引搜索（类似 Spotlight）。按文件名/路径/文本内容/音频标签/图片 AI 描述做严格子串搜索，并可按后缀、目录、大小、修改时间过滤。当需要在本机找文件、找"哪个文件里写了 X"、找某首歌/某张图，或在 grep/find 太慢、范围太大时使用。
---

# filedex

`filedex` 查询本机预先建好的 SQLite 索引（由 systemd 用户服务 `filedex` 定时增量更新），速度比 find/grep 快得多。项目：`/home/xm666/filedex`，配置：`~/.config/filedex/config.json`。

## 搜索

```sh
filedex search 关键词                 # 名称+路径+内容，多个词为 AND，均为大小写不敏感的子串匹配
filedex search "带 空格 的短语"         # 引号内作为一个整体子串（shell 需要再套一层：'"a b"'）
filedex search -f name report         # 仅文件名；-f path / -f content
filedex search -F report              # 快速模式：只匹配文件名+路径，不搜内容（更快，适合按名字找文件）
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

### 聚合（先摸清分布再细查）

```sh
filedex facet 发票                    # 按后缀统计命中数/总大小（facet 接受与 search 相同的过滤参数）
filedex facet -b dir --depth 4 -e mp3 # 按目录前 N 级聚合：歌都在哪
filedex facet -b year -e jpg -e heic  # 按年份（-b month 按月）；-b plugin / -b status / -b dir
```

### 查看内容

```sh
filedex show FILE -g 数据库 -C 2      # 只看内容里含该词的行（带行号和上下文），长文件优先用这个
filedex show FILE --start 4000        # 内容分页（默认显示 4000 字符，--max-chars 调整）；--full 全部
```

输出里 `[...]` 内为内容命中片段。没结果时考虑：换更短的子串、去掉过滤条件、`filedex status` 看索引是否最新。

## 维护

- `filedex status`：文件数、上次扫描、是否正在运行。`filedex errors`：提取失败列表。`filedex plugins`：插件及后缀路由。
- 手动更新：`filedex index`（若服务正在跑会提示；加 `--wait` 等待）。服务一般已定时更新，不必手动。
- 手动编辑过的记录状态为 `manual`，扫描/提取不会覆盖（Web UI 的“立即索引”可恢复自动提取）。
- Web UI：https://filedex.xm728070.dpdns.org （密码在配置文件里，不要在聊天中输出 api_key）。
