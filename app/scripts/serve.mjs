// Serve the built app the way a CDN would: compressed, and cached by file name.
import { createReadStream, existsSync } from 'node:fs'
import { readFile } from 'node:fs/promises'
import { createServer } from 'node:http'
import { extname, join, normalize } from 'node:path'
import { brotliCompressSync } from 'node:zlib'

const root = join(import.meta.dirname, '../dist')
const port = Number(process.argv[2] ?? 4173)
const TYPES = { '.html': 'text/html; charset=utf-8', '.js': 'text/javascript', '.css': 'text/css', '.json': 'application/json', '.woff2': 'font/woff2', '.png': 'image/png' }
const packed = new Map()

createServer(async (request, response) => {
  const path = normalize(new URL(request.url, 'http://x').pathname)
  const file = join(root, path === '/' || path === '\\' ? 'index.html' : path)
  if (!file.startsWith(root) || !existsSync(file)) return response.writeHead(404).end()
  const type = TYPES[extname(file)] ?? 'application/octet-stream'
  const cache = path.includes('assets') ? 'public, max-age=31536000, immutable' : 'no-cache'
  if (extname(file) === '.woff2' || extname(file) === '.png') {
    response.writeHead(200, { 'content-type': type, 'cache-control': cache })
    return createReadStream(file).pipe(response)
  }
  if (!packed.has(file)) packed.set(file, brotliCompressSync(await readFile(file)))
  response.writeHead(200, { 'content-type': type, 'cache-control': cache, 'content-encoding': 'br' }).end(packed.get(file))
}).listen(port, '127.0.0.1', () => console.log(`http://127.0.0.1:${port}`))
