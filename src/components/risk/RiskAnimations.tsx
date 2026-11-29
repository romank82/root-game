import { useEffect, useRef, useState } from 'react'
import type { RiskWagerStep } from '../../api/engineApi'

/* ============================================================
   Анимации игр раздела «Риск».

   Правило, ради которого всё так устроено: анимация НЕ решает исход.
   Сервер уже вернул карту/кости/сектор/путь, компонент только проигрывает
   движение к этому результату. Если анимация не успела или её отключили —
   состояние всё равно правильное, потому что оно пришло с сервера.

   Механика запуска — `key` по номеру шага. Новый шаг = новая нода = CSS
   анимация играет с начала. Никакого «состояния анимации» и лишних рендеров:
   там, где нужно только проиграть движение, state не нужен вовсе.
   ============================================================ */

const HILO_RANKS = [
  'A', '2', '3', '4', '5', '6', '7', '8', '9', '10', 'J', 'Q', 'K',
] as const

// --- Hi-Lo ----------------------------------------------------------------

export function HiLoCard({
  card,
  step,
}: {
  card: string | undefined
  step: RiskWagerStep | null
}) {
  const shown = step?.outcome.card ?? card ?? '—'
  const index = HILO_RANKS.indexOf(shown as (typeof HILO_RANKS)[number])
  const tone =
    index < 0 ? 'is-mid' : index < 6 ? 'is-lo' : index > 6 ? 'is-hi' : 'is-mid'

  return (
    <div className="risk-stage risk-anim">
      <div
        // Новый шаг — новый ключ: карта «влетает» переворотом, показывая уже
        // выпавший ранг. Старое значение не нужно анимировать отдельно:
        // игрок видит приход новой карты, а не подмену числа.
        key={`hilo-${step?.stepIndex ?? 'start'}`}
        className="risk-card3d is-flipping-in"
        aria-live="polite"
      >
        <div className="risk-card-inner">
          <div className={`risk-card-rank-big ${tone}`}>{shown}</div>
          <div className="risk-card-suit">CARD</div>
        </div>
      </div>
    </div>
  )
}

// --- Кости ----------------------------------------------------------------

// Позиции точек на грани: сетка 3×3, как у настоящей кости.
const DIE_PIPS: Record<number, number[]> = {
  1: [4],
  2: [0, 8],
  3: [0, 4, 8],
  4: [0, 2, 6, 8],
  5: [0, 2, 4, 6, 8],
  6: [0, 2, 3, 5, 6, 8],
}

function Die({ value, animate }: { value: number; animate: boolean }) {
  const on = DIE_PIPS[value] ?? []
  return (
    <div className={`risk-die${animate ? ' is-rolling' : ''}`} aria-hidden="true">
      {Array.from({ length: 9 }, (_, i) => (
        <span key={i} className={`risk-pip${on.includes(i) ? ' is-on' : ''}`} />
      ))}
    </div>
  )
}

export function DiceStage({ step }: { step: RiskWagerStep | null }) {
  const faces = step?.outcome.dice
  const dice: [number, number] =
    faces && faces.length === 2 ? [faces[0], faces[1]] : [3, 4]

  return (
    <div className="risk-stage risk-anim">
      <div className="risk-dice-row" key={`dice-${step?.stepIndex ?? 'start'}`}>
        <Die value={dice[0]} animate={Boolean(step)} />
        <Die value={dice[1]} animate={Boolean(step)} />
      </div>
    </div>
  )
}

// --- Колесо ---------------------------------------------------------------

const WHEEL_COLORS: Record<number, string> = {
  0: '#FF8B7E',
  1500: '#FFC46B',
  2500: '#4da6ff',
  5000: '#2EE6A0',
}

function wheelLabel(milli: number): string {
  return milli === 0 ? '×0' : `×${milli / 1000}`
}

export function WheelStage({
  layout,
  step,
}: {
  layout: number[]
  step: RiskWagerStep | null
}) {
  // Угол колеса копится между спинами: это единственное состояние, которое
  // действительно нужно, иначе колесо каждый раз начинало бы с нуля.
  const [rotation, setRotation] = useState(0)
  const lastStepRef = useRef<number | null>(null)

  useEffect(() => {
    const sector = step?.outcome.sector
    if (!step || sector === undefined || layout.length === 0) return
    if (lastStepRef.current === step.stepIndex) return
    lastStepRef.current = step.stepIndex

    // Указатель сверху = -90°. Сектор должен встать ровно под него.
    const angle = 360 / layout.length
    const center = sector * angle + angle / 2
    setRotation((current) => {
      const currentAngle = ((current % 360) + 360) % 360
      const wanted = (((-90 - center) % 360) + 360) % 360
      const delta = (((wanted - currentAngle) % 360) + 360) % 360
      // Всегда вперёд: колесо не должно «отматываться» назад.
      return current + delta + 360 * 4
    })
  }, [layout, step])

  const cx = 200
  const cy = 200
  const radius = 186
  const inner = 44
  const angle = layout.length > 0 ? 360 / layout.length : 0

  return (
    <div className="risk-wheel-zone risk-anim">
      <div className="risk-wheel-pointer" aria-hidden="true" />
      <svg viewBox="0 0 400 400" role="img" aria-label="Колесо">
        <g
          className="risk-wheel-rot"
          style={{ transform: `rotate(${rotation}deg)` }}
        >
          {layout.map((milli, index) => {
            const a0 = index * angle
            const a1 = (index + 1) * angle
            const x0 = cx + radius * Math.cos((a0 * Math.PI) / 180)
            const y0 = cy + radius * Math.sin((a0 * Math.PI) / 180)
            const x1 = cx + radius * Math.cos((a1 * Math.PI) / 180)
            const y1 = cy + radius * Math.sin((a1 * Math.PI) / 180)
            const mid = ((a0 + a1) / 2) * (Math.PI / 180)
            const labelRadius = (radius + inner) / 2
            const lx = cx + labelRadius * Math.cos(mid)
            const ly = cy + labelRadius * Math.sin(mid)
            return (
              <g key={index}>
                <path
                  d={`M ${cx} ${cy} L ${x0} ${y0} A ${radius} ${radius} 0 0 1 ${x1} ${y1} Z`}
                  fill={WHEEL_COLORS[milli] ?? '#2b3a33'}
                  stroke="#050706"
                  strokeWidth="1.5"
                />
                <text
                  x={lx}
                  y={ly}
                  fill="#04120c"
                  fontSize="11"
                  fontWeight="700"
                  fontFamily="JetBrains Mono, monospace"
                  textAnchor="middle"
                  dominantBaseline="central"
                  transform={`rotate(${(a0 + a1) / 2} ${lx} ${ly})`}
                >
                  {wheelLabel(milli)}
                </text>
              </g>
            )
          })}
        </g>
      </svg>
      <div className="risk-wheel-hub" aria-hidden="true">
        CHIMERA
      </div>
    </div>
  )
}

// --- Плинко ---------------------------------------------------------------

const PLINKO_ROWS = 8
const BOARD_W = 620
const TOP_Y = 46
const PEG_DY = 34
const SLOT_Y = 342
const PEG_R = 4
const ROW_MS = 105

function pegPos(row: number, index: number) {
  const count = row + 1
  const rowWidth = 96 + row * 58
  const y = TOP_Y + row * PEG_DY
  const x =
    count === 1
      ? BOARD_W / 2
      : (BOARD_W - rowWidth) / 2 + (index * rowWidth) / (count - 1)
  return { x, y }
}

function slotPos(slot: number) {
  const left = 78
  const right = BOARD_W - 78
  const width = (right - left) / (PLINKO_ROWS + 1)
  return { x: left + width * slot + width / 2, width }
}

// Цвет слота по множителю: чем выше платит, тем зеленее.
function slotColor(milli: number) {
  if (milli >= 8000) return '#2EE6A0'
  if (milli >= 3000) return '#59eead'
  if (milli >= 1200) return '#ffd36b'
  if (milli >= 600) return '#FFC46B'
  return '#ff9d7e'
}

export function PlinkoStage({
  paytable,
  step,
}: {
  // Множители по слотам приходят с сервера (CMS), в тысячных.
  paytable: number[]
  step: RiskWagerStep | null
}) {
  // Шарик — единственная по-настоящему временная величина: он проходит
  // несколько гвоздей. Всё остальное считается из props.
  const [ball, setBall] = useState<{ x: number; y: number } | null>(null)
  const [hitPeg, setHitPeg] = useState<string | null>(null)
  const timersRef = useRef<number[]>([])
  const lastStepRef = useRef<number | null>(null)

  useEffect(() => {
    if (!step) return
    if (lastStepRef.current === step.stepIndex) return
    const path = step.outcome.path
    if (!path || path.length !== PLINKO_ROWS) return
    lastStepRef.current = step.stepIndex

    timersRef.current.forEach((id) => window.clearTimeout(id))
    timersRef.current = []

    // Путь с сервера: 0 — влево, 1 — вправо. Шарик встаёт на тот гвоздь,
    // по которому сервер считал слот, а не «прыгает в случайную сторону».
    // Первый кадр тоже в таймере: синхронный setState внутри эффекта
    // запускал бы лишний рендер прямо в коммите.
    let rights = 0
    path.forEach((dir, row) => {
      rights += dir
      const peg = pegPos(row, rights)
      timersRef.current.push(
        window.setTimeout(() => {
          setBall({ x: peg.x, y: peg.y })
          setHitPeg(`${row}-${rights}`)
          timersRef.current.push(window.setTimeout(() => setHitPeg(null), 200))
        }, ROW_MS * (row + 1)),
      )
    })

    const slot = slotPos(rights)
    timersRef.current.push(
      window.setTimeout(() => {
        setBall({ x: slot.x, y: SLOT_Y + 8 })
      }, ROW_MS * (PLINKO_ROWS + 1)),
    )
    timersRef.current.push(
      window.setTimeout(() => setBall(null), ROW_MS * (PLINKO_ROWS + 1) + 260),
    )

    return () => {
      timersRef.current.forEach((id) => window.clearTimeout(id))
    }
  }, [step])

  return (
    <div className="risk-board risk-anim">
      <svg
        viewBox={`0 0 ${BOARD_W} 400`}
        preserveAspectRatio="xMidYMid meet"
        role="img"
        aria-label="Плинко"
      >
        {Array.from({ length: PLINKO_ROWS }, (_, row) =>
          Array.from({ length: row + 1 }, (_, index) => {
            const p = pegPos(row, index)
            const hit = hitPeg === `${row}-${index}`
            return (
              <circle
                key={`${row}-${index}`}
                className={`risk-peg${hit ? ' is-hit' : ''}`}
                cx={p.x}
                cy={p.y}
                r={PEG_R}
              />
            )
          }),
        )}
        {paytable.map((milli, slot) => {
          const s = slotPos(slot)
          return (
            <g key={`slot-${slot}`}>
              <rect
                x={s.x - s.width / 2 + 3}
                y={SLOT_Y}
                width={s.width - 6}
                height={30}
                rx={5}
                fill={slotColor(milli)}
                opacity={0.92}
              />
              <text
                x={s.x}
                y={SLOT_Y + 20}
                fill="#04120c"
                fontSize="10"
                fontWeight="700"
                fontFamily="JetBrains Mono, monospace"
                textAnchor="middle"
              >
                ×{(milli / 1000).toFixed(2)}
              </text>
            </g>
          )
        })}
        {ball && <circle className="risk-ball" cx={ball.x} cy={ball.y} r={7} />}
      </svg>
    </div>
  )
}
