---
name: filedex
description: 本機檔案索引搜尋與標籤庫（類似 Spotlight + 標籤虛擬資料夾）。按檔名/路徑/標籤/文字內容/音訊標籤/圖片 AI 描述做嚴格子字串搜尋，按層級標籤（人物/主題/來源/合集…）瀏覽，並可按副檔名、目錄、大小、修改時間過濾；也能給檔案打標籤、寫標籤規則、把檔案放進 ~/Storage 檔案庫。當需要在本機找檔案、找「哪個檔案裡寫了 X」、找某首歌/某張圖、按人物或主題找一類檔案、給檔案分類打標籤，或在 grep/find 太慢、範圍太大時使用。
---

# filedex

`filedex` 查詢本機預先建好的 SQLite 索引（由 svc-panel 託管的 filedex 服務定時增量更新），速度比 find/grep 快得多。專案目錄：`install.sh` 所在目錄（見 `~/.local/bin/filedex` 包裝腳本），設定與資料位於專案目錄下的 `data/`（`data/config.json`）。

檔案庫 `~/Storage` 按**類型平鋪**（Pictures/Videos/Music/Documents/Software/Archives/Projects/Others，Projects 下每個專案保持整個資料夾）；人物、主題、來源、合集等分類全部是**層級標籤**（如 `人物/永雛塔菲`、`來源/小紅書`、`合集/廣東城際開通`），不要按資料夾路徑猜分類，用 `-t` 按標籤找或直接搜尋標籤關鍵字。設計說明見 `docs/LIBRARY.md`。

## 搜尋

```sh
filedex search 關鍵字                 # 名稱+路徑+標籤+內容+關鍵字，多個詞為 AND，均為大小寫不敏感的子字串匹配
filedex search "帶 空格 的短語"         # 引號內作為一個整體子字串（shell 需要再套一層：'"a b"'）
filedex search -f name report         # 僅檔名；-f path / -f content（提取內容+關鍵字）/ -f keywords
filedex search -k 颱風 --show-keywords  # 帶有該關鍵字（整詞，大小寫不敏感，可重複）的檔案；--show-keywords 顯示關鍵字
filedex search -F report              # 快速模式：只匹配檔名+路徑，不搜內容與標籤（更快，適合按名字找檔案）
filedex search -S 報銷流程             # 語意向量搜尋（需先生成嵌入向量，適合同義/概念搜尋）
filedex search --hybrid 報銷流程       # 混合搜尋（全文 + 語意 RRF 融合，兼顧精確詞與語意）
filedex search -e pdf -e md 合同       # 按副檔名
filedex search -u ~/Storage --after 7d   # 目錄 + 7 天內修改（也支援 2026-01-01、12h）
filedex search --min-size 100M --sort size   # 無關鍵字時純按中繼資料篩選
filedex search 晴天 -e mp3            # 音訊標籤（標題/藝人/專輯/歌詞）
filedex search 貓 -e jpg -e heic      # 圖片 AI 描述
filedex search 發票 -e pdf -e docx -e xlsx   # PDF/Office 全文
filedex search -f content 資料庫遷移 -e py    # 程式碼檔案含 LLM 概括（【LLM 概括】開頭）
filedex search -l ...                 # 只輸出路徑；--json 結構化；-n 50 --offset 50 翻頁
filedex show /path/to/file            # 查看某檔案的索引中繼資料與提取內容
```

### 查詢語法與進階過濾

```sh
filedex search 合同 '報價|估價'             # a|b 任一命中；多個詞仍為 AND
filedex search 合同 -- -草稿 -範本           # -詞 排除；排除詞必須放在 `--` 之後（否則被當成選項）
filedex search -u ~/Docs -u ~/Storage 發票   # -u 可重複（OR）
filedex search -x node_modules -x /.git/ config   # -x 排除路徑中含該子字串的
filedex search -E log -E tmp 錯誤            # -E 排除副檔名
filedex search --regex '/20\d\d-\d\d/.*\.jpg$' -e jpg   # Python 正則（不區分大小寫）匹配完整路徑，配合其它過濾以縮小範圍
filedex search --dirs-only -F 專案           # 只找目錄（--dirs 則檔案+目錄）
filedex search --content no -e pdf          # 沒提取出文字的檔案（掃描件等）；--content yes 相反
filedex search --status error --plugin pdf  # 按提取狀態/外掛（可重複）
filedex search --sort mtime_asc ...         # 排序：rank mtime mtime_asc size size_asc name name_desc path ctime
filedex search -c 發票 -e pdf                # 只輸出命中數
filedex search --jsonl --fields path,size,mtime_iso,snip 發票   # 每行一個 JSON，欄位可選（另有 name ext plugin status score ctime is_dir）
filedex search -l -0 -e log --min-size 1G | xargs -0 ls -l   # NUL 分隔路徑
filedex search --snippet-len 60 關鍵字       # 更長的命中片段
```

### 標籤（虛擬資料夾）

```sh
filedex tag tree                      # 所有維度及檔案數（-d 2 限深度；可帶搜尋詞/過濾，只統計命中的檔案）
filedex tag tree -p 人物              # 某個標籤下的子標籤
filedex search -t 人物/永雛塔菲 -e gif   # 有該標籤或其子標籤的檔案；-t 可重複（AND），-T 排除
filedex search --tagged no            # 沒有任何標籤的檔案
filedex search --direct 永雛塔菲        # 只打了「永雛塔菲」本身、不在任何子標籤裡的檔案（待細分）
filedex search --show-tags 關鍵字      # 結果下顯示標籤（--json 結果裡自帶 tags 和 keywords）
filedex tag show FILE                 # 某檔案的標籤及來源（manual/import/llm/規則名）
filedex tag add FILE... -t 主題/旅行 -t 人物/我   # FILE 可為路徑或 id
filedex tag rm FILE -t 主題/旅行
filedex tag bulk 發票 -e pdf --add 類型/發票     # 給所有搜尋結果加/減標籤（--remove）
filedex tag mv 收藏 狀態/收藏          # 重新命名/移動子樹，目標已存在則合併；規則同步更新
filedex tag move 歌手/周杰倫 收藏       # 變成「收藏」的子標籤（保留名字和檔案）；省略父標籤 = 移回頂層
filedex tag order 歌單 歌手 永雛塔菲     # 同層標籤手動排序（其餘按檔案數排在後面）
filedex tag hide 舊標籤 ; filedex tag show-tag 舊標籤   # 在網頁側邊欄折疊到「Hidden」/恢復
filedex tag meta 歌手 --color '#e8a0b0' --description 說明 --pin   # 顏色、懸停說明、無檔案也保留
filedex tag fav [--add T] [--remove T] [--set A B C]   # 常用標籤（網頁打標籤時優先顯示，按此順序）
filedex rule ls | rule preview ... | rule add -N 名稱 [搜尋詞與過濾] --add '標籤/{1}'   # 規則：儲存的搜尋，索引後自動同步標籤
filedex suggest run -n 20 | suggest ls | suggest accept FILE   # AI 標籤建議（需確認才生效）
```

打標籤前先 `filedex tag tree` 看已有詞彙，優先複用已有標籤；批次分類優先寫規則（會自動維護），而不是逐個手動打。

### 聚合（先摸清分布再細查）

```sh
filedex facet 發票                    # 按副檔名統計命中數/總大小（facet 接受與 search 相同的過濾參數）
filedex facet -b dir --depth 4 -e mp3 # 按目錄前 N 級聚合：歌都在哪
filedex facet -b year -e jpg -e heic  # 按年份（-b month 按月）；-b plugin / -b status / -b dir / -b tag / -b keyword
filedex kw top -e pdf                 # 命中檔案裡最常見的關鍵字
```

### 查看內容

```sh
filedex show FILE -g 資料庫 -C 2      # 只看內容裡含該詞的行（帶行號和上下文），長檔案優先用這個
filedex show FILE --start 4000        # 內容分頁（預設顯示 4000 字元，--max-chars 調整）；--full 全部
```

輸出裡 `[...]` 內為內容命中片段。沒結果時考慮：換更短的子字串、去掉過濾條件、`filedex status` 看索引是否最新。

## 維護

- `filedex status`：檔案數、上次掃描、是否正在執行。`filedex errors`：提取失敗列表。`filedex plugins`：外掛及副檔名路由。
- 重新提取：`filedex reextract errors|incomplete|all [--plugin P] [-n]`（incomplete = 標記成功但模型其實沒回傳內容的，如只有 size/EXIF 行的圖片；-n 只計數），之後服務會自動跑，或 `filedex index --no-scan`。
- 關鍵字（`keywords.enabled` 開啟後提取完自動生成）：`filedex kw show FILE`、`kw set FILE 詞...`（手動，內容變化也保留；不給詞 = 恢復自動）、`kw gen FILE`（立即生成一個）、`kw status`、`kw requeue [errors|all]`、`kw run -n 50`（`--force` = 未開啟自動時也跑）。
- 語意向量（可選開關 `embeddings.enabled`，預設關閉）：`filedex embed status`、`embed run -n 50 [--force]`、`embed requeue [errors|all]`；`filedex index --no-embed` 跳過。更換模型或維度後會自動清空重建。
- 手動更新：`filedex index`（若服務正在跑會提示；加 `--wait` 等待；結束時順帶生成縮圖，`--no-thumbs` 跳過）。服務會處理 Inbox 和後台批次，一般不必手動。
- 縮圖：`filedex thumbs --status` 看待生成數，`filedex thumbs -n 200` 生成一批，`--force` 全部重做。服務在空閒時自動小批生成（`storage.auto_thumbs`）。
- 手動編輯過的記錄狀態為 `manual`，掃描/提取不會覆蓋（Web UI 的「立即索引」可恢復自動提取）。
- 檔案庫命令：`filedex storage info|categories|inbox|check`；`storage organize ID... [-c 分類|--split]` 顯式整理收件匣（split 把收件匣內相對目錄變為手動標籤）；`storage add FILE... [-t TAG] [--name N] [--move]` 把本機檔案匯入收件匣並打標籤（腳本/自動任務用，等待執行中的索引任務最多 `--wait` 秒）；`storage rename ID NAME`、`trash ID...`、`restore ID...`；`storage rebalance [--apply]` 預覽/執行副檔名歸類。遷移匯入保留 `filedex library plan|apply --spec FILE`。**移動/刪除使用者檔案前先 plan 給使用者確認。**
- 檔案在庫內移動/改名後，下次掃描會識別並保留標籤和 AI 描述。
- 模型服務統一在 `llm.providers`（`filedex llm ls` / `llm test`）。HTTP API 文件：`docs/API.md`（App 用 `filedex token create 名稱` 生成 Bearer token）。
- Web UI：`http://127.0.0.1:8768`（密碼在設定檔裡，不要在聊天中輸出 `api_key`）。
