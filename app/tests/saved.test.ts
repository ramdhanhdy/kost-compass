import assert from 'node:assert/strict'
import { test } from 'node:test'
import type { Detail } from '../src/lib/detail.ts'
import { ANY, type Building, type Room } from '../src/lib/fit.ts'
import { beats, candidates, changes, compare, groups, inOrder, item, keep, pack, roomOf, study, suggestion, tags, unpack, type Item, type Kept } from '../src/lib/saved.ts'

const goal = { name: 'SCBD', lat: -6.2252, lon: 106.8087 }
const room = (r: Partial<Room> = {}): Room => ({ rent: 2_000_000, state: 'available', value: 70, ...r })
/** ``south`` is roughly how many kilometres south of the destination it stands. */
const kost = (id: string, rooms: Room[], south = 3): Building => ({ id, name: `Kost ${id}`, url: 'https://contoh.id', lat: goal.lat - south / 111.2, lon: goal.lon, rooms })
const page = (has: Record<string, string> = {}, d: Partial<Detail> = {}): Detail => ({ shared: {}, rules: {}, near: [], photos: [], rooms: [{ has, source: 'rukita' }], ...d })
const saved = (id: string, r: Partial<Room> = {}, south = 3, detail = page(), kept: Partial<Kept> = {}): Item => {
  const b = kost(id, [room(r)], south)
  return item(b, b.rooms[0]!, { ...keep(b, b.rooms[0]!), ...kept }, goal, detail)
}
const names = (items: Item[]) => items.map((x) => x.b.id)

test('worth a visit first, then surely free, then the highest value; full ones last', () => {
  const list = [saved('full', { state: 'full', value: 99 }), saved('low', { value: 40 }), saved('mid', { value: 60 }), saved('ask', { value: 90, state: 'unknown' }), saved('free', { value: 80 })]
  assert.deepEqual(names(inOrder(list)), ['free', 'ask', 'mid', 'low', 'full'])
  const done = [...inOrder(list), saved('done', {}, 3, page(), { contacted: true })]
  assert.deepEqual(groups(done).map((g) => [g.title, ...names(g.items)]), [['Hubungi dulu', 'free', 'ask', 'mid'], ['Cadangan', 'low'], ['Sudah dihubungi', 'done'], ['Penuh', 'full']])
})

test('the kept room is found again by name, then by rent', () => {
  const b = kost('a', [room({ name: 'A', rent: 1e6 }), room({ name: 'B', rent: 2e6 }), room({ name: 'B', rent: 3e6 })])
  assert.equal(roomOf(b, { room: 'B', rent: 2.8e6 }), b.rooms[2])
  assert.equal(roomOf(b, { room: 'gone', rent: 1.1e6 }), b.rooms[0])
})

test('changes since it was kept', () => {
  assert.deepEqual(changes(saved('a', { rent: 1_800_000, state: 'full' }, 3, page(), { rent: 2e6, state: 'available' })).map((c) => c.text), ['Turun Rp200 rb', 'Sekarang penuh'])
  assert.deepEqual(changes(saved('a', {}, 3, page(), { state: 'unknown' })), [{ text: 'Sekarang tersedia', good: true }])
  assert.deepEqual(changes(saved('a')), [])
})

test('a kost is beaten only when nothing that matters gets worse', () => {
  const plain = saved('plain', { rent: 2.5e6 }, 4)
  assert.ok(beats(saved('better'), plain))
  assert.ok(!beats(saved('same', { rent: 2.5e6 }, 4), plain))
  assert.ok(!beats(saved('farther', {}, 5), plain))
  assert.ok(!beats(saved('full', { state: 'full' }), plain))
  assert.ok(!beats(saved('no ac'), saved('ac', { rent: 2.5e6 }, 4, page({ ac: '' }))))
  assert.ok(!beats(saved('extra bill'), saved('all in', { rent: 2.1e6, electricity: true }, 4)))
})

test('the study names who is left and what the choice comes down to', () => {
  const s = study([saved('dekat', { rent: 2.4e6 }, 2), saved('murah', { rent: 2e6 }, 3), saved('kalah', { rent: 2.6e6, value: 60 }, 4)])!
  assert.deepEqual([names(s.strong), s.title], [['dekat', 'murah'], 'Pilihan terkuat tinggal 2 dari 3'])
  assert.equal(s.lead, 'Kost dekat lebih dekat 1,0 km. Kost murah lebih murah Rp400 rb per bulan.')
  assert.equal(study([saved('one')]), null)
  const billed = study([saved('dekat', { rent: 2.4e6, electricity: true }, 2), saved('murah', {}, 3)])!
  assert.match(billed.lead, /tapi Kost dekat sudah termasuk listrik\.$/)
})

test('a poor kost is never a strong choice, however cheap', () => {
  const s = study([saved('good', { rent: 2e6 }), saved('poor', { rent: 1e6, value: 43 })])!
  assert.deepEqual([names(s.strong), s.title, s.lead], [['good'], 'Kost good paling kuat', ''])
  assert.equal(study([saved('a', { value: 40 }), saved('b', { rent: 1e6, value: 30 })])!.title, 'Nilainya rendah semua')
})

test('a tie never reads as "0 m closer" or "Rp0 cheaper"', () => {
  for (const [a, b] of [[{ value: 80, rent: 2.2e6 }, {}], [{ value: 80 }, {}], [{ rent: 2.2e6, value: 70 }, {}]] as Partial<Room>[][]) {
    const s = study([saved('a', a, 3, page()), saved('b', b, 3, page({ ac: '' }))])!
    assert.doesNotMatch(s.lead, /dekat 0|Rp0/)
  }
})

test('a suggestion beats a strong one and leaves out at most one main facility', () => {
  const s = study([saved('a', { rent: 2.4e6 }, 3, page({ hot: '', desk: '' })), saved('b', { rent: 2e6, value: 60 }, 5, page({ hot: '' }))])!
  const all = [kost('better', [room({ value: 80 })], 2), kost('putra', [room({ value: 90, gender: 'putra' })], 2), kost('ask', [room({ value: 90, state: 'unknown' })], 2), kost('a', [room({ value: 95 })], 1)]
  const found = candidates(s, new Set(['a', 'b']), all, { ...ANY, goal })
  assert.deepEqual(names(found), ['better'])
  const know = (has: Record<string, string>) => found.map((x) => item(x.b, x.room, x.kept, goal, page(has)))
  assert.equal(suggestion(s, found), null)
  assert.equal(suggestion(s, know({})), null)
  assert.equal(suggestion(s, know({ desk: '' }))?.without, 'air panas')
})

test('the comparison lists differences, and says once what is the same', () => {
  const list = [saved('a', { rent: 2e6 }, 2, page({ ac: '', bed: 'Kasur queen' }, { rules: { nosmoke: '' } })), saved('b', { rent: 3e6, state: 'full' }, 3, page({ ac: '' }, { rules: { nosmoke: '' } }))]
  const { rows, same } = compare(list, goal)
  assert.equal(same, 'AC, tidak boleh merokok')
  assert.deepEqual(rows.find((r) => r.label === 'Kasur')?.cells, ['Queen', null])
  assert.deepEqual([...rows[0]!.best], [0])
  assert.ok(rows.every((r) => r.label !== 'AC'))
  assert.ok(compare(list, null).rows.every((r) => !r.label.startsWith('Ke ')))
})

test('no "cheapest" among fewer than two that are open', () => {
  assert.deepEqual([...tags([saved('a'), saved('b', { state: 'full' })]).values()], [[], []])
})

test('a shared list survives the address, and nonsense does not', () => {
  assert.deepEqual(unpack(pack([saved('prop-1'), saved('prop-2', { rent: 1_850_000 })])), [{ id: 'prop-1', rent: 2_000_000 }, { id: 'prop-2', rent: 1_850_000 }])
  assert.deepEqual(unpack('x,.5,y.-1,z.abc'), [])
})

test('a kost without a value says so, is never beaten or called poor, and comes after the ones that are worth a visit', () => {
  const thin = saved('thin', { value: undefined, rent: 1e6 }), good = saved('good', { value: 80 }), poor = saved('poor', { value: 40 })
  assert.deepEqual(names(inOrder([poor, thin, good])), ['good', 'thin', 'poor'])
  assert.equal(study([thin, good]), null)
  assert.deepEqual(compare([thin, good], null).rows.find((r) => r.label === 'Nilai kost')!.cells, ['Info belum cukup', '80'])
})
