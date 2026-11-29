import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import {
  cashOutRiskWagerRound,
  formatChance,
  formatRiskMultiplier,
  formatRootFromNano,
  getActiveRiskWagerRound,
  getRiskWagerConfig,
  startRiskWagerRound,
  stepRiskWagerRound,
  type RiskWagerConfig,
  type RiskWagerRound,
} from '../../api/engineApi'
import { ErrorWithCode } from '../ErrorWithCode'
import {
  DiceStage,
  HiLoCard,
  PlinkoStage,
  WheelStage,
} from './RiskAnimations'

// Раздел «Риск» — игры на ставку ROOT.
// Контракт: docs/risk-wager-contract.md. Контейнер (доступ, оплата газом) —
// docs/risk-section-contract.md.
//
// Ключевое: ни одна вероятность и ни один множитель здесь НЕ считаются.
// Сервер отдаёт betInputs (шанс + готовый множитель) и результат шага; экран
// их рисует. Исход раунда решает сервер по своему seed, поэтому подделка из
// браузера невозможна в принципе.

type RiskWagerProps = {
  // Активный раунд на момент открытия (поднят RiskScreen, чтобы не терять
  // уже списанную ставку при перезапуске Mini App).
  initialRound?: RiskWagerRound | null
  // Вызывается, когда ROOT реально сдвинулся (старт раунда, «Забрать»):
  // родитель перезапрашивает bootstrap, чтобы шапка показала новый баланс.
  onBalanceChange?: () => void
}

type Screen = 'list' | 'play' | 'rules'

const GAME_LABELS: Record<string, string> = {
  hilo: 'Больше / Меньше',
  dice: 'Кости',
  wheel: 'Колесо',
  plinko: 'Плинко',
}

const GAME_TAGLINES: Record<string, string> = {
  hilo: 'Угадай, будет ли следующая карта выше или ниже текущей.',
  dice: 'Угадай, будет ли сумма двух кубиков больше или меньше цели.',
  wheel: 'Крути колесо. Красный сектор сжигает ставку.',
  plinko: 'Бросай шарик по гвоздям. Центральные слоты платят меньше ставки.',
}

const GAME_ICONS: Record<string, string> = {
  hilo: '▲▼',
  dice: '⚄⚅',
  wheel: '◎',
  plinko: '⏷',
}

// Свежий requestId на каждый старт. Идемпотентность на сервере строится на
// нём: повторная отправка того же id не спишет ставку второй раз.
function newRequestId(): string {
  if (typeof crypto !== 'undefined' && 'randomUUID' in crypto) {
    return crypto.randomUUID().replace(/-/g, '')
  }
  return `${Date.now().toString(36)}${Math.random().toString(36).slice(2)}`
}

export function RiskWager({ initialRound, onBalanceChange }: RiskWagerProps) {
  const { t } = useTranslation(['risk', 'common'])
  const [config, setConfig] = useState<RiskWagerConfig | null>(null)
  // Баланс, который показывает сам раздел. Держим отдельно от config: после
  // ставки и после «Забрать» он приходит в ответе сервера и должен
  // обновиться сразу, не дожидаясь повторной загрузки конфига.
  const [balanceNano, setBalanceNano] = useState<string | null>(null)
  const [round, setRound] = useState<RiskWagerRound | null>(
    initialRound ?? null,
  )
  const [screen, setScreen] = useState<Screen>(initialRound ? 'play' : 'list')
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [stake, setStake] = useState(10)
  const [diceTarget, setDiceTarget] = useState(7)
  const [plinkoMode, setPlinkoMode] = useState('medium')
  const [selectedGame, setSelectedGame] = useState<string>('hilo')
  // Текущее время обновляется таймером (Date.now() в теле рендера нечистый).
  // 0 — таймер ещё не тикнул, обратный отсчёт не показываем.
  const [nowMs, setNowMs] = useState(0)
  const startingRef = useRef(false)

  useEffect(() => {
    let cancelled = false
    getRiskWagerConfig()
      .then((data) => {
        if (cancelled) return
        setConfig(data)
        setBalanceNano(data.rootBalanceNano)
        setStake((current) =>
          Math.min(Math.max(current, data.minStakeRoot), data.maxStakeRoot),
        )
      })
      .catch((err: Error) => {
        if (!cancelled) setError(err.message)
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [])

  // Страховка: если родитель не поднял активный раунд, пробуем сами.
  useEffect(() => {
    if (initialRound) return
    let cancelled = false
    getActiveRiskWagerRound()
      .then((active) => {
        if (cancelled || !active) return
        setRound(active)
        setSelectedGame(active.gameType)
        setScreen('play')
      })
      .catch(() => {
        // Не критично: активного раунда может не быть.
      })
    return () => {
      cancelled = true
    }
  }, [initialRound])

  // Тик раз в секунду — для обратного отсчёта истечения раунда.
  useEffect(() => {
    if (!round || round.state !== 'active') return
    const id = window.setInterval(() => setNowMs(Date.now()), 1000)
    return () => window.clearInterval(id)
  }, [round])

  // movesRoot: двигал ли этот ответ ROOT. Старт раунда списывает ставку,
  // «Забрать» начисляет выигрыш — только тогда шапке надо обновиться. Шаг
  // раунда баланс не трогает, лишний запрос bootstrap не нужен.
  const applyRound = (next: RiskWagerRound, movesRoot = false) => {
    setRound(next)
    if (next.rootBalanceNano) setBalanceNano(next.rootBalanceNano)
    if (movesRoot) onBalanceChange?.()
  }

  const handleStart = (gameType: string) => {
    if (!config || busy || startingRef.current) return
    startingRef.current = true
    setBusy(true)
    setError(null)
    const params =
      gameType === 'dice'
        ? { target: diceTarget }
        : gameType === 'plinko'
          ? { mode: plinkoMode }
          : undefined
    startRiskWagerRound({
      gameType,
      stakeRoot: stake,
      requestId: newRequestId(),
      params,
    })
      .then((started) => {
        applyRound(started, true)
        setSelectedGame(gameType)
        setScreen('play')
      })
      .catch((err: Error) => setError(err.message))
      .finally(() => {
        setBusy(false)
        startingRef.current = false
      })
  }

  const handleStep = (input: Record<string, string>) => {
    if (!round || round.state !== 'active' || busy) return
    setBusy(true)
    setError(null)
    // stepIndex — из состояния раунда: повторный тап с тем же индексом
    // сервер отдаст из кэша и не сделает второй бросок.
    stepRiskWagerRound(round.roundId, round.stepCount, input)
      .then(applyRound)
      .catch((err: Error) => setError(err.message))
      .finally(() => setBusy(false))
  }

  const handleCashOut = () => {
    if (!round || busy) return
    // Закрытый раунд: кнопка становится «играть снова».
    if (round.state !== 'active') {
      setRound(null)
      setScreen('list')
      return
    }
    setBusy(true)
    setError(null)
    cashOutRiskWagerRound(round.roundId)
      .then((settled) => applyRound(settled, true))
      .catch((err: Error) => setError(err.message))
      .finally(() => setBusy(false))
  }

  if (loading) {
    return <p>{t('common:loading')}</p>
  }

  if (!config) {
    return <ErrorWithCode message={error} className="admin-alert admin-error" />
  }

  if (!config.enabled) {
    return (
      <article className="message-card">
        <p>{t('risk:wager.disabled')}</p>
      </article>
    )
  }

  const balanceRoot = formatRootFromNano(
    balanceNano ?? config.rootBalanceNano,
  )
  const canAfford = Number(balanceRoot) >= stake

  // ---------- Экран правил ----------
  if (screen === 'rules') {
    return (
      <section className="risk">
        <button
          type="button"
          className="btn-ghost"
          onClick={() => setScreen(round ? 'play' : 'list')}
        >
          {t('risk:wager.back')}
        </button>
        <h2>{GAME_LABELS[selectedGame] ?? selectedGame}</h2>
        <RulesPanel gameType={selectedGame} config={config} />
      </section>
    )
  }

  // ---------- Раунд ----------
  if (screen === 'play' && round) {
    return (
      <section className="risk">
        <ErrorWithCode message={error} className="admin-alert admin-error" />
        <RoundView
          round={round}
          stake={stake}
          busy={busy}
          nowMs={nowMs}
          config={config}
          onStep={handleStep}
          onCashOut={handleCashOut}
          onOpenRules={() => {
            setSelectedGame(round.gameType)
            setScreen('rules')
          }}
        />
      </section>
    )
  }

  // ---------- Список игр ----------
  return (
    <section className="risk">
      <ErrorWithCode message={error} className="admin-alert admin-error" />
      <p className="risk-balance">
        {t('risk:wager.balance', { balance: balanceRoot })}
      </p>

      <div className="risk-stake">
        <button
          type="button"
          className="btn-ghost"
          onClick={() =>
            setStake((v) => Math.max(config.minStakeRoot, v - 5))
          }
          disabled={stake <= config.minStakeRoot}
        >
          −
        </button>
        <span className="risk-stake-value">
          {t('risk:wager.stake')} {stake}
        </span>
        <button
          type="button"
          className="btn-ghost"
          onClick={() =>
            setStake((v) => Math.min(config.maxStakeRoot, v + 5))
          }
          disabled={stake >= config.maxStakeRoot}
        >
          +
        </button>
      </div>
      {!canAfford && (
        <p className="risk-warning">{t('risk:wager.notEnoughRoot')}</p>
      )}

      {/* Параметры игры выбираются ДО старта: цель костей и режим плинко
          входят в снимок раунда на сервере. */}
      <div className="risk-params">
        <label htmlFor="risk-dice-target">
          {t('risk:wager.diceTarget')}
        </label>
        <select
          id="risk-dice-target"
          value={diceTarget}
          onChange={(event) => setDiceTarget(Number(event.target.value))}
        >
          {config.diceTargets.map((target) => (
            <option key={target} value={target}>
              {target}
            </option>
          ))}
        </select>

        <label htmlFor="risk-plinko-mode">
          {t('risk:wager.plinkoMode')}
        </label>
        <select
          id="risk-plinko-mode"
          value={plinkoMode}
          onChange={(event) => setPlinkoMode(event.target.value)}
        >
          <option value="low">НИЗКИЙ</option>
          <option value="medium">СРЕДНИЙ</option>
          <option value="high">ВЫСОКИЙ</option>
        </select>
      </div>

      <div className="risk-games">
        {config.games.map((gameType) => (
          <article key={gameType} className="risk-game">
            <span className="risk-game-icon" aria-hidden="true">
              {GAME_ICONS[gameType] ?? '◆'}
            </span>
            <div>
              <h3>{GAME_LABELS[gameType] ?? gameType}</h3>
              <p>{GAME_TAGLINES[gameType] ?? ''}</p>
            </div>
            <div className="risk-actions">
              <button
                type="button"
                className="btn-primary"
                disabled={busy || !canAfford}
                onClick={() => handleStart(gameType)}
              >
                {busy
                  ? t('risk:wager.starting')
                  : t('risk:wager.playFor', { stake })}
              </button>
              <button
                type="button"
                className="btn-ghost"
                onClick={() => {
                  setSelectedGame(gameType)
                  setScreen('rules')
                }}
              >
                {t('risk:wager.rules')}
              </button>
            </div>
          </article>
        ))}
      </div>
    </section>
  )
}

// ---------------------------------------------------------------------------

type RoundViewProps = {
  round: RiskWagerRound
  stake: number
  busy: boolean
  // Текущее время от родительского таймера; 0 — ещё не тикнул.
  nowMs: number
  config: RiskWagerConfig
  onStep: (input: Record<string, string>) => void
  onCashOut: () => void
  onOpenRules: () => void
}

function RoundView({
  round,
  busy,
  nowMs,
  config,
  onStep,
  onCashOut,
  onOpenRules,
}: RoundViewProps) {
  const { t } = useTranslation(['risk', 'common'])
  const active = round.state === 'active'
  const busted = round.state === 'busted'
  const lastStep = round.step
  const steps = round.steps ?? []
  const cashOutRoot = formatRootFromNano(round.payoutIfCashOutNano)
  const payoutRoot = formatRootFromNano(round.payoutRootNano)
  const stakeRoot = formatRootFromNano(round.stakeRootNano)

  // Обратный отсчёт выводится из nowMs, который тикает в родителе:
  // ни Date.now() в рендере, ни setState внутри эффекта.
  const expiresMs = new Date(round.expiresAt).getTime()
  const leftSeconds =
    nowMs > 0 && Number.isFinite(expiresMs)
      ? Math.max(0, Math.floor((expiresMs - nowMs) / 1000))
      : null

  // Кнопки ставок приходят с сервера: nWin/nTotal и готовый множитель.
  const betInputs = round.betInputs ?? []
  const singleAction = round.gameType === 'wheel' || round.gameType === 'plinko'

  return (
    <>
      <div className="risk-round-head">
        <span className="eyebrow">
          {t('risk:wager.round')} {steps.length + (active ? 1 : 0)}
        </span>
        <span className="risk-round-stake">
          {t('risk:wager.stakeLabel')} {stakeRoot}
        </span>
      </div>

      {active && leftSeconds !== null && (
        <p className="risk-notice">
          {t('risk:wager.expiresIn', { seconds: leftSeconds })}
        </p>
      )}

      {/* Игровое поле. Анимация проигрывает уже принятый сервером исход:
          карта переворачивается к выпавшему рангу, кости падают на нужные
          грани, колесо встаёт сектором под указатель, шарик идёт по тому же
          пути, по которому сервер считал слот. */}
      {round.gameType === 'hilo' && (
        <HiLoCard
          card={round.gameState.card as string | undefined}
          step={lastStep ?? null}
        />
      )}

      {round.gameType === 'dice' && <DiceStage step={lastStep ?? null} />}

      {round.gameType === 'wheel' && (
        <WheelStage layout={config.wheelLayout} step={lastStep ?? null} />
      )}

      {round.gameType === 'plinko' && (
        <PlinkoStage
          paytable={plinkoPaytable(config, round.gameState)}
          step={lastStep ?? null}
        />
      )}

      {round.gameType === 'dice' && (
        <p className="risk-board-note">
          {t('risk:wager.diceTarget')}{' '}
          {String(round.gameState.target ?? '—')}
          {lastStep?.outcome.sum !== undefined
            ? ` · ${t('risk:wager.diceSum')} ${lastStep.outcome.sum}`
            : ''}
        </p>
      )}

      <div className="risk-mult">
        <span className="eyebrow">{t('risk:wager.multiplier')}</span>
        <span className="risk-mult-value">
          {formatRiskMultiplier(round.multiplier)}
        </span>
      </div>

      {/* Кнопки выбора. Для колеса и плинко — одно действие без направления. */}
      {active && (
        <div className="risk-bets">
          {singleAction ? (
            <button
              type="button"
              className="btn-primary"
              disabled={busy}
              onClick={() => onStep({})}
            >
              {round.stepCount === 0
                ? round.gameType === 'wheel'
                  ? t('risk:wager.spin')
                  : t('risk:wager.drop')
                : round.gameType === 'wheel'
                  ? t('risk:wager.spin')
                  : t('risk:wager.dropAgain')}
            </button>
          ) : (
            betInputs.map((bet) => {
              const kind = bet.input.bet
              return (
                <button
                  key={kind}
                  type="button"
                  className={`risk-bet risk-bet-${kind}`}
                  disabled={busy || !bet.available}
                  onClick={() => onStep(bet.input)}
                >
                  <span className="risk-bet-dir">
                    {kind === 'lo'
                      ? t('risk:wager.lower')
                      : kind === 'hi'
                        ? t('risk:wager.higher')
                        : t('risk:wager.same')}
                  </span>
                  <span className="risk-bet-meta">
                    {bet.available
                      ? t('risk:wager.chanceMult', {
                          chance: formatChance(bet.nWin, bet.nTotal),
                          mult: formatRiskMultiplier(bet.ratio),
                        })
                      : t('risk:wager.unavailable')}
                  </span>
                </button>
              )
            })
          )}
        </div>
      )}

      {/* Итог раунда или кнопка «Забрать» — она же рестарт после закрытия. */}
      {active ? (
        <button
          type="button"
          className="btn-primary risk-cashout"
          disabled={busy || round.stepCount === 0}
          onClick={onCashOut}
        >
          {t('risk:wager.cashOut', { amount: cashOutRoot })}
        </button>
      ) : (
        <button
          type="button"
          className={`risk-result ${busted ? 'risk-result-lose' : 'risk-result-win'}`}
          onClick={onCashOut}
        >
          <span className="risk-result-title">
            {busted
              ? t('risk:wager.lost')
              : Number(payoutRoot) < Number(stakeRoot)
                ? t('risk:wager.partial')
                : t('risk:wager.won')}
          </span>
          {!busted && (
            <span className="risk-result-amount">
              {t('risk:wager.payout', { amount: payoutRoot })}
            </span>
          )}
          <span className="risk-result-hint">{t('risk:wager.playAgain')}</span>
        </button>
      )}

      {steps.length > 0 && (
        <div className="risk-history">
          <span className="eyebrow">{t('risk:wager.history')}</span>
          <div className="risk-chips">
            {steps.map((step) => (
              <span
                key={step.stepIndex}
                className={`risk-chip ${
                  step.outcome.bust
                    ? 'risk-chip-lose'
                    : step.outcome.won
                      ? 'risk-chip-win'
                      : 'risk-chip-neutral'
                }`}
              >
                {step.outcome.card ??
                  (step.outcome.sum !== undefined
                    ? step.outcome.sum
                    : step.outcome.multiplierMilli !== undefined
                      ? `×${(step.outcome.multiplierMilli / 1000).toFixed(1)}`
                      : '·')}
              </span>
            ))}
          </div>
        </div>
      )}

      <button type="button" className="btn-ghost" onClick={onOpenRules}>
        {t('risk:wager.rulesLink')}
      </button>

      {round.state !== 'active' && round.serverSeed && (
        <p className="risk-seed">
          {t('risk:wager.seedRevealed', { seed: round.serverSeed })}
        </p>
      )}
      {active && round.serverSeedHash && (
        <p className="risk-seed">
          {t('risk:wager.seedHash', { hash: round.serverSeedHash.slice(0, 24) })}
        </p>
      )}
      {round.multiplierCapMilli > 0 && (
        <p className="risk-seed">
          {t('risk:wager.cap', { cap: round.multiplierCapMilli / 1000 })}
        </p>
      )}
      {config.maxSteps > 0 && (
        <p className="risk-seed">
          {t('risk:wager.maxSteps', { steps: config.maxSteps })}
        </p>
      )}
    </>
  )
}

// ---------------------------------------------------------------------------

// Множители по слотам текущего режима. Режим лежит в состоянии раунда
// (снимок сервера), таблицы — в конфиге CMS.
function plinkoPaytable(
  config: RiskWagerConfig,
  state: Record<string, unknown>,
): number[] {
  const mode =
    typeof state.mode === 'string'
      ? state.mode
      : (Object.keys(config.plinkoPaytables)[0] ?? 'medium')
  const table =
    config.plinkoPaytables[mode] ??
    config.plinkoPaytables.medium ??
    Object.values(config.plinkoPaytables)[0] ??
    []
  // Подстраховка на случай, если таблица пришла короткой: показываем 9 слотов.
  const slots = config.plinkoRows + 1
  if (table.length >= slots) return table
  return [...table, ...Array(slots - table.length).fill(0)]
}

// Панель правил: текст и таблица шансов в человеческом виде. Шансы считаются
// из чисел исходов сервера, множители — из его же ответа.
function RulesPanel({
  gameType,
  config,
}: {
  gameType: string
  config: RiskWagerConfig
}) {
  const { t } = useTranslation(['risk'])

  if (gameType === 'hilo') {
    const ranks = ['A', '2', '3', '4', '5', '6', '7', '8', '9', '10', 'J', 'Q', 'K']
    return (
      <>
        <p>{t('risk:rules.hilo.intro')}</p>
        <p>{t('risk:rules.hilo.sameOnEdges')}</p>
        <table className="risk-odds">
          <thead>
            <tr>
              <th>{t('risk:rules.hilo.card')}</th>
              <th>{t('risk:rules.hilo.lower')}</th>
              <th>{t('risk:rules.hilo.same')}</th>
              <th>{t('risk:rules.hilo.higher')}</th>
            </tr>
          </thead>
          <tbody>
            {ranks.map((rank, index) => {
              const nLo = index
              const nHi = 12 - index
              return (
                <tr key={rank}>
                  <td>{rank}</td>
                  <td>{nLo > 0 ? `${Math.round((nLo / 13) * 100)}%` : '—'}</td>
                  <td>8%</td>
                  <td>{nHi > 0 ? `${Math.round((nHi / 13) * 100)}%` : '—'}</td>
                </tr>
              )
            })}
          </tbody>
        </table>
        <p className="risk-notice">
          {t('risk:rules.houseEdge', { edge: config.houseEdgeBps / 100, returnPct: (10000 - config.houseEdgeBps) / 100 })}
        </p>
      </>
    )
  }

  if (gameType === 'dice') {
    const combos = (sum: number) => (sum <= 7 ? sum - 1 : 13 - sum)
    const sums = [2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12]
    return (
      <>
        <p>{t('risk:rules.dice.intro')}</p>
        <p>{t('risk:rules.dice.equalLoses')}</p>
        <p>{t('risk:rules.dice.closedTargets')}</p>
        <table className="risk-odds">
          <thead>
            <tr>
              <th>{t('risk:rules.dice.sum')}</th>
              <th>{t('risk:rules.dice.combos')}</th>
              <th>{t('risk:rules.dice.chance')}</th>
            </tr>
          </thead>
          <tbody>
            {sums.map((sum) => (
              <tr key={sum}>
                <td>{sum}</td>
                <td>
                  {combos(sum)} / 36
                </td>
                <td>{Math.round((combos(sum) / 36) * 100)}%</td>
              </tr>
            ))}
          </tbody>
        </table>
        <p className="risk-notice">
          {t('risk:rules.houseEdge', { edge: config.houseEdgeBps / 100, returnPct: (10000 - config.houseEdgeBps) / 100 })}
        </p>
      </>
    )
  }

  if (gameType === 'wheel') {
    const layout = config.wheelLayout
    const counts = new Map<number, number>()
    layout.forEach((m) => counts.set(m, (counts.get(m) ?? 0) + 1))
    return (
      <>
        <p>{t('risk:rules.wheel.intro')}</p>
        <p>{t('risk:rules.wheel.cumulative')}</p>
        <table className="risk-odds">
          <thead>
            <tr>
              <th>{t('risk:rules.wheel.sector')}</th>
              <th>{t('risk:rules.wheel.count')}</th>
              <th>{t('risk:rules.wheel.chance')}</th>
            </tr>
          </thead>
          <tbody>
            {[...counts.entries()]
              .sort((a, b) => a[0] - b[0])
              .map(([multiplier, count]) => (
                <tr key={multiplier}>
                  <td>
                    {multiplier === 0 ? t('risk:rules.wheel.fail') : `×${multiplier / 1000}`}
                  </td>
                  <td>
                    {count} / {layout.length}
                  </td>
                  <td>{Math.round((count / layout.length) * 100)}%</td>
                </tr>
              ))}
          </tbody>
        </table>
        <p className="risk-notice">
          {t('risk:rules.houseEdge', { edge: config.houseEdgeBps / 100, returnPct: (10000 - config.houseEdgeBps) / 100 })}
        </p>
      </>
    )
  }

  // plinko
  return (
    <>
      <p>{t('risk:rules.plinko.intro')}</p>
      <p>{t('risk:rules.plinko.centre')}</p>
      <p>{t('risk:rules.plinko.modes')}</p>
      <table className="risk-odds">
        <thead>
          <tr>
            <th>{t('risk:rules.plinko.mode')}</th>
            {Object.values(config.plinkoPaytables)[0]?.map((_, index) => (
              <th key={index}>{index}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {Object.entries(config.plinkoPaytables).map(([mode, table]) => (
            <tr key={mode}>
              <td>{mode.toUpperCase()}</td>
              {table.map((value, index) => (
                <td key={index}>×{(value / 1000).toFixed(2)}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
      <p className="risk-notice">
        {t('risk:rules.houseEdge', { edge: config.houseEdgeBps / 100, returnPct: (10000 - config.houseEdgeBps) / 100 })}
      </p>
    </>
  )
}
