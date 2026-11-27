// PDF pages drawn with pdf.js, fitted to the width. Used on touch screens, where iOS Safari's
// built-in iframe viewer shows only a zoomed-in first page. pdf.js is loaded on first use
// (its own chunk) and pages render lazily as they scroll into view.

import { useEffect, useRef, useState } from 'preact/hooks'
import { Loading } from './ui'

type Doc = { numPages: number; getPage: (n: number) => Promise<any>; destroy: () => void }

let lib: Promise<any> | null = null
function pdfjs() {
  return (lib ??= Promise.all([import('pdfjs-dist/legacy/build/pdf.min.mjs'), import('pdfjs-dist/legacy/build/pdf.worker.min.mjs?url')])
    .then(([m, w]) => { m.GlobalWorkerOptions.workerSrc = w.default; return m }))
}

export function PdfView({ url, title }: { url: string; title: string }) {
  const [doc, setDoc] = useState<Doc | null>(null)
  const [err, setErr] = useState('')
  useEffect(() => {
    let d: Doc | null = null, alive = true
    setDoc(null); setErr('')
    pdfjs().then((m) => m.getDocument({ url, withCredentials: true, disableAutoFetch: true }).promise)
      .then((x: Doc) => { d = x; if (alive) setDoc(x); else x.destroy() })
      .catch((e: Error) => alive && setErr(e.message || 'Could not open the PDF'))
    return () => { alive = false; d?.destroy() }
  }, [url])
  if (err) return <p class="err pad">{err}</p>
  if (!doc) return <Loading label="Opening PDF" />
  return (
    <div class="pdfv" role="document" aria-label={title}>
      <p class="meta small">{doc.numPages} page{doc.numPages === 1 ? '' : 's'}</p>
      {Array.from({ length: doc.numPages }, (_, i) => <Page key={i} doc={doc} n={i + 1} />)}
    </div>
  )
}

function Page({ doc, n }: { doc: Doc; n: number }) {
  const box = useRef<HTMLDivElement>(null), cv = useRef<HTMLCanvasElement>(null)
  const [ratio, setRatio] = useState(1.414)
  useEffect(() => {
    let task: any = null, done = false
    const io = new IntersectionObserver(async ([e]) => {
      if (!e.isIntersecting || done) return
      done = true; io.disconnect()
      const page = await doc.getPage(n)
      const v1 = page.getViewport({ scale: 1 })
      setRatio(v1.height / v1.width)
      const w = box.current!.clientWidth || 360
      // device pixels, capped so a phone never allocates huge canvases
      const scale = Math.min(w * Math.min(devicePixelRatio || 1, 2) / v1.width, 3)
      const vp = page.getViewport({ scale })
      const c = cv.current!
      c.width = Math.floor(vp.width); c.height = Math.floor(vp.height)
      task = page.render({ canvas: c, canvasContext: c.getContext('2d')!, viewport: vp })
      task.promise.catch(() => {})
    }, { rootMargin: '600px 0px' })
    io.observe(box.current!)
    return () => { io.disconnect(); task?.cancel() }
  }, [doc, n])
  return <div ref={box} class="pdfv-page" style={{ aspectRatio: `1 / ${ratio}` }}><canvas ref={cv} aria-label={`Page ${n}`} /></div>
}
