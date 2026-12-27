// What the Detail page says about a kost. No browser code, so it is tested on its own.
import { ELECTRICITY, km, type Building, type Gender, type Room } from './fit.ts'
import type { DetailIcon } from './icons.ts'

export type Photo = { u: string; l?: string }
type Part = { score: number }
type Counted = Part & { have: number; of: number }
export type Value = { total: number; price?: Part & { gap: number; peers: number }; room?: Counted; shared?: Counted; rating?: Part }
/** A key is there only when the ad says so; its text may be empty. */
export type Facts = Record<string, string>
export type RoomDetail = {
  has: Facts; size?: string; photos?: Photo[]; thumb?: string; deposit?: number; min_months?: number; token?: boolean; source: string; value?: Value
}
export type Detail = {
  shared: Facts; rules: Facts; near: [kind: string, name: string | null, metres: number][]; photos: Photo[]; rating?: number; place?: string; rooms: RoomDetail[]
}
export type Level = 'good' | 'mid' | 'low'
export type Reason = { title: string; score: number; text: string; map?: boolean }
type Row = [icon: DetailIcon, label: string]

export const ROOM: Record<string, Row> = {
  ac: ['snowflake', 'AC'], bath: ['bath', 'Kamar mandi dalam'], hot: ['shower-head', 'Air panas'], bed: ['bed-double', 'Kasur'], window: ['app-window', 'Jendela'],
  wardrobe: ['door-closed', 'Lemari'], desk: ['lamp-desk', 'Meja'], tv: ['tv', 'TV'], fridge: ['refrigerator', 'Kulkas'], balcony: ['sun', 'Balkon'],
}
export const SHARED: Record<string, Row> = {
  wifi: ['wifi', 'Wifi'], kitchen: ['cooking-pot', 'Dapur'], laundry: ['washing-machine', 'Laundry'], cleaning: ['sparkles', 'Dibersihkan'], moto: ['bike', 'Parkir motor'],
  car: ['car', 'Parkir mobil'], cctv: ['cctv', 'CCTV'], guard: ['shield-check', 'Satpam'], fridge: ['refrigerator', 'Kulkas bersama'], living: ['sofa', 'Ruang bersama'],
  drying: ['shirt', 'Tempat jemur'], lift: ['arrow-up-down', 'Lift'], pool: ['waves', 'Kolam renang'],
}
export const RULES: Record<string, [...Row, limit: boolean]> = {
  open: ['key-round', 'Akses 24 jam', false], curfew: ['moon', 'Ada jam malam', true], guest: ['users', 'Tamu', false], stay: ['bed-single', 'Tamu menginap', false],
  couple: ['user-round-check', 'Pasutri boleh', false], nocouple: ['users', 'Tidak untuk pasutri', true], child: ['baby', 'Anak boleh', false],
  nochild: ['baby', 'Tidak untuk anak', true], pet: ['paw-print', 'Hewan boleh', false], nopet: ['paw-print', 'Tanpa hewan peliharaan', true],
  nosmoke: ['cigarette-off', 'Tidak boleh merokok', true],
}
export const NEAR: Record<string, Row> = {
  rail: ['train-front', 'Stasiun'], brt: ['bus', 'Halte'], minimarket: ['store', 'Minimarket'], laundry: ['washing-machine', 'Laundry'],
  clinic: ['cross', 'Klinik atau rumah sakit'], mall: ['shopping-bag', 'Mall'],
}
export const SOURCES: Record<string, string> = { rukita: 'Rukita', infokost: 'Infokost', cove: 'Cove', pinhome: 'Pinhome', sewakost: 'SewaKost', mamikos: 'Mamikos' }
export const VERDICT: Record<Level, string> = { good: 'Layak disurvei', mid: 'Cukup layak', low: 'Pikir dua kali' }

export const level = (total: number): Level => (total >= 75 ? 'good' : total >= 55 ? 'mid' : 'low')
/** A part is judged against a fair price, which scores 60. */
export const partLevel = (score: number): Level => (score >= 60 ? 'good' : score >= 30 ? 'mid' : 'low')
export const cost = (r: Room) => r.rent + (r.electricity === true ? 0 : ELECTRICITY)

const LOW_RATING = 3

/** Why the value is what it is, the part that moved it most first. */
export function reasons(value: Value, rating?: number): Reason[] {
  const { price, room, shared } = value
  const out: (Reason & { weight: number })[] = []
  if (price) {
    const size = Math.abs(price.gap)
    const text = size < 3 ? `Setara dengan ${price.peers} kost sejenis di sekitarnya` : `${size}% lebih ${price.gap < 0 ? 'murah' : 'mahal'} dari ${price.peers} kost sejenis di sekitarnya`
    out.push({ title: 'Harga', score: price.score, text, weight: 40 })
  }
  if (room) out.push({ title: 'Fasilitas kamar', score: room.score, text: `${room.have} dari ${room.of} fasilitas utama`, weight: 20 })
  if (shared) out.push({ title: 'Fasilitas umum', score: shared.score, text: `${shared.have} dari ${shared.of} fasilitas utama`, weight: 20 })
  if (value.rating && rating !== undefined)
    out.push({ title: 'Rating Google', score: value.rating.score, text: `${rating.toLocaleString('id-ID', { minimumFractionDigits: 1 })} di Google Maps`, map: true, weight: rating < LOW_RATING ? 100 : 20 })
  const pull = (r: { score: number; weight: number }) => Math.abs(r.score - 60) * r.weight
  return out.sort((a, b) => pull(b) - pull(a)).map(({ weight: _, ...reason }) => reason)
}

const capital = (s: string) => s.charAt(0).toUpperCase() + s.slice(1)
const listed = (items: string[]) => (items.length > 2 ? `${items.slice(0, -1).join(', ')}, dan ${items.at(-1)}` : items.join(' dan '))

/** What the ad leaves open, as a message ready to send. */
export function message(b: Building, room: Room, detail: Detail | null, more: RoomDetail | undefined): string {
  const free = room.state === 'available'
  const asks: string[] = []
  if (!free) asks.push(`${room.name ? `Kamar ${room.name}` : 'Kamarnya'} masih tersedia?`)
  if (detail && more) {
    const money: string[] = []
    if (room.electricity === undefined && !more.token) money.push('listriknya sudah termasuk')
    if (more.deposit === undefined) money.push('depositnya berapa')
    if (!more.min_months) money.push('minimal sewa berapa bulan')
    if (money.length) asks.push(`${capital(listed(money))}?`)
    if ((more.value?.price?.gap ?? 0) <= -25) asks.push('Harganya sudah termasuk apa saja?')
    if (!('open' in detail.rules || 'curfew' in detail.rules)) asks.push('Ada jam malam?')
  }
  return [`Halo, saya tertarik dengan ${free && room.name ? `kamar ${room.name} di ` : ''}${b.name}.`, ...asks,
    'Boleh minta video singkat kamar mandi dengan keran menyala, jendela, lorong, dan jalan di depannya? Terima kasih.'].join(' ')
}

const suits = (a?: Gender, b?: Gender) => !b || a === b || a === 'campur' || b === 'campur'

/** For a full kost: the nearest ones with a room that may be free at about the same cost. */
export function similar(b: Building, room: Room, all: Building[]): { building: Building; cost: number; km: number }[] {
  const target = cost(room)
  return all.filter((o) => o.id !== b.id).flatMap((o) => {
    const costs = o.rooms.filter((r) => r.state !== 'full' && suits(room.gender, r.gender) && Math.abs(cost(r) - target) <= 0.3 * target).map(cost)
    const away = km(b, o)
    return costs.length && away <= 4 ? [{ building: o, cost: Math.min(...costs), km: away }] : []
  }).sort((x, y) => x.km - y.km).slice(0, 3)
}

/** The chosen room first, then the building, and no picture twice. */
export function gallery(detail: Detail | null, more: RoomDetail | undefined, fallback?: string): Photo[] {
  const seen = new Set<string>()
  const all = [...(more?.photos ?? []), ...(detail?.photos ?? [])].filter((p) => !seen.has(p.u) && seen.add(p.u))
  return all.length || !fallback ? all : [{ u: fallback }]
}

export const metres = (m: number) => (m < 1000 ? `${Math.round(m / 10) * 10} m` : `${(m / 1000).toLocaleString('id-ID', { minimumFractionDigits: 1, maximumFractionDigits: 1 })} km`)
