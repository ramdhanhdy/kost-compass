<script lang="ts">
  import Icon from './Icon.svelte'
  import { suggest, type Suggestion } from './lib/fit.ts'
  import { store } from './lib/store.svelte.ts'

  let { onpoint, onchoose }: { onpoint: () => void; onchoose: () => void } = $props()

  let open = $state(false)
  let typed = $state('')
  let box = $state<HTMLElement>()
  let input = $state<HTMLInputElement>()
  const current = $derived(store.choice.goal?.name ?? store.area ?? '')
  const groups = $derived(open && store.listings ? suggest(store.listings, typed) : [])

  function close() {
    open = false
    typed = ''
    input?.blur()
  }
  function choose(item: Suggestion) {
    if (item.kind === 'goal') store.goTo({ name: item.name, lat: item.lat, lon: item.lon })
    else store.goArea(item)
    close()
    onchoose()
  }
</script>

<svelte:document onpointerdown={(e) => { if (open && !box?.contains(e.target as Node)) close() }} />

<div class="search" bind:this={box}>
  <label class="field"><Icon name="search" />
    <input bind:this={input} value={open ? typed : current} autocomplete="off" placeholder={current || 'Kantor, kampus, stasiun, atau area'} aria-label="Cari tujuan atau area"
      onfocus={() => { open = true; typed = '' }} oninput={(e) => (typed = e.currentTarget.value)}
      onkeydown={(e) => { const first = groups[0]?.items[0]; if (e.key === 'Enter' && typed.trim() && first) choose(first); if (e.key === 'Escape') close() }} />
    {#if current && !open}<button class="icon" aria-label="Hapus tujuan" onclick={(e) => { e.preventDefault(); store.goTo(null) }}><Icon name="close" /></button>{/if}
  </label>
  {#if open}
    <div class="pop sug">
      <button onclick={() => { close(); onpoint() }}><Icon name="pin" />Pilih tujuan di peta</button>
      {#each groups as group}
        <h3>{group.title}</h3>
        {#each group.items as item}
          <button onclick={() => choose(item)}><Icon name={item.kind === 'area' ? 'area' : group.title === 'Stasiun' ? 'train' : 'pin'} />{item.name}<small>{item.note ?? ''}</small></button>
        {/each}
      {:else}<h3>Tidak ditemukan. Pilih titiknya di peta.</h3>{/each}
    </div>
  {/if}
</div>
