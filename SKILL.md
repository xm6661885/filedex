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

输出里 `[...]` 内为内容命中片段。没结果时考虑：换更短的子串、去掉过滤条件、`filedex status` 看索引是否最新。

## 维护

- `filedex status`：文件数、上次扫描、是否正在运行。`filedex errors`：提取失败列表。`filedex plugins`：插件及后缀路由。
- 手动更新：`filedex index`（若服务正在跑会提示；加 `--wait` 等待）。服务一般已定时更新，不必手动。
- Web UI：https://searchfile.xm728070.dpdns.org （密码在配置文件里，不要在聊天中输出 api_key）。
