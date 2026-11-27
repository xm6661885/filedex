import { useState } from 'preact/hooks'
import { post } from '../lib/api'
import { act, bumpTags } from '../lib/store'
import { Btn, Modal, openModal } from '../components/ui'

const SWATCHES = ['#e8a0b0', '#f0b37e', '#e6cf6e', '#9fcf8f', '#7fc4c9', '#8fb0e8', '#b39ce0', '#c9a98f', '#a8a29a']

export function editTagStyle(n: { name: string; color: string | null; description: string | null; pinned: number | boolean }) {
  openModal((close) => <StyleModal n={n} close={close} />)
}

function StyleModal({ n, close }: { n: { name: string; color: string | null; description: string | null; pinned: number | boolean }; close: () => void }) {
  const [color, setColor] = useState(n.color || '')
  const [desc, setDesc] = useState(n.description || '')
  const [pinned, setPinned] = useState(!!n.pinned)
  const [busy, setBusy] = useState(false)
  const save = async () => {
    setBusy(true)
    const r = await act('Saving', () => post('/api/tags/meta', { name: n.name, color: color || null, description: desc.trim(), pinned }), 'Saved')
    setBusy(false)
    if (r) { bumpTags(); close() }
  }
  return (
    <Modal title={`Tag: ${n.name}`} onClose={close} foot={<><Btn onClick={close}>Cancel</Btn><Btn kind="p" busy={busy} onClick={save}>Save</Btn></>}>
      <div class="field">Color
        <div class="swatches">
          <button type="button" class={!color ? 'sw cur none' : 'sw none'} onClick={() => setColor('')} aria-label="No color" />
          {SWATCHES.map((c) => <button type="button" key={c} class={color === c ? 'sw cur' : 'sw'} style={{ background: c }} onClick={() => setColor(c)} aria-label={c} />)}
          <input type="color" value={color || '#e8a0b0'} onInput={(e) => setColor(e.currentTarget.value)} aria-label="Custom color" />
        </div>
      </div>
      <label class="field">Description<input value={desc} onInput={(e) => setDesc(e.currentTarget.value)} placeholder="Shown on hover" /></label>
      <label class="ck"><input type="checkbox" checked={pinned} onChange={(e) => setPinned(e.currentTarget.checked)} /> Keep this tag even when no files use it</label>
    </Modal>
  )
}
