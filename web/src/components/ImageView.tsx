// Zoomable image for the preview. Fits by default; tall images (screenshots, long comics)
// open at full width so they can be scrolled. Click / double-tap toggles fit ↔ 100%,
// Ctrl/⌘+wheel or trackpad pinch and two-finger pinch zoom around the pointer, dragging (mouse)
// or swiping (touch) pans, + / - / 0 zoom from the keyboard. Panning is native scrolling.

import { useEffect, useLayoutEffect, useRef, useState } from 'preact/hooks'
import * as Ic from './icons'

const MAX = 8

export function ImageView({ src, alt }: { src: string; alt: string }) {
  const box = useRef<HTMLDivElement>(null)
  const img = useRef<HTMLImageElement>(null)
  const [nat, setNat] = useState<{ w: number; h: number } | null>(null)
  const [scale, setScale] = useState(0)          // 0 = not measured yet
  const anchor = useRef<{ px: number; py: number; cx: number; cy: number } | null>(null)
  const moved = useRef(false)
  // rendered = scale the current layout was drawn at (anchor math); want = latest requested
  // (several wheel/pinch events can arrive before the next render)
  const rendered = useRef(0), want = useRef(0)
  rendered.current = scale
  if (anchor.current == null) want.current = scale

  const fits = () => {
    const el = box.current!, n = nat!
    const fit = Math.min(el.clientWidth / n.w, el.clientHeight / n.h, 1)
    const width = Math.min(el.clientWidth / n.w, 1)
    return { fit, width, tall: n.h / n.w > 2.2 && width > fit * 1.5 }
  }
  const initial = () => { const f = fits(); return f.tall ? f.width : f.fit }

  useEffect(() => { if (nat) setScale(initial()) }, [nat])
  // keep the fitted size when the window / info panel changes size
  useEffect(() => {
    if (!nat) return
    let last = fits()
    const ro = new ResizeObserver(() => {
      const f = fits()
      setScale((s) => (Math.abs(s - last.fit) < 1e-3 ? f.fit : Math.abs(s - last.width) < 1e-3 ? f.width : s))
      last = f
    })
    ro.observe(box.current!)
    return () => ro.disconnect()
  }, [nat])

  /** Zoom to s keeping the image point under (cx, cy) (box coordinates) in place. */
  const zoomTo = (s: number, cx?: number, cy?: number) => {
    const el = box.current, im = img.current
    if (!el || !im || !nat) return
    const min = Math.min(fits().fit, 1)
    s = Math.max(min, Math.min(MAX, s))
    if (cx == null) { cx = el.clientWidth / 2; cy = el.clientHeight / 2 }
    anchor.current = { px: (el.scrollLeft + cx - im.offsetLeft) / rendered.current, py: (el.scrollTop + cy! - im.offsetTop) / rendered.current, cx, cy: cy! }
    want.current = s
    setScale(s)
  }
  useLayoutEffect(() => {
    const a = anchor.current, el = box.current, im = img.current
    if (!a || !el || !im) return
    anchor.current = null
    el.scrollLeft = a.px * scale + im.offsetLeft - a.cx
    el.scrollTop = a.py * scale + im.offsetTop - a.cy
  }, [scale])

  const toggle = (cx?: number, cy?: number) => {
    const f = fits(), base = f.tall ? f.width : f.fit
    zoomTo(Math.abs(scale - base) < 1e-3 ? (base < 0.6 ? 1 : Math.min(MAX, base * 2)) : base, cx, cy)
  }
  const local = (x: number, y: number) => { const r = box.current!.getBoundingClientRect(); return [x - r.left, y - r.top] as const }

  // wheel (Ctrl/⌘ or trackpad pinch) and two-finger pinch need non-passive listeners
  useEffect(() => {
    const el = box.current
    if (!el || !nat) return
    const wheel = (e: WheelEvent) => {
      if (!e.ctrlKey && !e.metaKey) return
      e.preventDefault()
      const [x, y] = local(e.clientX, e.clientY)
      zoomTo(want.current * Math.exp(-Math.max(-50, Math.min(50, e.deltaY)) * 0.01), x, y)
    }
    let pinch: { d: number; s: number } | null = null
    const dist = (t: TouchList) => Math.hypot(t[0].clientX - t[1].clientX, t[0].clientY - t[1].clientY)
    const ts = (e: TouchEvent) => { if (e.touches.length === 2) pinch = { d: dist(e.touches), s: want.current } }
    const tm = (e: TouchEvent) => {
      if (!pinch || e.touches.length !== 2) return
      e.preventDefault()
      const [x, y] = local((e.touches[0].clientX + e.touches[1].clientX) / 2, (e.touches[0].clientY + e.touches[1].clientY) / 2)
      zoomTo(pinch.s * dist(e.touches) / pinch.d, x, y)
    }
    const te = (e: TouchEvent) => { if (e.touches.length < 2) pinch = null }
    el.addEventListener('wheel', wheel, { passive: false })
    el.addEventListener('touchstart', ts, { passive: true })
    el.addEventListener('touchmove', tm, { passive: false })
    el.addEventListener('touchend', te)
    return () => { el.removeEventListener('wheel', wheel); el.removeEventListener('touchstart', ts); el.removeEventListener('touchmove', tm); el.removeEventListener('touchend', te) }
  }, [nat])

  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      if ((e.target as HTMLElement).closest('input,textarea,select,[contenteditable]') || document.querySelector('.modal') || !nat) return
      if (e.key === '+' || e.key === '=') zoomTo(scale * 1.25)
      else if (e.key === '-') zoomTo(scale / 1.25)
      else if (e.key === '0') zoomTo(initial())
    }
    addEventListener('keydown', key)
    return () => removeEventListener('keydown', key)
  })

  // mouse drag pans (touch already scrolls natively)
  const down = (e: PointerEvent) => {
    if (e.pointerType !== 'mouse' || e.button !== 0) return
    const el = box.current!, x0 = e.clientX, y0 = e.clientY, l0 = el.scrollLeft, t0 = el.scrollTop
    moved.current = false
    const mv = (m: PointerEvent) => {
      if (Math.abs(m.clientX - x0) + Math.abs(m.clientY - y0) > 4) { moved.current = true; el.classList.add('drag') }
      el.scrollLeft = l0 - (m.clientX - x0); el.scrollTop = t0 - (m.clientY - y0)
    }
    const up = () => { el.classList.remove('drag'); removeEventListener('pointermove', mv); removeEventListener('pointerup', up) }
    addEventListener('pointermove', mv); addEventListener('pointerup', up)
    e.preventDefault()
  }
  let lastTap = 0
  const click = (e: MouseEvent) => {
    if (moved.current) { moved.current = false; return }
    const [x, y] = local(e.clientX, e.clientY)
    if ((e as PointerEvent).pointerType === 'touch' || matchMedia('(hover: none)').matches) {
      const now = Date.now()
      if (now - lastTap < 320) { toggle(x, y); lastTap = 0 } else lastTap = now
      return
    }
    if (e.target === img.current) toggle(x, y)
  }

  const big = nat && scale > fits().fit + 1e-3
  return (
    <div class="iv-wrap">
      <div ref={box} class={'iv' + (big ? ' big' : '')} onPointerDown={down} onClick={click}>
        <img ref={img} src={src} alt={alt} draggable={false}
          style={nat && scale ? { width: nat.w * scale, height: nat.h * scale } : { maxWidth: '100%', maxHeight: '100%' }}
          onLoad={(e) => setNat({ w: e.currentTarget.naturalWidth || 1, h: e.currentTarget.naturalHeight || 1 })} />
      </div>
      {nat && scale > 0 && (
        <div class="iv-bar" onClick={(e) => e.stopPropagation()}>
          <button type="button" aria-label="Zoom out (-)" title="Zoom out (-)" onClick={() => zoomTo(scale / 1.25)}><Ic.IMinus size={15} /></button>
          <button type="button" class="iv-pct" title="Fit (0)" onClick={() => zoomTo(initial())}>{Math.round(scale * 100)}%</button>
          <button type="button" aria-label="Zoom in (+)" title="Zoom in (+)" onClick={() => zoomTo(scale * 1.25)}><Ic.IPlus size={15} /></button>
          <span class="iv-sep" />
          <button type="button" title="Fit the whole image" onClick={() => zoomTo(fits().fit)}>Fit</button>
          {fits().width > fits().fit * 1.05 && <button type="button" title="Fit the width" onClick={() => zoomTo(fits().width, box.current!.clientWidth / 2, 0)}>Width</button>}
          <button type="button" title="Actual size" onClick={() => zoomTo(1)}>1:1</button>
          <span class="meta iv-dim">{nat.w}×{nat.h}</span>
        </div>
      )}
    </div>
  )
}
