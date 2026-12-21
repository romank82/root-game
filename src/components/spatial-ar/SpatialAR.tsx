import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { WebGLRenderer } from 'three'
import { createSpatialScene } from './scene'
import './spatial-ar.css'

export type SpatialARProps = {
  objectType: string | null
  color: string
  canInteract: boolean
  onInteract: () => void
  onExit: () => void
}

type State = 'checking' | 'unsupported' | 'ready' | 'starting' | 'searching' | 'surface' | 'placed' | 'tracking' | 'ending' | 'error'
type Run = { cancel: () => void; exit: () => void; reset: () => void }
const copySurface = (matrix: Float32Array | undefined) =>
  matrix && matrix.length === 16 && matrix.every(Number.isFinite) && matrix[5] >= 0.85 ? matrix.slice() : null

const messages: Record<State, string> = {
  checking: 'Проверяем поддержку пространственного AR…',
  unsupported: 'Пространственный AR здесь недоступен. Вернитесь к обычной камере.',
  ready: 'Запустите AR и наведите телефон на свободный участок земли.',
  starting: 'Запускаем пространственный AR…',
  searching: 'Медленно направьте телефон на землю.',
  surface: 'Когда зелёное кольцо окажется в нужном месте, коснитесь кадра.',
  placed: 'Обойдите объект. Чтобы продолжить, коснитесь самого объекта.',
  tracking: 'Отслеживание временно недоступно. Медленно направьте телефон обратно на поверхность.',
  ending: 'Завершаем AR-сеанс…',
  error: 'Не удалось открыть пространственный AR. Попробуйте снова или вернитесь к обычной камере.',
}

export function SpatialAR(props: SpatialARProps) {
  const { objectType, color, canInteract } = props
  const [state, setState] = useState<State>('checking')
  const [inXR, setInXR] = useState(false)
  const [domOverlay, setDomOverlay] = useState(false)
  const [endFailed, setEndFailed] = useState(false)
  const overlayRef = useRef<HTMLDivElement>(null)
  const panelRef = useRef<HTMLElement>(null)
  const runRef = useRef<Run | null>(null)
  const mounted = useRef(false)
  const latest = useRef(props)
  useLayoutEffect(() => { latest.current = props }, [props])

  useEffect(() => {
    mounted.current = true
    let active = true
    const panel = panelRef.current
    const suppressSelect = (event: Event) => event.preventDefault()
    panel?.addEventListener('beforexrselect', suppressSelect)
    const xr = window.isSecureContext ? navigator.xr : undefined
    if (!xr) setState('unsupported')
    else void xr.isSessionSupported('immersive-ar').then(
      supported => { if (active) setState(supported ? 'ready' : 'unsupported') },
      () => { if (active) setState('unsupported') },
    )
    return () => {
      active = false
      mounted.current = false
      panel?.removeEventListener('beforexrselect', suppressSelect)
      runRef.current?.cancel()
      runRef.current = null
    }
  }, [])

  function start() {
    const overlay = overlayRef.current
    const xr = navigator.xr
    if (!xr || !overlay || !latest.current.canInteract || runRef.current || (state !== 'ready' && state !== 'error')) return
    let session: XRSession | undefined
    let renderer: WebGLRenderer | undefined
    let scene: ReturnType<typeof createSpatialScene> | undefined
    let space: XRReferenceSpace | undefined
    let viewerSpace: XRReferenceSpace | undefined
    let source: XRHitTestSource | undefined
    let candidate: { matrix: Float32Array; time: number } | null = null
    let placed = false
    let trackedAt = -Infinity
    let initialized = false
    let ending = false
    let ended = false
    let intent: 'stay' | 'exit' | 'interact' | 'error' | 'cancel' = 'stay'
    const current = () => mounted.current && runRef.current === run
    const clear = () => { candidate = null; if (scene) scene.reticle.visible = false }
    const invalidate = () => { trackedAt = -Infinity; clear() }
    const reset = () => {
      if (!current() || ending) return
      invalidate()
      placed = false
      if (scene) scene.object.visible = false
      setState('searching')
    }
    const finish = () => {
      if (ended) return
      ended = true
      session?.removeEventListener('end', finish)
      session?.removeEventListener('select', select)
      session?.removeEventListener('visibilitychange', invalidate)
      space?.removeEventListener('reset', reset)
      try { source?.cancel() } catch { /* Already released by the XR runtime. */ }
      // WebXRManager also processes the end event. Dispose only after dispatch.
      queueMicrotask(() => {
        renderer?.setAnimationLoop(null)
        scene?.dispose()
        renderer?.dispose()
        if (!current()) return
        runRef.current = null
        setInXR(false)
        setDomOverlay(false)
        setEndFailed(false)
        if (intent === 'interact' && latest.current.canInteract) latest.current.onInteract()
        else if (intent === 'exit' || intent === 'interact') latest.current.onExit()
        else setState(intent === 'error' ? 'error' : 'ready')
      })
    }
    const end = (next: typeof intent) => {
      if (ended) return
      if (ending && next !== 'cancel') return
      intent = next
      if (ending) return
      ending = true
      clear()
      if (current()) setState('ending')
      // A request may still be pending. Its continuation stops any late session.
      if (!session) return
      void session.end().catch(() => {
        if (!ended && current()) {
          // No callback until the session actually ends. System exit remains available.
          if (intent === 'interact') intent = 'stay'
          ending = false
          setEndFailed(true)
          setState(initialized ? (placed ? 'placed' : 'searching') : 'error')
        }
      })
    }
    const select = (event: XRInputSourceEvent) => {
      if (!current() || ending || !latest.current.canInteract || !scene || !session || !space || !initialized || session.visibilityState !== 'visible') return
      if (performance.now() - trackedAt > 250 || !viewerSpace) return
      // Event frames support getPose(), not getViewerPose() (animation frames only).
      try {
        const currentViewer = event.frame.getPose(viewerSpace, space)
        if (!currentViewer || currentViewer.emulatedPosition) return
        if (placed) {
          const pose = event.frame.getPose(event.inputSource.targetRaySpace, space)
          if (scene.object.visible && pose && scene.intersects(pose.transform.matrix)) end('interact')
          return
        }
      } catch {
        invalidate()
        return
      }
      if (!candidate || performance.now() - candidate.time > 250) return
      scene.object.matrix.fromArray(candidate.matrix)
      scene.object.matrixWorldNeedsUpdate = true
      scene.object.visible = true
      placed = true
      clear()
      setState('placed')
    }
    const run: Run = { cancel: () => end('cancel'), exit: () => end('exit'), reset }
    runRef.current = run
    setEndFailed(false)
    setState('starting')
    // Called synchronously from the button gesture, before any renderer setup.
    void (async () => {
      try {
        session = await xr.requestSession('immersive-ar', {
          requiredFeatures: ['hit-test'],
          optionalFeatures: ['dom-overlay'],
          domOverlay: { root: overlay },
        })
        session.addEventListener('end', finish, { once: true })
        if (ending || !current()) {
          try { await session.end() } catch { /* System session exit still owns the camera. */ }
          return
        }
        setInXR(true)
        setDomOverlay(Boolean(session.domOverlayState))
        renderer = new WebGLRenderer({ alpha: true, antialias: true })
        renderer.xr.enabled = true
        renderer.xr.setReferenceSpaceType('local')
        scene = createSpatialScene(objectType, color)
        await renderer.xr.setSession(session)
        if (!current() || ending || ended) return
        space = renderer.xr.getReferenceSpace() ?? undefined
        if (!space) throw new Error('Missing XR reference space')
        const viewer = await session.requestReferenceSpace('viewer')
        viewerSpace = viewer
        if (!current() || ending || ended) return
        const hitSource = await session.requestHitTestSource?.({ space: viewer })
        if (!hitSource) throw new Error('Missing XR hit test source')
        if (!current() || ending || ended) {
          try { hitSource.cancel() } catch { /* Already released. */ }
          return
        }
        source = hitSource
        initialized = true
        space.addEventListener('reset', reset)
        session.addEventListener('visibilitychange', invalidate)
        session.addEventListener('select', select)
        setState('searching')
        const view = scene
        const local = space
        const activeSession = session
        const webgl = renderer
        webgl.setAnimationLoop((_time, frame) => {
          if (!frame || !current() || ending || ended) return
          try {
            const pose = activeSession.visibilityState === 'visible' ? frame.getViewerPose(local) : null
            const tracked = Boolean(pose && !pose.emulatedPosition)
            trackedAt = tracked ? performance.now() : -Infinity
            view.object.visible = tracked && placed
            if (!tracked) {
              clear()
              setState('tracking')
              if (!pose) return
            } else if (!placed && latest.current.canInteract) {
              let matrix: Float32Array | null = null
              for (const hit of frame.getHitTestResults(hitSource)) {
                matrix = copySurface(hit.getPose(local)?.transform.matrix)
                if (matrix) break
              }
              candidate = matrix ? { matrix, time: performance.now() } : null
              view.reticle.visible = Boolean(matrix)
              if (matrix) {
                view.reticle.matrix.fromArray(matrix)
                view.reticle.matrixWorldNeedsUpdate = true
              }
              setState(matrix ? 'surface' : 'searching')
            } else {
              clear()
              setState(placed ? 'placed' : 'searching')
            }
            webgl.render(view.scene, view.camera)
          } catch { invalidate(); end('error') }
        })
      } catch {
        if (ended) return
        if (session) end('error')
        else {
          if (!ending) intent = 'error'
          finish()
        }
      }
    })()
  }

  return (
    <div ref={overlayRef} className={`spatial-ar${inXR ? ' spatial-ar--active' : ''}`}>
      <section ref={panelRef} className="spatial-ar__panel">
        <p role="status">{!canInteract ? 'Взаимодействие сейчас недоступно. Проверьте активную миссию и расстояние до точки.' : messages[state]}</p>
        {endFailed && <p role="alert">Не удалось закрыть AR автоматически. Выйдите системной кнопкой.</p>}
        <div className="spatial-ar__buttons">
          {!inXR && (state === 'ready' || state === 'error') && (
            <button type="button" onClick={start} disabled={!canInteract}>Запустить пространственный AR</button>
          )}
          {inXR && domOverlay && state === 'placed' && canInteract && (
            <button type="button" onClick={() => runRef.current?.reset()}>Поставить заново</button>
          )}
          {(!inXR || domOverlay) && (
            <button type="button" disabled={state === 'ending' && !endFailed} onClick={() => {
              if (runRef.current) runRef.current.exit()
              else latest.current.onExit()
            }}>К обычной камере</button>
          )}
        </div>
      </section>
    </div>
  )
}

export default SpatialAR
