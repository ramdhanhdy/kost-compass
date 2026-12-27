// One HTML file with everything inside, to try the app on a phone without a server.
// It carries the published listings, so it stays out of git: dist/ is ignored.
import { readFile, writeFile } from 'node:fs/promises'
import { join } from 'node:path'
import { svelte } from '@sveltejs/vite-plugin-svelte'
import { build } from 'vite'

const root = join(import.meta.dirname, '..')
const { output } = await build({
  root, configFile: false, plugins: [svelte()], logLevel: 'warn',
  build: { write: false, target: 'es2022', assetsInlineLimit: 1e8, cssCodeSplit: false, modulePreload: false, rolldownOptions: { output: { codeSplitting: false } } },
})
const code = output.find((f) => f.type === 'chunk').code.replaceAll('</script', '<\\/script')
const style = output.filter((f) => f.fileName.endsWith('.css')).map((f) => f.source).join('')
const listings = (await readFile(join(root, 'public/listings.json'), 'utf8')).replaceAll('</', '<\\/')
const page = (await readFile(join(root, 'index.html'), 'utf8'))
  .replace(/\s*<link rel="preload"[^>]*>/, '')
  .replace('</head>', () => `  <style>${style}</style>\n  </head>`)
  .replace(/<script type="module"[^>]*><\/script>/, () => `<script>globalThis.__LISTINGS__=${listings}</script>\n    <script type="module">${code}</script>`)
const target = process.argv[2] ?? join(root, 'dist/kost-compass.html')
await writeFile(target, page)
console.log(target, Math.round(page.length / 1024), 'KB')
