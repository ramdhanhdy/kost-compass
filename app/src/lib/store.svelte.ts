import { ANY, fit, fits, inside, located, type Box, type Choice, type Fit, type Listings, type Place } from './fit.ts'

const KEY = 'kost-compass'
type Kept = { choice: Choice; saved: string[]; started: boolean }

function kept(): Partial<Kept> {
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
  saved = $state.raw<ReadonlySet<string>>(new Set())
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

  buildings = $derived.by(() => {
    const all = this.listings?.buildings ?? []
    return this.onlySaved ? all.filter((b) => this.saved.has(b.id)) : all
  })
  /** Trip and days only: what someone saved, or was sent, stays visible whatever the filters say. */
  private unfiltered = $derived<Choice>({ ...ANY, full: true, goal: this.choice.goal, mode: this.choice.mode, days: this.choice.days })
  matches: Fit[] = $derived(fits(this.buildings, this.onlySaved ? this.unfiltered : this.choice, this.nearest && this.choice.goal !== null))
  pinned = $derived(this.matches.filter((f) => located(f.building)))
  here = $derived.by(() => {
    const box = this.view
    return box ? this.pinned.filter((f) => located(f.building) && inside(box, f.building)) : this.pinned
  })
  unplaced = $derived(this.matches.filter((f) => !located(f.building)))
  open = $derived.by(() => {
    if (this.selected === null) return null
    const building = this.listings?.buildings.find((b) => b.id === this.selected)
    return building ? (fit(building, this.choice) ?? fit(building, this.unfiltered)) : null
  })

  constructor() {
    const old = kept()
    this.choice = { ...ANY, ...old.choice }
    this.saved = new Set(old.saved ?? [])
    this.started = old.started === true || new URLSearchParams(location.search).has('kost')
  }

  keep() {
    try {
      localStorage.setItem(KEY, JSON.stringify({ choice: this.choice, saved: [...this.saved], started: this.started } satisfies Kept))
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

  toggleSaved(id: string) {
    const next = new Set(this.saved)
    if (!next.delete(id)) next.add(id)
    this.saved = next
  }
}

export const store = new Store()
