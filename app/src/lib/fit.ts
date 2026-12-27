// What a kost really costs a month, and which ones fit. No browser code, so it is tested on its own.

export type Gender = 'putri' | 'putra' | 'campur'
export type State = 'available' | 'unknown' | 'full'
export type Mode = 'motor' | 'ojol' | 'mobil'
export type Point = { lat: number; lon: number }
export type Place = Point & { name: string }
/** A missing field means the ad does not say. */
export type Room = { name?: string; gender?: Gender; rent: number; bath?: boolean; electricity?: boolean; state: State; url?: string }
export type Building = Partial<Point> & {
  id: string; name: string; area?: string; city?: string; url: string; photo?: string; rail_m?: number; brt_m?: number; rooms: Room[]
}
export type Listings = {
  at: string; buildings: Building[]; places: Place[]; stations: (Place & { kind: string })[]; areas: (Place & { city: string })[]
}
export type Choice = {
  goal: Place | null; budget: number | null; who: Gender[]; bath: boolean; walk: boolean; full: boolean; mode: Mode; days: number
}
export type Trip = { minutes: number; cost: number }
export type Fit = { building: Building; room: Room; cost: number; electricity: number; trip: Trip | null; state: State; free: number }
export type Box = { south: number; west: number; north: number; east: number }

export const GENDERS: Record<Gender, string> = { putri: 'Putri', putra: 'Putra', campur: 'Campur' }
export const ELECTRICITY = 250_000 // planning figure when the ad bills it separately or does not say
export const WALK_M = 800
/** Cost of one leg by road kilometres, and how much slower than a motorbike. */
export const MODES: Record<Mode, { label: string; by: string; leg: (km: number) => number; slow: number }> = {
  motor: { label: 'Motor', by: 'naik motor', leg: (km) => 2500 + 250 * km, slow: 1 },
  ojol: { label: 'Ojek online', by: 'naik ojek', leg: (km) => Math.max(11_000, 2700 * km), slow: 1 },
  mobil: { label: 'Mobil', by: 'naik mobil', leg: (km) => 15_000 + 2200 * km, slow: 1.3 },
}
export const ANY: Choice = { goal: null, budget: null, who: [], bath: false, walk: false, full: false, mode: 'motor', days: 20 }

const RANK: Record<State, number> = { available: 0, unknown: 1, full: 2 }

export function km(a: Point, b: Point): number {
  const r = Math.PI / 180
  const x = Math.sin(((b.lat - a.lat) * r) / 2) ** 2
    + Math.cos(a.lat * r) * Math.cos(b.lat * r) * Math.sin(((b.lon - a.lon) * r) / 2) ** 2
  return 12_742 * Math.asin(Math.sqrt(x))
}

export const located = (b: Building): b is Building & Point => b.lat != null && b.lon != null
export const inside = (box: Box, p: Point) => p.lat >= box.south && p.lat <= box.north && p.lon >= box.west && p.lon <= box.east

export function trip(b: Building, c: Choice): Trip | null {
  if (!c.goal || !located(b)) return null
  const road = km(b, c.goal) * 1.3
  const mode = MODES[c.mode]
  return { minutes: Math.ceil((5 + road * 3) * mode.slow), cost: Math.round(mode.leg(road) / 500) * 500 * 2 * c.days }
}

/** The best room of a building under these choices, or null: one that is free before one that is cheap. */
export function fit(building: Building, c: Choice): Fit | null {
  if (c.walk && Math.min(building.rail_m ?? Infinity, building.brt_m ?? Infinity) > WALK_M) return null
  const way = trip(building, c)
  let best: Fit | null = null
  let free = 0
  for (const room of building.rooms) {
    if (!c.full && room.state === 'full') continue
    if (c.who.length && !(room.gender && c.who.includes(room.gender))) continue
    if (c.bath && !room.bath) continue
    const electricity = room.electricity === true ? 0 : ELECTRICITY
    const cost = room.rent + electricity + (way?.cost ?? 0)
    if (c.budget != null && cost > c.budget) continue
    if (room.state === 'available') free++
    if (!best || (RANK[room.state] - RANK[best.state] || cost - best.cost) < 0)
      best = { building, room, cost, electricity, trip: way, state: room.state, free: 0 }
  }
  return best && { ...best, free }
}

export function fits(buildings: Building[], c: Choice, near = false): Fit[] {
  const found = buildings.map((b) => fit(b, c)).filter((f) => f !== null)
  return found.sort((a, b) => RANK[a.state] - RANK[b.state]
    || (near ? (a.trip?.minutes ?? Infinity) - (b.trip?.minutes ?? Infinity) || 0 : 0) || a.cost - b.cost)
}

export type Loosen = { change: Partial<Choice>; label: string; count: number }

/** Nothing fits: which single choice to loosen, and how many kosts each brings back. */
export function loosen(buildings: Building[], c: Choice): Loosen[] {
  const tries: Loosen[] = []
  const add = (change: Partial<Choice>, label: string) => tries.push({ change, label, count: fits(buildings, { ...c, ...change }).length })
  if (c.budget != null) {
    const costs = fits(buildings, { ...c, budget: null }).map((f) => f.cost).sort((a, b) => a - b)
    const enough = costs[Math.min(4, costs.length - 1)]
    if (enough) {
      const budget = Math.ceil(enough / 1e5) * 1e5
      add({ budget }, `Naikkan budget ke ${rp(budget)}`)
    }
  }
  if (c.who.length) add({ who: [] }, 'Tampilkan semua jenis kost')
  if (c.walk) add({ walk: false }, 'Tidak harus dekat stasiun')
  if (c.bath) add({ bath: false }, 'Kamar mandi luar juga boleh')
  const useful = tries.filter((t) => t.count).sort((a, b) => b.count - a.count).slice(0, 3)
  const full = { change: { full: true }, label: 'Tampilkan yang penuh', count: fits(buildings, { ...c, full: true }).length }
  return !c.full && full.count && useful.length < 3 ? [...useful, full] : useful
}

const jt = (n: number) => (n / 1e6).toLocaleString('id-ID', { maximumFractionDigits: 2, minimumFractionDigits: n % 1e6 ? 1 : 0 }) + ' jt'
export const short = (n: number) => (n < 1e6 ? `${Math.round(n / 1000)} rb` : jt(Math.round(n / 1e4) * 1e4))
export const rp = (n: number) => `Rp${short(n)}`
/** Pin label: one decimal is enough on a map. */
export const tag = (n: number) => (n < 995_000 ? `${Math.round(n / 1e4) * 10} rb` : `${(Math.round(n / 1e5) / 10).toLocaleString('id-ID')} jt`)

export type Suggestion = Place & { kind: 'goal' | 'area'; note?: string }

export function suggest(data: Listings, typed: string): { title: string; items: Suggestion[] }[] {
  const q = typed.trim().toLowerCase()
  const hit = (name: string) => name.toLowerCase().includes(q)
  const goal = (p: Place, note?: string): Suggestion => ({ name: p.name, lat: p.lat, lon: p.lon, kind: 'goal', note })
  return [
    { title: 'Tujuan', items: data.places.filter((p) => hit(p.name)).slice(0, 6).map((p) => goal(p)) },
    { title: 'Stasiun', items: q ? data.stations.filter((s) => hit(s.name)).slice(0, 5).map((s) => goal(s, s.kind.toUpperCase())) : [] },
    { title: 'Area', items: data.areas.filter((a) => hit(a.name) || (q !== '' && hit(a.city))).slice(0, 5)
      .map((a) => ({ name: a.name, lat: a.lat, lon: a.lon, kind: 'area' as const, note: a.city })) },
  ].filter((group) => group.items.length)
}
