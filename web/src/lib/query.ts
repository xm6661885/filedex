// URL params <-> API filter params for the library views.

import type { Q } from './api'
import { status } from './store'
import { tagList } from './util'

export const SORTS: [string, string][] = [['mtime', 'Newest'], ['name', 'Name'], ['size', 'Largest'], ['rank', 'Relevance']]
export const SEARCH_MODES: [string, string][] = [['text', 'Text'], ['hybrid', 'Hybrid'], ['semantic', 'Semantic']]

/** The configured default search mode from the server, falling back to 'text'. */
export function defaultMode(): string {
  return status.value?.default_mode || 'text'
}

export function filterQuery(p: URLSearchParams, withCat = true): Q {
  const q: Q = {}
  const cat = p.get('cat')
  if (withCat && cat && cat !== '.trash') q.category = cat
  if (p.getAll('tag').length) q.tag = p.getAll('tag')
  if (p.get('direct')) q.direct = p.get('direct')
  if (p.get('untagged')) q.tagged = '0'
  if (p.getAll('keyword').length) q.keyword = p.getAll('keyword')
  const nt = tagList(p.get('not_tag') || '')
  if (nt.length) q.not_tag = nt
  for (const k of ['ext', 'after', 'before', 'min_size', 'max_size']) if (p.get(k)) q[k] = p.get(k)
  const f = p.get('field')
  if (f === 'fast') q.fast = 1
  else if (f && f !== 'all') q.field = f
  const m = p.get('mode')
  if (m === 'semantic' || m === 'hybrid') q.mode = m
  return q
}

/** Same filters as a JSON object for POST /api/tags/bulk. */
export function filterObj(p: URLSearchParams) {
  return { ...filterQuery(p) } as Record<string, any>
}

export const pageSize = () => +(localStorage.getItem('fdx_ps') || 60)
