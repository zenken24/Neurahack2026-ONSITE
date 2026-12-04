import React, { useEffect, useState } from 'react'
import { getDma, getDmaReports } from './api.js'
import { fmtTs } from './App.jsx'
import { ROLE_LABEL, verdict } from './plain.js'
import { ConfChip } from './Queue.jsx'
import CasePanel from './CasePanel.jsx'

const fmtVal = (v) =>
  v == null ? '–' : Array.isArray(v) ? v.join(', ') : typeof v === 'object'
    ? Object.entries(v).map(([k, x]) => `${k}: ${x}`).join(', ') : String(v)

function Sparkline({ metrics }) {
  const pts = metrics.filter((m) => m.night_flow_kl_h != null).map((m) => ({ ts: m.ts, v: +m.night_flow_kl_h }))
  if (pts.length < 2) return <p className="muted">Not enough night-flow history yet.</p>
  const W = 260, H = 60, P = 4
  const vs = pts.map((p) => p.v)
  const lo = Math.min(...vs) * 0.95, hi = Math.max(...vs) * 1.05
  const x = (i) => P + (i * (W - 2 * P)) / (pts.length - 1)
  const y = (v) => H - P - ((v - lo) * (H - 2 * P)) / (hi - lo || 1)
  const d = pts.map((p, i) => `${i ? 'L' : 'M'}${x(i)},${y(p.v)}`).join(' ')
  return (
    <figure className="spark">
      <svg width={W} height={H} role="img" aria-label="night flow trend">
        <line x1={P} x2={W - P} y1={y(pts[0].v)} y2={y(pts[0].v)} className="spark-base" />
        <path d={d} className="spark-line" />
        {pts.map((p, i) => <circle key={i} cx={x(i)} cy={y(p.v)} r="2.5" className="spark-dot"><title>{fmtTs(p.ts)}: {p.v} kL/h</title></circle>)}
      </svg>
      <figcaption>
        Night flow kL/h: {pts[0].v} → <b>{pts.at(-1).v}</b> ({fmtTs(pts[0].ts).slice(0, 10)} to {fmtTs(pts.at(-1).ts).slice(0, 10)}).
        Dashed = first reading.
      </figcaption>
    </figure>
  )
}

// Several patterns can cite the same role evidence (e.g. night_flow_uplift and apparent_loss_widening both carry
// the temporal evidence): list each reading once.
function uniqueEvidence(patterns) {
  const seen = new Set()
  return patterns.flatMap((p) => p.evidence).filter((e) => {
    const k = `${e.field}|${JSON.stringify(e.value)}|${e.source_ts}`
    return seen.has(k) ? false : seen.add(k)
  })
}

// Presentation-only hints; the fusion layer (A) owns the real conflict rules and confidence.
function disagreements(item) {
  const out = []
  const s = item.role_scores
  if (s.reports != null && s.temporal != null && s.reports >= 0.4 && s.temporal < 0.3)
    out.push('Citizen reports are elevated but DMA metrics are flat: verify before acting.')
  if (s.temporal != null && s.temporal >= 0.6 && (s.reports ?? 0) < 0.2)
    out.push('Metrics show an unusual pattern but there are few or no citizen reports.')
  if (item.factors?.pressure_sensor === false)
    out.push('This DMA has no pressure sensor, so hydraulic evidence is missing and confidence is capped.')
  else if (item.freshness.pressure_status !== 'live')
    out.push(`Pressure feed is ${item.freshness.pressure_status} (last live ${fmtTs(item.freshness.last_live_at)}); hydraulic evidence is not current.`)
  if (item.roles_missing.length) out.push(`Missing roles: ${item.roles_missing.join(', ')}. The rank uses the remaining roles only.`)
  return out
}

function PriorityCard({ item }) {
  const conflicts = disagreements(item)
  const v = verdict(item)
  const nFactors = Object.keys(item.factors).filter((k) => !['mass', 'exposure', 'crew_suggestion', 'queue_state'].includes(k)).length
  return (
    <div className="card priority">
      <div className={`summary tone-box-${v.tone}`}>
        <div className={`verdict big tone-${v.tone}`}>{v.title}</div>
        <p>{v.why}</p>
        <p className="next-big"><span className="muted">Suggested next step:</span> {item.next_step}</p>
      </div>
      <div className="card-head">
        <h3>PRIORITY CASE: {item.dma_id} | Rank #{item.rank}</h3>
        <div>
          <ConfChip value={item.confidence} />
          {item.review_required && <span className="chip chip-review">human review required</span>}
        </div>
      </div>
      <dl>
        <dt>What we noticed</dt><dd>{item.patterns.map((p) => p.type.replaceAll('_', ' ')).join(' + ') || '–'}</dd>
        <dt>Evidence from the data</dt>
        <dd>
          <ul className="evlist">
            {uniqueEvidence(item.patterns).map((e, i) => (
              <li key={i}>
                <code>{e.field}</code> = <b>{fmtVal(e.value)}</b>
                {e.baseline != null && <span className="muted"> (baseline {fmtVal(e.baseline)})</span>}
                {e.source_ts && <span className="muted"> @ {fmtTs(e.source_ts)}</span>}
              </li>
            ))}
          </ul>
        </dd>
        <dt>Technical numbers</dt>
        <dd><details><summary>show the {nFactors} numbers behind the ranking</summary><div className="kv">{Object.entries(item.factors).filter(([k]) => !['mass', 'exposure', 'crew_suggestion', 'queue_state'].includes(k)).map(([k, v]) => <span key={k}><code>{k}</code> {fmtVal(v)}</span>)}</div></details></dd>
        <dt>Why it matters</dt>
        <dd>
          {item.impact.nrw_band_kl_day.length === 2 && <>{item.factors?.belief >= 0.3 ? 'Suspected loss band' : 'Size if a loss were real'} {item.impact.nrw_band_kl_day[0]}–{item.impact.nrw_band_kl_day[1]} kL/day. </>}
          {item.impact.critical_sites_400m.length
            ? item.impact.critical_sites_400m.map((s) => `${s.site_type} "${s.name}" (${s.distance_m ?? '?'} m)`).join('; ') + ' within 400 m'
            : 'No critical sites within 400 m'}
        </dd>
        <dt>Next step (full)</dt>
        <dd className="next">
          {item.next_step}
          {item.factors.queue_state && <span className="chip chip-frozen" style={{ marginLeft: 8 }}>{item.factors.queue_state}</span>}
          {item.factors.crew_suggestion && <span className="muted"> · suggested crew {fmtVal(item.factors.crew_suggestion)} (human assigns)</span>}
        </dd>
        <dt>Cautions</dt>
        <dd>{item.caveats.length ? <ul>{item.caveats.map((c, i) => <li key={i}>{c}</li>)}</ul> : '–'}</dd>
        {item.rank_frozen_at && <><dt>Rank frozen</dt><dd>{fmtTs(item.rank_frozen_at)}</dd></>}
      </dl>
      {conflicts.length > 0 && (
        <div className="disagree">
          <b>Signals disagree / limits</b>
          <ul>{conflicts.map((c, i) => <li key={i}>{c}</li>)}</ul>
        </div>
      )}
      {item.explanation?.alternatives_considered?.length > 0 && (
        <div className="alts">
          <b>Alternatives considered</b>
          <ul>{item.explanation.alternatives_considered.map((a, i) => <li key={i}>{fmtVal(a)}</li>)}</ul>
        </div>
      )}
      <div className="human">
        <b>Humans decide:</b> {item.explanation?.human_must_decide
          ? fmtVal(item.explanation.human_must_decide)
          : 'whether to dispatch, which crew, and any excavation.'} This system suggests; it does not dispatch.
      </div>
      {item.alert_bn && <blockquote className="alert-bn" lang="bn">{item.alert_bn}</blockquote>}
      <div className="versions muted">model {item.model_version} · policy {item.policy_version}</div>
    </div>
  )
}

function RoleTable({ outputs }) {
  return (
    <table className="roles">
      <thead><tr><th>Analysis</th><th title="how suspicious this analysis finds the area">Suspicion</th><th title="how sure this analysis is">Sureness</th><th>Status</th><th>Notes</th><th>Version</th></tr></thead>
      <tbody>
        {outputs.map((o) => (
          <tr key={o.role} className={o.status !== 'ok' ? 'row-warn' : ''}>
            <td>{ROLE_LABEL[o.role] || o.role}</td><td>{o.score.toFixed(2)}</td><td>{o.confidence.toFixed(2)}</td>
            <td>{o.status}</td><td>{o.flags.join(', ') || '–'}</td><td className="muted">{o.version}</td>
          </tr>
        ))}
      </tbody>
    </table>
  )
}

function Reports({ data, item }) {
  if (!data) return null
  if (!data.reports.length) return <p className="muted">No citizen reports mapped to this DMA.</p>
  const groupSize = Object.fromEntries(data.dedup_groups.map((g) => [g.canonical_id, g.size]))
  return (
    <>
      <p className="muted">
        {item?.factors?.raw_reports_6h != null && (
          <><b>Scoring window (last 6 h): {item.factors.raw_reports_6h} messages → {item.factors.unique_reports_6h} unique.</b>{' '}</>
        )}
        Table: all {data.reports.length} reports mapped to this DMA → {data.dedup_groups.length} unique (dedup groups) · as of {fmtTs(data.as_of)}
      </p>
      <table className="reports">
        <thead><tr><th>Time</th><th>Channel</th><th>Lang (label → detected)</th><th>Issue</th><th>Located by</th><th>Dup group</th><th>Text (redacted)</th></tr></thead>
        <tbody>
          {data.reports.map((r) => (
            <tr key={r.report_id} className={r.is_duplicate ? 'dup' : ''}>
              <td>{fmtTs(r.ts).slice(11)}</td>
              <td>{r.channel}</td>
              <td className={r.lang_label_mismatch ? 'warn' : ''}>{r.language} → {r.detected_lang}</td>
              <td>{r.issue}</td>
              <td>{r.dma_method} ({Number(r.dma_conf).toFixed(2)})</td>
              <td>{r.is_duplicate ? `↳ ${r.canonical_id}` : groupSize[r.report_id] > 1 ? `×${groupSize[r.report_id]}` : ''}</td>
              <td className="txt">{r.text_redacted}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {data.review.length > 0 && (
        <div className="disagree">
          <b>Reports needing review</b>
          <ul>{data.review.map((r) => <li key={r.report_id}>{r.report_id}: {r.reasons.join(', ')}</li>)}</ul>
        </div>
      )}
    </>
  )
}

export default function Detail({ dmaId, item, offline, dbDown, tick, onChanged }) {
  const [dma, setDma] = useState(null)
  const [reports, setReports] = useState(null)
  const [err, setErr] = useState(null)

  const load = () => {
    if (offline) return
    getDma(dmaId).then(setDma).catch((e) => setErr(e.message))
    getDmaReports(dmaId).then(setReports).catch(() => setReports(null))
  }
  useEffect(load, [dmaId, offline, tick])

  return (
    <section className="detail">
      {dma && <h2>{dma.dma.name} <span className="muted">· pop. {dma.dma.population_est} · {dma.dma.pipe_km_est} km pipe</span></h2>}
      {item ? <PriorityCard item={item} /> : <p className="muted">This DMA is not in the current queue.</p>}
      {err && <p className="error">{err}</p>}
      {dma && (
        <>
          <div className="grid2">
            <div className="card"><h3>Night flow (water use at night: a rise can mean a leak)</h3><Sparkline metrics={dma.timeline.metrics} /></div>
            <div className="card"><h3>What each analysis says</h3><RoleTable outputs={dma.role_outputs} /></div>
          </div>
          <CasePanel dmaId={dmaId} cases={dma.cases} defaultNextStep={item?.next_step} readOnly={dbDown}
                     crewSuggestion={item?.factors?.crew_suggestion}
                     onChanged={() => { load(); onChanged() }} />
          <div className="card"><h3>Citizen reports (duplicates are grouped)</h3><Reports data={reports} item={item} /></div>
        </>
      )}
    </section>
  )
}
