// Thin client for the FastAPI backend (docs/CONTRACT.md). Falls back to ../mock.json for the queue
// when the API is not reachable, so the UI is always demoable (and says so with a banner).
import mock from '../mock.json'

const BASE = '/api'

async function req(path, opts = {}) {
  const r = await fetch(BASE + path, {
    headers: { 'Content-Type': 'application/json' },
    ...opts,
    body: opts.body ? JSON.stringify(opts.body) : undefined,
  })
  if (!r.ok) {
    let detail = r.statusText
    try { detail = (await r.json()).detail ?? detail } catch { /* not JSON */ }
    throw new Error(typeof detail === 'string' ? detail : JSON.stringify(detail))
  }
  return r.json()
}

export async function getQueue() {
  try {
    return { items: await req('/queue'), offline: false }
  } catch {
    return { items: mock, offline: true }
  }
}

export const getHealth = () => req('/health')
export const getDma = (id) => req(`/dma/${id}`)
export const getDmaReports = (id) => req(`/dma/${id}/reports`)
export const getCrews = () => req('/crews')
export const getMap = () => req('/map')
export const replayScenario = (x) => req(`/scenarios/${x}/replay`, { method: 'POST' })
export const resetScenarios = () => req('/scenarios/reset', { method: 'POST' })
export const getFail = () => req('/admin/fail')
export const setFail = (target, on) => req(`/admin/fail/${target}?on=${on}`, { method: 'POST' })
export const createCase = (body) => req('/cases', { method: 'POST', body })
export const transitionCase = (id, body) => req(`/cases/${id}/transition`, { method: 'POST', body })

// Mirrors server/api/cases.py TRANSITIONS (the server enforces it; this only drives the buttons).
export const TRANSITIONS = {
  open: ['assigned', 'escalated', 'resolved'],
  assigned: ['assigned', 'acknowledged', 'escalated'],
  acknowledged: ['assigned', 'in_progress', 'escalated'],
  in_progress: ['resolved', 'escalated'],
  escalated: ['assigned', 'in_progress', 'resolved'],
  resolved: ['closed', 'in_progress'],
  closed: [],
}
export const ACTION_LABEL = {
  assigned: 'Assign', acknowledged: 'Acknowledge', in_progress: 'Start work',
  escalated: 'Escalate', resolved: 'Resolve', closed: 'Close',
}
