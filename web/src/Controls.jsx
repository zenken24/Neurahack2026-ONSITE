import React, { useEffect, useState } from 'react'
import { getFail, replayScenario, resetScenarios, setFail } from './api.js'

const SCENARIOS = [
  ['a', 'A · Billing spike', 'Consumption jumps but the pipes are fine.', 'JTR-002 is called a billing/meter issue, not a leak.'],
  ['b', 'B · Report flood', 'Many citizen complaints, but the meters look normal.', 'DHN-003 rises to #4, low confidence, "verify first", no crew suggested.'],
  ['c', 'C · Stale pressure', 'Pressure sensors go old or offline.', 'GUL-014 and MDP-007 drop to low confidence with "rank frozen". DHN-003 stays live.'],
  ['d', 'D · Heat + leak', 'Hot-weather demand and a real leak at once.', 'MDP-007 names both causes and the leak is still flagged.'],
  ['e', 'E · Repair closed', 'A repair work order is closed. (Open a case on GUL-014 first.)', 'GUL-014 drops in the ranking and the case audit records the closure.'],
]
const TARGETS = [
  ['temporal', 'Time-pattern analysis', 'Queue keeps working with the other analyses; a banner shows the gap.'],
  ['hydraulic', 'Pressure analysis', 'Same: the remaining analyses are fused, the gap is shown.'],
  ['reports', 'Citizen-reports analysis', 'Same: the remaining analyses are fused, the gap is shown.'],
  ['impact', 'Impact ranker', 'A simpler backup ranker takes over.'],
  ['model', 'Whole ranking engine', 'The last saved queue is shown and health says "degraded".'],
  ['db', 'Case database', 'Cases become read-only; the queue still works.'],
]

// Demo controls (scenario replay §9, failure simulation §10). Operators would not see this in production.
export default function Controls({ health, onChanged }) {
  const [fail, setFailState] = useState(null)
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState(null)

  useEffect(() => { getFail().then(setFailState).catch(() => setFailState(null)) }, [health])

  const run = async (fn, label, expect) => {
    setBusy(true); setMsg(null)
    try { await fn(); setMsg({ label, expect }) } catch (e) { setMsg({ label: `error: ${e.message}` }) } finally { setBusy(false); onChanged() }
  }
  const isDown = (t) => fail && (t === 'model' ? fail.model_down : t === 'db' ? fail.db_down : fail.roles_down.includes(t))
  const applied = health?.scenarios_applied ?? []
  const anyDown = TARGETS.some(([t]) => isDown(t))

  return (
    <details className="controls" open>
      <summary>
        <b>Demo &amp; simulation panel</b> · now showing: <b>{applied.length ? applied.join(' → ').toUpperCase() : 'baseline (starting state)'}</b>
        {anyDown && <span className="warn"> · something is switched off</span>}
      </summary>
      <p className="muted steps">How to use: <b>1.</b> press Reset &nbsp; <b>2.</b> press one story &nbsp; <b>3.</b> read the green box &nbsp; <b>4.</b> click a card on the left to see why.</p>
      <div className="ctl-row">
        <button disabled={busy} className="btn-ghost" onClick={() => run(resetScenarios, 'Reset to the starting state', 'Expect MDP-007 and GUL-014 at the top.')}>1 · Reset</button>
      </div>
      <div className="ctl-title">2 · Replay a story <span className="muted">(a scenario the platform must handle)</span></div>
      <div className="ctl-grid">
        {SCENARIOS.map(([x, label, what, expect]) => (
          <button key={x} disabled={busy} className="ctl-card" title={`Expect: ${expect}`}
                  onClick={() => run(() => replayScenario(x), `Scenario ${x.toUpperCase()} replayed: ${what}`, expect)}>
            <b>{label}</b><span>{what}</span>
          </button>
        ))}
      </div>
      <div className="ctl-title">Break a part on purpose <span className="muted">(click again to recover; shows the system keeps working)</span></div>
      <div className="ctl-grid">
        {TARGETS.map(([t, label, expect]) => (
          <button key={t} disabled={busy} className={`ctl-card ${isDown(t) ? 'is-down' : ''}`} title={`Expect: ${expect}`}
                  onClick={() => run(() => setFail(t, !isDown(t)), `${label} ${isDown(t) ? 'recovered' : 'switched off'}`, isDown(t) ? 'Back to normal.' : expect)}>
            <b>{isDown(t) ? `OFF · ${label}` : label}</b><span>{isDown(t) ? 'Click to switch it back on.' : expect}</span>
          </button>
        ))}
      </div>
      {msg && (
        <div className="expect">
          <b>{msg.label}</b>
          {msg.expect && <div><span className="muted">What you should see:</span> {msg.expect}</div>}
        </div>
      )}
    </details>
  )
}
