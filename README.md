# filedex

本機檔案索引、全文與語意搜尋、以及階層式標籤檔案庫（「給人與 Agent 用的本機 Spotlight + 虛擬資料夾」）。

以 **Python 3.13+ / SQLite (FTS5 + optional sqlite-vec)** 為核心，搭配 **Preact + Vite** 網頁介面與 **CLI**，提供低記憶體佔用、可離線執行、可擴充外掛的個人檔案管理與檢索系統。

---

## 核心特色

- **全欄位與 Tag 整合搜尋**
  - 使用 SQLite **FTS5 trigram** 分詞索引檔名、路徑、全文內文與 LLM 關鍵字，對 1～2 字元短詞（如中文單/雙字）自動退回 `LIKE` 查詢，避免漏檢。
  - 全域搜尋（`field=all`）同步匹配**階層標籤（含資料夾繼承標籤）**，支援 `AND`、`"片語"`、`a|b` 與 `-排除詞` 語法，並在結果中標示命中來源（`Name`、`Tag`、`Keywords`、`Path`、`Content`、`Semantic`、`Visual`）。
  - 依訊號層級統一排序：**精確檔名 > 手動精確標籤 > 手動部分標籤 > 檔名部分命中 > 自動標籤 > 資料夾繼承標籤 > 關鍵字 > 路徑 > 內文**，並以修改時間作為同分排序依據。
- **可選語意與混合搜尋（Semantic / Hybrid）**
  - 支援透過 OpenAI 相容 Embedding API 與 `sqlite-vec` 進行文字與圖片（縮圖視覺向量）語意檢索，並以 RRF（Reciprocal Rank Fusion）融合全文與語意結果。
- **階層式標籤與自動分類**
  - 標籤採用 `/`-分隔的樹狀路徑（例如 `人物/...`、`主題/...`、`來源/...`），支援子標籤統計彙總、資料夾標籤繼承、常用標籤、手動排序、隱藏標籤、匯入/匯出。
  - 支援**動態規則（Rules）**（以搜尋條件自動同步標籤與範本變數）與 **AI 標籤建議（Suggestions）**。
- **平鋪式檔案庫與收件匣（Storage & Inbox）**
  - 受管根目錄依檔案類型平鋪分類（`Pictures`、`Videos`、`Music`、`Documents`、`Software`、`Archives`、`Projects`、`Others`），其餘邏輯結構交由標籤維護；移動與重新命名皆保留索引 ID、摘要與標籤。
  - 支援收件匣（`Inbox`）上傳、整理、垃圾桶還原與清理。
- **內建內容提取外掛（Plugins）**
  - `text`（純文字/程式碼自動編碼偵測）、`text_llm`（LLM 摘要）、`pdf`（`pypdf` 文字層與中繼資料）、`office`（`docx`/`xlsx`/`pptx`）、`audio_tags`（`mutagen` 音訊標籤與歌詞）、`audio_asr`（語音轉寫）、`image_llm`（圖片壓縮含 HEIC 送交視覺模型描述 + EXIF）。
- **Web 介面、Agent 與 WebDAV**
  - 網頁端支援檔案瀏覽、預覽（含圖片縮放、PDF、Office 轉 HTML、壓縮檔單檔檢視）、標籤樹管理、SQL 查詢面板、批次操作與背景任務排程。
  - 內建唯讀 **Search Agent**（可執行唯讀 SQL 與讀取原檔/圖片進行多輪檢索）。
  - 提供唯讀 **WebDAV（`/dav/`）**，將標籤樹直接映射為虛擬資料夾，並支援細粒度 API Token 權限控管（`allow`/`deny` 標籤範圍）。

---

## 快速開始

### 環境需求

- **Python 3.13+**（建議使用 `uv` 管理 `.venv`）
- **Node.js / npm**（僅建置前端 `web/` 時需要）
- 可選：OpenAI 相容 LLM / Vision / Embedding API（用於圖片描述、文字摘要、關鍵字、語意搜尋與 AI 標籤建議）

### 安裝與建置

```sh
# 1. 安裝 Python 依賴與 CLI 包裝（會建立 .venv 並執行測試）
./install.sh

# 2. 若需重新建置前端（已預先建置可略過）
cd web && npm install && npm run build
```

### 啟動與使用

```sh
# 啟動 Web 服務（預設監聽 8768 連接埠）
.venv/bin/python -m filedex.cli serve

# 建立/更新索引
filedex index

# 搜尋檔案（支援檔名、路徑、標籤、內文、關鍵字）
filedex search 關鍵字
filedex search --hybrid 語意關鍵字
filedex search -t 人物/範例 -e jpg
```

啟動後可於瀏覽器開啟 `http://127.0.0.1:8768`。

---

## 執行測試

```sh
.venv/bin/python -W ignore -m unittest discover -s tests -q
```

---

## 專案結構與文件

- [filedex/](filedex/) — 核心索引、搜尋、標籤、檔案庫、Agent 與 Web API 伺服器
- [plugins/](plugins/) — 檔案內容提取外掛
- [web/](web/) — Preact + TypeScript + Vite 前端原始碼
- [tests/](tests/) — `unittest` 測試套件
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — 系統架構說明
- [docs/LIBRARY.md](docs/LIBRARY.md) — 檔案庫與收件匣設計模型
- [docs/API.md](docs/API.md) — HTTP API 與標籤/搜尋規格
- [SKILL.md](SKILL.md) — Agent 操作指南與 CLI 指令速查
