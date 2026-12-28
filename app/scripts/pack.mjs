// Put the built app and its Vercel settings in one folder. Only `public` is served.
import { cpSync, mkdirSync, rmSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'

const app = join(import.meta.dirname, '..')
const site = join(app, 'site')
rmSync(join(site, 'public'), { recursive: true, force: true })
mkdirSync(site, { recursive: true })
cpSync(join(app, 'dist'), join(site, 'public'), { recursive: true })
writeFileSync(join(site, 'public/robots.txt'), 'User-agent: *\nAllow: /\n') // crawlers must reach the pages to see "noindex"
const header = (source, key, value) => ({ source, headers: [{ key, value }] })
writeFileSync(join(site, 'vercel.json'), JSON.stringify({
  framework: null, installCommand: '', buildCommand: '', outputDirectory: 'public',
  headers: [
    header('/(.*)', 'X-Robots-Tag', 'noindex'),
    header('/(.*)', 'X-Content-Type-Options', 'nosniff'),
    header('/(.*)', 'Referrer-Policy', 'strict-origin-when-cross-origin'),
    header('/assets/(.*)', 'Cache-Control', 'public, max-age=31536000, immutable'),
  ],
}, null, 2))
