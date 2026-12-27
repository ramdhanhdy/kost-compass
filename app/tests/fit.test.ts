import assert from 'node:assert/strict'
import { test } from 'node:test'
import { ANY, ELECTRICITY, away, distance, fit, fits, loosen, rp, suggest, tag, type Building, type Listings } from '../src/lib/fit.ts'

const goal = { name: 'Kantor', lat: -6.2252, lon: 106.8087 }
const kost = (id: string, rooms: Partial<Building['rooms'][number]>[], more: Partial<Building> = {}): Building => ({
  id, name: id, url: 'https://contoh.id', lat: -6.24, lon: 106.8, ...more,
  rooms: rooms.map((r) => ({ rent: 2_000_000, state: 'available', ...r })),
})

test('the monthly cost is rent plus electricity, and a destination never changes it', () => {
  assert.equal(fit(kost('a', [{ electricity: true }]), ANY)?.cost, 2_000_000)
  assert.equal(fit(kost('a', [{}]), ANY)?.cost, 2_000_000 + ELECTRICITY)
  assert.equal(fit(kost('a', [{}]), { ...ANY, goal })?.cost, 2_000_000 + ELECTRICITY)
})

test('distance needs both a destination and a position', () => {
  const near = away(kost('a', [{}]), { ...ANY, goal })
  assert.ok(near !== null && near > 1.8 && near < 2.0)
  assert.equal(away(kost('a', [{}]), ANY), null)
  assert.equal(away(kost('a', [{}], { lat: undefined, lon: undefined }), { ...ANY, goal }), null)
})

test('nearest first, with unknown positions last', () => {
  const list = [kost('unplaced', [{ rent: 1e6 }], { lat: undefined, lon: undefined }), kost('far', [{ rent: 1e6 }], { lat: -6.4 }), kost('near', [{ rent: 3e6 }])]
  assert.deepEqual(fits(list, { ...ANY, goal }, true).map((f) => f.building.id), ['near', 'far', 'unplaced'])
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
  assert.deepEqual([rp(850_000), rp(2_000_000), rp(3_968_000), tag(999_000), tag(3_968_000), distance(3.24)], ['Rp850 rb', 'Rp2 jt', 'Rp3,97 jt', '1 jt', '4 jt', '3,2 km'])
})

test('search finds places, stations and areas', () => {
  const data: Listings = { at: '', buildings: [], places: [goal], stations: [{ name: 'Tebet', kind: 'krl', lat: 0, lon: 0 }], areas: [{ name: 'Tebet', city: 'Jakarta Selatan', lat: 0, lon: 0 }] }
  assert.deepEqual(suggest(data, 'teb').map((g) => g.title), ['Stasiun', 'Area'])
  assert.deepEqual(suggest(data, 'zzz'), [])
})
