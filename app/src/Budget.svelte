<script lang="ts">
  import { rp } from './lib/fit.ts'
  import { store } from './lib/store.svelte.ts'

  const TOP = 10_000_000
  const value = $derived(store.choice.budget ?? TOP)
</script>

<output class="budget">{store.choice.budget === null ? 'Tanpa batas' : `Maks. ${rp(value)}`}</output>
<input type="range" min="1000000" max={TOP} step="100000" {value} style:--at="{((value - 1e6) / (TOP - 1e6)) * 100}%"
  aria-label="Budget paling tinggi per bulan" aria-valuetext={store.choice.budget === null ? 'Tanpa batas' : rp(value)}
  oninput={(e) => { const n = +e.currentTarget.value; store.set({ budget: n >= TOP ? null : n }) }} />
