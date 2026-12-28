import assert from 'node:assert/strict'
import { test } from 'node:test'
import { checks, gallery, level, message, metres, reasons, similar, type Detail, type RoomDetail } from '../src/lib/detail.ts'
import type { Building, Room } from '../src/lib/fit.ts'

const room = (r: Partial<Room> = {}): Room => ({ rent: 2_000_000, state: 'available', ...r })
const kost = (id: string, rooms: Room[], more: Partial<Building> = {}): Building => ({ id, name: `Kost ${id}`, url: 'https://contoh.id', lat: -6.24, lon: 106.8, rooms, ...more })
const more = (r: Partial<RoomDetail> = {}): RoomDetail => ({ has: {}, source: 'rukita', ...r })
const page = (d: Partial<Detail> = {}): Detail => ({ shared: {}, rules: {}, near: [], photos: [], rooms: [more()], ...d })

test('the message asks only what the ad leaves open', () => {
  const r = room({ name: 'Queen A' })
  const open = message(kost('a', [r]), r, page(), more())
  assert.match(open, /kamar Queen A di Kost a/)
  assert.match(open, /Depositnya berapa dan minimal sewa berapa bulan\? Ada jam malam\?/)
  assert.doesNotMatch(open, /masih tersedia/)
  assert.doesNotMatch(open, /listrik/i)
  const known = room()
  const closed = message(kost('a', [known]), known, page({ rules: { open: '' } }), more({ deposit: 500_000, min_months: 3, value: { total: 70 } }))
  assert.equal(closed, 'Halo, saya tertarik dengan Kost a. Boleh minta video singkat kamar mandi dengan keran menyala, jendela, lorong, dan jalan di depannya? Terima kasih.')
})

test('an ad too thin for a value makes the message ask for the facilities', () => {
  const r = room()
  assert.match(message(kost('a', [r]), r, page(), more()), /Fasilitas kamar dan fasilitas umumnya apa saja\?/)
  assert.doesNotMatch(message(kost('a', [r]), r, page(), more({ value: { total: 70 } })), /Fasilitas/)
})

test('an unclear room asks for availability first, and a very low price asks what it covers', () => {
  const r = room({ state: 'unknown' })
  const text = message(kost('a', [r]), r, page(), more({ value: { total: 70, price: { score: 100, gap: -30, peers: 9 } } }))
  assert.match(text, /Kost a\. Kamarnya masih tersedia\?/)
  assert.match(text, /Harganya sudah termasuk apa saja\?/)
})

test('before the details arrive the message never asks about things we may know', () => {
  const r = room()
  assert.doesNotMatch(message(kost('a', [r]), r, null, undefined), /deposit|jam malam/)
})

test('the part that moved the value most comes first, and a very low rating leads', () => {
  const value = { total: 50, price: { score: 65, gap: -3, peers: 12 }, room: { score: 100, have: 6, of: 6 }, rating: { score: 0 } }
  assert.deepEqual(reasons(value, 1.7).map((r) => r.title), ['Rating Google', 'Fasilitas kamar', 'Harga'])
  assert.equal(reasons(value, 1.7)[0]!.text, '1,7 di Google Maps')
  assert.equal(reasons({ total: 60, price: { score: 62, gap: -1, peers: 8 } })[0]!.text, 'Setara dengan 8 kost sejenis di sekitarnya')
})

test('the words change at 75 and 55', () => {
  assert.deepEqual([75, 74, 55, 54].map(level), ['good', 'mid', 'mid', 'low'])
})

test('similar kosts are near, about as expensive, not full, and open to the same people', () => {
  const mine = room({ gender: 'putri', state: 'full' })
  const all = [
    kost('mine', [mine]), kost('near', [room({ gender: 'putri' })], { lat: -6.25 }), kost('nearest', [room({ gender: 'campur' })], { lat: -6.245 }),
    kost('putra', [room({ gender: 'putra' })]), kost('full', [room({ state: 'full' })]), kost('dear', [room({ rent: 5_000_000 })]), kost('far', [room()], { lat: -6.4 }),
  ]
  assert.deepEqual(similar(all[0]!, mine, all).map((s) => s.building.id), ['nearest', 'near'])
})

test('the room comes before the building, and no picture shows twice', () => {
  const photos = gallery(page({ photos: [{ u: 'lobby' }, { u: 'bed' }] }), more({ photos: [{ u: 'bed' }] }), 'card')
  assert.deepEqual(photos.map((p) => p.u), ['bed', 'lobby'])
  assert.deepEqual(gallery(null, undefined, 'card'), [{ u: 'card' }])
})

test('short distances are in metres', () => {
  assert.deepEqual([314, 1814].map(metres), ['310 m', '1,8 km'])
})

test('a complaint becomes something to do, and an unknown kind is skipped', () => {
  const found = checks([{ topic: 'water', mentions: 2, last: '2026-04', of: 5 }, { topic: 'deposit', mentions: 1, last: '2026-05', of: 5 }, { topic: 'x', mentions: 1, last: '2026-05', of: 5 }])
  assert.deepEqual(found.map((c) => c.note), ['2 keluhan soal air, terakhir April 2026', 'Keluhan soal pengembalian deposit, Mei 2026'])
  assert.deepEqual(checks(), [])
})
