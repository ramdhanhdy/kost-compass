<script lang="ts">
  import Card from './Card.svelte'
  import { loosen, type Fit, type State } from './lib/fit.ts'
  import { store } from './lib/store.svelte.ts'

  let { onopen, onwiden }: { onopen: (id: string) => void; onwiden: () => void } = $props()

  const PAGE = 5
  const HEADS: Record<State, string> = { available: '', unknown: 'Tanyakan dulu ketersediaannya', full: 'Sedang penuh' }
  type Row = { key: string; head: string; note: string } | { key: string; fit: Fit }

  let shown = $state(PAGE)
  let host = $state<HTMLElement>()
  let scrolled = false

  const rows = $derived.by(() => {
    const out: Row[] = []
    for (const state of ['available', 'unknown', 'full'] as const) {
      const some = store.here.filter((f) => f.state === state)
      if (some.length && HEADS[state]) out.push({ key: state, head: HEADS[state], note: `${some.length} kost` })
      for (const fit of some) out.push({ key: fit.building.id, fit })
    }
    if (store.unplaced.length) {
      out.push({ key: 'unplaced', head: 'Lokasi belum pasti', note: `Tidak tampil di peta${store.choice.goal ? ', biaya perjalanan belum dihitung' : ''}` })
      for (const fit of store.unplaced) out.push({ key: fit.building.id, fit })
    }
    return out
  })
  const ideas = $derived.by(() => (store.here.length || !store.listings ? [] : loosen(store.buildings, store.choice)))

  // A new set of answers starts at the top, with only the cards that can be seen.
  $effect.pre(() => {
    void [store.choice, store.onlySaved, store.nearest, store.view]
    shown = PAGE
    if (scrolled) host?.scrollTo(0, 0) // asking for the position would force a layout every time
    scrolled = false
  })

  function more(node: HTMLElement) {
    const watch = new IntersectionObserver((seen) => { if (seen.some((s) => s.isIntersecting)) shown += PAGE }, { root: host, rootMargin: '400px 0px' })
    watch.observe(node)
    return () => watch.disconnect()
  }
  const hover = (e: PointerEvent) => {
    if (e.pointerType === 'mouse') store.hovered = (e.target as Element).closest<HTMLElement>('.card')?.dataset.id ?? null
  }
</script>

<div class="list" bind:this={host} onscroll={() => (scrolled = true)} onpointerover={hover} onpointerleave={() => (store.hovered = null)} role="presentation">
  {#if store.failed}
    <div class="empty"><h2>Daftar kost belum bisa dimuat</h2><p>Periksa koneksimu, lalu coba lagi.</p><button class="btn" onclick={() => store.load()}>Coba lagi</button></div>
  {:else if store.listings && !store.here.length}
    <div class="empty">
      <h2>{store.onlySaved && !store.saved.size ? 'Belum ada kost tersimpan' : 'Belum ada yang cocok di area ini'}</h2>
      <p>{store.onlySaved && !store.saved.size ? 'Ketuk tanda hati di kost yang kamu suka.' : ideas.length || store.pinned.length ? 'Coba salah satu:' : 'Coba ubah pilihanmu.'}</p>
      {#if store.pinned.length}<button class="fix" onclick={onwiden}>Lihat area yang lebih luas<b>{store.pinned.length} kost</b></button>{/if}
      {#if !store.pinned.length}
        {#each ideas as idea}<button class="fix" onclick={() => store.set(idea.change)}>{idea.label}<b>{idea.count} kost</b></button>{/each}
      {/if}
    </div>
  {/if}
  {#each rows.slice(0, shown) as row (row.key)}
    {#if 'fit' in row}<Card fit={row.fit} onopen={() => onopen(row.fit.building.id)} />
    {:else}<div class="sub"><h2>{row.head}</h2><p>{row.note}</p></div>{/if}
  {/each}
  {#if shown < rows.length}{#key shown}<div {@attach more} class="more"></div>{/key}{/if}
</div>
