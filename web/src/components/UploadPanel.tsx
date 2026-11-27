import { useState } from 'preact/hooks'
import { cancel, cancelAll, clearDone, retry, retryFailed, upOpen, upSpeed, uploads, type Up } from '../lib/uploads'
import { cls, eta, hs, rate } from '../lib/util'
import * as Ic from './icons'
import { Btn, IconBtn, Spinner } from './ui'

export function UploadPanel() {
  const list = uploads.value
  const [min, setMin] = useState(false)
  if (!upOpen.value || !list.length) return null
  const total = list.filter((u) => u.state !== 'cancelled').reduce((a, u) => a + u.file.size, 0)
  const sent = list.filter((u) => u.state !== 'cancelled').reduce((a, u) => a + (u.state === 'done' ? u.file.size : u.loaded), 0)
  const done = list.filter((u) => u.state === 'done').length
  const failed = list.filter((u) => u.state === 'error').length
  const active = list.some((u) => u.state === 'uploading' || u.state === 'queued' || u.state === 'waiting')
  const pct = total ? (100 * sent) / total : 100
  const sp = upSpeed.value
  // active first, then failed, then done
  const order = { uploading: 0, waiting: 1, queued: 2, error: 3, done: 4, cancelled: 5 }
  // folders collapse into one row each (files done / total); loose files are listed one by one
  const groups = new Map<string, Up[]>()
  for (const u of list) if (u.dir) { const t = u.dir.split('/')[0]; groups.set(t, [...(groups.get(t) || []), u]) }
  const failedIn = list.filter((u) => u.dir && u.state === 'error').sort((a, b) => order[a.state] - order[b.state])
  const rows = [...list.filter((u) => !u.dir), ...failedIn].sort((a, b) => order[a.state] - order[b.state]).slice(0, 200)
  return (
    <section class={cls('uppanel', min && 'min')} aria-label="Uploads" aria-live="polite">
      <div class="up-h">
        {active ? <Spinner size={14} /> : failed ? <Ic.IInfo size={16} class="ic err" /> : <Ic.ICheck size={16} class="ic ok" />}
        <div class="grow">
          <b>{active ? `Uploading to Inbox · ${done}/${list.length}` : `Uploaded ${done} of ${list.length} to Inbox`}</b>
          <div class="meta">{hs(sent)} / {hs(total)}{active && sp > 0 && ` · ${rate(sp)} · ${eta((total - sent) / sp)} left`}{failed > 0 && ` · ${failed} failed`}</div>
        </div>
        <IconBtn label={min ? 'Expand' : 'Minimize'} onClick={() => setMin(!min)}>{min ? <Ic.IChevD style={{ transform: 'rotate(180deg)' }} /> : <Ic.IChevD />}</IconBtn>
        {!active && <IconBtn label="Close" onClick={() => { clearDone(); upOpen.value = false }}><Ic.IClose /></IconBtn>}
      </div>
      <div class="bar"><i style={{ width: pct + '%' }} /></div>
      {!min && <>
        <ul class="up-list">
          {[...groups].map(([t, us]) => {
            const live = us.filter((u) => u.state !== 'cancelled'), n = live.filter((u) => u.state === 'done').length
            const tb = live.reduce((a, u) => a + u.file.size, 0), sb = live.reduce((a, u) => a + (u.state === 'done' ? u.file.size : u.loaded), 0)
            const bad = live.filter((u) => u.state === 'error').length, busy = live.some((u) => u.state === 'uploading' || u.state === 'queued' || u.state === 'waiting')
            const dest = us[0].after ? (us[0].after === 'split' ? 'then split by type' : `then to ${us[0].after}`) : 'stays in Inbox'
            return <li key={'d:' + t} class={cls('up-it', busy ? 'uploading' : bad ? 'error' : 'done')}>
              <div class="grow nm" title={t}><Ic.IFolder size={14} /> {t}/</div>
              <span class="meta sz">{n}/{live.length} · {hs(sb)} / {hs(tb)}</span>
              {!busy && !bad && <Ic.ICheck size={15} class="ic ok" />}
              {busy && <IconBtn label={`Cancel folder ${t}`} onClick={() => us.forEach(cancel)}><Ic.IClose size={14} /></IconBtn>}
              <div class="bar thin"><i style={{ width: (100 * sb) / (tb || 1) + '%' }} /></div>
              <div class="meta small">{dest}{bad ? ` · ${bad} failed (listed below)` : ''}</div>
            </li>
          })}
          {rows.map((u) => (
            <li key={u.id} class={cls('up-it', u.state)}>
              <div class="grow nm" title={(u.dir ? u.dir + '/' : '') + u.file.name}>{u.dir && <span class="meta">{u.dir}/</span>}{u.file.name}</div>
              <span class="meta sz">{u.state === 'uploading' ? `${Math.round((100 * u.loaded) / (u.file.size || 1))}%` : hs(u.file.size)}</span>
              {u.state === 'done' && <Ic.ICheck size={15} class="ic ok" />}
              {(u.state === 'uploading' || u.state === 'queued' || u.state === 'waiting') && <IconBtn label={`Cancel ${u.file.name}`} onClick={() => cancel(u)}><Ic.IClose size={14} /></IconBtn>}
              {(u.state === 'error' || u.state === 'cancelled') && <IconBtn label={`Retry ${u.file.name}`} onClick={() => retry(u)}><Ic.IRefresh size={14} /></IconBtn>}
              {u.state === 'uploading' && <div class="bar thin"><i style={{ width: (100 * u.loaded) / (u.file.size || 1) + '%' }} /></div>}
              {u.savedAs && <div class="meta small">Saved as {u.savedAs} (Inbox already had {u.file.name})</div>}
              {u.error && <div class={cls(u.state === 'waiting' ? 'meta' : 'err', 'small')}>{u.error}</div>}
            </li>
          ))}
        </ul>
        <div class="up-f">
          {failed > 0 && <Btn onClick={retryFailed} icon={<Ic.IRefresh size={14} />}>Retry failed</Btn>}
          {active && <Btn onClick={cancelAll}>Cancel all</Btn>}
          {!active && <Btn onClick={clearDone}>Clear finished</Btn>}
        </div>
      </>}
    </section>
  )
}
