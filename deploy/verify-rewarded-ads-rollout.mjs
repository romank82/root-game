// Public GET-only smoke check. Does not log in or change server state.
const target = new URL(process.argv[2] ?? 'https://himeraprotocol.pro')
if (target.protocol !== 'https:' || target.username || target.password || target.pathname !== '/' || target.search || target.hash) {
  throw new Error('Expected a bare HTTPS origin without credentials')
}

async function get(path) {
  return fetch(new URL(path, target.origin), { signal: AbortSignal.timeout(8_000), redirect: 'error' })
}

async function main() {
  const health = await get('/health')
  const status = health.ok ? await health.json() : null
  if (status?.status !== 'ok') throw new Error(`Health check failed: HTTP ${health.status}`)

  const game = await get('/game/')
  if (!game.ok) throw new Error(`Game entry failed: HTTP ${game.status}`)
  const asset = (await game.text()).match(/<script\b[^>]*\bsrc=["'](\/game\/assets\/[\w.-]+\.js)["']/i)?.[1]
  if (!asset) throw new Error('Game JavaScript asset not found')
  const expectedAsset = process.argv[3]
  if (expectedAsset && asset !== expectedAsset) {
    throw new Error(`Published bundle ${asset}; expected ${expectedAsset}. Recent rollout is not verified.`)
  }
  const script = await get(asset)
  if (!script.ok) throw new Error(`Game JavaScript failed: HTTP ${script.status}`)
  const hasAds = (await script.text()).includes('/api/v1/ads/')
  const availability = await get('/api/v1/ads/availability')
  console.log(`Health: OK · bundle: ${asset} · advertising code: ${hasAds ? 'present' : 'absent'} · unauthenticated availability: HTTP ${availability.status}`)
  if (!hasAds || availability.status !== 401) {
    console.error('Expected advertising code in the client and HTTP 401 on the authenticated API. Release is not verified.')
    process.exitCode = 1
    return
  }
  console.log('Public rollout markers verified. Player flags, admin permissions, and mobile playback require authenticated checks.')
}

await main().catch(error => { console.error(error.message); process.exitCode = 1 })
