import type { Detail } from './detail.ts'
import { ANY, fit, fits, inside, type Box, type Building, type Choice, type Fit, type Listings, type Place, type Room } from './fit.ts'
import { keep, type Kept } from './saved.ts'

const KEY = 'kost-compass'
type Memory = { choice: Choice; kosts: Record<string, Kept>; started: boolean }

function memory(): Partial<Memory> {
  try {
    return JSON.parse(localStorage.getItem(KEY) ?? '{}')
  } catch {
    return {}
  }
}

class Store {
  listings = $state.raw<Listings | null>(null)
  failed = $state(false)
  choice = $state.raw<Choice>(ANY)
  /** Kosts someone kept, one room each. */
  saved = $state.raw<ReadonlyMap<string, Kept>>(new Map())
  /** The person has been through the questions, or skipped them. */
  started = $state(false)
  onlySaved = $state(false)
  nearest = $state(false)
  selected = $state<string | null>(null)
  hovered = $state<string | null>(null)
  /** The part of the map that is not covered, or null before there is a map. */
  view = $state.raw<Box | null>(null)
  /** Where the map should go next. */
  target = $state.raw<{ point: Place; zoom: number } | null>(null)
  area = $state<string | null>(null)
  /** The kost whose own page is open. */
  page = $state<string | null>(null)
  /** The Simpanan page: closed, one's own list (''), or a list someone sent. */
  list = $state<string | null>(null)
  details = $state.raw<ReadonlyMap<string, Detail>>(new Map())
  private failures = $state.raw<ReadonlySet<string>>(new Set())
  detailFailed = $derived(this.page !== null && this.failures.has(this.page))
  private asked = new Set<string>()

  shown = $derived(this.page === null ? null : (this.listings?.buildings.find((b) => b.id === this.page) ?? null))

  buildings = $derived.by(() => {
    const all = this.listings?.buildings ?? []
    return this.onlySaved ? all.filter((b) => this.saved.has(b.id)) : all
  })
  /** Only the destination: what someone saved, or was sent, stays visible whatever the filters say. */
  private unfiltered = $derived<Choice>({ ...ANY, full: true, goal: this.choice.goal })
  matches: Fit[] = $derived(fits(this.buildings, this.onlySaved ? this.unfiltered : this.choice, this.nearest && this.choice.goal !== null))
  here = $derived.by(() => {
    const box = this.view
    return box ? this.matches.filter((f) => inside(box, f.building)) : this.matches
  })
  open = $derived.by(() => {
    if (this.selected === null) return null
    const building = this.listings?.buildings.find((b) => b.id === this.selected)
    return building ? (fit(building, this.choice) ?? fit(building, this.unfiltered)) : null
  })

  constructor() {
    const old = memory()
    this.choice = { ...ANY, ...old.choice }
    this.saved = new Map(Object.entries(old.kosts ?? {}))
    this.started = old.started === true || /[?&](kost|simpanan)/.test(location.search)
  }

  remember() {
    try {
      localStorage.setItem(KEY, JSON.stringify({ choice: this.choice, kosts: Object.fromEntries(this.saved), started: this.started } satisfies Memory))
    } catch {
      // Private browsing: the choices last for this visit.
    }
  }

  async load() {
    this.failed = false
    try {
      const inline = (globalThis as { __LISTINGS__?: Listings }).__LISTINGS__
      const answer = inline ?? (await fetch('/listings.json').then((r) => (r.ok ? r.json() : Promise.reject(r.status))))
      this.listings = answer
    } catch {
      this.failed = true
    }
  }

  /** Photos, facilities and rules of one kost. Asked for as soon as someone seems about to open it. */
  async loadDetail(id: string) {
    if (this.asked.has(id)) return
    this.asked.add(id)
    if (this.failures.has(id)) this.failures = new Set([...this.failures].filter((x) => x !== id))
    try {
      const inline = (globalThis as { __KOSTS__?: Record<string, Detail> }).__KOSTS__?.[id]
      const answer: Detail = inline ?? (await fetch(`/kost/${id}.json`).then((r) => (r.ok ? r.json() : Promise.reject(r.status))))
      this.details = new Map(this.details).set(id, answer)
    } catch {
      this.asked.delete(id)
      this.failures = new Set(this.failures).add(id)
    }
  }

  set(change: Partial<Choice>) {
    this.choice = { ...this.choice, ...change }
  }

  goTo(goal: Place | null) {
    this.set({ goal })
    this.selected = this.area = null
    if (goal) this.target = { point: goal, zoom: 13.5 }
    else this.nearest = false
  }

  goArea(place: Place) {
    this.goTo(null)
    this.area = place.name
    this.target = { point: place, zoom: 14 }
  }

  /** Loaded, or known to be out of reach for now. */
  settled = (id: string) => this.details.has(id) || this.failures.has(id)

  /** One room per kost: keeping another room replaces it, and the note stays. */
  save(b: Building, room: Room) {
    const { contacted, note } = this.saved.get(b.id) ?? {}
    this.saved = new Map(this.saved).set(b.id, { ...keep(b, room), contacted, note })
  }

  drop(id: string) {
    const next = new Map(this.saved)
    next.delete(id)
    this.saved = next
  }

  mark(id: string, change: Pick<Kept, 'contacted' | 'note'>) {
    const old = this.saved.get(id)
    if (old) this.saved = new Map(this.saved).set(id, { ...old, ...change })
  }
}

export const store = new Store()
