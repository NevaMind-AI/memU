import { existsSync, readFileSync } from 'node:fs'
import { resolve } from 'node:path'

export default {
  load() {
    const manifest = resolve('site/public/skills/versions.json')
    return existsSync(manifest) ? JSON.parse(readFileSync(manifest, 'utf8')) : null
  },
}
