import { useEffect, useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'

// «Лазер»: источник, зеркала и приёмник. Игрок переворачивает зеркала, чтобы
// луч попал в приёмник. Получает готовую серверную сессию и НЕ знает про
// mission/bootstrap — этим занимается LaserScreen.
//
// Владеет: ориентациями зеркал, локальной трассировкой луча для подсветки и
// таймером попытки. Окончательно траекторию проверяет сервер (LaserHandler)
// по своей сессии; клиент присылает только ориентации.
//
// Таймер считает от серверного attemptDeadlineAt (его ставит start-attempt),
// при его отсутствии — legacy-countdown от timeLimitSeconds. При истечении
// времени отправляет пустой массив (гарантированный промах).

export interface LaserGameProps {
  gridSize: number
  sourceRow: number
  targetRow: number
  mirrors: { row: number; col: number }[]
  initial: number[]
  timeLimitSeconds: number | null
  attemptDeadlineAt?: string | null
  onSubmit: (sequence: string[]) => void
  isSubmitting?: boolean
  resetSignal?: number
  onTimeout?: () => void
  error?: string | null
}

const LASER_DIRECTIONS: Record<string, readonly [number, number]> = {
  E: [0, 1],
  S: [1, 0],
  W: [0, -1],
  N: [-1, 0],
}

// 0 = '/', 1 = '\'
const LASER_REFLECTIONS: Record<number, Record<string, string>> = {
  0: { E: 'N', N: 'E', W: 'S', S: 'W' },
  1: { E: 'S', S: 'E', W: 'N', N: 'W' },
}

interface SimPoint {
  x: number
  y: number
}

function simulate(
  gridSize: number,
  sourceRow: number,
  targetRow: number,
  mirrors: { row: number; col: number }[],
  orientations: number[],
): { hit: boolean; points: SimPoint[] } {
  const mirrorIndex = new Map<string, number>()
  mirrors.forEach((mirror, index) => {
    mirrorIndex.set(`${mirror.row},${mirror.col}`, index)
  })

  let row = sourceRow
  let col = 0
  let direction = 'E'
  const seen = new Set<string>()
  const points: SimPoint[] = [{ x: 50, y: (sourceRow + 0.5) * 100 }]
  let hit = false

  for (let guard = 0; guard < gridSize * gridSize * 8 + 32; guard += 1) {
    if (row === targetRow && col === gridSize - 1) {
      hit = true
      break
    }
    const key = `${row},${col},${direction}`
    if (seen.has(key)) break
    seen.add(key)

    const mirror = mirrorIndex.get(`${row},${col}`)
    if (mirror !== undefined) {
      const orientation = orientations[mirror] === 1 ? 1 : 0
      direction = LASER_REFLECTIONS[orientation][direction]
    }
    const delta = LASER_DIRECTIONS[direction]
    row += delta[0]
    col += delta[1]
    if (row < 0 || row >= gridSize || col < 0 || col >= gridSize) break
    points.push({ x: (col + 0.5) * 100, y: (row + 0.5) * 100 })
  }

  return { hit, points }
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

export function LaserGame({
  gridSize,
  sourceRow,
  targetRow,
  mirrors,
  initial,
  timeLimitSeconds,
  attemptDeadlineAt = null,
  onSubmit,
  isSubmitting = false,
  resetSignal = 0,
  onTimeout,
  error,
}: LaserGameProps) {
  const { t } = useTranslation(['laser'])

  const [orientations, setOrientations] = useState<number[]>(initial)
  const [timeLeft, setTimeLeft] = useState<number | null>(null)
  const [phase, setPhase] = useState<'play' | 'sent'>('play')

  const timersRef = useRef<number[]>([])
  const submittedRef = useRef(false)
  const orientationsRef = useRef<number[]>(initial)
  const phaseRef = useRef(phase)
  const localDeadlineRef = useRef<number | null>(null)
  const onSubmitRef = useRef(onSubmit)
  const onTimeoutRef = useRef(onTimeout)
  orientationsRef.current = orientations

  const mirrorsKey = mirrors.map((m) => `${m.row},${m.col}`).join('|')
  const initialKey = initial.join(',')
  const boardKey = `${gridSize}:${sourceRow}:${targetRow}:${mirrorsKey}`

  useEffect(() => {
    timersRef.current.forEach((id) => window.clearTimeout(id))
    timersRef.current = []
    submittedRef.current = false
    setPhase('play')
    setOrientations(initial)
    localDeadlineRef.current =
      attemptDeadlineAt === null && timeLimitSeconds !== null
        ? Date.now() + timeLimitSeconds * 1000
        : null
    setTimeLeft(remainingSeconds(attemptDeadlineAt, timeLimitSeconds))
  }, [boardKey, initialKey, resetSignal, attemptDeadlineAt, timeLimitSeconds])

  useEffect(() => {
    phaseRef.current = phase
    onSubmitRef.current = onSubmit
    onTimeoutRef.current = onTimeout
  }, [phase, onSubmit, onTimeout])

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

  const result = useMemo(
    () => simulate(gridSize, sourceRow, targetRow, mirrors, orientations),
    [gridSize, sourceRow, targetRow, mirrors, orientations],
  )

  const mirrorByKey = useMemo(() => {
    const map = new Map<string, number>()
    mirrors.forEach((mirror, index) => {
      map.set(`${mirror.row},${mirror.col}`, index)
    })
    return map
  }, [mirrors])

  function toggleMirror(index: number) {
    if (phaseRef.current !== 'play' || submittedRef.current) return
    setOrientations((current) =>
      current.map((value, position) =>
        position === index ? 1 - value : value,
      ),
    )
  }

  function handleSubmit() {
    if (phaseRef.current !== 'play' || submittedRef.current) return
    submittedRef.current = true
    setPhase('sent')
    onSubmit(orientationsRef.current.map(String))
  }

  const total = gridSize * gridSize
  const viewSize = gridSize * 100

  return (
    <>
      <div className="cipher-instruction">
        <p className="eyebrow">{t('laser:game.hintTitle')}</p>
        <p>{t('laser:game.hint')}</p>
      </div>

      <div className="laser-hud">
        <span className="laser-chip">
          {t('laser:game.grid', { size: gridSize })}
        </span>
        <span className={'laser-chip' + (result.hit ? ' is-hit' : '')}>
          {result.hit ? t('laser:game.hit') : t('laser:game.miss')}
        </span>
        {timeLeft !== null && (
          <span className="laser-chip">
            {t('laser:timer.seconds', { seconds: timeLeft })}
          </span>
        )}
      </div>

      <div className="laser-board-shell">
        <div
          className="laser-grid"
          style={{
            gridTemplateColumns: `repeat(${gridSize}, 1fr)`,
            gridTemplateRows: `repeat(${gridSize}, 1fr)`,
          }}
        >
          {Array.from({ length: total }, (_, index) => {
            const row = Math.floor(index / gridSize)
            const col = index % gridSize
            const mirrorIndex = mirrorByKey.get(`${row},${col}`)
            const isSource = row === sourceRow && col === 0
            const isTarget = row === targetRow && col === gridSize - 1
            return (
              <button
                key={index}
                type="button"
                className={
                  'laser-cell' +
                  (mirrorIndex !== undefined ? ' has-mirror' : '') +
                  (isSource ? ' is-source' : '') +
                  (isTarget ? ' is-target' : '')
                }
                onClick={() => {
                  if (mirrorIndex !== undefined) toggleMirror(mirrorIndex)
                }}
                disabled={phase !== 'play' || isSubmitting}
                aria-label={`cell ${row + 1}-${col + 1}`}
              />
            )
          })}
        </div>

        <svg
          className="laser-beam-svg"
          viewBox={`0 0 ${viewSize} ${viewSize}`}
          preserveAspectRatio="none"
          aria-hidden="true"
        >
          <polyline
            className={'laser-beam' + (result.hit ? ' is-hit' : '')}
            points={result.points.map((p) => `${p.x},${p.y}`).join(' ')}
          />
          {mirrors.map((mirror, index) => {
            const x = (mirror.col + 0.5) * 100
            const y = (mirror.row + 0.5) * 100
            const orientation = orientations[index] === 1 ? 1 : 0
            return (
              <line
                key={`${mirror.row},${mirror.col}`}
                className="laser-mirror"
                x1={x - 28}
                y1={orientation === 0 ? y + 28 : y - 28}
                x2={x + 28}
                y2={orientation === 0 ? y - 28 : y + 28}
              />
            )
          })}
          <circle
            className="laser-source"
            cx={50}
            cy={(sourceRow + 0.5) * 100}
            r={6}
          />
          <circle
            className="laser-target-ring"
            cx={(gridSize - 0.5) * 100}
            cy={(targetRow + 0.5) * 100}
            r={10}
          />
          <circle
            className="laser-target-core"
            cx={(gridSize - 0.5) * 100}
            cy={(targetRow + 0.5) * 100}
            r={5}
          />
        </svg>
      </div>

      {error && <p className="repair-error">{error}</p>}

      <div className="repair-actions">
        <button
          className="repair-submit-button"
          onClick={handleSubmit}
          disabled={phase !== 'play' || isSubmitting || !result.hit}
        >
          {isSubmitting
            ? t('laser:buttons.submitting')
            : t('laser:buttons.submit')}
        </button>
      </div>
    </>
  )
}
