<script lang="ts">
  import { onMount, tick, untrack } from 'svelte'
  import Budget from './Budget.svelte'
  import Card from './Card.svelte'
  import Icon from './Icon.svelte'
  import List from './List.svelte'
  import Start from './Start.svelte'
  import Where from './Where.svelte'
  import Who from './Who.svelte'
  import { GENDERS, WALK_M, rp } from './lib/fit.ts'
  import type { KostMap } from './lib/map.ts'
  import type DetailPage from './Detail.svelte'
  import type SavedPage from './Saved.svelte'
  import { store } from './lib/store.svelte.ts'

  type Pop = 'money' | 'who' | 'more'
  type Stop = 'full' | 'mid' | 'low'

  let map = $state.raw<KostMap | null>(null)
  let mapHost = $state<HTMLElement>()
  let main = $state<HTMLElement>()
  let panel = $state<HTMLElement>()
  let bar = $state<HTMLElement>()
  let pop = $state<Pop | null>(null)
  let popLeft = $state(0)
  let picking = $state(false)
  let stop = $state<Stop>('mid')
  let phone = $state(false)
  let height = $state(0)
  let leaving = $state(false)
  let Detail = $state.raw<typeof DetailPage | null>(null)
  let Saved = $state.raw<typeof SavedPage | null>(null)

  const c = $derived(store.choice)
  const extras = $derived(Number(c.bath) + Number(c.walk) + Number(c.full))
  const stops = $derived<Record<Stop, number>>({ full: 118, mid: Math.round(height * 0.5), low: height - 92 })
  const sheet = $derived(store.open || picking ? height + 20 : stops[stop])

  // ---- Map: its code waits in the background, its images start once we know where to look.
  const mapCode = () => import('./lib/map.ts')
  let looking = $state(false) // nothing behind the questions loads before there is somewhere to look
  async function startMap() {
    if (looking) return
    looking = true
    const { KostMap } = await mapCode()
    await tick()
    map = new KostMap(mapHost!, () => (phone ? { top: 104, bottom: height - (stop === 'full' ? stops.mid : stops[stop]) } : { top: 0, bottom: 0 }), {
      move: (box) => (store.view = box),
      pick: (id) => { if (!picking) open(id) },
      press: (p) => {
        if (picking) { picking = false; stop = 'mid'; store.goTo({ name: 'Tujuanmu', ...p }) }
        else store.selected = null
      },
    })
  }
  $effect(() => map?.setGoal(c.goal))
  $effect(() => {
    const go = store.target
    if (map && go) untrack(() => map!.moveTo(go.point, go.zoom))
  })
  let frame = 0
  let later: ReturnType<typeof setTimeout> | undefined
  $effect(() => {
    const [m, list, look] = [map, store.matches, { selected: store.selected, hovered: store.hovered, saved: store.saved }]
    void store.view
    if (!m) return
    // The list answers first; pins follow right after that frame is on screen.
    cancelAnimationFrame(frame)
    clearTimeout(later)
    frame = requestAnimationFrame(() => (later = setTimeout(() => m.draw(list, look))))
  })

  onMount(() => {
    const measure = () => { phone = innerWidth <= 760; height = main!.clientHeight; map?.resize() }
    measure()
    addEventListener('resize', measure)
    const idle = globalThis.requestIdleCallback ?? ((run: () => void) => setTimeout(run, 200))
    store.load().then(() => {
      const asked = spot()
      const b = store.listings?.buildings.find((x) => x.id === asked.page)
      turnTo(asked)
      if (b) store.target = { point: b, zoom: 15 }
      else if (store.started && c.goal) store.target = { point: c.goal, zoom: 13.5 }
      if (store.started) startMap()
      else idle(() => mapCode())
      idle(() => { pageCode(); savedCode() })
    })
    addEventListener('popstate', followAddress)
    return () => { removeEventListener('resize', measure); removeEventListener('popstate', followAddress) }
  })

  let first = true
  $effect(() => {
    void [store.choice, store.saved, store.started]
    if (first) first = false
    else untrack(() => store.remember())
  })

  function finish() {
    startMap()
    leaving = true
    store.started = true
    setTimeout(() => (leaving = false), 480)
  }
  function open(id: string) {
    store.selected = id
    store.loadDetail(id)
  }

  // ---- Pages over the map: one kost, or the saved ones. What is underneath stays, so going back finds it where it was.
  type Spot = { page: string | null; list: string | null }
  const pageCode = async () => (Detail ??= (await import('./Detail.svelte')).default)
  const savedCode = async () => (Saved ??= (await import('./Saved.svelte')).default)
  const openers: (Element | null)[] = []
  /** Our own steps are kept with the history entry; a link only has its address. */
  function spot(): Spot {
    if (history.state?.inside) return history.state
    const asked = new URLSearchParams(location.search)
    return { page: asked.get('kost'), list: asked.get('simpanan') }
  }
  function turnTo({ page, list }: Spot) {
    store.list = list
    store.page = store.listings?.buildings.some((b) => b.id === page) ? page : null
    if (list !== null) savedCode()
    if (store.page) { store.loadDetail(store.page); pageCode() }
  }
  function go(to: Spot, address: string) {
    openers.push(document.activeElement)
    const state = { inside: true, ...to }
    try {
      history.pushState(state, '', address)
    } catch {
      history.pushState(state, '') // a file opened from a phone's storage may not change its address
    }
    turnTo(to)
  }
  const openPage = (id: string) => go({ page: id, list: store.list }, `?kost=${id}`)
  const openSaved = () => { store.selected = null; go({ page: null, list: '' }, '?simpanan') }
  function back() {
    if (history.state?.inside) return history.back()
    history.replaceState(null, '', location.pathname) // opened from a link: there is no earlier page of ours
    followAddress()
  }
  function followAddress() {
    turnTo(spot())
    const from = openers.pop() as HTMLElement | null | undefined
    tick().then(() => from?.focus?.({ preventScroll: true }))
  }
  async function showSaved() {
    store.onlySaved = true
    back()
    if (!looking) await startMap()
    setTimeout(widen, 60) // after the page has closed and the list has changed
  }
  function widen() {
    const points = store.matches.map((f) => f.building)
    if (map && points.length) map.showAll(points)
  }

  // ---- Choices
  async function show(name: Pop, from: HTMLElement) {
    pop = pop === name ? null : name
    popLeft = Math.min(from.getBoundingClientRect().left, innerWidth - 360)
    await tick()
    if (pop) bar?.querySelector<HTMLElement>('#pop button, #pop input')?.focus({ preventScroll: true })
  }
  function reset() {
    if (pop === 'money') store.set({ budget: null })
    if (pop === 'who') store.set({ who: [] })
    if (pop === 'more') store.set({ bath: false, walk: false, full: false })
  }
  const RESET: Record<Pop, string> = { money: 'Hapus batas', who: 'Hapus pilihan', more: 'Hapus filter' }
  const SWITCHES = [
    { key: 'bath', label: 'Kamar mandi dalam', note: '' },
    { key: 'walk', label: 'Dekat stasiun atau halte', note: `Paling jauh ${WALK_M} m` },
    { key: 'full', label: 'Tampilkan yang penuh', note: '' },
  ] as const

  // ---- Sheet: follows the finger, then settles where the flick was going.
  let drag: { from: number; y: number; at: number; speed: number; last: [number, number] } | null = null
  function down(e: PointerEvent & { currentTarget: HTMLElement }) {
    if (!phone || (e.target as Element).closest('button')) return
    e.currentTarget.setPointerCapture(e.pointerId)
    const from = new DOMMatrix(getComputedStyle(panel!).transform).m42
    drag = { from, y: e.clientY, at: from, speed: 0, last: [e.clientY, e.timeStamp] }
    panel!.classList.add('drag')
  }
  function moved(e: PointerEvent) {
    if (!drag) return
    drag.at = drag.from + e.clientY - drag.y
    if (drag.at < stops.full) drag.at = stops.full - (stops.full - drag.at) * 0.3
    panel!.style.transform = `translateY(${drag.at}px)`
    const dt = e.timeStamp - drag.last[1]
    if (dt > 0) drag.speed = (e.clientY - drag.last[0]) / dt
    drag.last = [e.clientY, e.timeStamp]
  }
  function up(e: PointerEvent) {
    if (!drag) return
    const { at, speed, y } = drag
    drag = null
    panel!.classList.remove('drag')
    if (Math.abs(e.clientY - y) < 5) stop = stop === 'mid' ? 'full' : 'mid'
    else {
      const aim = at + speed * 180
      stop = (Object.keys(stops) as Stop[]).sort((a, b) => Math.abs(stops[a] - aim) - Math.abs(stops[b] - aim))[0]!
    }
    panel!.style.transform = `translateY(${stops[stop]}px)`
    if (map) store.view = map.box()
  }
</script>

<svelte:document
  onpointerdown={(e) => { if (pop && !(e.target as Element).closest('#pop, [data-pop]')) pop = null }}
  onkeydown={(e) => { if (e.key !== 'Escape' || document.querySelector('dialog[open]')) return; if (store.page || store.list !== null) back(); else { pop = null; picking = false; store.selected = null } }} />

{#if !store.started || leaving}
  <div class={{ leaving }}><Start onplace={startMap} onfinish={finish} /></div>
{/if}

{#if store.shown && Detail}
  {#key store.shown.id}<Detail building={store.shown} onback={back} onopen={openPage} />{/key}
{/if}
{#if store.list !== null && Saved}<Saved onback={back} onmap={showSaved} onopen={openPage} />{/if}

<div class="app" inert={!store.started || store.page !== null || store.list !== null}>
  <header class="bar" bind:this={bar}>
    <div class="logo">Kost Compass</div>
    <Where onpoint={() => { picking = true; store.selected = null }} onchoose={() => (stop = 'mid')} />
    <div class="chips">
      <button class={['chip', c.budget !== null && 'on']} data-pop aria-expanded={pop === 'money'} onclick={(e) => show('money', e.currentTarget)}>{c.budget === null ? 'Budget' : `Maks. ${rp(c.budget)}`}</button>
      <button class={['chip', c.who.length > 0 && 'on']} data-pop aria-expanded={pop === 'who'} onclick={(e) => show('who', e.currentTarget)}>{c.who.map((g) => GENDERS[g]).join(', ') || 'Jenis kost'}</button>
      <button class={['chip', extras > 0 && 'on']} data-pop aria-expanded={pop === 'more'} onclick={(e) => show('more', e.currentTarget)}><Icon name="sliders" />Filter{extras ? ` (${extras})` : ''}</button>
      <button class={['chip saved', store.onlySaved && 'on']} aria-label="Tersimpan, {store.saved.size}" onclick={openSaved}><Icon name="heart" /><span class="word">Tersimpan</span>{store.saved.size || ''}</button>
    </div>
    {#if pop}
      <div class="pop" id="pop" role="dialog" aria-label="Pilihan" style:left="{popLeft}px">
        {#if pop === 'money'}
          <h2>Budget per bulan</h2><Budget />
        {:else if pop === 'who'}
          <h2>Jenis kost</h2><p>Boleh pilih lebih dari satu</p><Who />
        {:else}
          <h2>Filter</h2>
          {#each SWITCHES as s}
            <button class="row" role="switch" aria-checked={c[s.key]} onclick={() => store.set({ [s.key]: !c[s.key] })}><span>{s.label}{#if s.note}<small>{s.note}</small>{/if}</span><i class="sw"></i></button>
          {/each}
        {/if}
        <div class="end"><button class="btn ghost" onclick={reset}>{RESET[pop]}</button><button class="btn" onclick={() => (pop = null)}>Lihat {store.matches.length} kost</button></div>
      </div>
    {/if}
  </header>

  <main bind:this={main}>
    <section class="panel" bind:this={panel} aria-label="Daftar kost" style:transform={phone ? `translateY(${sheet}px)` : null}>
      <div class="grab" onpointerdown={down} onpointermove={moved} onpointerup={up} onpointercancel={up} role="presentation">
        <div class="head">
          <div>
            <h1 aria-live="polite">{store.listings ? `${store.matches.length} kost ${store.onlySaved ? 'tersimpan' : 'cocok'}` : 'Memuat kost'}</h1>
            <p>{store.here.length} di area peta ini</p>
          </div>
          {#if store.onlySaved}<button class="sort" onclick={() => (store.onlySaved = false)}>Tampilkan semua</button>
          {:else if c.goal && store.here.length}<button class="sort" onclick={() => (store.nearest = !store.nearest)}>Urut: {store.nearest ? 'terdekat' : 'termurah'}</button>{/if}
        </div>
      </div>
      {#if looking}<List onopen={openPage} onwiden={widen} />{/if}
    </section>
    <div class="map" bind:this={mapHost} role="region" aria-label="Peta kost"></div>
    {#if picking}<div class="hint">Ketuk lokasi tujuanmu di peta <button onclick={() => (picking = false)}>Batal</button></div>{/if}
    {#if store.open}
      {#key store.open.building.id}
        <aside class="peek" aria-label="Kost terpilih">
          <Card fit={store.open} onopen={() => openPage(store.open!.building.id)} />
          <button class="btn" onclick={() => openPage(store.open!.building.id)}>Lihat detail</button>
        </aside>
      {/key}
    {/if}
  </main>
</div>
