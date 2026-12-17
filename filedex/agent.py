"""Small read-only file-search agent using OpenAI-compatible chat completions."""
import base64
import collections
import io
import json
import os
import re
import secrets
import sqlite3
import threading
import time
import urllib.error
import urllib.request

from . import db, llm


TOOLS = [
    {"type": "function", "function": {"name": "sql_query", "description":
     "Run one read-only SQLite SELECT/WITH query against the index. Joins, FTS5 MATCH, "
     "aggregates, subqueries, date/size filters and ORDER BY are supported. Include files.id "
     "(or files.path) in file-finding queries so results appear in the found-files menu.",
     "parameters": {"type": "object", "properties": {
         "sql": {"type": "string", "description": "A read-only SQLite query"},
         "max_rows": {"type": "integer", "description": "Returned rows, 1–200 (default 80)"}},
         "required": ["sql"]}}},
    {"type": "function", "function": {"name": "read_file", "description":
     "Read an indexed file by files.id. Returns indexed/extracted text or a slice of the "
     "disk file. For images, the actual resized image is also sent to the vision model.",
     "parameters": {"type": "object", "properties": {
         "id": {"type": "integer", "description": "files.id"},
         "offset": {"type": "integer", "description": "Character offset for long text (default 0)"},
         "max_chars": {"type": "integer", "description": "Characters, 1–16000 (default 12000)"}},
         "required": ["id"]}}},
]

_sessions = {}
_sessions_lock = threading.Lock()
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".tif", ".tiff", ".heic", ".heif", ".avif"}


class Session:
    def __init__(self):
        self.id = secrets.token_urlsafe(24)
        self.created = time.time()
        self.last_used = self.created
        self.cancel = threading.Event()
        self.files = []
        self.file_set = set()
        self.history = []  # completed user/assistant turns; tool output is rebuilt as needed
        self.lock = threading.Lock()
        self.run_lock = threading.Lock()

    def add(self, ids):
        with self.lock:
            for fid in ids:
                if fid not in self.file_set and len(self.files) < 5000:
                    self.file_set.add(fid)
                    self.files.append(fid)


def new_session():
    session = Session()
    with _sessions_lock:
        for key, old in list(_sessions.items()):
            if time.time() - old.last_used > 3600:
                del _sessions[key]
        if len(_sessions) >= 100:
            oldest = min(_sessions, key=lambda key: _sessions[key].created)
            del _sessions[oldest]
        _sessions[session.id] = session
    return session


def get_session(key):
    with _sessions_lock:
        session = _sessions.get(key)
        if not session or time.time() - session.last_used > 3600:
            raise ValueError("Agent session expired")
        session.last_used = time.time()
    return session


def clear_session(key):
    with _sessions_lock:
        session = _sessions.pop(key, None)
    if session:
        session.cancel.set()


def file_rows(cfg, session, offset=0, limit=30, ids=None):
    with session.lock:
        found = session.files[:]
        found_set = session.file_set.copy()
    if ids is None:
        chosen = found[offset:offset + limit]
    else:
        chosen = [fid for fid in ids if fid in found_set][:100]
    if not chosen:
        return {"rows": [], "total": len(found)}
    con = db.connect(cfg["db_path"], readonly=True)
    try:
        rows = con.execute("SELECT id,path,name,ext,size,mtime,ctime,is_dir,plugin,status "
                           "FROM files WHERE id IN (%s) AND trashed IS NULL AND is_dir=0" % ",".join("?" * len(chosen)), chosen).fetchall()
    finally:
        con.close()
    by_id = {r["id"]: dict(r) for r in rows}
    return {"rows": [by_id[fid] for fid in chosen if fid in by_id], "total": len(found)}


def session_snapshot(cfg, session):
    with session.lock:
        history = session.history[:]
        total = len(session.files)
    refs = []
    for message in history:
        if message["role"] == "assistant":
            refs.extend(int(x) for x in re.findall(r"\[\[file:(\d+)\]\]", message["content"]))
    cards = file_rows(cfg, session, ids=list(dict.fromkeys(refs)))["rows"] if refs else []
    return {"history": history, "cards": cards, "files_total": total}


def _sql(cfg, session, args):
    sql = str(args.get("sql", "")).strip()
    if not re.match(r"^(SELECT|WITH|EXPLAIN)\b", sql, re.I):
        raise ValueError("Only SELECT, WITH or EXPLAIN queries are allowed")
    if len(sql) > 20000:
        raise ValueError("SQL is too long")
    # A live files view protects arbitrary file queries. FTS must be joined directly
    # to that view; a raw FTS query would otherwise expose trashed text/aggregates.
    code = re.sub(r"'(?:''|[^'])*'", "''", sql)
    code = re.sub(r"--[^\n]*|/\*.*?\*/", " ", code, flags=re.S)
    if re.search(r"\bfts(?:_\w+)?\b", code, re.I):
        joins_live = re.search(r"\bFROM\s+fts\s+(?:INNER\s+)?JOIN\s+files\s+(?:AS\s+)?f\s+ON\s+f\.id\s*=\s*fts\.rowid\b(?=\s*(?:WHERE|GROUP|ORDER|LIMIT|HAVING|$))", code, re.I)
        joins_live = joins_live or re.search(r"\bFROM\s+files\s+(?:AS\s+)?f\s+(?:INNER\s+)?JOIN\s+fts\s+ON\s+(?:f\.id\s*=\s*fts\.rowid|fts\.rowid\s*=\s*f\.id)\b(?=\s*(?:WHERE|GROUP|ORDER|LIMIT|HAVING|$))", code, re.I)
        if not joins_live or len(re.findall(r"\bSELECT\b", code, re.I)) != 1 or re.search(r"\b(?:UNION|WITH|LEFT|RIGHT|FULL|CROSS|main|fts_\w+)\b", code, re.I):
            raise ValueError("FTS queries must use FROM fts JOIN files f ON f.id=fts.rowid directly, without subqueries")
    limit = max(1, min(int(args.get("max_rows", 80)), 200))
    con = db.connect(cfg["db_path"], readonly=True)
    con.execute("CREATE TEMP VIEW files AS SELECT * FROM main.files WHERE trashed IS NULL")
    deadline = time.monotonic() + 8
    allowed = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION}
    if hasattr(sqlite3, "SQLITE_RECURSIVE"):
        allowed.add(sqlite3.SQLITE_RECURSIVE)
    # FTS5 internally reads PRAGMA data_version when its virtual table opens.
    con.set_authorizer(lambda action, a, b, c, d: sqlite3.SQLITE_OK
                       if (action in allowed and not (action == sqlite3.SQLITE_READ and a == "emb")
                           and not (action == sqlite3.SQLITE_READ and a == "files" and c == "main" and d != "files"))
                       or (action == sqlite3.SQLITE_PRAGMA and a == "data_version")
                       else sqlite3.SQLITE_DENY)
    con.set_progress_handler(lambda: 1 if session.cancel.is_set() or time.monotonic() > deadline else 0, 1000)
    try:
        cur = con.execute(sql)
        names = [c[0] for c in cur.description or []]
        if not names:
            raise ValueError("Query returned no columns")
        raw = cur.fetchmany(limit + 1)
        truncated = len(raw) > limit
        raw = raw[:limit]
        ids = []
        for row in raw:
            for i, name in enumerate(names):
                if name.lower() in ("id", "file_id") and isinstance(row[i], int):
                    match = con.execute("SELECT id FROM files WHERE id=? AND trashed IS NULL AND is_dir=0", (row[i],)).fetchone()
                    if match:
                        ids.append(match[0])
                elif name.lower() in ("path", "file_path") and isinstance(row[i], str):
                    match = con.execute("SELECT id FROM files WHERE path=? AND trashed IS NULL AND is_dir=0", (row[i],)).fetchone()
                    if match:
                        ids.append(match[0])
        session.add(ids)
        def cell(v):
            if isinstance(v, bytes):
                return f"<binary {len(v)} bytes>"
            return v[:1200] + ("… [截斷]" if len(v) > 1200 else "") if isinstance(v, str) else v
        shown, chars = [], 0
        for r in raw:
            item = [cell(v) for v in r]
            cost = len(json.dumps(item, ensure_ascii=False, default=str))
            if shown and chars + cost > 35000:
                break
            shown.append(item)
            chars += cost
        more = truncated or len(shown) < len(raw)
        result = {"columns": names, "rows": shown, "returned": len(shown),
                  "more_rows": more, "found_files_total": len(session.files)}
        return result, f"{len(shown)} rows, {len(session.files)} files found so far" + ("; more rows available" if more else "")
    finally:
        con.close()


def _image_data(path):
    from PIL import Image, ImageOps
    try:
        import pillow_heif
        pillow_heif.register_heif_opener()
    except ImportError:
        pass
    with Image.open(path) as img:
        if img.width * img.height > 100_000_000:
            raise ValueError("Image too large")
        img.draft("RGB", (1024, 1024))
        img = ImageOps.exif_transpose(img)
        img.thumbnail((1024, 1024), Image.Resampling.LANCZOS)
        out = io.BytesIO()
        img.convert("RGB").save(out, "JPEG", quality=75)
    return "data:image/jpeg;base64," + base64.b64encode(out.getvalue()).decode("ascii")


def _read(cfg, session, args, resolve):
    fid = int(args["id"])
    offset = max(0, int(args.get("offset", 0)))
    length = max(1, min(int(args.get("max_chars", 12000)), 16000))
    con = db.connect(cfg["db_path"], readonly=True)
    try:
        row = con.execute("SELECT f.id,f.path,f.name,f.ext,f.size,fts.body FROM files f "
                          "LEFT JOIN fts ON fts.rowid=f.id WHERE f.trashed IS NULL AND f.id=? AND f.is_dir=0", (fid,)).fetchone()
    finally:
        con.close()
    if not row:
        raise ValueError("File is not indexed")
    path = resolve(row["path"])
    session.add([fid])
    body = row["body"] or ""
    source = "索引内容"
    disk_bytes = None
    if not body and row["ext"].lower() not in IMAGE_EXTS and os.path.isfile(path):
        disk_bytes = os.path.getsize(path)
        with open(path, "rb") as f:
            f.seek(min(offset, disk_bytes))
            data = f.read(length * 4 + 4)
        decoded = data.decode("utf-8", "replace")
        if b"\0" in data or (decoded and decoded.count("\ufffd") / len(decoded) > 0.05):
            source = "磁碟檔案（二進位預覽）"
            body = ""
        else:
            source = "磁碟檔案（UTF-8；offset 為位元組）"
            body = decoded
    text = body[:length] if disk_bytes is not None else body[offset:offset + length]
    result = {"id": fid, "path": path, "source": source, "offset": offset,
              "total_chars": None if disk_bytes is not None else len(body), "text": text,
              "has_more": offset + len(data) < disk_bytes if disk_bytes is not None else offset + length < len(body)}
    if disk_bytes is not None:
        result["total_bytes"] = disk_bytes
        if source == "磁碟檔案（二進位預覽）":
            result["binary_preview_hex"] = data[:256].hex(" ")
    image = None
    if row["ext"].lower() in IMAGE_EXTS and os.path.isfile(path):
        try:
            image = _image_data(path)
            result["image_attached"] = True
        except Exception as e:
            result["image_error"] = f"{type(e).__name__}: {e}"
    summary = (f"Read {row['name']}: first 256 binary bytes" if result.get("binary_preview_hex")
               else f"Read {row['name']}: {len(text)} chars")
    return result, summary + (", with image" if image else ""), image


def settings(cfg):
    """Agent model settings: cfg.agent (provider/model/effort/...) over the named provider."""
    return llm.resolve(cfg, cfg.get("agent") or {})


def _completion(cfg, messages, emit, session, tool_choice="auto"):
    s = settings(cfg)
    payload = {"model": s["model"], "messages": messages, "stream": True,
               "tools": TOOLS, "tool_choice": tool_choice}
    payload[llm.token_field(s)] = max(256, min(int(s.get("max_output_tokens") or 3000), 20000))
    effort = s.get("reasoning_effort") or ""
    if effort:
        if effort not in ("none", "minimal", "low", "medium", "high", "xhigh", "max"):
            raise ValueError("Invalid reasoning effort")
        payload["reasoning_effort"] = effort
    temp = s.get("temperature")
    if temp is not None and temp != "":
        temp = float(temp)
        if not 0 <= temp <= 2:
            raise ValueError("temperature must be between 0 and 2")
        payload["temperature"] = temp
    extra = s.get("extra_body") or {}
    if not isinstance(extra, dict):
        raise ValueError("Extra request params must be a JSON object")
    reserved = {"model", "messages", "tools", "tool_choice", "stream"}
    if reserved.intersection(extra):
        raise ValueError("Extra request params cannot override model/messages/tools/tool_choice/stream")
    payload.update(extra)
    try:
        response = llm.request(s, payload, stream=True)
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"Model API HTTP {e.code}: {e.read(500).decode('utf-8', 'replace')}") from e
    content = []
    calls = collections.OrderedDict()
    with response:
        for line in response:
            if session.cancel.is_set():
                raise InterruptedError("Cancelled")
            line = line.strip()
            if not line.startswith(b"data:"):
                continue
            data = line[5:].strip()
            if data == b"[DONE]":
                break
            chunk = json.loads(data)
            if chunk.get("error"):
                raise RuntimeError(str(chunk["error"]))
            for choice in chunk.get("choices", []):
                delta = choice.get("delta") or {}
                reasoning = delta.get("reasoning_content") or delta.get("reasoning_text") or delta.get("reasoning") or delta.get("thinking")
                if isinstance(reasoning, dict):
                    reasoning = reasoning.get("text")
                if isinstance(reasoning, str) and reasoning:
                    emit({"type": "reasoning", "text": reasoning})
                for detail in delta.get("reasoning_details") or []:
                    if isinstance(detail, dict) and isinstance(detail.get("text"), str):
                        emit({"type": "reasoning", "text": detail["text"]})
                part = delta.get("content")
                if isinstance(part, str) and part:
                    content.append(part)
                    emit({"type": "token", "text": part})
                elif isinstance(part, list):
                    for item in part:
                        if item.get("type") == "text":
                            t = item.get("text", "")
                            content.append(t)
                            emit({"type": "token", "text": t})
                        elif item.get("type") in ("reasoning", "thinking") and isinstance(item.get("text"), str):
                            emit({"type": "reasoning", "text": item["text"]})
                for tc in delta.get("tool_calls") or []:
                    index = tc.get("index", 0)
                    call = calls.setdefault(index, {"id": "", "type": "function", "function": {"name": "", "arguments": ""}})
                    call["id"] += tc.get("id") or ""
                    fn = tc.get("function") or {}
                    call["function"]["name"] += fn.get("name") or ""
                    call["function"]["arguments"] += fn.get("arguments") or ""
    return "".join(content), list(calls.values())


def run(question, cfg, session, emit, resolve):
    msg = llm.check(settings(cfg))
    if msg:
        raise ValueError(msg)
    roots = "\n".join("- " + r for r in [cfg["storage"]["root"]])
    with session.lock:
        recent_files = session.files[-50:]
        history = session.history[-20:]
    previous = file_rows(cfg, session, ids=recent_files)["rows"] if recent_files else []
    previous_text = ("\n本次對話之前已找到的檔案（ID 路徑，可再次查詢或 read_file）：\n" +
                     "\n".join(f"{r['id']} {r['path']}" for r in previous)) if previous else ""
    system = ("你是 filedex 檔案搜尋 Agent。使用者要你在本機索引中找檔案並回答。\n"
              "已索引目錄：\n" + roots + "\n"
              "SQLite 表：files(id,path,dir,name,ext,size,mtime,ctime,is_dir,plugin,status,error,indexed_at,seen,origin)；"
              "標籤：tags(id,name,parent_id) 的 name 是 / 分隔的層級路徑（如 人物/永雛塔菲，第一段是維度）；"
              "file_tags(file_id,tag_id,source)。查某標籤及其子標籤：EXISTS(SELECT 1 FROM file_tags ft JOIN tags t ON t.id=ft.tag_id "
              "WHERE ft.file_id=f.id AND (t.name='人物/永雛塔菲' OR t.name LIKE '人物/永雛塔菲/%'))。"
              "先 SELECT name FROM tags 了解有哪些標籤；按人物/主題/來源等找檔案時優先用標籤，再結合檔名和內容。"
              "fts 是 FTS5 trigram 表，rowid=files.id，欄位 name,path,body,kw（kw = LLM 從內容生成的關鍵字，每行一個，可能為空）。"
              "每個檔案的檔名和路徑在 files.name/files.path，也在 fts.name/fts.path；"
              "提取的索引內容在 fts.body。找檔案時必須同時考慮檔名、路徑和內容，不能只查 body。"
              "可先用 SELECT f.id,f.path,f.name FROM files f LEFT JOIN fts ON fts.rowid=f.id "
              "WHERE f.is_dir=0 AND (f.name LIKE '%關鍵字%' OR f.path LIKE '%關鍵字%' OR fts.body LIKE '%關鍵字%' OR fts.kw LIKE '%關鍵字%')；"
              "SQL 支援 JOIN、FTS5 MATCH、LIKE、聚合、排序、子查詢，以及 size 位元組數和 mtime Unix 秒數篩選。"
              "短於 3 字元的詞用 LIKE；多詞可組合 AND/OR，必要時換同義詞並檢查不同副檔名。"
              "若用 FTS5，範例：SELECT f.id,f.path FROM fts JOIN files f ON f.id=fts.rowid "
              "WHERE fts MATCH '關鍵字' AND f.is_dir=0。"
              "索引內容可能為空或過時；必要時用 read_file 閱讀原檔案或圖片。"
              "SQL 只能查詢，單次最多回傳 200 列；更多結果請用 LIMIT/OFFSET 翻頁。"
              "找檔案的 SQL 必須回傳 files.id AS id 或 files.path AS path，以便列入「找到的檔案」。"
              "這是連續對話，理解本輪問題時要結合前面的使用者問題、回答和已找到的檔案。"
              "允許多輪工具呼叫，先搜尋和核實，再回答。不得聲稱未核實的內容。"
              "最終回答使用 Markdown。要展示一個搜尋結果卡片，在獨立一行寫 [[file:檔案ID]]，"
              "可多次使用。只能引用本次工作階段工具查找到的檔案 ID；不要把這種標記放進程式碼區塊。"
              "給出簡明結論，並說明關鍵篩選依據。" + previous_text)
    messages = [{"role": "system", "content": system}, *history, {"role": "user", "content": question}]
    for turn in range(13):
        if session.cancel.is_set():
            raise InterruptedError("Cancelled")
        emit({"type": "stage", "text": f"Thinking · round {turn + 1}"})
        answer, calls = _completion(cfg, messages, emit, session, "none" if turn == 12 else "auto")
        if not calls:
            if not answer.strip():
                raise RuntimeError("The model returned no content")
            refs = list(dict.fromkeys(int(x) for x in re.findall(r"\[\[file:(\d+)\]\]", answer)))
            cards = file_rows(cfg, session, ids=refs)["rows"]
            with session.lock:
                session.history.extend([{"role": "user", "content": question},
                                        {"role": "assistant", "content": answer}])
                session.history = session.history[-40:]
            emit({"type": "done", "answer": answer, "cards": cards, "files_total": len(session.files)})
            return
        messages.append({"role": "assistant", "content": answer or None, "tool_calls": calls})
        images = []
        for call in calls:
            name = call["function"]["name"]
            raw = call["function"]["arguments"]
            try:
                args = json.loads(raw or "{}")
                emit({"type": "tool_start", "name": name, "args": args})
                if name == "sql_query":
                    result, summary = _sql(cfg, session, args)
                    image = None
                elif name == "read_file":
                    result, summary, image = _read(cfg, session, args, resolve)
                else:
                    raise ValueError("Unknown tool")
                tool_text = json.dumps(result, ensure_ascii=False, default=str)
                emit({"type": "tool_result", "name": name, "summary": summary,
                      "files_total": len(session.files), "sample": result.get("rows", [])[:3] if name == "sql_query" else []})
            except Exception as e:
                tool_text = json.dumps({"error": f"{type(e).__name__}: {e}"}, ensure_ascii=False)
                image = None
                emit({"type": "tool_result", "name": name, "summary": tool_text, "error": True})
            messages.append({"role": "tool", "tool_call_id": call["id"], "content": tool_text})
            if image:
                images.append({"type": "text", "text": f"工具 read_file 回傳的檔案 {args['id']} 的實際圖片："})
                images.append({"type": "image_url", "image_url": {"url": image}})
        if images:
            messages.append({"role": "user", "content": images})
        if turn == 11:
            messages.append({"role": "user", "content": "工具呼叫次數已用完，請基於現有結果直接回答。"})
