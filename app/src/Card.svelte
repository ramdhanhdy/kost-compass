<script lang="ts">
  import Icon from './Icon.svelte'
  import { GENDERS, distance, rp, short, type Fit } from './lib/fit.ts'
  import { store } from './lib/store.svelte.ts'

  let { fit, onopen }: { fit: Fit; onopen?: () => void } = $props()

  let broken = $state(false)
  const b = $derived(fit.building)
  const saved = $derived(store.saved.has(b.id))
  const kinds = $derived([...new Set(b.rooms.map((r) => r.gender).filter((g) => g !== undefined))])
  const place = $derived([kinds.length === 1 && `Kost ${GENDERS[kinds[0]!].toLowerCase()}`, b.area].filter(Boolean).join(', '))
  const parts = $derived(fit.electricity ? `Sewa ${rp(fit.room.rent)} + listrik ±${short(fit.electricity)}` : 'Termasuk listrik')
</script>

<article onpointerdown={() => onopen && store.loadDetail(b.id)} class={['card', (store.selected === b.id || store.hovered === b.id) && 'on']} data-id={b.id}>
  {#if b.photo && !broken}
    <img class="photo" src={b.photo} alt="" width="128" height="128" loading="lazy" decoding="async" referrerpolicy="no-referrer" onerror={() => (broken = true)} />
  {:else}
    <div class="photo none"><Icon name="home" />Belum ada foto</div>
  {/if}
  <div class="body">
    {#if onopen}<button class="name" onclick={onopen}>{b.name}</button>{:else}<h2 class="name">{b.name}</h2>{/if}
    <p class="area">{place}</p>
    <p class="cost">{rp(fit.cost)}<small> /bulan</small></p>
    <p class="parts">{parts}</p>
    <p class="facts">
      {#if fit.away !== null}<span>{distance(fit.away)} dari {store.choice.goal?.name === 'Tujuanmu' ? 'tujuanmu' : store.choice.goal?.name}</span>{/if}
      {#if fit.state === 'available'}<span>{fit.free} tipe kamar tersedia</span>
      {:else if fit.state === 'unknown'}<span class="ask">Tanya ketersediaan</span>
      {:else}<span class="full">Penuh</span>{/if}
    </p>
  </div>
  <button class="love" aria-pressed={saved} aria-label="Simpan {b.name}" onclick={() => store.toggleSaved(b.id)}><Icon name="heart" /></button>
</article>
