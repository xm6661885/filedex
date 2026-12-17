export interface FileTag { tag: string; sources: string[]; rules?: { id: number; name: string }[] }

export interface FileRow {
  id: number | null
  path: string
  name: string
  ext?: string
  size: number
  mtime: number
  is_dir: boolean | number
  status?: string
  plugin?: string
  category?: string
  thumb?: number | boolean
  snip?: string | null
  match?: { reasons: string[]; sim?: number }
  tags?: (FileTag | string)[]
  keywords?: string[]
  // inbox
  suggested?: string | null
  files?: number
  is_project?: boolean
  // trash
  trash_from?: string
  trashed?: number
}

export interface FileDetail extends FileRow {
  id: number
  body: string
  body_chars: number
  exists: boolean
  tags: FileTag[]
  suggestions: string[]
  origin?: string
  ctime?: number
  indexed_at?: number
  error?: string
  keywords: string[]
  kw_status?: 'done' | 'error' | 'manual' | null
  kw_error?: string | null
}

export interface TagNode {
  id: number
  name: string
  label: string
  color: string | null
  icon: string | null
  description: string | null
  pinned: number
  hidden: boolean
  ord: number
  fav?: number
  count: number
  size: number
  has_children: boolean
}

export interface TagTree { tag: TagNode | null; children: TagNode[]; path: { name: string; label: string }[]; total: number; direct?: number; untagged?: number }
export interface TagListItem { name: string; count: number; pinned: boolean; fav?: number; last_used?: number; ord?: number; hidden?: boolean }
export interface FavTag { name: string; count: number; color: string | null }

export interface Category { name: string; ext?: string[]; accept?: string[]; dirs?: boolean; default?: boolean; files: number; folders?: number; bytes?: number }
export interface StorageInfo {
  root: string
  categories: Category[]
  inbox: { files: number; bytes?: number }
  trash: { files: number }
  trash_days?: number
  free_bytes: number | null
  total_bytes: number | null
}

export interface Status {
  files: number
  pending: number
  thumbs_pending: number
  thumbs?: { total: number; done: number; failed: number; pending: number }
  busy: string | null
  running: boolean
  extract_paused: boolean
  thumbs_paused?: boolean
  storage_available?: boolean
  keywords?: { enabled: boolean; todo: number; done?: number; error?: number; manual?: number; paused: boolean; requested: boolean; running: boolean }
  embeddings?: { enabled: boolean; image_input?: boolean; todo: number; done?: number; error?: number; model?: string; paused: boolean; requested: boolean; running: boolean }
  default_mode?: string
  last_error: string | null
  by_status: Record<string, number>
  total_size: number
  db_bytes: number
  manual?: number
  job: { kind: string; running: boolean; result: any; error: string | null } | null
  [k: string]: any
}
