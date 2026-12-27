<!-- A day passes over the roofs while the questions are answered. Each lit window stands for matching kosts. -->
<script lang="ts">
  let { step, share }: { step: number; share: number } = $props()

  // Kost buildings, left to right: x, width, wall height, window columns, window rows, pitched roof.
  const STREET = [
    [-10, 92, 96, 3, 2, true], [86, 70, 150, 3, 4, false], [160, 104, 84, 4, 2, true], [268, 76, 128, 3, 3, false],
    [348, 96, 100, 4, 2, true], [448, 66, 168, 2, 5, false], [518, 110, 90, 4, 2, true], [632, 80, 136, 3, 3, false],
    [716, 98, 88, 4, 2, true],
  ] as const
  const BASE = 260
  const LONG = 824
  // Twice over, so a wide screen shows more street instead of a cropped, larger one.
  const HOUSES = [0, LONG].flatMap((far) => STREET.map(([x, ...rest]) => [x + far, ...rest] as const))

  const windows = HOUSES.flatMap(([x, w, h, cols, rows]) =>
    Array.from({ length: cols * rows }, (_, i) => ({
      x: x + (w / (cols + 1)) * ((i % cols) + 1) - 6, y: BASE - h + 20 + Math.floor(i / cols) * 28,
    })))
  // Spread the lights over the whole street instead of filling it from the left.
  const turn = windows.map((_, i) => (i * 19) % windows.length)
  const lit = $derived(Math.round(share * windows.length))
</script>

<div class="scene" data-step={step} aria-hidden="true">
  <i class="sky noon"></i><i class="sky dusk"></i>
  <i class="sun"></i>
  <svg viewBox="0 0 {LONG * 2} {BASE}" preserveAspectRatio="xMidYMax slice">
    {#each [0, LONG] as x}
      <path class="far" d="M0 260V150h38v-34h44v50h30V92h34v-22h8v22h10v74h40v-40h52v58h36V62h12V44h18v18h12v96h44v-52h40v70h38v-96h46v34h26v52h34v-70h12l16-22 16 22h12v88h40v-44h54v26h40V96h42v164z" transform="translate({x})" />
    {/each}
    <g class="near">
      {#each HOUSES as [x, w, h, , , pitched]}
        {#if pitched}<path d="M{x - 8} {BASE - h}l{w / 2 + 8}-34 {w / 2 + 8} 34z" />{:else}
          <path d="M{x - 3} {BASE - h - 5}h{w + 6}v6h-{w + 6}zM{x + w - 34} {BASE - h}v-14h3v10h16v-10h3v14z" />
          <rect class="tank" x={x + w - 36} y={BASE - h - 34} width="26" height="22" rx="4" />{/if}
        <rect {x} y={BASE - h} width={w} height={h} />
      {/each}
    </g>
    {#each windows as { x, y }, i}
      <rect class="pane" {x} {y} width="12" height="15" rx="1.5" />
      <rect class={['light', turn[i]! < lit && 'on']} {x} {y} width="12" height="15" rx="1.5" style:transition-delay="{(turn[i]! % 12) * 35}ms" />
    {/each}
  </svg>
</div>

<style>
  .scene { position: absolute; inset: 0; overflow: hidden; background: linear-gradient(#cfe6ec, #e6f1ee 52%, #f9e6cf); }
  .sky { position: absolute; inset: 0; opacity: 0; transition: opacity 900ms ease; }
  .noon { background: linear-gradient(#b9dcd6, #e9efd6 55%, #fbd9a4); }
  .dusk { background: linear-gradient(#17333f, #31596a 48%, #b9786a 84%, #e6a46f); }
  [data-step='2'] .noon, [data-step='3'] .dusk { opacity: 1; }
  .sun { position: absolute; left: 50%; bottom: 0; width: 84px; height: 84px; margin-left: -42px; border-radius: 50%; background: #fff6dc; box-shadow: 0 0 70px 26px #fff3cf99;
    transform: translate(-30vw, -22vh); transition: transform 1100ms cubic-bezier(0.77, 0, 0.175, 1), background-color 900ms ease; }
  [data-step='2'] .sun { transform: translate(30vw, -81vh); }
  [data-step='3'] .sun { transform: translate(28vw, -17vh); background: #ffd9a0; }
  svg { position: absolute; left: 0; bottom: 0; width: 100%; height: min(32vh, 300px); }
  .far { fill: #a9c9c6; transition: fill 900ms ease; }
  .near { fill: #2f6f5e; transition: fill 900ms ease; }
  .tank { fill: #e08a3c; transition: fill 900ms ease; }
  [data-step='3'] .tank { fill: #a85f34; }
  .pane { fill: #ffffff2e; }
  .light { fill: #ffd98a; opacity: 0; transition: opacity 420ms ease; }
  .light.on { opacity: 1; }
  [data-step='2'] .far { fill: #a3c3ab; }
  [data-step='3'] .far { fill: #3d5f6c; }
  [data-step='3'] .near { fill: #12282f; }
  @media (prefers-reduced-motion: reduce) {
    .sun { transition: none; }
  }
</style>
