import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'

// «Импульс» (Impulse): последовательность вспышек узлов, которую игрок должен
// повторить. Получает готовую серверную сессию (sequence/nodeCount/скорость) и
// НЕ знает про mission/bootstrap — этим занимается ImpulseScreen, как у
// MemoryGame/CipherGame.
//
// Владеет: показом вспышек, сбором нажатий, локальным таймером попытки.
// Окончательную проверку делает сервер (ImpulseHandler) по серверной сессии;
// клиент не решает, засчитан ли ответ.
//
// Таймер считает от серверного attemptDeadlineAt (его ставит start-attempt),
// при его отсутствии — legacy-countdown от timeLimitSeconds. При истечении
// времени отправляет пустую последовательность (гарантированный промах) и
// оповещает onTimeout.

export interface ImpulseGameProps {
  sequence: number[]
  nodeCount: number
  flashDurationMs: number
  gapMs: number
  timeLimitSeconds: number | null
  attemptDeadlineAt?: string | null
  onSubmit: (sequence: string[]) => void
  isSubmitting?: boolean
  resetSignal?: number
  onTimeout?: () => void
  error?: string | null
}

function remainingSeconds(
  attemptDeadlineAt: string | null,
  timeLimitSeconds: number | null,
): number | null {
  if (attemptDeadlineAt) {
    const deadlineMs = new Date(attemptDeadlineAt).getTime()
    if (Number.isFinite(deadlineMs)) {
      return Math.max(0, Math.floor((deadlineMs - Date.now()) / 1000))
    }
  }
  return timeLimitSeconds
}

export function ImpulseGame({
  sequence,
  nodeCount,
  flashDurationMs,
  gapMs,
  timeLimitSeconds,
  attemptDeadlineAt = null,
  onSubmit,
  isSubmitting = false,
  resetSignal = 0,
  onTimeout,
  error,
}: ImpulseGameProps) {
  const { t } = useTranslation(['impulse'])

  const [phase, setPhase] = useState<'showing' | 'input' | 'sent'>('showing')
  const [litNode, setLitNode] = useState<number | null>(null)
  const [wrongNode, setWrongNode] = useState<number | null>(null)
  const [history, setHistory] = useState<number[]>([])
  const [timeLeft, setTimeLeft] = useState<number | null>(null)

  const timersRef = useRef<number[]>([])
  const submittedRef = useRef(false)
  const phaseRef = useRef(phase)
  const historyRef = useRef<number[]>([])
  const localDeadlineRef = useRef<number | null>(null)
  const onSubmitRef = useRef(onSubmit)
  const onTimeoutRef = useRef(onTimeout)
  phaseRef.current = phase
  historyRef.current = history
  onSubmitRef.current = onSubmit
  onTimeoutRef.current = onTimeout

  const sequenceKey = sequence.join(',')

  function clearTimers() {
    timersRef.current.forEach((id) => window.clearTimeout(id))
    timersRef.current = []
  }

  // Показ последовательности. Перезапуск при новой сессии (resetSignal) или
  // смене данных; таймеры чистятся, чтобы старая вспышка не зажглась поверх.
  useEffect(() => {
    clearTimers()
    submittedRef.current = false
    setPhase('showing')
    setLitNode(null)
    setWrongNode(null)
    setHistory([])
    localDeadlineRef.current =
      attemptDeadlineAt === null && timeLimitSeconds !== null
        ? Date.now() + timeLimitSeconds * 1000
        : null
    setTimeLeft(remainingSeconds(attemptDeadlineAt, timeLimitSeconds))

    let cancelled = false
    let cursor = 0

    function nextFlash() {
      if (cancelled) return
      if (cursor >= sequence.length) {
        setLitNode(null)
        setPhase('input')
        return
      }
      const node = sequence[cursor]
      cursor += 1
      setLitNode(node)
      const offId = window.setTimeout(() => {
        if (cancelled) return
        setLitNode(null)
        const gapId = window.setTimeout(nextFlash, gapMs)
        timersRef.current.push(gapId)
      }, flashDurationMs)
      timersRef.current.push(offId)
    }

    const startId = window.setTimeout(nextFlash, 250)
    timersRef.current.push(startId)

    return () => {
      cancelled = true
      clearTimers()
    }
  }, [sequenceKey, flashDurationMs, gapMs, resetSignal, attemptDeadlineAt, timeLimitSeconds])

  // Таймер попытки: серверный дедлайн приоритетнее; без него — обратный
  // отсчёт от timeLimitSeconds.
  useEffect(() => {
    function tick() {
      const remaining =
        attemptDeadlineAt !== null
          ? remainingSeconds(attemptDeadlineAt, null)
          : localDeadlineRef.current !== null
            ? Math.max(0, Math.ceil((localDeadlineRef.current - Date.now()) / 1000))
            : null
      if (remaining === null) {
        setTimeLeft(null)
        return
      }
      setTimeLeft(remaining)
      if (remaining <= 0 && !submittedRef.current) {
        submittedRef.current = true
        setPhase('sent')
        onTimeoutRef.current?.()
        onSubmitRef.current([])
      }
    }
    tick()
    const intervalId = window.setInterval(tick, 1000)
    return () => window.clearInterval(intervalId)
  }, [attemptDeadlineAt, timeLimitSeconds])

  function handleNodeClick(node: number) {
    if (phaseRef.current !== 'input' || submittedRef.current) return
    if (node < 0 || node >= nodeCount) return

    const expected = sequence[historyRef.current.length]
    if (node !== expected) {
      // Неверный тап: показываем его и отправляем уже набранное (неполное)
      // как ответ — сервер его отклонит и засчитает провал попытки.
      submittedRef.current = true
      setWrongNode(node)
      setPhase('sent')
      const wrongId = window.setTimeout(() => {
        setWrongNode(null)
        onSubmit(historyRef.current.map(String))
      }, 350)
      timersRef.current.push(wrongId)
      return
    }

    const nextHistory = [...historyRef.current, node]
    historyRef.current = nextHistory
    setHistory(nextHistory)
    setLitNode(node)
    const litId = window.setTimeout(() => setLitNode(null), 140)
    timersRef.current.push(litId)

    if (nextHistory.length >= sequence.length) {
      submittedRef.current = true
      setPhase('sent')
      const doneId = window.setTimeout(() => {
        onSubmit(nextHistory.map(String))
      }, 180)
      timersRef.current.push(doneId)
    }
  }

  function phaseLabel() {
    if (phase === 'showing') return t('impulse:game.watch')
    if (phase === 'input') return t('impulse:game.repeat')
    return t('impulse:game.repeat')
  }

  const columns = nodeCount === 4 ? 2 : 3
  const rows = Math.ceil(nodeCount / columns)
  return (
    <>
      <div className="cipher-instruction">
        <p className="eyebrow">{phaseLabel()}</p>
        <p>{t('impulse:game.tapHint')}</p>
      </div>

      <div className="impulse-hud">
        <span className="impulse-chip">
          {t('impulse:game.progress', {
            done: history.length,
            total: sequence.length,
          })}
        </span>
        {timeLeft !== null && (
          <span className="impulse-chip">
            {t('impulse:timer.seconds', { seconds: timeLeft })}
          </span>
        )}
      </div>

      <div
        className="impulse-board"
        style={{
          gridTemplateColumns: `repeat(${columns}, 1fr)`,
          gridTemplateRows: `repeat(${rows}, 1fr)`,
          aspectRatio: `${columns} / ${rows}`,
        }}
      >
        {Array.from({ length: nodeCount }, (_, node) => {
          const isLit = litNode === node
          const isWrong = wrongNode === node
          return (
            <button
              key={node}
              type="button"
              className={
                'impulse-node' +
                (isLit ? ' is-lit' : '') +
                (isWrong ? ' is-wrong' : '')
              }
              onClick={() => handleNodeClick(node)}
              disabled={phase !== 'input' || isSubmitting}
              aria-label={`node ${node + 1}`}
            >
              {String(node + 1).padStart(2, '0')}
            </button>
          )
        })}
      </div>

      {error && <p className="repair-error">{error}</p>}

      <div className="repair-actions">
        <button
          className="repair-submit-button"
          onClick={() => onSubmit(historyRef.current.map(String))}
          disabled={phase !== 'input' || isSubmitting || history.length === 0}
        >
          {isSubmitting
            ? t('impulse:buttons.submitting')
            : t('impulse:buttons.submit')}
        </button>
      </div>
    </>
  )
}
