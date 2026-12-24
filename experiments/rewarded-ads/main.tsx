import { useState } from 'react'
import { createRoot } from 'react-dom/client'
import { RewardedAdQueue } from '../../src/components/ads/RewardedAdQueue'
import { AdInterruption } from '../../src/components/ads/AdInterruption'

// This fixture deliberately replaces fetch without a fallback to the network.
// No Telegram credentials, game data, real rewards, or live endpoints are used.
let active = false
let finished = false
let ticks = 0
let videoPosition = 0
let videoEnded = false
let contextStage = 0
let mode: 'image' | 'click' | 'video' | 'context' | 'broken' | 'interruption' = 'image'
let clicked = false
const fixtureLink = 'https://example.invalid/advertiser-fixture'
function openFixtureLink(url: string) {
  if (url !== fixtureLink) throw new Error('Fixture does not open external links')
  document.documentElement.dataset.fixtureOpenedLink = url
}
Object.defineProperty(window, 'Telegram', { value: { WebApp: { openLink: openFixtureLink } } })
const offer = { campaign_id: 'local-fixture', name: 'Тестовое изображение', required: false, media_type: 'image', media_url: new URL('./fixture-image.svg', import.meta.url).pathname, click_required: false, view_required: true, view_seconds: 3, reward_nano: '0' }
function viewCompleted() {
  if (mode === 'click') return true
  if (mode === 'video') return videoEnded
  if (mode === 'context') return ticks >= 1
  return ticks >= 3
}
function currentOffer() {
  if (mode === 'click') return { ...offer, name: 'Тестовый переход', view_required: false, click_required: true, view_seconds: 0 }
  if (mode === 'video') return { ...offer, name: 'Тестовое видео', media_type: 'video', media_url: new URL('./fixture-video.mp4', import.meta.url).pathname, view_seconds: 2 }
  if (mode === 'broken') return { ...offer, media_url: '/missing-fixture-image.png' }
  if (mode === 'context') return contextStage < 2
    ? { ...offer, campaign_id: `context-${contextStage + 1}`, name: `Обязательная реклама ${contextStage + 1}`, required: true, view_seconds: 1 }
    : null
  return offer
}
const session = () => ({
  session_id: 'local-session', status: finished ? 'completed' : 'reserved',
  remaining_seconds: mode === 'click' ? 0 : mode === 'video'
    ? (videoEnded ? 0 : Math.max(1, Math.ceil(2 - videoPosition)))
    : mode === 'context' ? (ticks >= 1 ? 0 : 1) : Math.max(0, 3 - ticks),
  reward_nano: '0', view_completed: viewCompleted(), impression_recorded: ticks > 0,
  position_seconds: mode === 'video' ? videoPosition : 0, click_recorded: clicked,
  link_url: mode === 'click' ? fixtureLink : null,
})
window.fetch = async (input, init) => {
  const url = new URL(String(input), window.location.origin)
  if (url.origin !== window.location.origin || !url.pathname.startsWith('/api/v1/ads/')) throw new Error('Network disabled in fixture')
  const route = url.pathname.slice('/api/v1/ads/'.length)
  if (route === 'offers') {
    if (mode === 'broken' && active) { finished = true; active = false }
    if (mode === 'context') {
      const next = currentOffer()
      return Response.json({ offer: next, session: active && next && !finished ? session() : null })
    }
    return Response.json({ offer: finished ? null : currentOffer(), session: active && !finished ? session() : null })
  }
  if (route === 'skip') { finished = true; return Response.json({ skipped: true }) }
  if (route === 'sessions') { active = true; finished = false; ticks = 0; videoPosition = 0; videoEnded = false; return Response.json(session()) }
  if (route === 'sessions/local-session/progress') {
    const body = JSON.parse(String(init?.body))
    if (body.visible) ticks++
    if (mode === 'video') {
      videoPosition = Math.max(videoPosition, Number(body.position_seconds) || 0)
      if (body.ended) videoEnded = true
    }
    return Response.json(session())
  }
  if (route === 'sessions/local-session/click' && mode === 'click' && ticks > 0) { clicked = true; return Response.json({ url: fixtureLink }) }
  if (route === 'sessions/local-session/complete' && (mode === 'click' ? clicked : viewCompleted())) {
    finished = true
    if (mode === 'context') { contextStage += 1; active = false }
    return Response.json(session())
  }
  if (route === 'sessions/local-session/cancel') { active = false; return Response.json({ ...session(), status: 'cancelled' }) }
  return Response.json({ fixture_error: true }, { status: 409 })
}

function Fixture() {
  const [status, setStatus] = useState('fixture-ready')
  const [run, setRun] = useState(0)
  function reset(nextMode: 'image' | 'click' | 'video' | 'context' | 'broken' | 'interruption') {
    active = false; finished = false; ticks = 0; videoPosition = 0; videoEnded = false; contextStage = 0; clicked = false; mode = nextMode
    delete document.documentElement.dataset.fixtureOpenedLink
    setStatus('fixture-ready'); setRun(run + 1)
  }
  return <><h1>Тест рекламы CHIMERA</h1><p>Локальная имитация API. Без сети, токенов и начислений.</p>
    <p role="status" id="fixture-status">{status}</p>
    <button type="button" onClick={() => reset('image')}>Сбросить стенд</button>
    <button type="button" onClick={() => reset('click')}>Проверить ссылку</button>
    <button type="button" onClick={() => reset('video')}>Проверить видео</button>
    <button type="button" onClick={() => reset('context')}>Проверить контекстную очередь</button>
    <button type="button" onClick={() => reset('broken')}>Проверить недоступный файл</button>
    <button type="button" onClick={() => reset('interruption')}>Проверить автозапуск</button>
    {mode === 'interruption'
      ? <AdInterruption key={run} value={{ placement: 'entry', id: `fixture-${run}` }}
          onFinish={() => setStatus('fixture-finished')} onAbort={() => setStatus('fixture-cancelled')}
          onReward={amount => setStatus(`fixture-completed:${amount}`)} />
      : <RewardedAdQueue key={run} placement={mode === 'context' ? 'entry' : 'earn_root'} eventId={`fixture-${run}`} language="ru"
          onFinish={() => setStatus(current => mode === 'context' || !current.startsWith('fixture-completed:') ? 'fixture-finished' : current)} onAbort={() => setStatus('fixture-cancelled')}
          onReward={amount => setStatus(`fixture-completed:${amount}`)} />}
  </>
}

createRoot(document.getElementById('root')!).render(<Fixture />)
