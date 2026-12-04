import React, { useEffect, useRef, useState } from 'react'
import L from 'leaflet'
import 'leaflet/dist/leaflet.css'
import { getMap } from './api.js'

// Colour by rank (1 = hottest). Grey = not ranked. Dashed outline = review required.
const rankColor = (rank, n) => {
  if (!rank) return '#6b7785'
  const t = (rank - 1) / Math.max(n - 1, 1)
  return t < 0.25 ? '#e0605a' : t < 0.5 ? '#e08a4a' : t < 0.75 ? '#d9b441' : '#4fa3d1'
}
const SITE_COLOR = { hospital: '#ff6fb1', clinic: '#ff6fb1', school: '#b47be0', other: '#9aa5b1' }

export default function MapView({ refreshKey, selected, onSelect }) {
  const el = useRef(null)
  const map = useRef(null)
  const layer = useRef(null)
  const [err, setErr] = useState(null)

  useEffect(() => {
    map.current = L.map(el.current, { zoomControl: true }).setView([23.775, 90.37], 13)
    // Base tiles are optional context; the DMA layer works without them (offline demo).
    L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
      maxZoom: 18, attribution: '© OpenStreetMap contributors',
    }).addTo(map.current)
    layer.current = L.layerGroup().addTo(map.current)
    return () => map.current.remove()
  }, [])

  useEffect(() => {
    let live = true
    getMap().then((m) => {
      if (!live) return
      setErr(null)
      const g = layer.current
      g.clearLayers()
      const n = m.dmas.filter((d) => d.rank).length
      const byId = Object.fromEntries(m.dmas.map((d) => [d.dma_id, d]))
      const tip = (d) => `<b>${d.dma_id}</b> ${d.name}<br/>rank #${d.rank ?? '–'} · score ${d.score?.toFixed(2) ?? '–'}`
        + ` · conf ${d.confidence?.toFixed(2) ?? '–'}${d.review_required ? '<br/><i>needs review</i>' : ''}`
        + `<br/>pressure: ${d.pressure_status ?? '–'}`
      L.geoJSON(m.boundaries, {
        style: (f) => {
          const d = byId[f.properties.dma_id] || {}
          return { color: rankColor(d.rank, n), weight: f.properties.dma_id === selected ? 4 : 2,
                   fillOpacity: 0.25, dashArray: d.review_required ? '6 4' : null }
        },
        onEachFeature: (f, lyr) => {
          const d = byId[f.properties.dma_id]
          if (d) lyr.bindTooltip(tip(d)).on('click', () => onSelect(d.dma_id))
        },
      }).addTo(g)
      for (const d of m.dmas) {
        L.circleMarker([d.lat, d.lon], {
          radius: d.dma_id === selected ? 13 : 10, color: '#0f1419', weight: 2,
          fillColor: rankColor(d.rank, n), fillOpacity: 0.95, dashArray: d.review_required ? '3 3' : null,
        }).bindTooltip(tip(d)).on('click', () => onSelect(d.dma_id)).addTo(g)
        L.marker([d.lat, d.lon], {
          icon: L.divIcon({ className: 'rank-label', html: d.rank ? `${d.rank}` : '', iconSize: [20, 20] }),
          interactive: false,
        }).addTo(g)
      }
      for (const s of m.sites) {
        L.circleMarker([s.lat, s.lon], { radius: 5, color: SITE_COLOR[s.site_type] || '#9aa5b1', weight: 2, fillOpacity: 0.6 })
          .bindTooltip(`${s.site_type}: ${s.name}`).addTo(g)
      }
    }).catch((e) => live && setErr(e.message))
    return () => { live = false }
  }, [refreshKey, selected, onSelect])

  return (
    <section className="card mapcard">
      <div className="card-head">
        <h3>DMA map</h3>
        <span className="legend muted">
          <i style={{ background: '#e0605a' }} />top rank <i style={{ background: '#4fa3d1' }} />lower
          <i className="ring" />dashed = needs review <i style={{ background: '#ff6fb1' }} />clinic/hospital
          <i style={{ background: '#b47be0' }} />school · polygons for 2 of 8 DMAs, others by centroid
        </span>
      </div>
      {err && <p className="error">{err}</p>}
      <div ref={el} className="map" />
    </section>
  )
}
