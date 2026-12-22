import { useEffect, useRef, useState } from 'react'
import { adsRequest, externalAdUrl, formatAdRoot, type AdOffer, type AdSession } from '../../api/rewardedAds'
import { adStrings } from './strings'

export type Session = AdSession & { position_seconds?: number; view_completed?: boolean; impression_recorded?: boolean; link_url?: string | null }
type Progress = { visible: boolean; playing: boolean; position_seconds?: number; ended?: boolean }

function mediaUrl(raw: string | null | undefined) {
  if (!raw) return null
  if (!raw.startsWith('/')) return externalAdUrl(raw)
  try {
    const url = new URL(raw, window.location.origin)
    return url.origin === window.location.origin ? url.href : null
  } catch { return null }
}

export function AdPlayback({ offer, initial, language, onResult, onExit, onRefresh }: {
  offer: AdOffer; initial: Session; language: string
  onResult: (session: Session) => void
  onExit: (technical: boolean) => void
  onRefresh: () => void
}) {
  const t = adStrings(language)
  const [state, setState] = useState(initial)
  const [loaded, setLoaded] = useState(false)
  const [failed, setFailed] = useState(false)
  const [playing, setPlaying] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const active = useRef(false)
  const generation = useRef(0)
  const pending = useRef(false)
  const result = useRef(onResult)
  result.current = onResult
  const video = useRef<HTMLVideoElement>(null)
  const ready = useRef(!offer.view_required)
  const userPosition = useRef(initial.position_seconds ?? 0)
  const confirmed = useRef(initial)
  const link = initial.link_url ? externalAdUrl(initial.link_url) : null
  const pendingProgress = useRef<Progress[]>([])
  const drain = useRef<Promise<void> | null>(null)
  const base = `sessions/${encodeURIComponent(initial.session_id)}`
  const complete = state.view_completed ?? (!offer.view_required || state.remaining_seconds <= 0)
  const media = mediaUrl(offer.media_url)
  const mediaFailed = offer.view_required && (!media || failed)

  function receive(next: Session) {
    if (!active.current) return
    confirmed.current = { ...next, click_recorded: next.click_recorded || confirmed.current.click_recorded }
    setState(confirmed.current)
    if (next.status !== 'reserved') {
      active.current = false
      result.current(next)
    }
  }
  function send(force = false, ended = false) {
    if (!active.current || !ready.current || (pending.current && !force)) return
    if (confirmed.current.view_completed && offer.view_required) return
    const visible = document.visibilityState === 'visible'
    const el = video.current
    const item: Progress = {
      visible,
      playing: visible && Boolean(el && ((!el.paused && !el.seeking && el.readyState >= 2) || ended)),
      ...(el && { position_seconds: el.currentTime, ended }),
    }
    const queue = pendingProgress.current
    const tail = queue.at(-1)
    if (tail && tail.visible === item.visible && tail.playing === item.playing && !tail.ended && !item.ended) queue[queue.length - 1] = item
    else { if (queue.length >= 8) queue.shift(); queue.push(item) }
    if (drain.current) return
    const token = generation.current
    drain.current = (async () => {
      while (active.current && token === generation.current && queue.length) {
        try {
          const next = await adsRequest<Session>(`${base}/progress`, queue.shift()!, true)
          if (!active.current || token !== generation.current) return
          receive(next)
          const el = video.current
          // A stalled connection or hidden interval can invalidate the last
          // video position. Resume only from the server's accepted checkpoint.
          const checkpoint = next.position_seconds ?? 0
          if (el && !next.view_completed && el.currentTime - checkpoint > 4) {
            el.pause()
            userPosition.current = checkpoint
            el.currentTime = checkpoint
            queue.length = 0
            setPlaying(false)
          }
        } catch {
          if (active.current && token === generation.current) {
            // Resync video to the last server checkpoint after a network gap.
            video.current?.pause()
            if (video.current) {
              userPosition.current = confirmed.current.position_seconds ?? 0
              video.current.currentTime = userPosition.current
            }
            queue.length = 0
            setPlaying(false)
            setError(t.error)
          }
        }
      }
    })().finally(() => { drain.current = null })
  }
  const sendRef = useRef(send)
  sendRef.current = send

  useEffect(() => {
    active.current = true
    const visibility = () => {
      if (document.hidden) video.current?.pause()
      sendRef.current(true)
    }
    const interval = window.setInterval(() => sendRef.current(), 1800)
    document.addEventListener('visibilitychange', visibility)
    // Click-only campaigns still need a confirmed impression.
    if (ready.current) queueMicrotask(() => sendRef.current(true))
    return () => {
      active.current = false
      generation.current += 1
      window.clearInterval(interval)
      document.removeEventListener('visibilitychange', visibility)
      pendingProgress.current.length = 0
    }
  }, [])

  function interact(kind: 'click' | 'complete') {
    if (!active.current || pending.current || document.hidden) return
    if (kind === 'click') {
      if (!confirmed.current.impression_recorded) return
      if (!link) { setError(t.failed); return }
      try {
        const webApp = window.Telegram?.WebApp
        if (webApp?.openLink) webApp.openLink(link)
        else {
          const target = window.open('about:blank', '_blank')
          if (!target) { setError(t.popup); return }
          target.opener = null
          target.location.replace(link)
        }
      } catch { setError(t.popup); return }
    }
    pending.current = true
    setBusy(true)
    setError(null)
    const token = generation.current
    const current = () => active.current && generation.current === token
    void (async () => {
      await drain.current
      if (!current()) return
      if (kind === 'click') {
        const response = await adsRequest<{ url: string }>(`${base}/click`, {}, true)
        if (!current()) return
        if (externalAdUrl(response.url) !== link) throw new Error('link unavailable')
        confirmed.current = { ...confirmed.current, click_recorded: true }
        setState(confirmed.current)
      } else {
        const next = await adsRequest<Session>(`${base}/complete`, {})
        if (current()) receive(next)
      }
    })().catch(() => { if (current()) setError(t.error) }).finally(() => {
      pending.current = false
      if (current()) setBusy(false)
    })
  }

  function markLoaded() { ready.current = true; setLoaded(true); send(true) }
  function markFailed() { ready.current = false; setFailed(true) }
  return <>
    <h2>{offer.name}</h2>
    <p>{t.reward} {formatAdRoot(state.reward_nano)}</p>
    {offer.view_required && !complete && !mediaFailed && (offer.media_type === 'image'
      ? <img src={media!} referrerPolicy="no-referrer" alt={offer.name} className="rewarded-ad__media" onLoad={markLoaded} onError={markFailed} />
      : <video ref={video} playsInline src={media!} preload="metadata" disablePictureInPicture disableRemotePlayback className="rewarded-ad__media"
          onLoadedMetadata={() => { if (video.current && userPosition.current > 0) video.current.currentTime = userPosition.current }}
          onLoadedData={markLoaded}
          onPlaying={() => { setPlaying(true); markLoaded() }}
          onPause={() => { setPlaying(false); if (!video.current?.ended) send(true) }}
          onWaiting={() => send(true)}
          onTimeUpdate={() => { const el = video.current; if (el && !el.seeking) userPosition.current = el.currentTime }}
          onSeeking={() => { const el = video.current; if (el && Math.abs(el.currentTime - userPosition.current) > .15) el.currentTime = userPosition.current }}
          onEnded={() => { setPlaying(false); send(true, true) }} onError={markFailed} />)}
    {offer.view_required && !complete && !mediaFailed && <p>{offer.media_type === 'image' ? t.image : t.video} {t.remaining} {state.remaining_seconds}</p>}
    {offer.click_required && <p>{state.click_recorded ? t.clicked : t.linkRequired}</p>}
    {mediaFailed && <p className="rewarded-ad__error" role="alert">{t.failed}</p>}
    {error && <p className="rewarded-ad__error" role="alert">{error}</p>}
    <div className="rewarded-ad__actions">
      {offer.view_required && offer.media_type === 'video' && !complete && !mediaFailed && <button type="button" disabled={busy} onClick={() => {
        const el = video.current
        if (!el) return
        setError(null)
        if (el.paused) {
          if (el.ended) {
            const checkpoint = confirmed.current.position_seconds ?? 0
            if (checkpoint < el.duration - .05) {
              userPosition.current = checkpoint
              el.currentTime = checkpoint
            } else { send(true, true); return }
          }
          void el.play().catch(() => { if (active.current) setError(t.failed) })
        } else el.pause()
      }}>{playing ? t.pause : t.resume}</button>}
      {offer.click_required && !mediaFailed && <button type="button" disabled={busy || !state.impression_recorded || (offer.view_required && !complete && !loaded)} onClick={() => interact('click')}>{t.open}</button>}
      {complete && (!offer.click_required || state.click_recorded) && !mediaFailed && <button type="button" disabled={busy} onClick={() => interact('complete')}>{t.finish}</button>}
      {mediaFailed && <button type="button" disabled={busy} onClick={onRefresh}>{t.retry}</button>}
      <button type="button" disabled={busy} onClick={() => onExit(mediaFailed)}>{t.exit}</button>
    </div>
  </>
}
