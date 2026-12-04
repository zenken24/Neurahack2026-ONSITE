import React, { useEffect, useState } from 'react'
import { getFail, replayScenario, resetScenarios, setFail } from './api.js'

const SCENARIOS = [
  ['a', 'A billing spike'], ['b', 'B report flood'], ['c', 'C stale pressure'],
  ['d', 'D heat + leak'], ['e', 'E case closure'],
]
const TARGETS = ['temporal', 'hydraulic', 'reports', 'impact', 'model', 'db']

// Demo controls: scenario replay (§9) and failure simulation (§10). Operators would not see this in production.
export default function Controls({ health, onChanged }) {
  const [fail, setFailState] = useState(null)
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState(null)

  useEffect(() => { getFail().then(setFailState).catch(() => setFailState(null)) }, [health])

  const run = async (fn, label) => {
    setBusy(true); setMsg(null)
    try { await fn(); setMsg(label) } catch (e) { setMsg(`error: ${e.message}`) } finally { setBusy(false); onChanged() }
  }
  const isDown = (t) => fail && (t === 'model' ? fail.model_down : t === 'db' ? fail.db_down : fail.roles_down.includes(t))
  const applied = health?.scenarios_applied ?? []

  return (
    <details className="controls">
      <summary>Demo controls · scenarios applied: <b>{applied.length ? applied.join(' → ').toUpperCase() : 'baseline'}</b></summary>
      <div className="ctl-row">
        <span className="muted">Replay</span>
        {SCENARIOS.map(([x, label]) => (
          <button key={x} disabled={busy} onClick={() => run(() => replayScenario(x), `Scenario ${x.toUpperCase()} replayed`)}>{label}</button>
        ))}
        <button disabled={busy} className="btn-ghost" onClick={() => run(resetScenarios, 'Reset to baseline')}>Reset</button>
      </div>
      <div className="ctl-row">
        <span className="muted">Simulate failure</span>
        {TARGETS.map((t) => (
          <button key={t} disabled={busy} className={isDown(t) ? 'btn-warn' : 'btn-ghost'}
                  onClick={() => run(() => setFail(t, !isDown(t)), `${t} ${isDown(t) ? 'recovered' : 'down'}`)}>
            {isDown(t) ? `✕ ${t} down` : t}
          </button>
        ))}
      </div>
      {msg && <div className="muted">{msg}</div>}
    </details>
  )
}
