import { useState } from 'react'
import { createRoot } from 'react-dom/client'
import { RewardedAdQueue } from '../../src/components/ads/RewardedAdQueue'

// This fixture deliberately replaces fetch without a fallback to the network.
// No Telegram credentials, game data, real rewards, or live endpoints are used.
let active = false
let finished = false
let ticks = 0
let mode: 'image' | 'click' | 'broken' = 'image'
let clicked = false
const fixtureLink = 'https://example.invalid/advertiser-fixture'
function openFixtureLink(url: string) {
  if (url !== fixtureLink) throw new Error('Fixture does not open external links')
  document.documentElement.dataset.fixtureOpenedLink = url
}
Object.defineProperty(window, 'Telegram', { value: { WebApp: { openLink: openFixtureLink } } })
const offer = { campaign_id: 'local-fixture', name: 'Тестовое изображение', required: false, media_type: 'image', media_url: new URL('./fixture-image.svg', import.meta.url).pathname, click_required: false, view_required: true, view_seconds: 3, reward_nano: '0' }
const currentOffer = () => mode === 'click'
  ? { ...offer, name: 'Тестовый переход', view_required: false, click_required: true, view_seconds: 0 }
  : mode === 'broken' ? { ...offer, media_url: '/missing-fixture-image.png' } : offer
const session = () => ({ session_id: 'local-session', status: finished ? 'completed' : 'reserved', remaining_seconds: mode === 'click' ? 0 : Math.max(0, 3 - ticks), reward_nano: '0', view_completed: mode === 'click' || ticks >= 3, impression_recorded: ticks > 0, click_recorded: clicked, link_url: mode === 'click' ? fixtureLink : null })
window.fetch = async (input, init) => {
  const url = new URL(String(input), window.location.origin)
  if (url.origin !== window.location.origin || !url.pathname.startsWith('/api/v1/ads/')) throw new Error('Network disabled in fixture')
  const route = url.pathname.slice('/api/v1/ads/'.length)
  if (route === 'offers') {
    if (mode === 'broken' && active) { finished = true; active = false }
    return Response.json({ offer: finished ? null : currentOffer(), session: active && !finished ? session() : null })
  }
  if (route === 'skip') { finished = true; return Response.json({ skipped: true }) }
  if (route === 'sessions') { active = true; ticks = 0; return Response.json(session()) }
  if (route === 'sessions/local-session/progress') {
    if (JSON.parse(String(init?.body)).visible) ticks++
    return Response.json(session())
  }
  if (route === 'sessions/local-session/click' && mode === 'click' && ticks > 0) { clicked = true; return Response.json({ url: fixtureLink }) }
  if (route === 'sessions/local-session/complete' && (mode === 'click' ? clicked : ticks >= 3)) { finished = true; return Response.json(session()) }
  if (route === 'sessions/local-session/cancel') { active = false; return Response.json({ ...session(), status: 'cancelled' }) }
  return Response.json({ fixture_error: true }, { status: 409 })
}

function Fixture() {
  const [status, setStatus] = useState('fixture-ready')
  const [run, setRun] = useState(0)
  function reset(nextMode: 'image' | 'click' | 'broken') {
    active = false; finished = false; ticks = 0; clicked = false; mode = nextMode
    delete document.documentElement.dataset.fixtureOpenedLink
    setStatus('fixture-ready'); setRun(run + 1)
  }
  return <><h1>Тест рекламы CHIMERA</h1><p>Локальная имитация API. Без сети, токенов и начислений.</p>
    <p role="status" id="fixture-status">{status}</p>
    <button type="button" onClick={() => reset('image')}>Сбросить стенд</button>
    <button type="button" onClick={() => reset('click')}>Проверить ссылку</button>
    <button type="button" onClick={() => reset('broken')}>Проверить недоступный файл</button>
    <RewardedAdQueue key={run} placement="earn_root" eventId={`fixture-${run}`} language="ru"
      onFinish={() => setStatus(current => current.startsWith('fixture-completed:') ? current : 'fixture-finished')} onAbort={() => setStatus('fixture-cancelled')}
      onReward={amount => setStatus(`fixture-completed:${amount}`)} />
  </>
}

createRoot(document.getElementById('root')!).render(<Fixture />)
