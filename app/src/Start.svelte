<script lang="ts">
  import { tick } from 'svelte'
  import Budget from './Budget.svelte'
  import Icon from './Icon.svelte'
  import Scene from './Scene.svelte'
  import Who from './Who.svelte'
  import { MODES, suggest, type Suggestion } from './lib/fit.ts'
  import { store } from './lib/store.svelte.ts'

  let { onplace, onfinish }: { onplace: () => void; onfinish: () => void } = $props()

  let step = $state(1)
  let typed = $state('')
  let title = $state<HTMLElement>()
  const total = $derived(store.listings?.buildings.length ?? 0)
  const count = $derived(store.matches.length)
  const groups = $derived(store.listings ? suggest(store.listings, typed) : [])
  const popular = $derived(store.listings?.places.slice(0, 5) ?? [])

  async function show(next: number) {
    if (next === 2 && step === 1) {
      onplace()
      if (store.choice.budget === null) store.set({ budget: 3_000_000 })
    }
    step = next
    await tick()
    title?.focus({ preventScroll: true })
  }
  function choose(place: Suggestion | null) {
    typed = ''
    if (!place) store.goTo(null)
    else if (place.kind === 'goal') store.goTo({ name: place.name, lat: place.lat, lon: place.lon })
    else store.goArea(place)
    show(2)
  }
  function skip() {
    if (step === 2) store.set({ budget: null })
    onfinish()
  }
</script>

<div class="start" data-step={step}>
  <Scene {step} share={total ? count / total : 0} />
  <header>
    {#if step > 1}<button class="round" aria-label="Kembali" onclick={() => show(step - 1)}><Icon name="back" /></button>{/if}
    <span class="brand">Kost Compass</span>
    <button class="skip" onclick={skip}>Lewati</button>
  </header>

  {#key step}
    <section>
      <p class="where">{step} dari 3</p>
      {#if step === 1}
        <h1 tabindex="-1" bind:this={title}>Mau ke mana tiap hari?</h1>
        <p class="why">Supaya ongkos dan waktu jalan ikut dihitung.</p>
        <label class="field"><Icon name="search" />
          <input bind:value={typed} autocomplete="off" placeholder="Kantor, kampus, stasiun, atau area" aria-label="Cari tujuan atau area"
            onkeydown={(e) => { const first = groups[0]?.items[0]; if (e.key === 'Enter' && typed.trim() && first) choose(first) }} />
        </label>
        {#if typed.trim()}
          <div class="found">
            {#each groups as group}
              {#each group.items as item}
                <button onclick={() => choose(item)}><Icon name={item.kind === 'area' ? 'area' : group.title === 'Stasiun' ? 'train' : 'pin'} />{item.name}<small>{item.note ?? ''}</small></button>
              {/each}
            {:else}
              <p>Belum ada di daftar. Lanjut dulu, nanti titiknya bisa dipilih di peta.</p>
            {/each}
          </div>
        {:else}
          <div class="quick">
            {#each popular as place}<button onclick={() => choose({ ...place, kind: 'goal' })}>{place.name}</button>{/each}
          </div>
        {/if}
        <button class="quiet" onclick={() => choose(null)}>Belum tahu</button>
      {:else if step === 2}
        <h1 tabindex="-1" bind:this={title}>Budget sebulan berapa?</h1>
        <p class="why">Sudah termasuk listrik{store.choice.goal ? ` dan ${MODES[store.choice.mode].by} ke ${store.choice.goal.name}, ${store.choice.days} hari` : ''}.</p>
        <Budget />
        <p class="count" aria-live="polite">{count ? `${count} kost cocok` : 'Belum ada yang cocok'}</p>
        <button class="main" onclick={() => show(3)}>Lanjut</button>
      {:else}
        <h1 tabindex="-1" bind:this={title}>Kost untuk siapa?</h1>
        <p class="why">Boleh pilih lebih dari satu. Kosongkan kalau semua boleh.</p>
        <Who />
        <button class="main" onclick={onfinish}>{count ? `Lihat ${count} kost` : 'Lihat peta'}</button>
      {/if}
    </section>
  {/key}
</div>

<style>
  .start { position: fixed; inset: 0; z-index: 3000; display: flex; flex-direction: column; color: var(--ink); overflow: hidden; }
  header { position: relative; display: flex; align-items: center; gap: 6px; padding: calc(12px + env(safe-area-inset-top)) 20px 0; min-height: 60px; }
  .brand { font-weight: 800; font-size: 17px; letter-spacing: -0.02em; }
  .round { width: 44px; height: 44px; display: grid; place-items: center; margin-left: -12px; border-radius: 50%; }
  .skip { margin-left: auto; min-height: 44px; padding: 0 12px; margin-right: -12px; font-weight: 600; }
  section { position: relative; width: min(520px, 100%); margin: 0 auto; padding: clamp(20px, 9vh, 104px) 20px 0; }
  .where { font-weight: 600; font-size: 14px; }
  h1 { font-size: clamp(32px, 8.6vw, 46px); line-height: 1.08; letter-spacing: -0.03em; word-spacing: 0.1em; font-weight: 800; margin: 6px 0 10px; outline: 0; text-wrap: balance; }
  .why { font-size: 16px; margin-bottom: 26px; max-width: 40ch; }
  .field { height: 58px; border: 0; border-radius: 18px; font-size: 16px; box-shadow: 0 1px 2px #15211c1a, 0 10px 30px #15211c1f; color: var(--ink); }
  .quick { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 14px; }
  .quick button { min-height: 44px; padding: 0 16px; border-radius: 22px; background: #ffffffb8; font-weight: 600; }
  .found { margin-top: 8px; padding: 6px; border-radius: 18px; background: #fff; box-shadow: 0 10px 30px #15211c1f; max-height: 38vh; overflow: auto; }
  .found button { display: flex; align-items: center; gap: 12px; width: 100%; min-height: 48px; padding: 0 12px; border-radius: 12px; text-align: left; font-weight: 600; }
  .found small { margin-left: auto; color: var(--soft); font-weight: 500; font-size: 13px; }
  .found p { padding: 12px; }
  .quiet { min-height: 48px; margin-top: 10px; font-weight: 700; text-decoration: underline; text-underline-offset: 4px; text-decoration-thickness: 1.5px; }
  .main { width: 100%; min-height: 58px; border-radius: 18px; background: var(--brand); color: #fff; font-weight: 700; font-size: 17px; }
  .count { margin: 14px 0 22px; font-size: 17px; font-weight: 700; }
  .start :global(.budget) { display: block; font-size: clamp(34px, 9.6vw, 50px); font-weight: 800; letter-spacing: -0.03em; word-spacing: 0.1em; line-height: 1.1; margin-bottom: 12px; }
  .start :global(.options) { gap: 10px; margin-bottom: 14px; }
  .start :global(.options button) { min-height: 72px; border: 0; border-radius: 18px; font-size: 17px; background: #ffffff24; color: #fff; }
  .start :global(.options button[aria-pressed='true']) { background: #fff; color: var(--ink); }
  [data-step='3'] { color: #fff; }
  [data-step='3'] .main { background: #ffd98a; color: #1c2a25; }
  .start header, section { transition: color 500ms ease; }
  section > :global(*) { animation: rise 460ms cubic-bezier(0.23, 1, 0.32, 1) backwards; }
  section > :global(:nth-child(3)) { animation-delay: 50ms; }
  section > :global(:nth-child(4)) { animation-delay: 100ms; }
  section > :global(:nth-child(n + 5)) { animation-delay: 150ms; }
  @keyframes rise { from { opacity: 0; transform: translateY(12px); } }
  @media (prefers-reduced-motion: reduce) { section > :global(*) { animation: none; } }
  @media (hover: hover) { .quick button:hover { background: #fff; } .found button:hover { background: var(--wash); } }
  @media (max-height: 620px) { section { padding-top: 8px; } .why { margin-bottom: 14px; } }
</style>
