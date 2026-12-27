// Fill the Simpanan mockup with every published kost and the app's own rules for cost, value and message.
// Run: node sketches/03-simpanan/build.mjs   (needs app/node_modules and a published app/public)
import { existsSync } from 'node:fs'
import { readFile, readdir, writeFile } from 'node:fs/promises'
import { createRequire } from 'node:module'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

const here = dirname(fileURLToPath(import.meta.url))
const app = join(here, '../../app')
const ts = createRequire(join(app, 'package.json'))('typescript')
const read = (path) => readFile(path, 'utf8')

const code = []
for (const name of ['fit', 'icons', 'detail']) {
  const { outputText } = ts.transpileModule(await read(join(app, `src/lib/${name}.ts`)), { compilerOptions: { module: 'esnext', target: 'es2023' } })
  code.push(outputText.replace(/^import .*$/gm, '').replace(/^export (?=const|function)/gm, '').replace(/^export \{.*$/gm, ''))
}
const listings = JSON.parse(await read(join(app, 'public/listings.json')))
const folder = join(app, 'public/kost')
const details = {}
for (const file of await readdir(folder)) details[file.replace('.json', '')] = JSON.parse(await read(join(folder, file)))

const kept = join(here, 'icons.json')
const extra = existsSync(kept) ? JSON.parse(await read(kept)) : {}
for (const name of ['heart', 'map', 'notebook-pen', 'plus', 'trash-2']) {
  if (extra[name]) continue
  const svg = await fetch(`https://unpkg.com/lucide-static@0.545.0/icons/${name}.svg`).then((r) => (r.ok ? r.text() : Promise.reject(new Error(name)))) // Lucide, ISC licence
  extra[name] = svg.match(/<svg[^>]*>([\s\S]*)<\/svg>/)[1].replace(/\s+/g, ' ').trim()
}
await writeFile(kept, JSON.stringify(extra, null, 1))

const data = JSON.stringify({ kosts: listings.buildings, details, extra, goal: listings.places.find((p) => p.name === 'SCBD') }).replaceAll('</', '<\\/')
const page = (await read(join(here, 'src.html'))).replace('__DATA__', () => data).replace('__CODE__', () => code.join('\n'))
await writeFile(join(here, 'index.html'), page)
console.log(listings.buildings.length, 'kosts', Math.round(page.length / 1024), 'KB')
