import assert from 'node:assert/strict'
import { test } from 'node:test'
import { ANY, ELECTRICITY, fit, fits, loosen, rp, suggest, tag, trip, type Building, type Listings } from '../src/lib/fit.ts'

const goal = { name: 'Kantor', lat: -6.2252, lon: 106.8087 }
const kost = (id: string, rooms: Partial<Building['rooms'][number]>[], more: Partial<Building> = {}): Building => ({
  id, name: id, url: 'https://contoh.id', lat: -6.24, lon: 106.8, ...more,
  rooms: rooms.map((r) => ({ rent: 2_000_000, state: 'available', ...r })),
})

test('the monthly cost adds electricity unless the ad includes it, and travel only with a destination', () => {
  assert.equal(fit(kost('a', [{ electricity: true }]), ANY)?.cost, 2_000_000)
  assert.equal(fit(kost('a', [{}]), ANY)?.cost, 2_000_000 + ELECTRICITY)
  const near = fit(kost('a', [{ electricity: true }]), { ...ANY, goal })
  assert.ok(near?.trip && near.cost === 2_000_000 + near.trip.cost)
})

test('a kost without a position never gets a travel figure', () => {
  assert.equal(trip(kost('a', [{}], { lat: undefined, lon: undefined }), { ...ANY, goal }), null)
})

test('more days cost more, and the days do not change the minutes', () => {
  const b = kost('a', [{}])
  const few = trip(b, { ...ANY, goal, days: 10 })!, many = trip(b, { ...ANY, goal, days: 20 })!
  assert.equal(many.cost, few.cost * 2)
  assert.equal(many.minutes, few.minutes)
})

test('full rooms stay out until asked for, and a free room leads a cheaper unknown one', () => {
  const b = kost('a', [{ rent: 1e6, state: 'full' }, { rent: 1.5e6, state: 'unknown' }, { rent: 2e6 }])
  assert.equal(fit(b, ANY)?.room.rent, 2e6)
  assert.equal(fit(b, ANY)?.free, 1)
  assert.equal(fit(kost('b', [{ state: 'full' }]), ANY), null)
  assert.equal(fit(kost('b', [{ state: 'full' }]), { ...ANY, full: true })?.state, 'full')
})

test('choosing putri never shows a kost putra or one that does not say', () => {
  const who = { ...ANY, who: ['putri' as const] }
  assert.equal(fit(kost('a', [{ gender: 'putra' }]), who), null)
  assert.equal(fit(kost('a', [{}]), who), null)
  assert.ok(fit(kost('a', [{ gender: 'putra' }, { gender: 'putri' }]), who))
})

test('available first, then cheapest', () => {
  const list = [kost('unknown', [{ rent: 1e6, state: 'unknown' }]), kost('dear', [{ rent: 3e6 }]), kost('cheap', [{ rent: 2e6 }])]
  assert.deepEqual(fits(list, ANY).map((f) => f.building.id), ['cheap', 'dear', 'unknown'])
})

test('nothing fits: each suggestion brings back what it says', () => {
  const list = [kost('a', [{ rent: 2e6, gender: 'putra' }]), kost('b', [{ rent: 3e6, gender: 'putri' }])]
  const choice = { ...ANY, budget: 1e6, who: ['putri' as const] }
  assert.equal(fits(list, choice).length, 0)
  const ideas = loosen(list, choice)
  assert.ok(ideas.length)
  for (const idea of ideas) assert.equal(fits(list, { ...choice, ...idea.change }).length, idea.count)
})

test('prices read the way people say them', () => {
  assert.deepEqual([rp(850_000), rp(2_000_000), rp(3_968_000), tag(999_000), tag(3_968_000)], ['Rp850 rb', 'Rp2 jt', 'Rp3,97 jt', '1 jt', '4 jt'])
})

test('search finds places, stations and areas', () => {
  const data: Listings = { at: '', buildings: [], places: [goal], stations: [{ name: 'Tebet', kind: 'krl', lat: 0, lon: 0 }], areas: [{ name: 'Tebet', city: 'Jakarta Selatan', lat: 0, lon: 0 }] }
  assert.deepEqual(suggest(data, 'teb').map((g) => g.title), ['Stasiun', 'Area'])
  assert.deepEqual(suggest(data, 'zzz'), [])
})
