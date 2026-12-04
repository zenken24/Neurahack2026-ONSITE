import React, { useCallback, useEffect, useState } from 'react'
import { getHealth, getQueue } from './api.js'
import Queue from './Queue.jsx'
import Detail from './Detail.jsx'

const REFRESH_MS = 15000

function OpsStrip({ health, offline }) {
  if (offline || !health) {
    return (
      <div className="ops ops-bad">
        <b>API unreachable</b>: showing <code>mock.json</code>, read-only. Cases are disabled.
      </div>
    )
  }
  const c = health.components
  const roles = Object.entries(c.roles)
  return (
    <div className={`ops ${health.status === 'ok' ? '' : 'ops-warn'}`}>
      <span><b>Scenario clock</b> {fmtTs(health.as_of)}</span>
      <span><b>Queue</b> {c.queue_source === 'mock' ? <em className="warn">mock data</em> : c.queue_source}</span>
      <span><b>DB</b> <Dot ok={c.db === 'ok'} /> {c.db}</span>
      <span><b>Roles</b> {roles.map(([r, s]) => <span key={r} className="role-pill"><Dot ok={s === 'ok'} />{r}</span>)}</span>
      <span>
        <b>Pressure feeds not live</b>{' '}
        {c.pressure_feeds_not_live.length ? c.pressure_feeds_not_live.join(', ') : 'none'}
      </span>
    </div>
  )
}

export const Dot = ({ ok }) => <i className={`dot ${ok ? 'dot-ok' : 'dot-bad'}`} />

export function fmtTs(ts) {
  if (!ts) return '–'
  const d = new Date(ts)
  if (isNaN(d)) return ts
  return d.toISOString().replace('T', ' ').slice(0, 16) + 'Z'
}

export default function App() {
  const [queue, setQueue] = useState([])
  const [offline, setOffline] = useState(false)
  const [health, setHealth] = useState(null)
  const [selected, setSelected] = useState(null)

  const load = useCallback(async () => {
    const q = await getQueue()
    setQueue(q.items)
    setOffline(q.offline)
    setHealth(q.offline ? null : await getHealth().catch(() => null))
    setSelected((s) => s ?? q.items[0]?.dma_id ?? null)
  }, [])

  useEffect(() => {
    load()
    const t = setInterval(load, REFRESH_MS)
    return () => clearInterval(t)
  }, [load])

  return (
    <div className="app">
      <header>
        <h1>NRW Command <span className="sub">Leak & loss prioritization: decision support, humans decide</span></h1>
      </header>
      <OpsStrip health={health} offline={offline} />
      <main>
        <Queue items={queue} selected={selected} onSelect={setSelected} />
        {selected && (
          <Detail key={selected} dmaId={selected} item={queue.find((i) => i.dma_id === selected)}
                  offline={offline} onChanged={load} />
        )}
      </main>
    </div>
  )
}
