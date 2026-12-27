import L from 'leaflet'
import 'leaflet/dist/leaflet.css'
import { located, rp, tag, type Box, type Fit, type Place, type Point } from './fit.ts'

const ESRI = 'https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Light_Gray_'
const HOME: Point = { lat: -6.262, lon: 106.808 }
const empty = (html = '') => L.divIcon({ className: '', iconSize: [0, 0], html })

type Pin = { marker: L.Marker; button: HTMLElement; look: string }
export type Look = { selected: string | null; hovered: string | null; saved: ReadonlySet<string> }
/** Pixels at the top and bottom that the search bar and the sheet cover. */
export type Cover = { top: number; bottom: number }

export class KostMap {
  private map: L.Map
  private pins = new Map<string, Pin>()
  private goal: L.Marker | null = null

  constructor(host: HTMLElement, private cover: () => Cover, on: { move: (box: Box) => void; pick: (id: string) => void; press: (p: Point) => void }) {
    this.map = L.map(host, { zoomControl: false, zoomSnap: 0.5 })
    L.control.zoom({ position: 'topright' }).addTo(this.map)
    this.map.attributionControl.setPrefix(false)
    for (const layer of ['Base', 'Reference'])
      L.tileLayer(`${ESRI}${layer}/MapServer/tile/{z}/{y}/{x}`, { maxZoom: 19, maxNativeZoom: 16, attribution: layer === 'Base' ? 'Esri, OpenStreetMap' : '' }).addTo(this.map)
    this.pick = on.pick
    this.moveTo(HOME, 13)
    this.map.on('moveend resize', () => on.move(this.box()))
    this.map.on('click', (e) => on.press({ lat: e.latlng.lat, lon: e.latlng.lng }))
    on.move(this.box())
  }

  private pick: (id: string) => void

  box(): Box {
    const { x, y } = this.map.getSize()
    const { top, bottom } = this.cover()
    const nw = this.map.containerPointToLatLng([0, top]), se = this.map.containerPointToLatLng([x, y - bottom])
    return { north: nw.lat, west: nw.lng, south: se.lat, east: se.lng }
  }

  /** Centre a point in the part of the map that is not covered. */
  moveTo(at: Point, zoom: number) {
    const { top, bottom } = this.cover()
    const level = this.map.getSize().x < 760 ? zoom - 1 : zoom
    const middle = this.map.project([at.lat, at.lon], level).add([0, (bottom - top) / 2])
    this.map.setView(this.map.unproject(middle, level), level, { animate: false })
  }

  showAll(points: Point[]) {
    const { top, bottom } = this.cover()
    this.map.fitBounds(points.map((p) => [p.lat, p.lon]), { paddingTopLeft: [40, top + 30], paddingBottomRight: [40, bottom + 30], animate: false })
  }

  resize() {
    this.map.invalidateSize({ pan: false })
  }

  setGoal(goal: Place | null) {
    this.goal?.remove()
    this.goal = null
    if (!goal) return
    const flag = document.createElement('div')
    flag.className = 'goal'
    const name = document.createElement('b')
    name.textContent = goal.name
    flag.append(name, document.createElement('i'))
    this.goal = L.marker([goal.lat, goal.lon], { interactive: false, zIndexOffset: 3000, icon: empty(flag.outerHTML) }).addTo(this.map)
  }

  /** Prices where they fit, dots where they would overlap. Only pins that changed are touched. */
  draw(list: Fit[], { selected, hovered, saved }: Look) {
    const area = this.map.getBounds().pad(0.15)
    const lit = (f: Fit) => f.building.id === selected || f.building.id === hovered
    const shown = list.filter((f) => located(f.building) && area.contains([f.building.lat, f.building.lon]))
    if (selected || hovered) shown.sort((a, b) => Number(lit(b)) - Number(lit(a)))
    const taken: L.Point[] = []
    const seen = new Set<string>()
    for (const f of shown) {
      const b = f.building
      if (!located(b)) continue
      const at = this.map.project([b.lat, b.lon])
      const tight = taken.some((q) => Math.abs(q.x - at.x) < 66 && Math.abs(q.y - at.y) < 33)
      if (!tight) taken.push(at)
      seen.add(b.id)
      const kind = `pin ${tight ? 'dot' : 'price'}${saved.has(b.id) ? ' saved' : ''}${lit(f) ? ' on' : ''}`
      const text = tight ? '' : tag(f.cost)
      const look = kind + text
      const old = this.pins.get(b.id)
      if (old?.look === look) continue
      const pin = old ?? this.add(b.id, b)
      pin.look = look
      pin.button.className = kind
      pin.button.textContent = text
      pin.button.setAttribute('aria-label', `${b.name}, ${rp(f.cost)}`)
      pin.marker.setZIndexOffset(lit(f) ? 2000 : tight ? 0 : 1000)
    }
    for (const [id, pin] of this.pins)
      if (!seen.has(id)) {
        pin.marker.remove()
        this.pins.delete(id)
      }
  }

  private add(id: string, at: Point): Pin {
    const marker = L.marker([at.lat, at.lon], { keyboard: false, icon: empty('<button type="button"></button>') }).addTo(this.map)
    marker.on('click', () => this.pick(id))
    const pin = { marker, button: marker.getElement()!.firstElementChild as HTMLElement, look: '' }
    this.pins.set(id, pin)
    return pin
  }
}
