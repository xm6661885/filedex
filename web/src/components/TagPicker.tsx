// Tag tree picker: hierarchical tag browser for adding/creating tags

import { useRef, useState } from 'preact/hooks'
import { tagNames } from '../lib/store'
import { cls } from '../lib/util'
import * as Ic from './icons'
import { Btn, Modal } from './ui'

export interface TagTreeNode {
  name: string
  full: string
  children: TagTreeNode[]
  count: number
}

export function buildTree(tags: { name: string; count: number }[]): TagTreeNode[] {
  const roots: TagTreeNode[] = []
  const byFull = new Map<string, TagTreeNode>()

  // Sort so parents come before children
  const sorted = [...tags].sort((a, b) => a.name.localeCompare(b.name))

  for (const tag of sorted) {
    const parts = tag.name.split('/')
    const node: TagTreeNode = { name: parts[parts.length - 1], full: tag.name, children: [], count: tag.count }
    byFull.set(tag.name, node)

    if (parts.length === 1) {
      roots.push(node)
    } else {
      const parentFull = parts.slice(0, -1).join('/')
      const parent = byFull.get(parentFull)
      if (parent) {
        parent.children.push(node)
      } else {
        // Parent doesn't exist as a tag, create it
        roots.push(node)
      }
    }
  }

  return roots
}

function TreeItem({ node, onSelect, expanded, onToggle, selected, onChild }:
  { node: TagTreeNode; onSelect: (tag: string) => void; expanded: Set<string>; onToggle: (tag: string) => void; selected: Set<string>; onChild: (parent: string) => void }) {
  const hasKids = node.children.length > 0
  const isExp = expanded.has(node.full)
  const isSel = selected.has(node.full.toLowerCase())

  return (
    <div class="tpick-item">
      <div class={cls('tpick-row', isSel && 'selected')}>
        {hasKids ? (
          <button type="button" class="tpick-exp" onClick={() => onToggle(node.full)} aria-label={isExp ? 'Collapse' : 'Expand'}>
            {isExp ? <Ic.IChevD size={14} /> : <Ic.IChevR size={14} />}
          </button>
        ) : <span class="tpick-exp" />}
        <button type="button" class="tpick-label" onClick={() => onSelect(node.full)} disabled={isSel}>
          {node.name} <span class="meta">{node.count}</span>
        </button>
        <button type="button" class="tpick-exp tpick-add" title={`New tag under ${node.full}`} aria-label={`New tag under ${node.full}`} onClick={() => onChild(node.full)}><Ic.IPlus size={13} /></button>
      </div>
      {isExp && hasKids && (
        <div class="tpick-kids">
          {node.children.map((c) => <TreeItem key={c.full} node={c} onSelect={onSelect} expanded={expanded} onToggle={onToggle} selected={selected} onChild={onChild} />)}
        </div>
      )}
    </div>
  )
}

export function TagPicker({ onSelect, onClose, selected = [] }: { onSelect: (tags: string[]) => void; onClose: () => void; selected?: string[] }) {
  const [expanded, setExpanded] = useState<Set<string>>(new Set())
  // picked: lowercase key -> name as typed/stored; have: tags the target already carries (shown, not returned)
  const have = new Set(selected.map((t) => t.toLowerCase()))
  const [picked, setPicked] = useState<Map<string, string>>(new Map())
  const sel = new Set([...have, ...picked.keys()])
  const [filter, setFilter] = useState('')
  const [newTag, setNewTag] = useState('')
  const inp = useRef<HTMLInputElement>(null)

  const tags = tagNames.value
  const tree = buildTree(tags)

  const toggle = (tag: string) => {
    const e = new Set(expanded)
    e.has(tag) ? e.delete(tag) : e.add(tag)
    setExpanded(e)
  }

  const select = (tag: string) => {
    const low = tag.toLowerCase()
    if (sel.has(low)) return
    setPicked(new Map(picked).set(low, tags.find((t) => t.name.toLowerCase() === low)?.name || tag))

    // Auto-expand parent
    const parts = tag.split('/')
    if (parts.length > 1) {
      const e = new Set(expanded)
      for (let i = 1; i < parts.length; i++) {
        e.add(parts.slice(0, i).join('/'))
      }
      setExpanded(e)
    }
  }

  const remove = (tag: string) => {
    const m = new Map(picked); m.delete(tag.toLowerCase()); setPicked(m)
  }

  const addNew = () => {
    const t = newTag.trim()
    if (!t) return
    select(t)
    setNewTag('')
    inp.current?.focus()
  }

  const filtered = filter ? tags.filter((t) => t.name.toLowerCase().includes(filter.toLowerCase())) : null

  const done = () => onSelect([...picked.values()])

  return (
    <Modal title="Pick tags" onClose={onClose} wide
      foot={<><Btn onClick={onClose}>Cancel</Btn><Btn kind="p" onClick={done}>Add {picked.size > 0 ? picked.size : ''}</Btn></>}>
      <div class="tpick">
        <label class="field">Search tags
          <input value={filter} onInput={(e) => setFilter(e.currentTarget.value)} placeholder="Start typing…" /></label>

        {picked.size > 0 && (
          <div class="tpick-sel">
            <span class="meta small">Selected:</span>
            {[...picked].map(([low, t]) => {
              return <span key={low} class="tg"><button type="button" onClick={() => remove(low)}>{t}</button><button type="button" class="x" onClick={() => remove(low)}><Ic.IClose size={11} /></button></span>
            })}
          </div>
        )}

        {filtered ? (
          <div class="tpick-tree">
            <p class="meta small">{filtered.length} matching tags</p>
            {filtered.map((t) => (
              <button key={t.name} type="button" class={cls('tpick-flat', sel.has(t.name.toLowerCase()) && 'selected')} onClick={() => select(t.name)} disabled={sel.has(t.name.toLowerCase())}>
                {t.name} <span class="meta">{t.count}</span>
              </button>
            ))}
          </div>
        ) : (
          <div class="tpick-tree">
            {tree.map((n) => <TreeItem key={n.full} node={n} onSelect={select} expanded={expanded} onToggle={toggle} selected={sel} onChild={(par) => { setNewTag(par + '/'); inp.current?.focus() }} />)}
          </div>
        )}

        <label class="field">Or create new tag
          <div class="row">
            <input ref={inp} value={newTag} onInput={(e) => setNewTag(e.currentTarget.value)} onKeyDown={(e) => e.key === 'Enter' && !e.isComposing && e.keyCode !== 229 && addNew()} placeholder="Work/Projects or New Tag" class="grow" />
            <Btn onClick={addNew} disabled={!newTag.trim()}>Add</Btn>
          </div>
        </label>
      </div>
    </Modal>
  )
}
