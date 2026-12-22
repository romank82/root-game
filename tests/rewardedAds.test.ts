import assert from 'node:assert/strict'
import test from 'node:test'
import { AdRequestError, adsRequest } from '../src/api/rewardedAds.ts'

test('requests work without AbortSignal.timeout', async (t) => {
  const descriptor = Object.getOwnPropertyDescriptor(AbortSignal, 'timeout')
  Object.defineProperty(AbortSignal, 'timeout', { configurable: true, value: undefined })
  t.after(() => {
    if (descriptor) Object.defineProperty(AbortSignal, 'timeout', descriptor)
    else Reflect.deleteProperty(AbortSignal, 'timeout')
  })
  const sent = t.mock.method(globalThis, 'fetch', async (url: string, options: RequestInit) => {
    assert.equal(url, '/api/v1/ads/offers')
    assert.equal(options.credentials, 'same-origin')
    assert.equal(options.method, 'POST')
    assert.equal(options.body, '{"placement":"entry"}')
    assert.equal(options.signal?.aborted, false)
    return Response.json({ offer: null })
  })
  assert.deepEqual(await adsRequest('offers', { placement: 'entry' }), { offer: null })
  assert.equal(sent.mock.callCount(), 1)
})

test('aborts a stuck request and cleans up the timeout', async (t) => {
  t.mock.timers.enable({ apis: ['setTimeout'] })
  let signal: AbortSignal | null | undefined
  t.mock.method(globalThis, 'fetch', (_url: string, options: RequestInit) => {
    signal = options.signal
    return new Promise((_resolve, reject) => {
      signal?.addEventListener('abort', () => reject(signal?.reason), { once: true })
    })
  })
  const result = assert.rejects(adsRequest('availability'), { name: 'AbortError' })
  t.mock.timers.tick(7999)
  assert.equal(signal?.aborted, false)
  t.mock.timers.tick(1)
  await result
  assert.equal(signal?.aborted, true)
})

test('preserves HTTP error status instead of reading it as a successful offer', async (t) => {
  t.mock.method(globalThis, 'fetch', async () => Response.json({ detail: 'fixture' }, { status: 409 }))
  await assert.rejects(adsRequest('offers', {}), error => error instanceof AdRequestError && error.status === 409)
})
