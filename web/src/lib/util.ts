import type { FileRow, FileTag } from './types'

export const IMG = new Set(['.jpg', '.jpeg', '.png', '.webp', '.gif', '.bmp', '.tif', '.tiff', '.heic', '.heif', '.avif'])
export const WEB_IMG = new Set(['.jpg', '.jpeg', '.png', '.webp', '.gif', '.bmp', '.avif', '.svg'])
export const VID = new Set(['.mp4', '.mov', '.m4v', '.mkv', '.avi', '.flv', '.webm', '.wmv', '.ts', '.mts', '.3gp'])
export const WEB_VID = new Set(['.mp4', '.m4v', '.webm', '.mov'])
export const AUD = new Set(['.mp3', '.m4a', '.flac', '.wav', '.aac', '.ogg', '.oga', '.opus'])
export const TEXT = new Set(['.txt', '.md', '.markdown', '.json', '.csv', '.tsv', '.log', '.yaml', '.yml', '.xml', '.html', '.htm', '.ini', '.conf',
  '.toml', '.py', '.js', '.ts', '.tsx', '.jsx', '.css', '.sh', '.c', '.h', '.cpp', '.java', '.go', '.rs', '.swift', '.kt', '.sql', '.srt', '.ass', '.lrc'])

export const extOf = (r: { ext?: string; name?: string; is_dir?: any }) =>
  r.is_dir ? '' : (r.ext || (r.name?.match(/\.[^.]+$/)?.[0] ?? '')).toLowerCase()

export type Kind = 'dir' | 'image' | 'video' | 'audio' | 'pdf' | 'text' | 'archive' | 'doc' | 'file'
export function kindOf(r: FileRow): Kind {
  if (r.is_dir) return 'dir'
  const e = extOf(r)
  if (IMG.has(e) || e === '.svg') return 'image'
  if (VID.has(e)) return 'video'
  if (AUD.has(e)) return 'audio'
  if (e === '.pdf') return 'pdf'
  if (TEXT.has(e)) return 'text'
  if (['.zip', '.rar', '.7z', '.tar', '.gz', '.xz', '.bz2', '.zst', '.iso', '.img', '.dmg'].includes(e)) return 'archive'
  if (['.doc', '.docx', '.xls', '.xlsx', '.ppt', '.pptx', '.odt', '.ods', '.odp', '.rtf', '.epub', '.pages', '.key', '.numbers'].includes(e)) return 'doc'
  return 'file'
}

export function hs(n: number | null | undefined) {
  let v = +(n || 0)
  for (const u of ['B', 'K', 'M', 'G', 'T']) {
    if (v < 1024 || u === 'T') return u === 'B' ? `${v}B` : `${v.toFixed(1)}${u}`
    v /= 1024
  }
  return ''
}
export const dt = (t?: number | null) => (t ? new Date(t * 1000).toLocaleString(undefined, { hour12: false }) : '-')
export const day = (t?: number | null) => (t ? new Date(t * 1000).toLocaleDateString() : '')
export const tagName = (t: FileTag | string) => (typeof t === 'string' ? t : t.tag)
export const tagList = (v: string) => String(v || '').split(/[,，\n]/).map((x) => x.trim()).filter(Boolean)
export const leaf = (name: string) => name.split('/').pop() || name
export const parentOf = (name: string) => (name.includes('/') ? name.slice(0, name.lastIndexOf('/')) : '')
export const srcLabel = (s: string) => (s === 'manual' ? 'Manual' : s === 'import' ? 'Import' : s === 'llm' ? 'AI' : s.startsWith('rule:') ? 'Rule' : s)
export const plural = (n: number, w: string) => `${n} ${w}${n === 1 ? '' : 's'}`

export function rate(bps: number) { return hs(bps) + '/s' }
export function eta(sec: number) {
  if (!isFinite(sec) || sec < 0) return ''
  if (sec < 60) return `${Math.ceil(sec)}s`
  if (sec < 3600) return `${Math.floor(sec / 60)}m ${Math.round(sec % 60)}s`
  return `${Math.floor(sec / 3600)}h ${Math.round((sec % 3600) / 60)}m`
}

export function cls(...xs: (string | false | null | undefined)[]) { return xs.filter(Boolean).join(' ') }
