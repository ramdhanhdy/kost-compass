<script lang="ts">
  import { onMount, tick } from 'svelte'
  import { NEAR, ROOM, RULES, SHARED, SOURCES, VERDICT, cost, gallery, level, message, metres, partLevel, reasons, similar, type Facts } from './lib/detail.ts'
  import { GENDERS, distance, fit, km, rp, type Building, type Room, type State } from './lib/fit.ts'
  import { ICONS, type DetailIcon } from './lib/icons.ts'
  import { store } from './lib/store.svelte.ts'

  let { building: b, onback, onopen }: { building: Building; onback: () => void; onopen: (id: string) => void } = $props()

  const FEW = 3
  const RANK: Record<State, number> = { available: 0, unknown: 1, full: 2 }
  const STATES: Record<State, string> = { available: 'Tersedia', unknown: 'Tanya dulu', full: 'Penuh' }

  let picked = $state<number | null>(null)
  let every = $state(false)
  let at = $state(0)
  let copied = $state(false)
  let shared = $state(false)
  let broken = $state.raw<ReadonlySet<string>>(new Set())
  let title = $state<HTMLElement>()
  let reel = $state<HTMLElement>()
  let ask = $state<HTMLDialogElement>()
  let all = $state<HTMLDialogElement>()
  let alike = $state<HTMLElement>()

  const order = $derived(b.rooms.map((room, i) => ({ room, i })).sort((x, y) => RANK[x.room.state] - RANK[y.room.state] || cost(x.room) - cost(y.room)))
  /** The room that fits the filters, or else the first that may be free. */
  const chosen = $derived.by(() => {
    if (picked !== null) return picked
    const best = fit(b, store.choice)?.room
    return best ? b.rooms.indexOf(best) : order[0]!.i
  })
  const room = $derived(b.rooms[chosen]!)
  const detail = $derived(store.details.get(b.id) ?? null)
  const more = $derived(detail?.rooms[chosen])
  const rows = $derived.by(() => {
    if (every || order.length <= FEW + 1) return order
    const some = order.slice(0, FEW)
    return some.some((r) => r.i === chosen) ? some : [...some, order.find((r) => r.i === chosen)!]
  })
  const photos = $derived(gallery(detail, more, b.photo).filter((p) => !broken.has(p.u)))
  const own = $derived(photos.filter((p) => more?.photos?.some((q) => q.u === p.u)))
  const rest = $derived(photos.filter((p) => !own.includes(p)))
  const allFull = $derived(b.rooms.every((r) => r.state === 'full'))
  const others = $derived(allFull ? similar(b, room, store.listings?.buildings ?? []) : [])
  const saved = $derived(store.saved.has(b.id))
  const goal = $derived(store.choice.goal)
  const where = $derived([b.area, b.city].filter(Boolean).join(', '))
  const text = $derived(message(b, room, detail, more))
  const lv = $derived(level(more?.value?.total ?? 0))
  const rules = $derived(Object.entries(RULES).filter(([key]) => detail && key in detail.rules))
  const mapLink = $derived(`https://www.google.com/maps/search/?api=1&query=${encodeURIComponent([detail?.place, b.city].filter(Boolean).join(' '))}`)

  const facts = (table: typeof ROOM, found: Facts) => Object.entries(table).filter(([key]) => key in found).map(([key, [icon, label]]) => {
    const note = found[key]!
    const named = key === 'bed' || key === 'window' // the note is the full name: "Kasur queen 160 x 200"
    return { icon, label: named && note ? note : label, note: named ? '' : note }
  })
  const inRoom = $derived(more ? [...(more.size ? [{ icon: 'maximize-2' as DetailIcon, label: more.size, note: '' }] : []), ...facts(ROOM, more.has)] : [])
  const inHouse = $derived(detail ? facts(SHARED, detail.shared) : [])

  onMount(() => title?.focus({ preventScroll: true }))
  $effect(() => {
    document.title = `${b.name} | Kost Compass`
    return () => (document.title = 'Kost Compass')
  })

  function pick(i: number) {
    picked = i
    at = 0
    reel?.scrollTo(0, 0)
  }
  /** Arrow keys move between rooms, as in any group of radio buttons. */
  async function arrows(e: KeyboardEvent & { currentTarget: HTMLElement }) {
    const step = { ArrowDown: 1, ArrowRight: 1, ArrowUp: -1, ArrowLeft: -1 }[e.key]
    if (!step) return
    e.preventDefault()
    const now = rows.findIndex((r) => r.i === chosen)
    const group = e.currentTarget
    pick(rows[(now + step + rows.length) % rows.length]!.i)
    await tick()
    group.querySelector<HTMLElement>('[aria-checked="true"]')?.focus()
  }
  const lost = (u: string) => (broken = new Set(broken).add(u))
  async function copy(what: string) {
    try {
      await navigator.clipboard.writeText(what)
      return true
    } catch {
      return false
    }
  }
  async function share() {
    const link = new URL(`?kost=${b.id}`, location.href).href
    if (navigator.share) return void navigator.share({ title: b.name, url: link }).catch(() => {})
    shared = await copy(link)
    setTimeout(() => (shared = false), 1600)
  }
  async function copyText() {
    copied = await copy(text)
    if (!copied) getSelection()?.selectAllChildren(ask!.querySelector('blockquote')!) // the person can copy it by hand
  }
  const outside = (e: MouseEvent & { currentTarget: HTMLDialogElement }) => { if (e.target === e.currentTarget) e.currentTarget.close() }
</script>

{#snippet ic(name: DetailIcon)}<svg viewBox="0 0 24 24" aria-hidden="true">{@html ICONS[name]}</svg>{/snippet}
{#snippet list(items: { icon: DetailIcon; label: string; note: string }[])}
  <ul class="has">{#each items as f}<li>{@render ic(f.icon)}<span>{f.label}{#if f.note}<small>{f.note}</small>{/if}</span></li>{/each}</ul>
{/snippet}
{#snippet thumb(src: string | undefined, icon: DetailIcon)}
  {#if src && !broken.has(src)}<img {src} alt="" loading="lazy" decoding="async" referrerpolicy="no-referrer" onerror={() => lost(src)} />{:else}<span class="blank">{@render ic(icon)}</span>{/if}
{/snippet}
{#snippet option(r: Room, i: number)}
  <button class={['pick', r.state === 'full' && 'out']} role="radio" aria-checked={i === chosen} tabindex={i === chosen ? 0 : -1} onclick={() => pick(i)}>
    {@render thumb(detail?.rooms[i]?.thumb ?? b.photo, 'bed-double')}
    <span><b>{r.name ?? 'Kamar'}</b><small>{[detail?.rooms[i]?.size, detail?.rooms[i]?.has.bed].filter(Boolean).join(', ')}</small></span>
    <span class="pay"><b>{rp(cost(r))}</b><small class={{ gone: r.state === 'full' }}>{STATES[r.state]}</small></span>
  </button>
{/snippet}

<article class="detail">
  <div class="page">
    <div class="over">
      <button class="round" aria-label="Kembali" onclick={onback}>{@render ic('arrow-left')}</button>
      <button class="round share" aria-label={shared ? 'Tautan tersalin' : 'Bagikan'} onclick={share}>{@render ic(shared ? 'check' : 'share-2')}</button>
      <button class="round heart" aria-label="Simpan" aria-pressed={saved} onclick={() => store.toggleSaved(b.id)}><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 20s-7.5-4.6-7.5-10.2A4.3 4.3 0 0 1 12 7.2a4.3 4.3 0 0 1 7.5 2.6C19.5 15.4 12 20 12 20z" /></svg></button>
    </div>

    {#if photos.length}
      <div class="shots">
        <div class={['reel', photos.length < 5 && 'short']} bind:this={reel} onscroll={(e) => (at = Math.round(e.currentTarget.scrollLeft / e.currentTarget.clientWidth))}>
          {#each photos as p, i (p.u)}
            <button aria-label="Foto {i + 1} dari {photos.length}" onclick={() => all?.showModal()}><img src={p.u} alt={p.l ?? ''} loading={i ? 'lazy' : 'eager'} fetchpriority={i ? 'auto' : 'high'} decoding="async" referrerpolicy="no-referrer" onerror={() => lost(p.u)} /></button>
          {/each}
        </div>
        {#if detail}<span class="count"><span class="phone">{Math.min(at + 1, photos.length)}/{photos.length}</span><span class="wide">{photos.length} foto</span></span>{/if}
      </div>
    {:else}<div class="bare"></div>{/if}

    <div class="sheet">
      <header>
        <h1 class={{ long: b.name.length > 44 }} tabindex="-1" bind:this={title}>{b.name}</h1>
        <p>{room.gender ? `Kost ${GENDERS[room.gender].toLowerCase()}${where ? ' di ' : ''}` : ''}{where}</p>
        {#if goal}<p>{distance(km(b, goal))} dari {goal.name === 'Tujuanmu' ? 'tujuanmu' : goal.name}</p>{/if}
      </header>

      <div class="side">
        {#if b.rooms.length > 1}
          <section class="rooms">
            <h2>Pilih kamar</h2>
            <div role="radiogroup" aria-label="Kamar" tabindex="-1" onkeydown={arrows}>{#each rows as r (r.i)}{@render option(r.room, r.i)}{/each}</div>
            {#if rows.length < order.length}<button class="extra" onclick={() => (every = true)}>Lihat {order.length - rows.length} kamar lain {@render ic('chevron-down')}</button>{/if}
          </section>
        {/if}
        <div class="act">
          <p><b>{rp(cost(room))}</b><small>{room.electricity ? 'per bulan, termasuk listrik' : 'per bulan dengan listrik'}</small></p>
          {#if allFull && others.length}<button class="btn" onclick={() => alike?.scrollIntoView({ behavior: 'smooth' })}>Lihat kost mirip</button>
          {:else if room.state === 'full'}<button class="btn" disabled>Kamar penuh</button>
          {:else}<button class="btn" onclick={() => { copied = false; ask?.showModal() }}>Hubungi pemilik</button>{/if}
        </div>
      </div>

      <div class="main">
        {#if others.length}
          <section bind:this={alike}>
            <h2>Penuh. Ini yang mirip di sekitarnya</h2>
            <div class="alike">
              {#each others as o (o.building.id)}
                <button class="pick" onclick={() => onopen(o.building.id)}>{@render thumb(o.building.photo, 'house')}<span><b>{o.building.name}</b><small>{distance(o.km)} dari sini</small><strong>{rp(o.cost)}</strong></span></button>
              {/each}
            </div>
          </section>
        {/if}

        {#if more?.value}
          <section>
            <h2>Nilai kost</h2>
            <div class={['score', lv]}><output>{more.value.total}</output><div><b>{VERDICT[lv]}</b><small>dari 100</small></div></div>
            <ul class="why">
              {#each reasons(more.value, detail?.rating) as r (r.title)}
                <li class={partLevel(r.score)}><b>{r.title}</b><span>{#if r.map}<a href={mapLink} target="_blank" rel="noopener noreferrer">{r.text}</a>{:else}{r.text}{/if}</span><i style:--w="{Math.max(4, r.score)}%"></i></li>
              {/each}
            </ul>
          </section>
        {/if}

        <section>
          <h2>Biaya</h2>
          <dl>
            <div><dt>Sewa</dt><dd>{rp(room.rent)}</dd></div>
            <div><dt>{more?.token && !room.electricity ? 'Listrik token' : 'Listrik'}</dt><dd>{room.electricity ? 'Termasuk' : `±${rp(cost(room) - room.rent)}`}</dd></div>
            <div class="sum"><dt>Per bulan</dt><dd>{rp(cost(room))}</dd></div>
            {#if more?.deposit !== undefined}<div><dt>Deposit</dt><dd>{more.deposit ? rp(more.deposit) : 'Tidak ada'}</dd></div>{/if}
            {#if more?.min_months}<div><dt>Minimal sewa</dt><dd>{more.min_months} bulan</dd></div>{/if}
          </dl>
        </section>

        {#if store.detailFailed}
          <section><h2>Fasilitas dan aturan belum bisa dimuat</h2><button class="btn" onclick={() => store.loadDetail(b.id)}>Coba lagi</button></section>
        {/if}
        {#if inRoom.length || inHouse.length}
          <section>
            <h2>Fasilitas</h2>
            {#if inRoom.length}<h3>Di kamar</h3>{@render list(inRoom)}{/if}
            {#if inHouse.length}<h3>Dipakai bersama</h3>{@render list(inHouse)}{/if}
          </section>
        {/if}
        {#if rules.length}
          <section>
            <h2>Aturan</h2>
            <ul class="rules">{#each rules as [key, [icon, label, limit]] (key)}<li class={{ limit }}>{@render ic(icon)}<div><b>{label}</b>{#if detail!.rules[key]}<small>{detail!.rules[key]}</small>{/if}</div></li>{/each}</ul>
          </section>
        {/if}
        {#if detail?.near.length}
          <section>
            <h2>Sekitar kost</h2>
            <ul class="near">{#each detail.near as [kind, name, m] (kind)}<li>{@render ic(NEAR[kind]![0])}<span>{kind === 'brt' && name ? `Halte ${name}` : (name ?? NEAR[kind]![1])}</span><b>{metres(m)}</b></li>{/each}</ul>
          </section>
        {/if}
      </div>
    </div>
  </div>

  <dialog class="ask-owner" aria-labelledby="ask-title" bind:this={ask} onclick={outside}>
    <div class="head-row"><h2 id="ask-title">Pesan untuk pemilik</h2><button aria-label="Tutup" onclick={() => ask?.close()}>{@render ic('x')}</button></div>
    <blockquote>{text}</blockquote>
    <div class="two">
      <button class="btn" onclick={copyText}>{@render ic(copied ? 'check' : 'copy')}{copied ? 'Tersalin' : 'Salin pesan'}</button>
      <a class="btn line" href={room.url ?? b.url} target="_blank" rel="noopener noreferrer">Buka iklan{more ? ` di ${SOURCES[more.source] ?? 'situsnya'}` : ''}{@render ic('external-link')}</a>
    </div>
  </dialog>

  <dialog class="all" aria-label="Semua foto" bind:this={all} onclick={outside}>
    <div class="head-row"><h2>Semua foto</h2><button aria-label="Tutup" onclick={() => all?.close()}>{@render ic('x')}</button></div>
    <div class="grid">
      {#snippet figures(some: typeof photos)}{#each some as p (p.u)}<img src={p.u} alt={p.l ?? ''} loading="lazy" decoding="async" referrerpolicy="no-referrer" onerror={() => lost(p.u)} />{/each}{/snippet}
      {#if own.length && rest.length}<h3>{room.name ?? 'Kamar'}</h3>{/if}
      {@render figures(own)}
      {#if own.length && rest.length}<h3>Gedung dan area bersama</h3>{/if}
      {@render figures(rest)}
    </div>
  </dialog>
</article>

<style>
  .detail { --good: #08704e; --mid: #9a5b00; --low: #b42635; position: fixed; inset: 0; z-index: 2000; overflow-y: auto; overscroll-behavior: contain; background: #fff; font-size: 15px; line-height: 1.5; transition: opacity 180ms var(--out), transform 180ms var(--out); }
  @starting-style { .detail { opacity: 0; transform: translateY(14px); } }
  .detail svg { width: 22px; height: 22px; stroke-width: 1.7; display: block; }
  h1 { font-size: 26px; line-height: 1.18; font-weight: 800; letter-spacing: -0.028em; text-wrap: balance; outline: 0; }
  h1.long { font-size: 21px; line-height: 1.25; }
  h2 { font-size: 19px; line-height: 1.25; font-weight: 800; letter-spacing: -0.02em; }
  h3 { font-size: 13px; font-weight: 600; color: var(--soft); }
  small { font-weight: 500; }
  .page { position: relative; font-variant-numeric: tabular-nums; }

  .over { position: absolute; z-index: 20; inset: 0 0 auto; display: flex; gap: 8px; padding: calc(12px + env(safe-area-inset-top)) 12px 0; pointer-events: none; }
  .round { pointer-events: auto; width: 44px; height: 44px; border-radius: 50%; display: grid; place-items: center; background: #fff; box-shadow: 0 1px 4px #15211c40; }
  .share { margin-left: auto; }
  .heart[aria-pressed='true'] { color: var(--heart); }
  .heart[aria-pressed='true'] svg { fill: currentColor; }

  .shots { position: relative; background: var(--wash); }
  .reel { display: flex; overflow-x: auto; scroll-snap-type: x mandatory; scrollbar-width: none; aspect-ratio: 5 / 4; }
  .reel button { flex: 0 0 100%; scroll-snap-align: start; scroll-snap-stop: always; }
  .reel button:active { transform: none; }
  .reel img { width: 100%; height: 100%; object-fit: cover; display: block; }
  .count { position: absolute; right: 12px; bottom: 34px; padding: 4px 11px; border-radius: 14px; background: #15211ccc; color: #fff; font-size: 13px; font-weight: 600; pointer-events: none; }
  .wide { display: none; }
  .bare { height: calc(90px + env(safe-area-inset-top)); }

  .sheet { position: relative; z-index: 2; margin-top: -22px; border-radius: 22px 22px 0 0; background: #fff; padding: 22px 20px 116px; }
  header p { color: var(--soft); }
  h1 + p { margin-top: 6px; }
  section { padding-top: 26px; margin-top: 26px; border-top: 1px solid var(--line); }
  section > h2 { margin-bottom: 14px; }

  .pick { display: grid; grid-template-columns: 64px minmax(0, 1fr) auto; gap: 12px; align-items: center; width: 100%; padding: 8px; text-align: left; border-radius: 16px; box-shadow: inset 0 0 0 1px var(--line); transition: box-shadow 160ms var(--out), background-color 160ms, transform 140ms var(--out); }
  .pick + .pick { margin-top: 8px; }
  .pick:active { transform: scale(0.985); }
  .pick img, .blank { width: 64px; height: 64px; border-radius: 10px; object-fit: cover; background: var(--wash); }
  .blank { display: grid; place-items: center; color: var(--soft); }
  .pick b { display: block; font-weight: 700; line-height: 1.3; }
  .pick small { display: block; font-size: 13px; color: var(--soft); }
  .pay { text-align: right; padding-right: 6px; white-space: nowrap; }
  .pick[aria-checked='true'] { background: var(--tint); box-shadow: inset 0 0 0 2px var(--brand); }
  .out b, .out img { opacity: 0.6; }
  .pick .gone { color: var(--low); font-weight: 600; }
  .extra { display: flex; align-items: center; justify-content: center; gap: 6px; width: 100%; min-height: 48px; margin-top: 6px; font-weight: 700; color: var(--brand); }

  .good { --c: var(--good); }
  .mid { --c: #c77a0a; }
  .low { --c: var(--low); }
  .score { display: flex; align-items: center; gap: 16px; margin-bottom: 18px; }
  .score.mid { --c: var(--mid); }
  .score output { font-size: 60px; line-height: 1; font-weight: 800; letter-spacing: -0.05em; color: var(--c); }
  .score b { display: block; font-size: 18px; font-weight: 800; letter-spacing: -0.02em; line-height: 1.25; }
  .score small { font-size: 13px; color: var(--soft); }
  .why { display: grid; gap: 14px; list-style: none; max-width: 500px; }
  .why li { display: grid; grid-template-columns: minmax(0, 1fr) 84px; gap: 1px 14px; align-items: center; }
  .why span { grid-column: 1; font-size: 14px; color: var(--soft); }
  .why i { grid-area: 1 / 2 / 3 / 3; height: 8px; border-radius: 4px; background: #15211c14; overflow: hidden; }
  .why i::after { content: ''; display: block; height: 100%; width: var(--w); border-radius: 4px; background: var(--c); }
  .why a { font-weight: 600; color: var(--brand); text-underline-offset: 3px; }

  dl div { display: flex; justify-content: space-between; gap: 16px; padding: 7px 0; }
  dd { font-weight: 600; text-align: right; }
  dt { color: var(--soft); }
  .sum { border-top: 1px solid var(--line); margin-top: 7px; padding-top: 13px; font-size: 18px; }
  .sum dt, .sum dd { font-weight: 800; color: var(--ink); letter-spacing: -0.02em; }
  .sum + div { margin-top: 12px; }

  .has { list-style: none; display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 14px 16px; margin: 12px 0 24px; }
  .has:last-child { margin-bottom: 0; }
  .has li { display: flex; gap: 11px; align-items: flex-start; line-height: 1.35; }
  .has svg { color: var(--brand); }
  .has small { display: block; font-size: 13px; color: var(--soft); }
  .rules { list-style: none; display: grid; gap: 14px; }
  .rules li { display: flex; gap: 12px; }
  .rules svg { color: var(--soft); }
  .limit svg { color: var(--low); }
  .rules b { font-weight: 600; display: block; }
  .rules small { font-size: 14px; color: var(--soft); display: block; text-wrap: pretty; }
  .near { list-style: none; }
  .near li { display: flex; align-items: center; gap: 12px; padding: 9px 0; }
  .near svg { color: var(--soft); }
  .near span { flex: 1; min-width: 0; }
  .near b { white-space: nowrap; }

  .alike { display: grid; gap: 8px; }
  .alike .pick { grid-template-columns: 84px minmax(0, 1fr); margin: 0; }
  .alike .pick :is(img, .blank) { width: 84px; height: 84px; }
  .alike strong { display: block; font-weight: 800; letter-spacing: -0.02em; margin-top: 3px; }

  .act { position: fixed; z-index: 30; inset: auto 0 0; display: flex; align-items: center; gap: 12px; padding: 12px 20px calc(12px + env(safe-area-inset-bottom)); background: #fff; border-top: 1px solid var(--line); }
  .act p { flex: 1; min-width: 0; line-height: 1.25; }
  .act b { font-size: 21px; font-weight: 800; letter-spacing: -0.03em; }
  .act small { display: block; font-size: 13px; color: var(--soft); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .btn { display: inline-flex; align-items: center; justify-content: center; gap: 8px; min-height: 50px; padding: 0 20px; border-radius: 14px; white-space: nowrap; }
  .btn:disabled { background: #e6ebe8; color: var(--soft); cursor: default; transform: none; }
  .detail .btn svg { width: 19px; height: 19px; }
  .line { background: #fff; color: var(--brand); box-shadow: inset 0 0 0 1.5px var(--brand); }

  dialog { border: 0; color: inherit; background: #fff; }
  dialog::backdrop { background: #15211c73; }
  .head-row { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
  .head-row button { width: 44px; height: 44px; margin: -8px -10px -8px 0; display: grid; place-items: center; }
  .ask-owner { position: fixed; inset: auto 0 0; width: 100%; max-width: none; border-radius: 22px 22px 0 0; padding: 22px 20px calc(20px + env(safe-area-inset-bottom)); transition: transform 280ms var(--drawer); }
  @starting-style { .ask-owner[open] { transform: translateY(100%); } }
  blockquote { margin: 14px 0 16px; padding: 14px 16px; border-radius: 4px 18px 18px 18px; background: var(--tint); text-wrap: pretty; user-select: text; }
  .two { display: grid; gap: 8px; }
  .all { width: 100%; max-width: none; height: 100%; max-height: none; overflow: auto; overscroll-behavior: contain; }
  .all .head-row { position: sticky; top: 0; z-index: 2; background: #fff; padding: calc(14px + env(safe-area-inset-top)) 20px 14px; }
  .grid { display: grid; gap: 6px; padding-bottom: 24px; }
  .grid img { width: 100%; display: block; min-height: 160px; background: var(--wash); }
  .grid h3 { padding: 14px 20px 4px; font-size: 15px; font-weight: 700; color: var(--ink); }

  @media (hover: hover) { .pick:hover { box-shadow: inset 0 0 0 1px #9fb1a8; } .pick[aria-checked='true']:hover { box-shadow: inset 0 0 0 2px var(--brand); } }

  @media (min-width: 900px) {
    h1 { font-size: 34px; }
    h1.long { font-size: 27px; }
    h2 { font-size: 21px; }
    .page { max-width: 1128px; margin: 0 auto; padding: 84px 24px 80px; }
    .over { inset: 20px 24px auto; padding: 0; }
    .round { box-shadow: inset 0 0 0 1px var(--line); }
    .shots { background: none; }
    .reel { display: grid; grid-template: 1fr 1fr / 2fr 1fr 1fr; gap: 8px; aspect-ratio: auto; height: 420px; border-radius: 20px; overflow: hidden; }
    .reel button { min-height: 0; background: var(--wash); }
    .reel button:nth-child(n + 6) { display: none; }
    .reel button:first-child { grid-row: 1 / 3; }
    .reel.short { grid-template: 1fr / repeat(auto-fit, minmax(0, 1fr)); grid-auto-flow: column; grid-auto-columns: minmax(0, 1fr); grid-template-columns: none; }
    .reel.short button:first-child { grid-row: auto; }
    .count { bottom: 16px; right: 16px; }
    .phone { display: none; }
    .wide { display: inline; }
    .bare { display: none; }
    .sheet { margin: 28px 0 0; padding: 0; border-radius: 0; display: grid; grid-template-columns: minmax(0, 1fr) 380px; gap: 0 56px; align-items: start; }
    .side { grid-column: 2; grid-row: 1 / 3; position: sticky; top: 24px; border-radius: 20px; box-shadow: 0 0 0 1px var(--line), 0 10px 32px #15211c14; padding: 20px; max-height: calc(100vh - 48px); overflow: auto; }
    .rooms { border: 0; margin: 0 0 18px; padding: 0; }
    .main { grid-column: 1; }
    .act { position: static; padding: 0; border: 0; }
    .rooms + .act { padding-top: 18px; border-top: 1px solid var(--line); }
    .has { grid-template-columns: repeat(3, minmax(0, 1fr)); }
    .rules { grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 18px 32px; }
    .near { columns: 2; column-gap: 40px; }
    .near li { break-inside: avoid; }
    .alike { grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 14px; }
    .alike .pick { grid-template-columns: 1fr; align-content: start; }
    .alike .pick :is(img, .blank) { width: 100%; height: 130px; }
    .ask-owner { inset: 0; margin: auto; width: 460px; height: fit-content; border-radius: 22px; padding: 24px; }
    @starting-style { .ask-owner[open] { transform: translateY(12px); } }
    .all { width: min(1000px, 94%); height: 92%; margin: auto; border-radius: 20px; }
    .grid { grid-template-columns: 1fr 1fr; gap: 8px; padding: 0 20px 24px; }
    .grid img { height: 340px; object-fit: cover; border-radius: 10px; }
    .grid h3 { grid-column: 1 / -1; padding: 14px 0 0; }
  }
  @media (prefers-reduced-motion: reduce) { .detail, .pick, .ask-owner { transition-duration: 1ms; } }
</style>
