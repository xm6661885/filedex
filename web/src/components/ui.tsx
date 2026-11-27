// Shared UI: spinner, buttons, modal (+ imperative confirm/prompt), context menu, toasts,
// top progress bar, pager, file icon/thumbnail, tag autocomplete input.

import { signal } from '@preact/signals'
import type { ComponentChildren, JSX } from 'preact'
import { useEffect, useRef, useState } from 'preact/hooks'
import { fileUrl, thumbUrl } from '../lib/api'
import { dismiss, inflight, tagNames, toasts } from '../lib/store'
import type { FileRow } from '../lib/types'
import { cls, kindOf } from '../lib/util'
import * as Ic from './icons'

export const Spinner = ({ size = 16 }: { size?: number }) => <span class="spin" style={{ width: size, height: size }} aria-hidden="true" />

export function Btn({ kind = 's', busy, icon, children, class: c, ...p }:
  JSX.ButtonHTMLAttributes<HTMLButtonElement> & { kind?: 'p' | 's' | 'ghost' | 'danger'; busy?: boolean; icon?: ComponentChildren }) {
  return (
    <button type="button" class={cls('btn', kind, c as string)} disabled={busy || (p.disabled as boolean)} {...p}>
      {busy ? <Spinner size={14} /> : icon}{children != null && <span>{children}</span>}
    </button>
  )
}
export const IconBtn = ({ label, children, class: c, ...p }: JSX.ButtonHTMLAttributes<HTMLButtonElement> & { label: string }) => (
  <button type="button" class={cls('iconbtn', c as string)} aria-label={label} title={label} {...p}>{children}</button>
)

// ---------- modal
export function Modal({ title, onClose, children, wide, foot }:
  { title: ComponentChildren; onClose: () => void; children: ComponentChildren; wide?: boolean | 'xl'; foot?: ComponentChildren }) {
  const ref = useRef<HTMLDivElement>(null)
  useEffect(() => {
    const prev = document.activeElement as HTMLElement | null
    const y = scrollY
    const el = ref.current
    // touch screens: don't pop the keyboard unless a field asks for focus
    const f = el?.querySelector<HTMLElement>('[data-autofocus]')
      || el?.querySelector<HTMLElement>(matchMedia('(hover: none)').matches ? 'button.p' : 'input:not([type=hidden]):not([type=checkbox]), select, textarea, button.p')
    f?.focus({ preventScroll: true })
    const key = (e: KeyboardEvent) => {
      if (e.key === 'Escape') { e.stopPropagation(); onClose() }
      if (e.key === 'Tab' && el) {
        const fs = [...el.querySelectorAll<HTMLElement>('button,a[href],input,select,textarea,[tabindex]:not([tabindex="-1"])')].filter((x) => !(x as any).disabled && x.offsetParent)
        if (!fs.length) return
        const a = fs[0], z = fs[fs.length - 1]
        if (e.shiftKey && document.activeElement === a) { e.preventDefault(); z.focus() }
        else if (!e.shiftKey && document.activeElement === z) { e.preventDefault(); a.focus() }
      }
    }
    el?.addEventListener('keydown', key)
    // preventScroll: giving focus back must not scroll the page under the dialog (e.g. to a header button)
    return () => { el?.removeEventListener('keydown', key); if (prev?.isConnected) prev.focus({ preventScroll: true }); if (Math.abs(scrollY - y) > 2) scrollTo(0, y) }
  }, [])
  return (
    <div class="modal" onMouseDown={(e) => { if (e.target === e.currentTarget) onClose() }}>
      <div ref={ref} class={cls('modal-in', wide === 'xl' ? 'xl' : wide && 'wide')} role="dialog" aria-modal="true" aria-label={typeof title === 'string' ? title : undefined}>
        <div class="modal-h"><h2>{title}</h2><IconBtn label="Close" onClick={onClose}><Ic.IClose /></IconBtn></div>
        <div class="modal-b">{children}</div>
        {foot && <div class="modal-f">{foot}</div>}
      </div>
    </div>
  )
}

// imperative dialogs: await confirm(...), await prompt(...)
interface Dlg { title: string; text?: ComponentChildren; ok: string; danger?: boolean; input?: { label: string; value: string; list?: boolean; hint?: string; select?: [number, number] }; typed?: string; resolve: (v: any) => void }
const dlg = signal<Dlg | null>(null)
export const confirm = (title: string, text: ComponentChildren, o: { ok?: string; danger?: boolean; typed?: string } = {}) =>
  new Promise<boolean>((resolve) => { dlg.value = { title, text, ok: o.ok || 'OK', danger: o.danger, typed: o.typed, resolve } })
export const prompt = (title: string, label: string, value = '', o: { ok?: string; list?: boolean; hint?: string; text?: ComponentChildren; select?: [number, number] } = {}) =>
  new Promise<string | null>((resolve) => { dlg.value = { title, text: o.text, ok: o.ok || 'OK', input: { label, value, list: o.list, hint: o.hint, select: o.select }, resolve } })

// arbitrary modal content rendered by the host: openModal(close => <Modal …/>)
const custom = signal<((close: () => void) => ComponentChildren)[]>([])
export function openModal(render: (close: () => void) => ComponentChildren) { custom.value = [...custom.value, render] }

export function DialogHost() {
  return <>{custom.value.map((r, i) => <div key={i}>{r(() => { custom.value = custom.value.filter((x) => x !== r) })}</div>)}<Dialog /></>
}

function Dialog() {
  const d = dlg.value
  const [v, setV] = useState('')
  const [typed, setTyped] = useState('')
  const inp = useRef<HTMLInputElement>(null)
  useEffect(() => {
    setV(d?.input?.value ?? ''); setTyped('')
    if (d?.input?.select) setTimeout(() => inp.current?.setSelectionRange(...d.input!.select!), 0)
  }, [d])
  if (!d) return null
  const close = (r: any) => { dlg.value = null; d.resolve(r) }
  const ok = () => {
    if (d.input) { const t = v.trim(); close(t || null) } else close(true)
  }
  const disabled = !!d.typed && typed.trim() !== d.typed
  return (
    <Modal title={d.title} onClose={() => close(d.input ? null : false)}
      foot={<><Btn onClick={() => close(d.input ? null : false)}>Cancel</Btn><Btn kind={d.danger ? 'danger' : 'p'} disabled={disabled} onClick={ok}>{d.ok}</Btn></>}>
      <form onSubmit={(e) => { e.preventDefault(); if (!disabled) ok() }}>
        {d.text && <div class="dlg-text">{d.text}</div>}
        {d.input && <label class="field">{d.input.label}
          {d.input.list ? <TagInput value={v} onInput={setV} autoFocus /> :
            <input ref={inp} value={v} onInput={(e) => setV(e.currentTarget.value)} autocomplete="off" data-autofocus />}</label>}
        {d.input?.hint && <p class="meta">{d.input.hint}</p>}
        {d.typed && <label class="field">Type <b>{d.typed}</b> to confirm<input value={typed} onInput={(e) => setTyped(e.currentTarget.value)} autocomplete="off" data-autofocus /></label>}
        <button type="submit" hidden />
      </form>
    </Modal>
  )
}

// ---------- context menu (right click / "more" button)
export interface MenuItem { label: string; icon?: ComponentChildren; danger?: boolean; fn: () => void; disabled?: boolean }
const menu = signal<{ x: number; y: number; items: (MenuItem | '-')[]; title?: string } | null>(null)
/** Floating menu at the pointer; on touch screens it shows as a bottom sheet (title = its heading). */
export function openMenu(e: { clientX: number; clientY: number; preventDefault?: () => void; currentTarget?: any }, items: (MenuItem | '-')[], title?: string) {
  e.preventDefault?.()
  let { clientX: x, clientY: y } = e
  if (!x && !y && e.currentTarget?.getBoundingClientRect) { const r = e.currentTarget.getBoundingClientRect(); x = r.left; y = r.bottom }
  menu.value = { x, y, items, title }
}
export function MenuHost() {
  const m = menu.value
  const ref = useRef<HTMLDivElement>(null)
  const [pos, setPos] = useState<{ left: number; top: number } | null>(null)
  const sheet = matchMedia('(hover: none) and (max-width: 860px)').matches
  useEffect(() => {
    if (!m) return
    const r = ref.current!.getBoundingClientRect()
    if (sheet) setPos({ left: 0, top: 0 }); else setPos({ left: Math.min(m.x, innerWidth - r.width - 8), top: Math.min(m.y, innerHeight - r.height - 8) })
    ref.current?.querySelector<HTMLElement>('button')?.focus()
    const off = (e: Event) => { if (!ref.current?.contains(e.target as Node)) menu.value = null }
    const key = (e: KeyboardEvent) => {
      if (e.key === 'Escape') menu.value = null
      if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
        e.preventDefault()
        const bs = [...ref.current!.querySelectorAll<HTMLElement>('button:not([disabled])')]
        const i = bs.indexOf(document.activeElement as HTMLElement)
        bs[(i + (e.key === 'ArrowDown' ? 1 : bs.length - 1)) % bs.length]?.focus()
      }
    }
    setTimeout(() => { document.addEventListener('mousedown', off); document.addEventListener('touchstart', off) }, 0)
    document.addEventListener('keydown', key); window.addEventListener('blur', () => (menu.value = null), { once: true })
    return () => { document.removeEventListener('mousedown', off); document.removeEventListener('touchstart', off); document.removeEventListener('keydown', key); setPos(null) }
  }, [m])
  if (!m) return null
  return (<>
    {sheet && <div class="sheet-scrim" onClick={() => (menu.value = null)} />}
    <div ref={ref} class={cls('ctx', sheet && 'sheet')} role="menu" style={sheet ? undefined : pos ? pos : { left: m.x, top: m.y, visibility: 'hidden' }}>
      {sheet && m.title && <div class="sheet-t">{m.title}</div>}
      {m.items.map((it, i) => it === '-' ? <hr key={i} /> :
        <button key={i} type="button" role="menuitem" class={cls(it.danger && 'danger')} disabled={it.disabled}
          onClick={() => { menu.value = null; it.fn() }}>{it.icon}<span>{it.label}</span></button>)}
    </div>
  </>)
}

// ---------- toasts + global loading bar
export function Toasts() {
  return (
    <div class="toasts" aria-live="polite">
      {toasts.value.map((t) => (
        <div key={t.id} class={cls('toast', t.kind)} role={t.kind === 'error' ? 'alert' : 'status'}>
          {t.kind === 'ok' ? <Ic.ICheck size={16} /> : t.kind === 'error' ? <Ic.IInfo size={16} /> : t.text.endsWith('…') ? <Spinner size={14} /> : <Ic.IInfo size={16} />}
          <span class="grow">{t.text}</span>
          {t.action && <button type="button" class="link" onClick={() => { dismiss(t.id); t.action!.fn() }}>{t.action.label}</button>}
          <button type="button" class="x" aria-label="Dismiss" onClick={() => dismiss(t.id)}><Ic.IClose size={14} /></button>
        </div>
      ))}
    </div>
  )
}
export function TopProgress() {
  const [show, setShow] = useState(false)
  const on = inflight.value > 0
  useEffect(() => {
    if (!on) { setShow(false); return }
    const t = setTimeout(() => setShow(true), 150)  // fast requests don't flash
    return () => clearTimeout(t)
  }, [on])
  return <div class={cls('topbar-progress', show && 'on')} role="progressbar" aria-hidden={!show} aria-label="Loading" />
}

// ---------- Google-style pager
export function Pager({ page, pages, onPage }: { page: number; pages: number; onPage: (p: number) => void }) {
  if (pages <= 1) return null
  const nums: (number | '…')[] = []
  const add = (n: number) => { if (!nums.includes(n)) nums.push(n) }
  add(1)
  if (page > 4) nums.push('…')
  for (let i = Math.max(2, page - 2); i <= Math.min(pages - 1, page + 2); i++) add(i)
  if (page < pages - 3) nums.push('…')
  add(pages)
  return (
    <nav class="pager" aria-label="Pages">
      <Btn kind="ghost" icon={<Ic.IChevL size={16} />} disabled={page <= 1} onClick={() => onPage(page - 1)}>Previous</Btn>
      {nums.map((n, i) => n === '…' ? <span key={'e' + i} class="pg-gap">…</span> :
        <button key={n} type="button" class={cls('pg', n === page && 'cur')} aria-current={n === page ? 'page' : undefined} onClick={() => onPage(n)}>{n}</button>)}
      <Btn kind="ghost" disabled={page >= pages} onClick={() => onPage(page + 1)}>Next<Ic.IChevR size={16} /></Btn>
    </nav>
  )
}

// ---------- file icon / thumbnail (only pre-generated thumbs are requested: no live decoding)
const KIND_ICON = { dir: Ic.IFolder, image: Ic.IImage, video: Ic.IVideo, audio: Ic.IMusic, pdf: Ic.IPdf, text: Ic.ICode, archive: Ic.IArchive, doc: Ic.IDoc, file: Ic.IFile }
export function FileIcon({ r, size = 22 }: { r: FileRow; size?: number }) {
  const k = kindOf(r)
  const C = KIND_ICON[k]
  return <span class={cls('ficon', 'k-' + k)}><C size={size} /></span>
}
/** SVGs have no raster thumbnail; small ones are drawn straight from the file. */
export const isSvg = (r: FileRow) => !r.is_dir && /\.svg$/i.test(r.name) && (r.size || 0) < 2e6
export function Thumb({ r, size = 320, icon = 30 }: { r: FileRow; size?: number; icon?: number }) {
  const [bad, setBad] = useState(false)
  const [ok, setOk] = useState(false)
  const k = kindOf(r), svg = isSvg(r)
  if (r.id && (r.thumb || svg) && !bad && (k === 'image' || k === 'video'))
    return <span class={ok ? 'thumb ok' : 'thumb'}>
      <img loading="lazy" decoding="async" src={svg ? fileUrl(r.id, true) : thumbUrl(r.id, size)} alt="" onLoad={() => setOk(true)} onError={() => setBad(true)} />
      {k === 'video' && <span class="play"><Ic.IPlay size={14} /></span>}
    </span>
  return <span class="thumb none"><FileIcon r={r} size={icon} /></span>
}

// ---------- tag input with autocomplete (comma separated; completes the last segment)
export function TagInput({ value, onInput, onEnter, placeholder, autoFocus, single }:
  { value: string; onInput: (v: string) => void; onEnter?: () => void; placeholder?: string; autoFocus?: boolean; single?: boolean }) {
  const [open, setOpen] = useState(false)
  const [hi, setHi] = useState(0)
  const ref = useRef<HTMLInputElement>(null)
  useEffect(() => { if (autoFocus) ref.current?.focus({ preventScroll: true }) }, [])
  const parts = value.split(/[,，]/)
  const cur = (single ? value : parts[parts.length - 1]).trim().toLowerCase()
  // favorites first (in their order), then the rest by count
  const sugg = cur ? tagNames.value.filter((t) => t.name.toLowerCase().includes(cur) && t.name.toLowerCase() !== cur)
    .sort((a, b) => (a.fav || 1e9) - (b.fav || 1e9)).slice(0, 8) : []
  const pick = (name: string) => {
    const v = single ? name : [...parts.slice(0, -1).map((x) => x.trim()).filter(Boolean), name].join(', ') + ', '
    onInput(v); setOpen(false); ref.current?.focus()
  }
  return (
    <div class="tagin">
      <input ref={ref} value={value} placeholder={placeholder} autocomplete="off" role="combobox" aria-expanded={open && sugg.length > 0}
        onInput={(e) => { onInput(e.currentTarget.value); setOpen(true); setHi(0) }}
        onBlur={() => setTimeout(() => setOpen(false), 150)}
        onKeyDown={(e) => {
          if (e.isComposing || e.keyCode === 229) return  // IME candidate confirm, not a command
          if (open && sugg.length && (e.key === 'ArrowDown' || e.key === 'ArrowUp')) { e.preventDefault(); setHi((hi + (e.key === 'ArrowDown' ? 1 : sugg.length - 1)) % sugg.length) }
          else if (open && sugg.length && (e.key === 'Tab' || (e.key === 'Enter' && hi >= 0))) { e.preventDefault(); pick(sugg[hi].name) }
          else if (e.key === 'Enter' && onEnter) { e.preventDefault(); onEnter() }
          else if (e.key === 'Escape' && open) { e.stopPropagation(); setOpen(false) }
        }} data-autofocus={autoFocus || undefined} />
      {open && sugg.length > 0 && (
        <div class="tagin-list" role="listbox">
          {sugg.map((t, i) => <button type="button" key={t.name} role="option" aria-selected={i === hi} class={cls(i === hi && 'hi')}
            onMouseDown={(e) => { e.preventDefault(); pick(t.name) }}>{t.fav ? <Ic.IStar size={14} /> : <Ic.ITag size={14} />}<span class="grow">{t.name}</span><span class="meta">{t.count}</span></button>)}
        </div>
      )}
    </div>
  )
}

export function Empty({ title, children, icon }: { title: string; children?: ComponentChildren; icon?: ComponentChildren }) {
  return <div class="empty">{icon && <div class="empty-ic">{icon}</div>}<b>{title}</b>{children && <div class="meta">{children}</div>}</div>
}
export function Loading({ label = 'Loading' }: { label?: string }) {
  return <div class="loading" role="status"><Spinner size={20} /><span>{label}…</span></div>
}
