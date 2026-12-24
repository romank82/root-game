import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { AdRequestError, adsRequest, formatAdRoot, type AdContext, type AdOffer, type AdPlacement } from '../../api/rewardedAds'
import { AdPlayback, type Session } from './AdPlayback'
import { adLanguage, adStrings } from './strings'
import './rewarded-ads.css'

type OfferResponse = { event_id: string; offer: AdOffer | null; session: Session | null }
export type AdAbortReason = 'user' | 'unavailable' | 'expired'
export type RewardedAdQueueProps = {
  placement: AdPlacement
  eventId: string
  language?: string
  onFinish: () => void
  onReward: (rewardNano: string) => void
  onAbort: (reason?: AdAbortReason) => void
  /** Contextual ads start playback immediately; earning ads keep the offer screen. */
  autoStart?: boolean
  /** Called once the auto-starting queue has something to present (playback or recovery). */
  onPresent?: () => void
}

function cancel(session: Session | null) {
  if (session?.status === 'reserved') void adsRequest(`sessions/${encodeURIComponent(session.session_id)}/cancel`, {}, true).catch(() => undefined)
}

export function RewardedAdQueue(props: RewardedAdQueueProps) {
  const { i18n } = useTranslation()
  const language = adLanguage(props.language ?? i18n.resolvedLanguage ?? i18n.language ?? 'ru')
  return <Queue key={`${props.placement}:${props.eventId}`} {...props} language={language} />
}

function Queue(props: RewardedAdQueueProps & { language: string }) {
  const t = adStrings(props.language)
  const [context] = useState<AdContext>(() => ({ placement: props.placement, event_id: props.eventId, language: props.language }))
  const autoStart = Boolean(props.autoStart && context.placement !== 'earn_root')
  const callbacks = useRef(props)
  callbacks.current = props
  const active = useRef(false)
  const generation = useRef(0)
  const session = useRef<Session | null>(null)
  const inFlight = useRef(false)
  const credited = useRef(new Set<string>())
  const finished = useRef(false)
  const retry = useRef<null | (() => void)>(null)
  const [view, setView] = useState<'loading' | 'offer' | 'watch' | 'done' | 'empty' | 'expired'>('loading')
  const [offer, setOffer] = useState<AdOffer | null>(null)
  const offerRef = useRef<AdOffer | null>(null)
  const [state, setState] = useState<Session | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  function apply(next: Session | null) {
    session.current = next
    setState(next)
    if (!next) return
    if (next.status === 'completed') {
      if (!credited.current.has(next.session_id)) {
        credited.current.add(next.session_id)
        callbacks.current.onReward(next.reward_nano)
      }
      // A contextual break can require more than one ad. Continue loading
      // the next queued offer before letting the parent admit the action;
      // otherwise entry/mission admission is rejected for unfinished ads.
      if (context.placement !== 'earn_root' && offerRef.current?.required) {
        queueMicrotask(() => { if (active.current) load() })
      } else {
        setView('done')
        if (!finished.current) {
          finished.current = true
          queueMicrotask(() => { if (active.current) callbacks.current.onFinish() })
        }
      }
    } else setView(next.status === 'reserved' ? 'watch' : 'expired')
  }

  function run(action: (current: () => boolean) => Promise<void>, tryAgain: () => void) {
    if (!active.current || inFlight.current) return
    inFlight.current = true
    setBusy(true)
    setError(null)
    retry.current = null
    const token = ++generation.current
    const current = () => active.current && generation.current === token
    void action(current).catch(() => {
      if (current()) { retry.current = tryAgain; setError(t.error) }
    }).finally(() => {
      if (current()) { inFlight.current = false; setBusy(false) }
    })
  }

  async function loadOffer(current: () => boolean, refreshOnConflict = true) {
    setView('loading')
    const response = await adsRequest<OfferResponse>('offers', context)
    if (!current()) {
      if (!active.current) cancel(response.session)
      return
    }
    setOffer(response.offer)
    offerRef.current = response.offer
    if (response.session && response.offer) apply(response.session)
    else if (response.offer) {
      apply(null)
      if (autoStart) await beginOffer(response.offer, current, refreshOnConflict)
      else setView('offer')
    } else {
      apply(null)
      setView('empty')
      if (context.placement !== 'earn_root') callbacks.current.onFinish()
    }
  }
  function load() { run(loadOffer, load) }
  useEffect(() => {
    active.current = true
    // Defer the request so React StrictMode's simulated initial mount does not POST twice.
    const token = generation.current
    queueMicrotask(() => { if (active.current && generation.current === token) load() })
    return () => {
      active.current = false
      generation.current += 1
      inFlight.current = false
      queueMicrotask(() => { if (!active.current) cancel(session.current) })
    }
    // The parent key recreates the queue for a different event or placement.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  useEffect(() => {
    if (!autoStart) return
    if (view === 'watch' || view === 'offer' || view === 'expired' || error) callbacks.current.onPresent?.()
  }, [autoStart, view, error])

  async function beginOffer(candidate: AdOffer, current: () => boolean, refreshOnConflict = true) {
    try {
      const next = await adsRequest<Session>('sessions', { ...context, campaign_id: candidate.campaign_id })
      if (current()) apply(next)
      else if (!active.current) cancel(next)
    } catch (error) {
      // Budget, format, or schedule may change after the offer was displayed.
      // Retry the same offer only after transport errors, not a stale decision.
      if (!(error instanceof AdRequestError) || error.status !== 409 || !refreshOnConflict) throw error
      if (current()) await loadOffer(current, false)
    }
  }
  function start() {
    if (!offer) return
    run(current => beginOffer(offer, current), start)
  }
  function skip() {
    if (!offer || offer.required) return
    run(async current => {
      await adsRequest('skip', { placement: context.placement, event_id: context.event_id, campaign_id: offer.campaign_id })
      if (current()) await loadOffer(current)
    }, skip)
  }
  function abort(reason: AdAbortReason = 'user') {
    active.current = false
    generation.current += 1
    cancel(session.current)
    session.current = null
    callbacks.current.onAbort(reason)
  }

  const exit = (reason?: AdAbortReason) => <button type="button" onClick={() => abort(reason)}>{t.exit}</button>
  const watching = view === 'watch'
  return <section className={`rewarded-ad${watching ? ' rewarded-ad--fullscreen' : ''}`} aria-label={t.label}>
    {!watching && <header><span>{t.label}</span>{offer && view !== 'empty' && <strong>{offer.required ? t.required : t.optional}</strong>}</header>}
    {error && <p className="rewarded-ad__error" role="alert">{error}</p>}
    {view === 'loading' && <>
      {!error && <p role="status">{t.loading}</p>}
      <div className="rewarded-ad__actions">{error && <button type="button" onClick={load} disabled={busy}>{t.retry}</button>}{exit(error ? 'unavailable' : 'user')}</div>
    </>}
    {view === 'empty' && <><p role="status">{t.empty}</p><div className="rewarded-ad__actions"><button type="button" onClick={() => callbacks.current.onFinish()}>{t.exit}</button></div></>}
    {view === 'offer' && offer && <>
      <h2>{offer.name}</h2>
      <p>{t.reward} {formatAdRoot(offer.reward_nano)}</p>
      {offer.view_required && <p>{offer.media_type === 'image' ? `${t.image} ${t.remaining} ${offer.view_seconds}` : t.video}</p>}
      {offer.click_required && <p>{t.linkRequired}</p>}
      <div className="rewarded-ad__actions">
        {error && retry.current ? <button type="button" disabled={busy} onClick={() => retry.current?.()}>{t.retry}</button> : <button type="button" disabled={busy} onClick={start}>{t.start}</button>}
        {!offer.required && <button type="button" disabled={busy} onClick={skip}>{t.skip}</button>}
        {exit(error ? 'unavailable' : 'user')}
      </div>
    </>}
    {view === 'watch' && offer && state && <AdPlayback key={state.session_id} offer={offer} initial={state} language={props.language} onResult={apply} onRefresh={load} onExit={technical => abort(technical ? 'unavailable' : 'user')} />}
    {view === 'done' && state && <><p role="status">{t.done}</p>
      {state.reward_nano !== '0' && <p>{t.credited} {formatAdRoot(state.reward_nano)}</p>}
    </>}
    {view === 'expired' && <><p role="status">{t.expired}</p><div className="rewarded-ad__actions"><button type="button" onClick={load}>{t.next}</button>{exit('expired')}</div></>}
  </section>
}
