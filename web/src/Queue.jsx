import React from 'react'
import { fmtTs } from './App.jsx'
import { ROLE_LABEL, ROLE_SHORT, confWord, verdict } from './plain.js'

const ROLES = ['temporal', 'hydraulic', 'reports', 'impact']

export function confClass(c) {
  return c >= 0.7 ? 'conf-high' : c >= 0.5 ? 'conf-mid' : 'conf-low'
}

export function ConfChip({ value }) {
  return <span className={`chip ${confClass(value)}`} title={`How sure the system is (${value.toFixed(2)} out of 1). Low means: verify before acting.`}>{confWord(value)} confidence · {value.toFixed(2)}</span>
}

function FactorChips({ item }) {
  return (
    <div className="factors">
      {ROLES.map((r) => {
        const v = item.role_scores[r]
        const missing = v == null || item.roles_missing.includes(r)
        return (
          <span key={r} className={`factor ${missing ? 'factor-missing' : ''}`} title={missing ? `${ROLE_LABEL[r]}: no result` : `${ROLE_LABEL[r]}: how suspicious this looks`}>
            <span className="factor-name">{ROLE_SHORT[r]}</span>
            {missing ? '–' : <span className="factor-bar"><i style={{ width: `${v * 100}%` }} /></span>}
          </span>
        )
      })}
    </div>
  )
}

export default function Queue({ items, selected, onSelect }) {
  return (
    <section className="queue">
      <h2>What to check first <span className="muted">({items.length} areas, #1 = most urgent)</span></h2>
      {items.map((it) => {
        const noSensor = it.factors?.pressure_sensor === false
        const notLive = it.freshness.pressure_status !== 'live' && !noSensor
        const v = verdict(it)
        return (
          <button key={it.dma_id} className={`qrow ${selected === it.dma_id ? 'sel' : ''}`} onClick={() => onSelect(it.dma_id)}>
            <div className="qtop">
              <span className="rank">#{it.rank}</span>
              <span className="dma">{it.dma_id}</span>
              <span className="score" title="priority score">
                <span className="scorebar"><i style={{ width: `${it.score * 100}%` }} /></span>
                {it.score.toFixed(2)}
              </span>
            </div>
            <div className={`verdict tone-${v.tone}`}>{v.title}</div>
            <div className="qmid">
              <ConfChip value={it.confidence} />
              {it.review_required && <span className="chip chip-review">a person must verify</span>}
              {notLive && (
                <span className="chip chip-stale" title={`pressure last live ${fmtTs(it.freshness.last_live_at)}`}>
                  ⏱ pressure {it.freshness.pressure_status}
                </span>
              )}
              {noSensor && <span className="chip chip-nosensor" title="This DMA has no pressure sensor; confidence is capped">no pressure sensor</span>}
              {it.rank_frozen_at && <span className="chip chip-frozen">rank frozen {fmtTs(it.rank_frozen_at).slice(11)}</span>}
            </div>
            <FactorChips item={it} />
            <div className="patterns">{it.patterns.map((p) => p.type.replaceAll('_', ' ')).join(' · ')}</div>
          </button>
        )
      })}
    </section>
  )
}
