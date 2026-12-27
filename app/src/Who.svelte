<script lang="ts">
  import { GENDERS, type Gender } from './lib/fit.ts'
  import { store } from './lib/store.svelte.ts'

  function toggle(g: Gender) {
    const who = store.choice.who
    store.set({ who: who.includes(g) ? who.filter((x) => x !== g) : [...who, g] })
  }
</script>

<div class="options" role="group" aria-label="Jenis kost">
  {#each Object.entries(GENDERS) as [key, label]}
    <button type="button" aria-pressed={store.choice.who.includes(key as Gender)} onclick={() => toggle(key as Gender)}>{label}</button>
  {/each}
</div>
