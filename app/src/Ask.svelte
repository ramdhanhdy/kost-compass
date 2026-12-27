<script lang="ts">
  import Glyph from './Glyph.svelte'
  import { SOURCES, message, type Detail } from './lib/detail.ts'
  import type { Building, Room } from './lib/fit.ts'
  import { store } from './lib/store.svelte.ts'

  let { building: b, room, detail }: { building: Building; room: Room; detail: Detail | null } = $props()

  let box = $state<HTMLDialogElement>()
  let copied = $state(false)
  const more = $derived(detail?.rooms[b.rooms.indexOf(room)])
  const text = $derived(message(b, room, detail, more))

  export function show() {
    copied = false
    box?.showModal()
  }
  async function copy() {
    try {
      await navigator.clipboard.writeText(text)
      copied = true
    } catch {
      getSelection()?.selectAllChildren(box!.querySelector('blockquote')!) // the person can copy it by hand
    }
  }
  /** Leaving for the ad is as close to "contacted" as this app can see. */
  function visit() {
    store.mark(b.id, { contacted: true })
    setTimeout(() => box?.close())
  }
</script>

<dialog class="ask-owner" aria-labelledby="ask-title" bind:this={box} onclick={(e) => { if (e.target === e.currentTarget) box?.close() }}>
  <div class="head-row"><h2 id="ask-title">Pesan untuk pemilik</h2><button aria-label="Tutup" onclick={() => box?.close()}><Glyph name="x" /></button></div>
  <blockquote>{text}</blockquote>
  <div class="two">
    <button class="btn" onclick={copy}><Glyph name={copied ? 'check' : 'copy'} />{copied ? 'Tersalin' : 'Salin pesan'}</button>
    <a class="btn line" href={room.url ?? b.url} target="_blank" rel="noopener noreferrer" onclick={visit}>Buka iklan{more ? ` di ${SOURCES[more.source] ?? 'situsnya'}` : ''}<Glyph name="external-link" /></a>
  </div>
</dialog>

<style>
  h2 { font-size: 19px; line-height: 1.25; font-weight: 800; letter-spacing: -0.02em; }
  .ask-owner { position: fixed; inset: auto 0 0; width: 100%; max-width: none; border-radius: 22px 22px 0 0; padding: 22px 20px calc(20px + env(safe-area-inset-bottom)); transition: transform 280ms var(--drawer); }
  @starting-style { .ask-owner[open] { transform: translateY(100%); } }
  blockquote { margin: 14px 0 16px; padding: 14px 16px; border-radius: 4px 18px 18px 18px; background: var(--tint); text-wrap: pretty; user-select: text; }
  .two { display: grid; gap: 8px; }
  .btn { display: flex; align-items: center; justify-content: center; gap: 8px; min-height: 50px; border-radius: 14px; }
  @media (min-width: 900px) {
    .ask-owner { inset: 0; margin: auto; width: 460px; height: fit-content; border-radius: 22px; padding: 24px; }
    @starting-style { .ask-owner[open] { transform: translateY(12px); } }
  }
  @media (prefers-reduced-motion: reduce) { .ask-owner { transition-duration: 1ms; } }
</style>
