// What the Simpanan page says about the kosts someone kept. No browser code, so it is tested on its own.
import { NEAR, ROOM, SHARED, UNSURE, level, metres, type Detail, type RoomDetail } from './detail.ts'
import { GENDERS, away, distance, fit, rp, type Building, type Choice, type Place, type Room, type State } from './fit.ts'

/** Enough to still show a kost after its ad is gone, and to see what changed. */
export type Kept = { name: string; room?: string; rent: number; state: State; photo?: string; contacted?: true; note?: string }
/** Rent and distance are rounded as shown, so a tie on screen is a tie. */
export type Item = {
  b: Building; room: Room; kept: Kept; rent: number; away: number | null; value: number | null; detail: Detail | null; more: RoomDetail | undefined
}
export type Lists = { title: string; items: Item[] }[]
export type Cell = string | true | null
export type Row = { label: string; cells: Cell[]; best: ReadonlySet<number>; bad: ReadonlySet<number> }
export type Measure = 'value' | 'rent' | 'away'

export const STATES: Record<State, string> = { available: 'Tersedia', unknown: 'Tanya dulu', full: 'Penuh' }
const RANK: Record<State, number> = { available: 0, unknown: 1, full: 2 }
const WORTH = { good: 0, mid: 1, low: 2 }
const SMALLEST_CHANGE = 10_000

export const keep = (b: Building, room: Room): Kept => ({ name: b.name, room: room.name, rent: room.rent, state: room.state, photo: b.photo })

/** The room that was kept: the same name, and of those the closest rent. */
export function roomOf(b: Building, kept: Pick<Kept, 'room' | 'rent'>): Room {
  const same = b.rooms.filter((r) => kept.room !== undefined && r.name === kept.room)
  return [...(same.length ? same : b.rooms)].sort((x, y) => Math.abs(x.rent - kept.rent) - Math.abs(y.rent - kept.rent))[0]!
}

export function item(b: Building, room: Room, kept: Kept, goal: Place | null, detail: Detail | null): Item {
  const far = away(b, { goal } as Choice)
  return {
    b, room, kept, detail, more: detail?.rooms[b.rooms.indexOf(room)], value: room.value ?? null,
    rent: Math.round(room.rent / 1e4) * 1e4, away: far === null ? null : Math.round(far * 10) / 10,
  }
}

const worth = (x: Item) => (x.value === null ? 1 : WORTH[level(x.value)])
export const isLow = (x: Item) => worth(x) === 2

/** Who to contact first: worth a visit, then surely free, then the highest value. Full ones come last. */
export const inOrder = (items: Item[]): Item[] => [...items].sort((x, y) => Number(x.room.state === 'full') - Number(y.room.state === 'full')
  || worth(x) - worth(y) || RANK[x.room.state] - RANK[y.room.state] || (y.value ?? -1) - (x.value ?? -1) || x.rent - y.rent)

export function groups(items: Item[]): Lists {
  const open = items.filter((x) => x.room.state !== 'full')
  const waiting = open.filter((x) => !x.kept.contacted)
  return [
    { title: 'Hubungi dulu', items: waiting.filter((x) => !isLow(x)) },
    { title: 'Cadangan', items: waiting.filter(isLow) },
    { title: 'Sudah dihubungi', items: open.filter((x) => x.kept.contacted) },
    { title: 'Penuh', items: items.filter((x) => x.room.state === 'full') },
  ].filter((g) => g.items.length)
}

/** What is different from the day it was kept. */
export function changes({ kept, room }: Item): { text: string; good: boolean }[] {
  const out: { text: string; good: boolean }[] = []
  const diff = room.rent - kept.rent
  if (Math.abs(diff) >= SMALLEST_CHANGE) out.push({ text: `${diff < 0 ? 'Turun' : 'Naik'} ${rp(Math.abs(diff))}`, good: diff < 0 })
  if (room.state === 'full' && kept.state !== 'full') out.push({ text: 'Sekarang penuh', good: false })
  if (room.state === 'available' && kept.state !== 'available') out.push({ text: 'Sekarang tersedia', good: true })
  return out
}

const open = (items: Item[]) => items.filter((x) => x.room.state !== 'full')
/** The kosts that lead on a measure, among those one can still get. */
function leaders(items: Item[], key: Measure): Item[] {
  const some = open(items).filter((x) => x[key] !== null)
  const sign = key === 'value' ? -1 : 1
  const top = Math.min(...some.map((x) => sign * x[key]!))
  return some.filter((x) => sign * x[key]! === top)
}

export function tags(items: Item[]): Map<Item, string[]> {
  const out = new Map(items.map((x) => [x, [] as string[]]))
  if (open(items).length < 2) return out
  for (const [key, word] of [['value', 'Nilai tertinggi'], ['rent', 'Termurah'], ['away', 'Paling dekat']] as const) {
    const lead = leaders(items, key)
    if (lead.length === 1) out.get(lead[0]!)!.push(word)
  }
  return out
}

const has = (x: Item, key: string) => (key === 'bath' && x.room.bath !== undefined ? x.room.bath : key in (x.more?.has ?? {}))

/** No worse on rent, distance, value, AC, own bathroom and included electricity, and better on one of the first three. */
export function beats(a: Item, b: Item): boolean {
  if (a === b || a.room.state === 'full' || a.value === null || b.value === null) return false
  const [near, far] = [a.away ?? 0, b.away ?? 0]
  return a.rent <= b.rent && near <= far && a.value >= b.value && (a.rent < b.rent || near < far || a.value > b.value)
    && ['ac', 'bath'].every((key) => has(a, key) || !has(b, key)) && !(b.room.electricity && !a.room.electricity)
}

/** Main facilities the others have and this ad does not mention. */
export function missing(a: Item, others: Item[]): string[] {
  const lack = (keys: string[], names: typeof ROOM, found: (x: Item) => object) =>
    keys.filter((k) => !(k in found(a)) && others.some((b) => k in found(b))).map((k) => names[k]![1])
  return [...lack(['hot', 'bed', 'wardrobe', 'desk'], ROOM, (x) => x.more?.has ?? {}),
    ...lack(['wifi', 'kitchen', 'laundry', 'cleaning', 'moto', 'cctv'], SHARED, (x) => x.detail?.shared ?? {})]
    .map((label) => (label === 'CCTV' ? label : label.toLowerCase()))
}

export type Study = { open: Item[]; beaten: ReadonlyMap<Item, Item>; strong: Item[]; title: string; lead: string }

/** Which saved kosts are really left to choose from, or null when there is nothing to choose. */
export function study(items: Item[]): Study | null {
  const some = open(items).filter((x) => x.value !== null)
  if (some.length < 2) return null
  const beaten = new Map<Item, Item>()
  for (const b of some) {
    const winner = some.filter((a) => beats(a, b)).sort((p, q) => q.value! - p.value!)[0]
    if (winner) beaten.set(b, winner)
  }
  const strong = some.filter((x) => !beaten.has(x) && !isLow(x)) // cheap alone does not make a poor kost a strong choice
  const title = !strong.length ? 'Nilainya rendah semua' : strong.length === 1 ? `${brief(strong[0]!.b.name)} paling kuat`
    : strong.length < some.length ? `Pilihan terkuat tinggal ${strong.length} dari ${some.length}` : 'Semuanya punya kelebihan sendiri'
  return { open: some, beaten, strong, title, lead: strong.length > 1 ? tradeOff(strong) : '' }
}

/** One sentence on what choosing between the strongest ones comes down to. */
function tradeOff(strong: Item[]): string {
  const first = (...keys: ((x: Item) => number)[]) => [...strong].sort((x, y) => keys.map((k) => k(x) - k(y)).find((d) => d !== 0) ?? 0)[0]!
  const rent = (x: Item) => x.rent, far = (x: Item) => x.away ?? 0, low = (x: Item) => -x.value!
  const cheap = first(rent, far, low), near = first(far, rent, low), best = first(low, rent, far)
  const name = (x: Item) => brief(x.b.name)
  const other = near.away !== null && near.away < cheap.away! ? near : best
  if (other === cheap || other.rent <= cheap.rent) return ''
  const plus = other === near && near.away !== null && near.away < cheap.away!
    ? `${name(near)} lebih dekat ${metres(Math.round((cheap.away! - near.away) * 1000))}` : `${name(best)} nilainya lebih tinggi, ${best.value}`
  const catchy = other.room.electricity && !cheap.room.electricity ? `, tapi ${name(other)} sudah termasuk listrik` : ''
  return `${plus}. ${name(cheap)} lebih murah ${rp(other.rent - cheap.rent)} per bulan${catchy}.`
}

const GOOD_ENOUGH = 75
/** A suggestion has to better one of the strongest, or of the unbeaten ones when none is strong. */
const isTarget = (x: Item, strong: Item[], beaten: Study['beaten']) => (strong.length ? strong.includes(x) : !beaten.has(x))

/** Kosts not kept yet that may do better than a strong one. Their facilities still have to be checked with ``suggestion``. */
export function candidates({ open: some, strong, beaten }: Study, saved: { has(id: string): boolean }, all: Building[], choice: Choice): Item[] {
  const kinds = new Set(some.map((x) => x.room.gender))
  return all.filter((b) => !saved.has(b.id)).flatMap((b) => {
    const room = fit(b, { ...choice, full: false })?.room
    if (room?.state !== 'available' || (room.value ?? 0) < GOOD_ENOUGH || !(room.gender === undefined || room.gender === 'campur' || kinds.has(room.gender))) return []
    const x = item(b, room, keep(b, room), choice.goal, null)
    const worse = some.filter((s) => x.rent <= s.rent && (x.away ?? 0) <= (s.away ?? 0) && x.value! >= s.value!)
    return worse.some((s) => isTarget(s, strong, beaten)) ? [{ x, worse: worse.length }] : []
  }).sort((p, q) => q.worse - p.worse || q.x.value! - p.x.value!).slice(0, 4).map((c) => c.x)
}

/** The first candidate that holds up once its facilities are known, with the one main facility its ad leaves out. */
export function suggestion({ open: some, strong, beaten }: Study, found: Item[]): { item: Item; without?: string } | null {
  for (const x of found) {
    if (!x.more) continue
    const worse = some.filter((s) => beats(x, s))
    const gone = missing(x, worse)
    if (worse.some((s) => isTarget(s, strong, beaten)) && gone.length < 2) return { item: x, without: gone[0] }
  }
  return null
}

/** Two or three words of a name, for bars and sentences. */
export function brief(name: string): string {
  let out = ''
  for (const word of name.split(/\s+/)) {
    if (out && `${out} ${word}`.length > 16) break
    out += (out && ' ') + word
  }
  return out
}

const capital = (s: string) => s.charAt(0).toUpperCase() + s.slice(1)

/** Rows where the kosts differ, and in one list what is the same everywhere. A null cell: the ad does not say. */
export function compare(items: Item[], goal: Place | null): { rows: Row[]; same: string } {
  const rows: Row[] = [], same: string[] = []
  const add = (label: string, get: (x: Item) => Cell | undefined, more: { best?: Measure; bad?: (x: Item) => boolean; always?: boolean; plain?: (v: string) => string } = {}) => {
    const cells = items.map((x) => get(x) || null)
    const first = cells[0]!
    if (cells.every((c) => c === null)) return
    if (!more.always && cells.every((c) => c === first))
      return void same.push(first === true ? label : more.plain ? more.plain(first) : `${label}: ${first.toLowerCase()}`)
    const lead = more.best ? leaders(items, more.best) : []
    rows.push({ label, cells, best: new Set(lead.map((x) => items.indexOf(x))), bad: new Set(items.flatMap((x, i) => (more.bad?.(x) ? [i] : []))) })
  }
  const fact = (found: Record<string, string> | undefined, key: string, tidy = (s: string) => s): Cell => (found && key in found ? capital(tidy(found[key]!)) || true : null)
  const rule = (yes: string, no: string) => (x: Item) => (x.detail && no in x.detail.rules ? 'Tidak' : x.detail && yes in x.detail.rules ? x.detail.rules[yes] || 'Boleh' : null)

  add('Per bulan', (x) => rp(x.rent), { best: 'rent', always: true })
  add('Termasuk listrik', (x) => x.room.electricity || null)
  add('Nilai kost', (x) => x.value?.toString() ?? UNSURE, { best: 'value', bad: isLow, always: true })
  add('Ketersediaan', (x) => STATES[x.room.state], { bad: (x) => x.room.state === 'full' })
  if (goal) add(goal.name === 'Tujuanmu' ? 'Ke tujuanmu' : `Ke ${goal.name}`, (x) => distance(x.away!), { best: 'away', always: true })
  add('Catatan', (x) => x.kept.note, { always: true })
  add('Rating Google', (x) => x.detail?.rating?.toLocaleString('id-ID', { minimumFractionDigits: 1 }), { bad: (x) => (x.detail?.rating ?? 5) < 3 })
  add('Tipe', (x) => x.room.gender && GENDERS[x.room.gender], { plain: (v) => `kost ${v.toLowerCase()}` })
  add('Ukuran', (x) => x.more?.size)
  add('Kasur', (x) => fact(x.more?.has, 'bed', (s) => s.replace('Kasur ', '')))
  for (const [key, [, label]] of Object.entries(ROOM))
    if (key !== 'bed') add(label, (x) => (key === 'bath' && x.room.bath === false ? 'Di luar' : fact(x.more?.has, key, (s) => s.replace('Jendela ', ''))))
  for (const [key, [, label]] of Object.entries(SHARED)) add(label, (x) => fact(x.detail?.shared, key))
  add('Jam malam', (x) => (x.detail && 'open' in x.detail.rules ? 'Akses 24 jam' : x.detail && 'curfew' in x.detail.rules ? x.detail.rules.curfew || 'Ada' : null), { plain: (v) => (v === 'Ada' ? 'ada jam malam' : v.toLowerCase()) })
  add('Tamu', (x) => x.detail?.rules.guest)
  add('Tamu menginap', (x) => x.detail?.rules.stay)
  add('Pasutri', rule('couple', 'nocouple'))
  add('Anak', rule('child', 'nochild'))
  add('Hewan', rule('pet', 'nopet'))
  add('Merokok', (x) => (x.detail && 'nosmoke' in x.detail.rules ? 'Tidak boleh' : null), { plain: () => 'tidak boleh merokok' })
  add('Deposit', (x) => (x.more?.deposit === undefined ? null : x.more.deposit ? rp(x.more.deposit) : 'Tidak ada'))
  add('Minimal sewa', (x) => (x.more?.min_months ? `${x.more.min_months} bulan` : null))
  for (const kind of ['rail', 'minimarket']) add(NEAR[kind]![1], (x) => {
    const found = x.detail?.near.find(([k]) => k === kind)
    return found && metres(found[2])
  })
  return { rows, same: capital(same.join(', ')) }
}

/** A shared list travels in the address as ``id.rent``: the rent finds the room again. */
export const pack = (items: Item[]) => items.map((x) => `${x.b.id}.${x.room.rent}`).join(',')
export const unpack = (text: string) => text.split(',').flatMap((part) => {
  const [id, rent] = part.split('.')
  return id && Number(rent) > 0 ? [{ id, rent: Number(rent) }] : []
})
