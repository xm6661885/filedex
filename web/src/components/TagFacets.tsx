// Refine-by chips for the current result: sub-tags of the current tag (or the top-level tag
// dimensions), counted within the result. Hidden tags fold under "More". Optional file-type facet.

import { useEffect, useState } from 'preact/hooks'
import { get, type Q } from '../lib/api'
import { route, setParams } from '../lib/router'
import { filesVer, tagsVer } from '../lib/store'
import type { TagTree } from '../lib/types'
import { cls } from '../lib/util'
import * as Ic from './icons'

export function TagFacets({ q, filters, types }: { q: string; filters: Q; types?: boolean }) {
  const p = route.value.params
  const tags = p.getAll('tag')
  const parent = tags[tags.length - 1] || ''
  const [t, setT] = useState<TagTree | null>(null)
  const [ext, setExt] = useState<[string, number][]>([])
  const [more, setMore] = useState(false)
  const { mode: _mode, ...facetFlt } = filters
  const key = JSON.stringify([q, facetFlt, parent])
  useEffect(() => {
    const ac = new AbortController()
    get<TagTree>('/api/tags/tree', { ...facetFlt, q, parent: parent || null }, { signal: ac.signal, quiet: true }).then(setT).catch(() => setT(null))
    if (types) get<any>('/api/facets', { ...facetFlt, q, by: 'ext', limit: 12 }, { signal: ac.signal, quiet: true })
      .then((r) => setExt((r.rows || r || []).map((x: any) => [x.key ?? x.value ?? x[0], x.count ?? x.n ?? x[1]]))).catch(() => setExt([]))
    return () => ac.abort()
  }, [key, tagsVer.value, filesVer.value])
  if (!t) return null
  const kids = t.children.filter((c) => c.count > 0 && c.count < (t.total || Infinity) + 1)
  const shown = kids.filter((c) => !c.hidden), hidden = kids.filter((c) => c.hidden)
  const pick = (n: string) => {
    const next = [...tags]
    if (next.length && n.startsWith(next[next.length - 1] + '/')) next[next.length - 1] = n; else next.push(n)
    setParams({ tag: next, page: null, direct: null })
  }
  const curExt = p.get('ext')
  if (!shown.length && !hidden.length && !(types && ext.length > 1) && !(parent && t.direct)) return null
  return (
    <div class="facets">
      {(shown.length > 0 || hidden.length > 0 || (parent && !!t.direct)) && (
        <div class="facet-row">
          <span class="facet-l"><Ic.ITag size={14} />{parent ? parent.split('/').pop() : 'Tags'}</span>
          {shown.map((c) => <button type="button" key={c.name} class="sub" onClick={() => pick(c.name)} title={c.name}>
            {c.color && <span class="tdot" style={{ background: c.color }} />}{c.label}<i>{c.count}</i></button>)}
          {parent && !!t.direct && <button type="button" class={cls('sub', p.get('direct') === parent && 'on')} onClick={() => setParams({ direct: parent, tag: tags.slice(0, -1), page: null })}>
            Not in sub-tags<i>{t.direct}</i></button>}
          {!parent && !!t.untagged && <button type="button" class="sub" onClick={() => setParams({ untagged: 1, page: null })}>Untagged<i>{t.untagged}</i></button>}
          {hidden.length > 0 && (more ? hidden.map((c) => <button type="button" key={c.name} class="sub dim" onClick={() => pick(c.name)}>{c.label}<i>{c.count}</i></button>)
            : <button type="button" class="sub ghost" onClick={() => setMore(true)} aria-expanded={false}>More ({hidden.length})</button>)}
        </div>
      )}
      {types && ext.length > 1 && (
        <div class="facet-row">
          <span class="facet-l"><Ic.IFile size={14} />Type</span>
          {ext.map(([e, n]) => <button type="button" key={e} class={cls('sub', curExt === e && 'on')} onClick={() => setParams({ ext: curExt === e ? null : e, page: null })}>
            {e || '(none)'}<i>{n}</i></button>)}
        </div>
      )}
    </div>
  )
}
