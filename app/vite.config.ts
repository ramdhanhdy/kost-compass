import { svelte } from '@sveltejs/vite-plugin-svelte'
import { defineConfig, type Plugin } from 'vite'

/** Put the small main stylesheet in the page itself: the first paint then waits for one request, not two. */
const inlineStyles: Plugin = {
  name: 'inline-styles',
  enforce: 'post',
  transformIndexHtml(page, { bundle }) {
    return page.replace(/<link rel="stylesheet"[^>]*href="\/([^"]+)">/g, (link, file) => {
      const sheet = bundle?.[file]
      return sheet?.type === 'asset' ? `<style>${sheet.source}</style>` : link
    }).replace('</head>', () => {
      const font = Object.keys(bundle ?? {}).find((f) => /latin-wght-normal/.test(f) && !/ext/.test(f))
      return font ? `  <link rel="preload" href="/${font}" as="font" type="font/woff2" crossorigin>\n  </head>` : '</head>'
    })
  },
}

export default defineConfig({
  plugins: [svelte(), inlineStyles],
  build: { target: 'es2022', assetsInlineLimit: 0, modulePreload: { polyfill: false } },
})
