import React, { useCallback, useEffect, useState } from 'react'
import { getHealth, getQueue } from './api.js'
import Queue from './Queue.jsx'
import Detail from './Detail.jsx'
import MapView from './MapView.jsx'
import Controls from './Controls.jsx'

const REFRESH_MS = 15000

export const Dot = ({ ok }) => <i className={`dot ${ok ? 'dot-ok' : 'dot-bad'}`} />

export function fmtTs(ts) {
  if (!ts) return '–'
  const d = new Date(ts)
  if (isNaN(d)) return ts
  return d.toISOString().replace('T', ' ').slice(0, 16) + 'Z'
}

function Banner({ health, offline }) {
  if (offline) return <div className="banner banner-bad"><b>API unreachable</b>: showing demo <code>mock.json</code>, not real readings. Read-only.</div>
  if (!health) return null
  const c = health.components
  const out = []
  if (c.queue_source === 'snapshot')
    out.push(<div key="s" className="banner banner-bad"><b>Model service unavailable</b>: showing the last good ranking from {fmtTs(c.last_good_rank_at)}. Every item needs manual review.</div>)
  if (c.queue_source === 'mock')
    out.push(<div key="m" className="banner banner-bad"><b>Intelligence unavailable</b>: showing DEMO MOCK DATA, not real readings.</div>)
  if (c.db === 'down')
    out.push(<div key="d" className="banner banner-warn"><b>Case database unavailable</b>: read-only mode (cached cases); assignments are disabled.</div>)
  const down = Object.entries(c.roles).filter(([, s]) => s !== 'ok').map(([r]) => r)
  if (down.length && c.queue_source === 'intel')
    out.push(<div key="r" className="banner banner-warn"><b>Role down: {down.join(', ')}</b>. The ranking fuses the remaining roles (gap shown on each item).</div>)
  return out
}

// Split "not live" into what the operator must act on: stale vs offline feeds, and DMAs with no sensor at all.
function PressureFeeds({ queue }) {
  const by = { stale: [], offline: [], none: [] }
  for (const i of queue) {
    const f = i.freshness
    if (f.pressure_status === 'live') continue
    if (i.factors?.pressure_sensor === false || !f.last_live_at) by.none.push(i.dma_id)
    else by[f.pressure_status]?.push(`${i.dma_id} (last live ${fmtTs(f.last_live_at).slice(11)})`)
  }
  const short = (id) => id.replace('DMA-', '')
  return (
    <span>
      <b>Pressure</b>{' '}
      {by.stale.length > 0 && <span className="warn">stale: {by.stale.join(', ')} </span>}
      {by.offline.length > 0 && <span className="error">offline: {by.offline.join(', ')} </span>}
      {!by.stale.length && !by.offline.length && 'all sensors live '}
      {by.none.length > 0 && <span className="muted" title={by.none.join(', ')}>· no sensor: {by.none.map(short).join(', ')}</span>}
    </span>
  )
}

function OpsStrip({ health, queue }) {
  if (!health) return null
  const c = health.components
  return (
    <div className={`ops ${health.status === 'ok' ? '' : 'ops-warn'}`}>
      <span><b>Scenario clock</b> {fmtTs(health.as_of)}</span>
      <span><b>Queue</b> {c.queue_source}</span>
      <span><b>DB</b> <Dot ok={c.db === 'ok'} />{c.db}</span>
      <span><b>Roles</b> {Object.entries(c.roles).map(([r, s]) => <span key={r} className="role-pill"><Dot ok={s === 'ok'} />{r}</span>)}</span>
      <PressureFeeds queue={queue} />
    </div>
  )
}

export default function App() {
  const [queue, setQueue] = useState([])
  const [offline, setOffline] = useState(false)
  const [health, setHealth] = useState(null)
  const [selected, setSelected] = useState(null)
  const [view, setView] = useState('queue')
  const [tick, setTick] = useState(0)

  const load = useCallback(async () => {
    const q = await getQueue()
    setQueue(q.items)
    setOffline(q.offline)
    setHealth(q.offline ? null : await getHealth().catch(() => null))
    setSelected((s) => (s && q.items.some((i) => i.dma_id === s) ? s : q.items[0]?.dma_id ?? null))
    setTick((t) => t + 1)
  }, [])

  useEffect(() => {
    load()
    const t = setInterval(load, REFRESH_MS)
    return () => clearInterval(t)
  }, [load])

  const select = useCallback((id) => { setSelected(id); setView('queue') }, [])

  return (
    <div className="app">
      <header>
        <h1>NRW Command <span className="sub">Leak & loss prioritization: decision support, humans decide</span></h1>
        <nav>
          <button className={view === 'queue' ? 'tab on' : 'tab'} onClick={() => setView('queue')}>Queue</button>
          <button className={view === 'map' ? 'tab on' : 'tab'} onClick={() => setView('map')}>Map</button>
        </nav>
      </header>
      <OpsStrip health={health} queue={queue} />
      <Banner health={health} offline={offline} />
      {!offline && <Controls health={health} onChanged={load} />}
      <main className={view === 'map' ? 'main-map' : ''}>
        <Queue items={queue} selected={selected} onSelect={setSelected} />
        {view === 'map'
          ? <MapView refreshKey={tick} selected={selected} onSelect={select} />
          : selected && (
            <Detail key={selected} tick={tick} dmaId={selected} item={queue.find((i) => i.dma_id === selected)}
                    offline={offline} dbDown={health?.components.db === 'down'} onChanged={load} />
          )}
      </main>
    </div>
  )
}
