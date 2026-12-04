// Presentation-only helpers: turn the engine's fields into plain words. No scoring happens here;
// every sentence is derived from fields the API already returns (belief, confidence, review_required, freshness, patterns).
export const ROLE_LABEL = {
  temporal: 'Time pattern', hydraulic: 'Pressure & work orders', reports: 'Citizen reports', impact: 'Impact',
}
export const ROLE_SHORT = { temporal: 'time', hydraulic: 'press.', reports: 'reports', impact: 'impact' }

export function confWord(c) {
  return c >= 0.7 ? 'High' : c >= 0.5 ? 'Medium' : 'Low'
}

// -> { tone: 'bad'|'warn'|'info'|'ok', title, why }
export function verdict(item) {
  const f = item.factors || {}
  const belief = f.belief ?? 0
  const types = item.patterns.map((p) => p.type)
  const noSensor = f.pressure_sensor === false
  const notLive = item.freshness.pressure_status !== 'live' && !noSensor
  const rules = f.rules_fired || []
  if (item.rank_frozen_at || notLive) {
    return { tone: 'warn', title: 'Verify first: pressure data is not current',
      why: 'A pressure sensor is stale or offline, so the system will not claim to be sure. Check when the feed recovers, or inspect by hand.' }
  }
  if (types.includes('billing_artifact') && !types.includes('night_flow_uplift') && belief < 0.3) {
    return { tone: 'info', title: 'Probably a billing or meter issue, not a leak',
      why: 'Metered use jumped but the water entering the area did not. Send it to meter/billing review.' }
  }
  if (rules.includes('F1')) {
    return { tone: 'warn', title: 'Verify first: reports are not backed by the meters',
      why: 'Many citizen messages came in (many are duplicates), but the area meters look normal. Call back reporters before sending anyone.' }
  }
  if (belief < 0.15) {
    return { tone: 'ok', title: 'Low concern: keep monitoring',
      why: noSensor ? 'No unusual pattern in the meter data. This area has no pressure sensor, so confidence is capped.' : 'No unusual pattern in the data.' }
  }
  if (item.review_required) {
    return { tone: 'warn', title: 'Needs a human check before any action',
      why: 'The system is not sure enough on its own. A person decides the next step.' }
  }
  if (belief >= 0.5 && item.confidence >= 0.7) {
    return { tone: 'bad', title: 'Likely water loss: plan a field check',
      why: 'Several independent signals agree. The system suggests a check and a person approves it. Nothing is sent automatically.' }
  }
  return { tone: 'info', title: 'Possible loss: keep watching', why: 'Some signs, not strong enough to act on yet.' }
}
