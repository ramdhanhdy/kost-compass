<script lang="ts">
  import { onMount, tick } from 'svelte'
  import Ask from './Ask.svelte'
  import Glyph from './Glyph.svelte'
  import { UNSURE, VERDICT, level, reasons } from './lib/detail.ts'
  import { distance, rp } from './lib/fit.ts'
  import { STATES, brief, candidates, changes, compare, groups, inOrder, isLow, item, keep, pack, roomOf, study, suggestion, tags, unpack, type Item, type Measure } from './lib/saved.ts'
  import { store } from './lib/store.svelte.ts'

  let { onback, onmap, onopen }: { onback: () => void; onmap: () => void; onopen: (id: string) => void } = $props()

  let tab = $state<'list' | 'compare'>('list')
  let by = $state<Measure>('value')
  let shared = $state(false)
  let broken = $state.raw<ReadonlySet<string>>(new Set())
  let toast = $state.raw<{ text: string; undo?: () => void } | null>(null)
  let asked = $state.raw<Item | null>(null)
  let ask = $state<ReturnType<typeof Ask>>()
  let title = $state<HTMLElement>()
  let strip = $state<HTMLElement>()
  let past = $state(false)

  /** A list someone sent shows here without touching one's own. */
  const sent = $derived(store.list ? unpack(store.list) : null)
  const goal = $derived(store.choice.goal)
  const all = $derived(new Map((store.listings?.buildings ?? []).map((b) => [b.id, b])))
  const ids = $derived(sent ? sent.map((s) => s.id) : [...store.saved.keys()])
  const items = $derived(inOrder(ids.flatMap((id) => {
    const b = all.get(id)
    if (!b) return []
    const mine = sent ? undefined : store.saved.get(id)
    const room = roomOf(b, mine ?? sent!.find((s) => s.id === id)!)
    return [item(b, room, mine ?? keep(b, room), goal, store.details.get(id) ?? null)]
  })))
  const gone = $derived(store.listings && !sent ? [...store.saved].filter(([id]) => !all.has(id)) : [])
  const total = $derived(items.length + gone.length)
  const ready = $derived(store.listings !== null && items.every((x) => store.settled(x.b.id)))
  const view = $derived(items.length > 1 ? tab : 'list')
  const lead = $derived(tags(items))
  const lists = $derived(sent ? [{ title: '', items }] : groups(items))
  const from = $derived(goal?.name === 'Tujuanmu' ? 'tujuanmu' : goal?.name)

  const found = $derived(view === 'compare' && ready ? study(items) : null)
  const maybe = $derived(found && !sent ? candidates(found, store.saved, store.listings!.buildings, store.choice) : [])
  const fresh = $derived(found && suggestion(found, maybe.map((x) => item(x.b, x.room, x.kept, goal, store.details.get(x.b.id) ?? null))))
  const table = $derived(view === 'compare' && ready ? compare(items, goal) : null)
  const measures = $derived<[Measure, string][]>([['value', 'Nilai'], ['rent', 'Harga'], ...(goal ? [['away', 'Jarak'] as [Measure, string]] : [])])
  const measure = $derived(goal || by !== 'away' ? by : 'value')
  const bars = $derived.by(() => {
    if (!found) return []
    const some = [...found.open, ...(fresh ? [fresh.item] : [])]
    const most = measure === 'value' ? 100 : Math.max(...some.map((x) => x[measure]!), 0.1)
    const sign = measure === 'value' ? -1 : 1
    return some.sort((p, q) => sign * (p[measure]! - q[measure]!) || q.value! - p.value!).map((x) => {
      const winner = found.beaten.get(x)
      const isNew = x === fresh?.item
      const note = isNew ? `Belum disimpan${fresh!.without ? `. Iklannya tidak menyebut ${fresh!.without}` : ''}`
        : winner ? `Kalah dari ${brief(winner.b.name)}` : isLow(x) ? 'Nilainya rendah' : x.room.state === 'unknown' ? 'Pilihan terkuat, tanya dulu kamarnya' : 'Pilihan terkuat'
      const figure = measure === 'value' ? x.value : measure === 'rent' ? rp(x.rent) : distance(x.away!)
      return { x, isNew, note, figure, look: isNew ? 'new' : winner || isLow(x) ? 'lost' : 'top1', width: (100 * x[measure]!) / most }
    })
  })

  $effect(() => { for (const x of items) store.loadDetail(x.b.id) })
  $effect(() => { for (const x of maybe) store.loadDetail(x.b.id) })
  onMount(() => {
    title?.focus({ preventScroll: true })
    return () => clearTimeout(timer)
  })

  let timer: ReturnType<typeof setTimeout> | undefined
  function say(text: string, undo?: () => void) {
    toast = { text, undo }
    clearTimeout(timer)
    timer = setTimeout(() => (toast = null), 5000)
  }
  function drop(id: string, name: string) {
    const before = store.saved
    store.drop(id)
    say(`Dihapus: ${name}`, () => (store.saved = before))
  }
  function add(some: Item[]) {
    const before = store.saved
    for (const x of some) if (!store.saved.has(x.b.id)) store.save(x.b, x.room)
    say(some.length === 1 ? `Disimpan: ${some[0]!.b.name}` : `${some.length} kost disimpan`, () => (store.saved = before))
  }
  async function contacted(x: Item, e: MouseEvent) {
    const from = (e.currentTarget as HTMLElement).dataset.tick
    store.mark(x.b.id, { contacted: x.kept.contacted ? undefined : true })
    await tick()
    document.querySelector<HTMLElement>(`[data-tick="${from}"]`)?.focus({ preventScroll: true }) // the card moved to another group
  }
  async function contact(x: Item) {
    asked = x
    await tick()
    ask?.show()
  }
  async function share() {
    const link = new URL(`?simpanan=${pack(items)}`, location.href).href
    if (navigator.share) return void navigator.share({ title: `${items.length} kost pilihan`, url: link }).catch(() => {})
    try {
      await navigator.clipboard.writeText(link)
      shared = true
      setTimeout(() => (shared = false), 1600)
    } catch {
      say('Tautan belum bisa disalin')
    }
  }
  const lost = (u: string) => (broken = new Set(broken).add(u))
  const picture = (x: Item) => x.more?.thumb ?? x.b.photo
  function reason(x: Item): string {
    const top = x.more?.value && reasons(x.more.value, x.detail?.rating)[0]
    if (!top) return ''
    return top.title === 'Harga' ? top.text : top.map ? `Rating ${top.text}` : `${top.title} ${top.text.replace(' fasilitas utama', '')}`
  }
  /** What changed since it was kept comes before what it leads on. */
  const badges = (x: Item) => [...(sent ? [] : changes(x)), ...lead.get(x)!.map((text) => ({ text, good: true }))]
  /** The names stay in view once their photos have scrolled away. */
  function watch(node: HTMLElement) {
    const seen = new IntersectionObserver(([e]) => (past = !e!.isIntersecting && e!.boundingClientRect.top < 0))
    seen.observe(node)
    return () => seen.disconnect()
  }
</script>

{#snippet thumb(src: string | undefined)}
  {#if src && !broken.has(src)}<img {src} alt="" loading="lazy" decoding="async" referrerpolicy="no-referrer" onerror={() => lost(src)} />{:else}<span class="none"><Glyph name="house" /></span>{/if}
{/snippet}
{#snippet heart(x: Item)}
  <button class={['love', !store.saved.has(x.b.id) && 'off']} aria-pressed={store.saved.has(x.b.id)} aria-label="Simpan {x.b.name}" onclick={() => (store.saved.has(x.b.id) ? drop(x.b.id, x.b.name) : add([x]))}><Glyph name="heart" /></button>
{/snippet}

<article class="saved" inert={store.page !== null}>
  <div class="page">
    <div class="top">
      <button class="round" aria-label="Kembali" onclick={onback}><Glyph name="arrow-left" /></button><span class="gap"></span>
      {#if items.length}
        {#if sent}<button class="pill" onclick={() => add(items)}><Glyph name="heart" />Simpan semua</button>
        {:else}
          <button class="pill" onclick={onmap}><Glyph name="map" />Peta</button>
          <button class="round" aria-label={shared ? 'Tautan tersalin' : 'Bagikan'} onclick={share}><Glyph name={shared ? 'check' : 'share-2'} /></button>
        {/if}
      {/if}
    </div>

    {#if store.failed}
      <div class="empty"><h1 tabindex="-1" bind:this={title}>Daftar kost belum bisa dimuat</h1><p>Periksa koneksimu, lalu coba lagi.</p><button class="btn" onclick={() => store.load()}>Coba lagi</button></div>
    {:else if store.listings && !total}
      <div class="empty"><Glyph name="heart" /><h1 tabindex="-1" bind:this={title}>{sent ? 'Iklan kost ini sudah tidak ada' : 'Belum ada kost tersimpan'}</h1>{#if !sent}<p>Ketuk tanda hati di kost yang kamu suka.</p>{/if}<button class="btn" onclick={onback}>Cari kost</button></div>
    {:else}
      <div class="headline">
        <h1 tabindex="-1" bind:this={title}>{sent ? `${total} kost dibagikan ke kamu` : `${total} kost tersimpan`}</h1>
        {#if items.length > 1}
          <div class="tabs" role="group" aria-label="Tampilan"><button aria-pressed={view === 'list'} onclick={() => (tab = 'list')}>Daftar</button><button aria-pressed={view === 'compare'} onclick={() => (tab = 'compare')}>Bandingkan</button></div>
        {/if}
      </div>

      {#if ready && view === 'list'}
        {#each lists as group (group.title)}
          <section class="group">
            {#if group.title}<h2>{group.title}</h2>{/if}
            <div class="cards">
              {#each group.items as x, i (x.b.id)}
                <article class={['card', x.room.state === 'full' ? 'taken' : x.room.state === 'available' && 'free']}>
                  <button class="open" onpointerdown={() => store.loadDetail(x.b.id)} onclick={() => onopen(x.b.id)}>
                    {@render thumb(picture(x))}
                    <span>
                      <b>{x.b.name}</b>
                      <span class="cost">{rp(x.rent)}<small> /bulan</small></span>
                      {#if x.room.electricity}<small>Termasuk listrik</small>{/if}
                      {#if x.room.name}<small>{x.room.name}</small>{/if}
                      {#if x.away !== null}<small>{distance(x.away)} dari {from}</small>{/if}
                      <small class="state">{STATES[x.room.state]}</small>
                      {#if badges(x).length}<span class="tags">{#each badges(x) as n (n.text)}<i class={{ less: !n.good }}>{n.text}</i>{/each}</span>{/if}
                    </span>
                  </button>
                  {@render heart(x)}
                  {#if x.value !== null}<div class={['why', level(x.value)]}><output>{x.value}</output><span><strong>{VERDICT[level(x.value)]}.</strong> {reason(x)}</span></div>
                  {:else}<div class="why"><span><strong>{UNSURE}.</strong> Iklannya hanya menyebut sedikit fasilitas</span></div>{/if}
                  {#if !sent && x.kept.contacted}
                    <label class="note"><Glyph name="notebook-pen" /><input value={x.kept.note ?? ''} maxlength="200" placeholder="Catatan: deposit, jadwal survei" aria-label="Catatan untuk {x.b.name}"
                      onchange={(e) => store.mark(x.b.id, { note: e.currentTarget.value.trim() || undefined })} /></label>
                  {/if}
                  {#if !sent && x.room.state !== 'full'}
                    <div class="act">
                      {#if !x.kept.contacted}<button class={['btn', !(group.title === 'Hubungi dulu' && i === 0) && 'line']} onclick={() => contact(x)}>Hubungi pemilik</button>{/if}
                      <button class="tick" data-tick={x.b.id} aria-pressed={x.kept.contacted === true} onclick={(e) => contacted(x, e)}>Sudah dihubungi</button>
                    </div>
                  {/if}
                </article>
              {/each}
            </div>
          </section>
        {/each}
        {#if gone.length}
          <section class="group">
            <h2>Iklannya sudah tidak ada</h2>
            <div class="cards">
              {#each gone as [id, old] (id)}
                <article class="card taken">
                  <div class="open">{@render thumb(old.photo)}<span><b>{old.name}</b><span class="cost">{rp(old.rent)}<small> /bulan</small></span>{#if old.room}<small>{old.room}</small>{/if}{#if old.note}<small>{old.note}</small>{/if}</span></div>
                  <button class="love" aria-pressed="true" aria-label="Simpan {old.name}" onclick={() => drop(id, old.name)}><Glyph name="heart" /></button>
                </article>
              {/each}
            </div>
          </section>
        {/if}
      {:else if table}
        {#if found}
          <section class="insight">
            <h2>{found.title}</h2>
            {#if found.lead}<p class="lead">{found.lead}</p>{/if}
            <div class="by" role="group" aria-label="Urutkan">{#each measures as [key, label] (key)}<button aria-pressed={measure === key} onclick={() => (by = key)}>{label}</button>{/each}</div>
            <ol class="bars">
              {#each bars as bar (bar.x.b.id)}
                <li class={bar.look}><b>{brief(bar.x.b.name)}</b><output>{bar.figure}</output><span class="track"><i style:width="{bar.width}%"></i></span><small>{bar.note}</small>
                  {#if bar.isNew}<span class="offer"><button class="pill" onclick={() => onopen(bar.x.b.id)}>Lihat</button><button class="pill" onclick={() => add([bar.x])}><Glyph name="heart" />Simpan</button></span>{/if}</li>
              {/each}
            </ol>
          </section>
        {/if}
        <div class={['names', past && 'on']} aria-hidden="true"><div bind:this={strip}>{#each items as x (x.b.id)}<b><span>{x.b.name}</span></b>{/each}</div></div>
        <!-- svelte-ignore a11y_no_noninteractive_tabindex (a table wider than the screen has to scroll from the keyboard) -->
        <div class="scroll" tabindex="0" role="region" aria-label="Perbandingan kost" onscroll={(e) => strip?.scrollTo(e.currentTarget.scrollLeft, 0)}>
          <table>
            <thead {@attach watch}><tr><td></td>{#each items as x (x.b.id)}<th scope="col"><button class="to" onclick={() => onopen(x.b.id)}>{@render thumb(picture(x))}<b>{x.b.name}</b></button>{@render heart(x)}</th>{/each}</tr></thead>
            <tbody>
              {#each table.rows as row (row.label)}
                <tr><th scope="row">{row.label}</th>{#each row.cells as cell, i}<td class={{ best: row.best.has(i), bad: row.bad.has(i) }}>{#if cell === null}<span class="dash" role="img" aria-label="Tidak disebut di iklan">–</span>{:else if cell === true}<span role="img" aria-label="Ada"><Glyph name="check" /></span>{:else}{cell}{/if}</td>{/each}</tr>
              {/each}
            </tbody>
          </table>
        </div>
        {#if table.same}<p class="same"><b>Sama di semua kost</b><span>{table.same}</span></p>{/if}
      {/if}
    {/if}
  </div>

  {#if toast}
    <div class="toast" role="status"><span>{toast.text}</span>{#if toast.undo}<button onclick={() => { toast?.undo?.(); toast = null }}>Urungkan</button>{/if}</div>
  {/if}
  {#if asked}<Ask building={asked.b} room={asked.room} detail={asked.detail} bind:this={ask} />{/if}
</article>

<style>
  .saved { --edge: 20px; --good: #08704e; --mid: #9a5b00; --low: #b42635; position: fixed; inset: 0; z-index: 1900; overflow-y: auto; overscroll-behavior: contain; background: #fff; font-size: 15px; line-height: 1.5; font-variant-numeric: tabular-nums; transition: opacity 180ms var(--out), transform 180ms var(--out); }
  @starting-style { .saved { opacity: 0; transform: translateY(14px); } }
  h1 { font-size: 26px; line-height: 1.18; font-weight: 800; letter-spacing: -0.028em; outline: 0; }
  h2 { font-size: 19px; line-height: 1.25; font-weight: 800; letter-spacing: -0.02em; }
  button { text-align: left; }
  .good { --c: var(--good); }
  .mid { --c: var(--mid); }
  .low { --c: var(--low); }
  .page { max-width: 1128px; margin: 0 auto; padding: calc(12px + env(safe-area-inset-top)) var(--edge) 48px; }
  .top { display: flex; gap: 8px; margin: 0 -8px 14px; }
  .round { width: 44px; height: 44px; border-radius: 50%; display: grid; place-items: center; box-shadow: inset 0 0 0 1px var(--line); transition: transform 140ms var(--out); }
  .top .gap { flex: 1; }
  .pill { display: inline-flex; align-items: center; gap: 8px; height: 44px; padding: 0 16px; border-radius: 22px; box-shadow: inset 0 0 0 1px var(--line); font-weight: 700; transition: transform 140ms var(--out); }
  .pill :global(svg) { width: 19px; height: 19px; }
  .round:active, .pill:active { transform: scale(0.96); }

  .tabs { display: grid; grid-template-columns: 1fr 1fr; gap: 4px; padding: 4px; margin: 16px 0 0; border-radius: 14px; background: var(--wash); max-width: 420px; }
  .tabs button { height: 40px; border-radius: 10px; text-align: center; font-weight: 700; color: var(--soft); }
  .tabs [aria-pressed='true'] { background: #fff; color: var(--ink); box-shadow: 0 1px 3px #15211c2e; }

  .group { padding-top: 24px; }
  .group h2 { margin-bottom: 12px; }
  .cards { display: grid; grid-template-columns: minmax(0, 1fr); gap: 12px; }
  .card { display: block; position: relative; border-radius: 18px; box-shadow: inset 0 0 0 1px var(--line); padding: 12px; }
  .open { display: grid; grid-template-columns: 92px minmax(0, 1fr); gap: 14px; width: 100%; }
  .open img, .none { width: 92px; height: 116px; border-radius: 12px; object-fit: cover; background: var(--wash); }
  .none { display: grid; place-items: center; color: var(--soft); }
  .open b { display: -webkit-box; -webkit-line-clamp: 2; line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; padding-right: 36px; font-weight: 700; line-height: 1.3; }
  .open .cost { font-size: 20px; font-weight: 800; letter-spacing: -0.03em; line-height: 1.3; margin-top: 3px; }
  .open small { display: block; font-size: 13px; color: var(--soft); font-weight: 500; letter-spacing: 0; }
  .open .cost small { display: inline; }
  .tags { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 8px; }
  .tags .less { background: #fdecee; color: #9c1f2c; }
  .tags i { font-style: normal; font-size: 12.5px; font-weight: 700; padding: 2px 9px; border-radius: 8px; background: var(--tint); color: #065a3f; }
  .love { position: absolute; top: 4px; right: 4px; width: 44px; height: 44px; display: grid; place-items: center; color: var(--heart); }
  .love :global(svg) { fill: currentColor; width: 20px; height: 20px; }
  .why { display: flex; align-items: baseline; gap: 10px; margin-top: 12px; padding-top: 11px; border-top: 1px solid var(--line); line-height: 1.35; }
  .why output { font-size: 22px; font-weight: 800; letter-spacing: -0.04em; color: var(--c); }
  .why span { font-size: 14px; color: var(--soft); }
  .why strong { color: var(--ink); font-weight: 700; }
  .act { display: flex; align-items: center; gap: 8px; margin-top: 12px; }
  .act .btn { flex: 1; min-height: 46px; padding: 0 12px; border-radius: 13px; white-space: nowrap; }
  .tick { display: inline-flex; align-items: center; gap: 9px; min-height: 46px; padding: 0 4px; font-weight: 600; white-space: nowrap; }
  .tick::before { content: ''; width: 22px; height: 22px; border-radius: 7px; box-shadow: inset 0 0 0 1.7px #8b9a93; }
  .tick[aria-pressed='true']::before { box-shadow: none; background: var(--brand) url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='%23fff' stroke-width='3' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M19 7 10 17l-5-5'/%3E%3C/svg%3E") center / 18px no-repeat; }
  .note { display: flex; align-items: center; gap: 10px; margin-top: 12px; padding: 0 14px; border-radius: 12px; background: var(--wash); color: var(--soft); }
  .note:focus-within { outline: 2px solid var(--brand); }
  .note :global(svg) { width: 18px; height: 18px; }
  .note input { flex: 1; min-width: 0; height: 46px; border: 0; outline: 0; background: none; color: var(--ink); font-size: 16px; }
  .taken .open img { opacity: 0.55; }
  .taken .state { color: var(--low); font-weight: 600; }
  .free .state { color: var(--good); font-weight: 600; }

  .insight { margin-top: 22px; }
  .insight h2 { text-wrap: balance; }
  .insight .lead { margin-top: 4px; color: var(--soft); text-wrap: pretty; }
  .by { display: flex; gap: 8px; margin-top: 14px; }
  .by button { height: 44px; padding: 0 16px; border-radius: 22px; box-shadow: inset 0 0 0 1px var(--line); font-weight: 700; color: var(--soft); }
  .by [aria-pressed='true'] { background: var(--ink); color: #fff; box-shadow: none; }
  .bars { list-style: none; margin-top: 10px; }
  .bars li { display: grid; grid-template-columns: minmax(0, 1fr) auto; column-gap: 12px; align-items: baseline; padding: 9px 0; }
  .bars b { font-weight: 700; }
  .bars output { justify-self: end; font-weight: 800; font-size: 17px; letter-spacing: -0.02em; }
  .bars .track { grid-column: 1 / -1; height: 16px; margin: 4px 0 3px; border-radius: 5px; background: var(--wash); }
  .bars .track i { display: block; height: 100%; border-radius: 5px; background: #a5cdbd; }
  .bars .top1 i { background: var(--brand); }
  .bars .new i { background: var(--ink); }
  .bars small { font-size: 13.5px; line-height: 1.4; color: var(--soft); }
  .bars .top1 small { color: var(--good); font-weight: 700; }
  .offer { display: flex; gap: 8px; grid-row: 3; grid-column: 2; margin-top: 4px; }
  .offer .pill { padding: 0 14px; }
  .love.off :global(svg) { fill: none; }
  .love.off { color: var(--soft); }

  .scroll { overflow-x: auto; margin: 20px calc(-1 * var(--edge)) 0; scrollbar-width: none; overscroll-behavior-x: contain; }
  .scroll::-webkit-scrollbar { display: none; }
  table { border-collapse: separate; border-spacing: 0; }
  th, td { text-align: left; vertical-align: top; font-weight: 500; }
  tbody th { position: sticky; left: 0; z-index: 2; width: 116px; min-width: 116px; padding: 12px 10px 12px var(--edge); background: #fff; font-size: 13px; line-height: 1.35; color: var(--soft); border-top: 1px solid var(--line); }
  thead td:first-child { position: sticky; left: 0; z-index: 2; background: #fff; }
  tbody td { width: 142px; min-width: 142px; padding: 11px 14px 11px 0; line-height: 1.4; border-top: 1px solid var(--line); font-size: 14.5px; }
  tbody td.best { font-weight: 800; color: var(--good); }
  tbody td.bad { font-weight: 700; color: var(--low); }
  tbody td :global(svg) { width: 20px; height: 20px; color: var(--good); }
  .dash { color: #8b9a93; }
  thead th { position: relative; padding: 0 14px 14px 0; }
  thead .to { display: block; width: 100%; }
  thead img, thead .none { width: 128px; height: 84px; border-radius: 12px; object-fit: cover; display: block; margin-bottom: 8px; background: var(--wash); }
  thead .none { display: grid; }
  thead b { display: -webkit-box; -webkit-line-clamp: 3; line-clamp: 3; -webkit-box-orient: vertical; overflow: hidden; font-size: 14px; line-height: 1.3; font-weight: 700; min-height: 55px; }
  thead .love { top: -2px; right: 12px; }
  thead .love :global(svg) { stroke: #fff; stroke-width: 1.6; }
  .names { position: sticky; top: 0; z-index: 5; height: 0; margin: 0 calc(-1 * var(--edge)); visibility: hidden; }
  .names.on { visibility: visible; }
  .names div { display: flex; overflow: hidden; padding: calc(10px + env(safe-area-inset-top)) 0 10px 116px; background: #fff; box-shadow: 0 1px 0 var(--line), 0 6px 14px #15211c12; }
  .names b { flex: 0 0 142px; padding-right: 14px; font-size: 13px; line-height: 1.3; font-weight: 700; }
  .names span { display: -webkit-box; -webkit-line-clamp: 2; line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
  .names::before { content: ''; position: absolute; z-index: 1; top: 0; left: 0; width: 116px; height: 44px; background: #fff; }
  .same { margin-top: 22px; padding: 16px 18px; border-radius: 16px; background: var(--wash); }
  .same b { display: block; font-weight: 700; }
  .same span { color: var(--soft); }

  .empty { padding: 72px 0; display: grid; justify-items: center; gap: 8px; text-align: center; }
  .empty :global(svg) { width: 44px; height: 44px; color: var(--heart); margin-bottom: 6px; }
  .empty p { color: var(--soft); margin-bottom: 12px; }

  .toast { position: fixed; z-index: 40; inset: auto 16px calc(16px + env(safe-area-inset-bottom)); max-width: 420px; margin: 0 auto; display: flex; align-items: center; justify-content: space-between; gap: 12px; padding: 6px 6px 6px 18px; border-radius: 14px; background: var(--ink); color: #fff; transition: opacity 180ms var(--out), transform 180ms var(--out); }
  .toast span { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .toast button { min-height: 44px; padding: 0 14px; font-weight: 700; color: #8fe0bd; }
  @starting-style { .toast { opacity: 0; transform: translateY(10px); } }
  @media (min-width: 900px) {
    .saved { --edge: 24px; }
    h1 { font-size: 34px; } h2 { font-size: 21px; }
    .page { padding-top: 20px; }
    .top { margin: 0 0 24px; }
    .headline { display: flex; align-items: center; justify-content: space-between; gap: 24px; }
    .tabs { margin: 0; width: 320px; }
    .cards { grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 16px; }
    .card { padding: 16px; display: flex; flex-direction: column; }
    .act, .note { margin-top: auto; } .why { margin-bottom: 12px; }
    .scroll { margin-top: 28px; }
    .insight { max-width: 760px; margin-top: 28px; }
    tbody th { width: 170px; min-width: 170px; font-size: 14px; }
    .names div { padding-left: 170px; } .names b { flex-basis: 178px; font-size: 14px; } .names::before { width: 170px; }
    tbody td { width: 178px; min-width: 178px; font-size: 15px; }
    thead img, thead .none { width: 162px; height: 108px; }
  }
  @media (prefers-reduced-motion: reduce) { .saved, .toast, .round, .pill { transition-duration: 1ms; } }
</style>
