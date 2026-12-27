<script lang="ts">
  import { ICONS, type DetailIcon } from './lib/icons.ts'
  let { name }: { name: DetailIcon } = $props()
</script>

<svg class="glyph" viewBox="0 0 24 24" aria-hidden="true">{@html ICONS[name]}</svg>
