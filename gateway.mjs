// Ponte sem dependências adicionais. Usa o cliente local em loopback, não o contexto remoto.
import { createHash } from 'node:crypto'
import { join } from 'node:path'
import { homedir } from 'node:os'
import { existsSync, readFileSync } from 'node:fs'
import { pathToFileURL } from 'node:url'
const root = process.argv[2]
const emit = obj => process.stdout.write(JSON.stringify(obj))
// Versões do OmniRoute em que a ponte foi testada. Fora delas, o cliente não é importado nem chamado.
const TESTADAS = ['3.8.55']
try {
  const pkg = JSON.parse(readFileSync(join(root, 'package.json'), 'utf8'))
  if (!TESTADAS.includes(pkg.version)) {
    throw Object.assign(new Error(), { versao: String(pkg.version ?? 'ausente').slice(0, 40) })
  }
  if (!existsSync(join(homedir(), '.omniroute/cli-token-salt.json'))) {
    throw new Error()
  }
  const { apiFetch } = await import(pathToFileURL(join(root, 'bin/cli/api.mjs')))
  const response = await apiFetch('/api/usage/provider-limits', {
    baseUrl: 'http://127.0.0.1:20128', method: 'GET', redirect: 'error',
    timeout: 3500, retry: false, acceptNotOk: true
  })
  if (!response.ok) {
    emit({ error: response.status, retry: response.headers.get('retry-after') })
  } else {
    const { caches } = await response.json()
    const result = {}
    for (const [id, row] of Object.entries(caches)) {
      const hash = createHash('sha256').update(id).digest('hex').slice(0, 16)
      const quotas = Object.create(null)
      for (const [key, q] of Object.entries(row.quotas ?? {})) {
        if (!q) continue
        quotas[key] = { remainingPercentage: q.remainingPercentage, resetAt: q.resetAt,
          fractionReported: q.fractionReported, currency: q.currency,
          remaining: typeof q.remaining === 'number' ? q.remaining : null }
      }
      result[hash] = { fetchedAt: row.fetchedAt, quotas }
    }
    emit({ result })
  }
} catch (err) {
  emit(err.versao ? { error: 'versao', versao: err.versao }
    : { error: ['TimeoutError','AbortError'].includes(err.name) ? 408 : 0 })
}
