import React, { useEffect, useState } from 'react'
import { ACTION_LABEL, TRANSITIONS, createCase, getCrews, transitionCase } from './api.js'
import { fmtTs } from './App.jsx'

function useActor() {
  const [actor, setActor] = useState(() => localStorage.getItem('nrw.actor') || 'coordinator')
  useEffect(() => localStorage.setItem('nrw.actor', actor), [actor])
  return [actor, setActor]
}

function Case({ c, crews, actor, readOnly, suggested, onChanged }) {
  const [note, setNote] = useState('')
  const [crew, setCrew] = useState('')
  const [err, setErr] = useState(null)
  const [busy, setBusy] = useState(false)

  const go = async (to) => {
    setErr(null); setBusy(true)
    try {
      await transitionCase(c.case_id, { to, actor, note, assigned_to: to === 'assigned' ? crew : undefined })
      setNote('')
      onChanged()
    } catch (e) { setErr(e.message) } finally { setBusy(false) }
  }
  const falsePositive = async () => {
    setErr(null); setBusy(true)
    try {
      await transitionCase(c.case_id, { to: 'resolved', actor, note: `resolution false_positive${note ? ': ' + note : ''}` })
      setNote(''); onChanged()
    } catch (e) { setErr(e.message) } finally { setBusy(false) }
  }
  const allowed = TRANSITIONS[c.status] || []

  return (
    <div className="case">
      <div className="case-head">
        <b>{c.case_id}</b>
        <span className={`chip status status-${c.status}`}>{c.status.replace('_', ' ')}</span>
        <span>owner <b>{c.owner}</b></span>
        <span>assigned to <b>{c.assigned_to || '–'}</b></span>
      </div>
      <div className="muted">Next step: {c.next_step}</div>
      {allowed.length > 0 && !readOnly && (
        <div className="case-actions">
          {allowed.includes('assigned') && (
            <select value={crew} onChange={(e) => setCrew(e.target.value)} aria-label="crew">
              <option value="">Choose crew…</option>
              {crews.map((cr) => (
                <option key={cr.crew_id} value={cr.crew_id}>
                  {cr.crew_id} · {cr.crew_type.replace('_', ' ')} · {cr.shift} · {cr.status}
                  {String(suggested ?? '').includes(cr.crew_id) ? ' · suggested' : ''}
                </option>
              ))}
            </select>
          )}
          <input placeholder="note (optional)" value={note} onChange={(e) => setNote(e.target.value)} maxLength={1000} />
          {allowed.map((to) => (
            <button key={to} disabled={busy || (to === 'assigned' && !crew)} onClick={() => go(to)}
                    className={to === 'escalated' ? 'btn-warn' : ''}>
              {to === 'assigned' && c.status !== 'open' ? 'Reassign' : ACTION_LABEL[to]}
            </button>
          ))}
          {allowed.includes('resolved') && (
            <button disabled={busy} onClick={falsePositive} title="Close as a documented false positive (nothing was found)">Resolve: false positive</button>
          )}
        </div>
      )}
      {err && <p className="error">{err}</p>}
      <ol className="audit">
        {c.audit.map((a, i) => (
          <li key={i}>
            <span className="muted">{fmtTs(a.ts)}</span> <b>{a.actor}</b> {a.action}
            {a.from && <> ({a.from} → {a.to})</>}
            {a.note && <span className="muted">: {a.note}</span>}
          </li>
        ))}
      </ol>
    </div>
  )
}

export default function CasePanel({ dmaId, cases, defaultNextStep, readOnly, crewSuggestion, onChanged }) {
  const [actor, setActor] = useActor()
  const [crews, setCrews] = useState([])
  const [err, setErr] = useState(null)
  useEffect(() => { getCrews().then(setCrews).catch(() => setCrews([])) }, [])

  const open = async () => {
    setErr(null)
    try {
      await createCase({ dma_id: dmaId, owner: actor, next_step: defaultNextStep })
      onChanged()
    } catch (e) { setErr(e.message) }
  }

  return (
    <div className="card">
      <div className="card-head">
        <h3>Cases</h3>
        <label className="actor">acting as <input value={actor} onChange={(e) => setActor(e.target.value)} maxLength={80} /></label>
      </div>
      {readOnly && <p className="warn">Case database unavailable: read-only (cached). Changes are disabled.</p>}
      {cases.map((c) => <Case key={c.case_id} c={c} crews={crews} actor={actor} readOnly={readOnly} suggested={crewSuggestion} onChanged={onChanged} />)}
      {!cases.some((c) => c.status !== 'closed') && (
        <button onClick={open} disabled={readOnly || !actor.trim()}>Open case for {dmaId} (owner: {actor || '?'})</button>
      )}
      {err && <p className="error">{err}</p>}
    </div>
  )
}
