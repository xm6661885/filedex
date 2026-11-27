// Grid / list of files used by Library, Search and Inbox. Clicking the name previews;
// the pencil opens the file's edit page; the checkbox (or shift-click) selects.
// Rows can be dragged onto a sidebar tag to tag them. On touch screens a long press selects
// (then taps toggle), since there is no hover or shift-click.

import type { ComponentChildren } from 'preact'
import type { FileRow } from '../lib/types'
import { cls, day, hs, tagName } from '../lib/util'
import { FILE_DRAG } from '../pages/Sidebar'
import { longPress, touchUI } from '../lib/tags'
import * as Ic from './icons'
import { FileIcon, Thumb, isSvg } from './ui'
import { fileUrl } from '../lib/api'

export interface GridProps {
  rows: FileRow[]
  grid: boolean
  fullTags?: boolean // show 'SCNU/Timeline' instead of 'Timeline'
  sel: Map<number, FileRow>
  onOpen: (i: number) => void
  onEdit?: (i: number) => void
  onToggle: (i: number, range: boolean) => void
  onTag?: (tag: string) => void
  highlight?: boolean
  showCat?: boolean
  extra?: (r: FileRow, i: number) => ComponentChildren
  sub?: (r: FileRow) => ComponentChildren
}

const hl = (s: string) => {
  const out: ComponentChildren[] = []
  s.split(/(\[[^\]]*\])/).forEach((x, i) => out.push(x.startsWith('[') && x.endsWith(']') ? <mark key={i}>{x.slice(1, -1)}</mark> : x))
  return out
}

export function TagChips({ tags, max = 5, onTag, full }: { tags?: FileRow['tags']; max?: number; onTag?: (t: string) => void; full?: boolean }) {
  if (!tags?.length) return null
  return (
    <div class="tags">
      {tags.slice(0, max).map((t) => {
        const n = tagName(t), label = full ? n : n.split('/').pop(), auto = typeof t !== 'string' && !t.sources.includes('manual')
        return onTag ? <button type="button" key={n} class={cls('tg', auto && 'auto')} onClick={(e) => { e.stopPropagation(); onTag(n) }} title={n}>{label}</button>
          : <span key={n} class={cls('tg', auto && 'auto')} title={n}>{label}</span>
      })}
      {tags.length > max && <span class="meta">+{tags.length - max}</span>}
    </div>
  )
}

export function FileGrid(p: GridProps) {
  const selecting = p.sel.size > 0
  const dragStart = (e: DragEvent, r: FileRow) => {
    if (!r.id) return
    const ids = p.sel.has(r.id) ? [...p.sel.keys()] : [r.id]
    e.dataTransfer!.setData(FILE_DRAG, JSON.stringify(ids))
    e.dataTransfer!.effectAllowed = 'copy'
  }
  const drag = !touchUI()
  const lp = (r: FileRow, i: number) => r.id ? longPress(() => p.onToggle(i, false)) : {}
  if (p.grid) return (
    <div class={cls('fgrid', selecting && 'selecting')}>
      {p.rows.map((r, i) => {
        const on = !!r.id && p.sel.has(r.id)
        return (
          <div key={r.id ?? r.path} class={cls('fc', on && 'sel')} style={{ '--i': Math.min(i, 24) }} draggable={drag && !!r.id} onDragStart={(e) => dragStart(e as any, r)} {...lp(r, i)}>
            <button type="button" class="fc-body" onClick={(e) => (selecting || e.shiftKey || e.ctrlKey || e.metaKey) && r.id ? p.onToggle(i, e.shiftKey) : p.onOpen(i)} title={r.path}>
              <Thumb r={r} />
              <span class="cap"><span class="nm">{r.name}</span><span class="sm meta">{r.is_dir ? 'Folder' : `${hs(r.size)} · ${day(r.mtime)}`}</span></span>
            </button>
            {r.id && <button type="button" class="ckb" role="checkbox" aria-checked={on} aria-label={`Select ${r.name}`} onClick={() => p.onToggle(i, false)}><Ic.ICheck size={14} /></button>}
            {r.id && p.onEdit && <button type="button" class="fc-edit" aria-label={`Edit ${r.name}`} title="Edit tags and details" onClick={() => p.onEdit!(i)}><Ic.IEdit size={15} /></button>}
            {r.id && !r.is_dir && <a class="fc-edit fc-dl" href={fileUrl(r.id)} download="" aria-label={`Download ${r.name}`} title="Download" onClick={(e) => e.stopPropagation()}><Ic.IDownload size={15} /></a>}
            {p.extra?.(r, i)}
            <TagChips tags={r.tags} max={3} onTag={p.onTag} full={p.fullTags} />
          </div>
        )
      })}
    </div>
  )
  return (
    <div class={cls('flist', selecting && 'selecting')} role="list">
      {p.rows.map((r, i) => {
        const on = !!r.id && p.sel.has(r.id)
        return (
          <div key={r.id ?? r.path} class={cls('fr', on && 'sel')} style={{ '--i': Math.min(i, 24) }} role="listitem" draggable={drag && !!r.id} onDragStart={(e) => dragStart(e as any, r)} {...lp(r, i)}>
            {r.id ? <input type="checkbox" class="rck" checked={on} aria-label={`Select ${r.name}`} onClick={(e) => p.onToggle(i, (e as MouseEvent).shiftKey)} /> : <span />}
            <span class="fr-ic">{r.thumb || isSvg(r) ? <Thumb r={r} icon={20} /> : <FileIcon r={r} />}</span>
            <div class="fr-main">
              <button type="button" class="fr-name" onClick={(e) => (selecting || e.shiftKey) && r.id ? p.onToggle(i, e.shiftKey) : p.onOpen(i)} title={r.path}>
                {p.highlight && r.snip !== undefined ? hl(r.name) : r.name}
              </button>
              {p.highlight && r.snip && r.snip.replace(/[…[\]\s]/g, '') && <div class="snip">{hl(r.snip)}</div>}
              {p.sub?.(r)}
              <TagChips tags={r.tags} max={8} onTag={p.onTag} full={p.fullTags} />
            </div>
            <span class="fr-rt meta">
              {r.is_dir ? 'Folder' : hs(r.size)}<br />{day(r.mtime)}
              {p.showCat && r.category && <><br />{r.category}</>}
              {r.status === 'manual' && <><br /><span class="st manual">manual</span></>}
              {r.status === 'error' && <><br /><span class="st error">extract failed</span></>}
            </span>
            {p.extra?.(r, i)}
            {r.id && p.onEdit && <button type="button" class="iconbtn fr-edit" aria-label={`Edit ${r.name}`} title="Edit tags and details" onClick={() => p.onEdit!(i)}><Ic.IEdit size={16} /></button>}
            {r.id && !r.is_dir ? <a class="iconbtn fr-edit" href={fileUrl(r.id)} download="" aria-label={`Download ${r.name}`} title="Download"><Ic.IDownload size={16} /></a> : <span />}
          </div>
        )
      })}
    </div>
  )
}
