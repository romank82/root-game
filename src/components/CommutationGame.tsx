import { useEffect, useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'

// «Коммутация»: поворот плиток-проводов, чтобы соединить IN и OUT.
// Получает серверную сессию (base + startRotation + gridSize) и НЕ знает про
// mission/bootstrap — этим занимается CommutationScreen.
//
// Владеет: поворотами плиток, подсветкой достижимых клеток и путём до выхода,
// локальным таймером попытки. Окончательную проверку связности делает сервер
// (CommutationHandler) по своей сессии; клиент присылает только повороты.
//
// Таймер считает от серверного attemptDeadlineAt (его ставит start-attempt),
// при его отсутствии — legacy-countdown от timeLimitSeconds. При истечении
// времени отправляет пустую последовательность (гарантированный промах).

export interface CommutationGameProps {
  gridSize: number
  // Битовые маски рёбер (N=1, E=2, S=4, W=8) для каждой клетки.
  base: number[]
  startRotation: number[]
  timeLimitSeconds: number | null
  attemptDeadlineAt?: string | null
  onSubmit: (sequence: string[]) => void
  isSubmitting?: boolean
  resetSignal?: number
  onTimeout?: () => void
  error?: string | null
}

const DIRECTIONS: ReadonlyArray<readonly [number, number]> = [
  [-1, 0],
  [0, 1],
  [1, 0],
  [0, -1],
]
const BITS = [1, 2, 4, 8]

function rotateMask(mask: number, turns: number): number {
  let rotated = 0
  for (let direction = 0; direction < 4; direction += 1) {
    if (mask & BITS[direction]) {
      rotated |= BITS[(direction + turns) % 4]
    }
  }
  return rotated
}

function analyze(
  gridSize: number,
  base: number[],
  rotations: number[],
): { connected: boolean; reachable: Set<number>; path: Set<number> } {
  const total = gridSize * gridSize
  const edges = base.map((mask, index) =>
    rotateMask(mask, rotations[index] % 4),
  )
  const seen = new Array<boolean>(total).fill(false)
  const parent = new Array<number>(total).fill(-1)
  seen[0] = true
  const queue = [0]
  let head = 0
  while (head < queue.length) {
    const current = queue[head]
    head += 1
    const row = Math.floor(current / gridSize)
    const column = current % gridSize
    for (let direction = 0; direction < 4; direction += 1) {
      if (!(edges[current] & BITS[direction])) continue
      const nextRow = row + DIRECTIONS[direction][0]
      const nextColumn = column + DIRECTIONS[direction][1]
      if (
        nextRow < 0 ||
        nextRow >= gridSize ||
        nextColumn < 0 ||
        nextColumn >= gridSize
      ) {
        continue
      }
      const nextIndex = nextRow * gridSize + nextColumn
      const opposite = (direction + 2) % 4
      if (!(edges[nextIndex] & BITS[opposite])) continue
      if (seen[nextIndex]) continue
      seen[nextIndex] = true
      parent[nextIndex] = current
      queue.push(nextIndex)
    }
  }
  const reachable = new Set<number>()
  for (let index = 0; index < total; index += 1) {
    if (seen[index]) reachable.add(index)
  }
  const path = new Set<number>()
  if (seen[total - 1]) {
    let cursor = total - 1
    while (cursor !== -1) {
      path.add(cursor)
      cursor = parent[cursor]
    }
  }
  return { connected: seen[total - 1], reachable, path }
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

function svgForMask(mask: number): string {
  const coords = [
    [50, 50, 50, 0],
    [50, 50, 100, 50],
    [50, 50, 50, 100],
    [50, 50, 0, 50],
  ]
  let lines = ''
  for (let direction = 0; direction < 4; direction += 1) {
    if (mask & BITS[direction]) {
      const [x1, y1, x2, y2] = coords[direction]
      lines += `<line class="wire" x1="${x1}" y1="${y1}" x2="${x2}" y2="${y2}"></line>`
    }
  }
  return `<svg viewBox="0 0 100 100" aria-hidden="true">${lines}<circle class="hub" cx="50" cy="50" r="6"></circle></svg>`
}

export function CommutationGame({
  gridSize,
  base,
  startRotation,
  timeLimitSeconds,
  attemptDeadlineAt = null,
  onSubmit,
  isSubmitting = false,
  resetSignal = 0,
  onTimeout,
  error,
}: CommutationGameProps) {
  const { t } = useTranslation(['commutation'])

  const [rotations, setRotations] = useState<number[]>(startRotation)
  const [timeLeft, setTimeLeft] = useState<number | null>(null)
  const [phase, setPhase] = useState<'play' | 'sent'>('play')

  const timersRef = useRef<number[]>([])
  const submittedRef = useRef(false)
  const rotationsRef = useRef<number[]>(startRotation)
  const phaseRef = useRef(phase)
  const localDeadlineRef = useRef<number | null>(null)
  const onSubmitRef = useRef(onSubmit)
  const onTimeoutRef = useRef(onTimeout)
  rotationsRef.current = rotations

  const baseKey = base.join(',')
  const startKey = startRotation.join(',')

  useEffect(() => {
    timersRef.current.forEach((id) => window.clearTimeout(id))
    timersRef.current = []
    submittedRef.current = false
    setPhase('play')
    setRotations(startRotation)
    localDeadlineRef.current =
      attemptDeadlineAt === null && timeLimitSeconds !== null
        ? Date.now() + timeLimitSeconds * 1000
        : null
    setTimeLeft(remainingSeconds(attemptDeadlineAt, timeLimitSeconds))
  }, [baseKey, startKey, gridSize, resetSignal, attemptDeadlineAt, timeLimitSeconds])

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

  const analysis = useMemo(
    () => analyze(gridSize, base, rotations),
    [gridSize, base, rotations],
  )

  function handleTileClick(index: number) {
    if (phaseRef.current !== 'play' || submittedRef.current) return
    setRotations((current) =>
      current.map((value, position) =>
        position === index ? (value + 1) % 4 : value,
      ),
    )
  }

  function handleSubmit() {
    if (phaseRef.current !== 'play' || submittedRef.current) return
    submittedRef.current = true
    setPhase('sent')
    onSubmit(rotationsRef.current.map(String))
  }

  const total = gridSize * gridSize

  return (
    <>
      <div className="cipher-instruction">
        <p className="eyebrow">{t('commutation:game.hintTitle')}</p>
        <p>{t('commutation:game.hint')}</p>
      </div>

      <div className="commutation-hud">
        <span className="commutation-chip">
          {t('commutation:game.grid', { size: gridSize })}
        </span>
        <span
          className={
            'commutation-chip' + (analysis.connected ? ' is-connected' : '')
          }
        >
          {analysis.connected
            ? t('commutation:game.connected')
            : t('commutation:game.disconnected')}
        </span>
        {timeLeft !== null && (
          <span className="commutation-chip">
            {t('commutation:timer.seconds', { seconds: timeLeft })}
          </span>
        )}
      </div>

      <div
        className="commutation-board"
        style={{
          gridTemplateColumns: `repeat(${gridSize}, 1fr)`,
          gridTemplateRows: `repeat(${gridSize}, 1fr)`,
        }}
      >
        {Array.from({ length: total }, (_, index) => {
          const isStart = index === 0
          const isEnd = index === total - 1
          const isPath = analysis.path.has(index)
          const isReachable = analysis.reachable.has(index)
          return (
            <button
              key={index}
              type="button"
              className={
                'commutation-tile' +
                (isPath ? ' is-path' : '') +
                (isReachable ? ' is-live' : '') +
                (isStart ? ' is-start' : '') +
                (isEnd ? ' is-end' : '')
              }
              onClick={() => handleTileClick(index)}
              disabled={phase !== 'play' || isSubmitting}
              aria-label={`tile ${index + 1}`}
            >
              <span
                className="commutation-tile-inner"
                style={{ transform: `rotate(${rotations[index] * 90}deg)` }}
                dangerouslySetInnerHTML={{ __html: svgForMask(base[index]) }}
              />
              {isStart && <span className="commutation-tag">IN</span>}
              {isEnd && <span className="commutation-tag is-out">OUT</span>}
            </button>
          )
        })}
      </div>

      {error && <p className="repair-error">{error}</p>}

      <div className="repair-actions">
        <button
          className="repair-submit-button"
          onClick={handleSubmit}
          disabled={
            phase !== 'play' || isSubmitting || !analysis.connected
          }
        >
          {isSubmitting
            ? t('commutation:buttons.submitting')
            : t('commutation:buttons.submit')}
        </button>
      </div>
    </>
  )
}
