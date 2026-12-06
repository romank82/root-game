import { useEffect, useState, type CSSProperties } from 'react'
import {
  listDeposits,
  matchDeposit,
  rejectDeposit,
  type AdminDeposit,
} from '../../api/adminApi'
import { formatRootFromNano } from '../../utils/formatRoot'

// P1-5 аудита TON-ввода: админ-разбор поступлений ROOT-jetton.
//
// Зачем экран: поллер зачисляет автоматически только когда адрес отправителя
// уже привязан к игроку (TonWallet). Иначе перевод остаётся `pending` —
// деньги на сейфе есть, в ledger нет. До этого экрана такие строки не видел
// никто, и игрок молча терял пополнение.
//
// `rejected` показываем тоже: там видна причина (выключенный депозит, ниже
// минимума, чужой jetton, не тот адрес) — по ней админ понимает, что чинить.

type StatusFilter = '' | 'pending' | 'confirmed' | 'rejected'
type PeriodFilter = 'day' | 'week' | 'month' | 'all'

const PAGE_SIZE = 50

const STATUS_OPTIONS: { value: StatusFilter; label: string }[] = [
  { value: 'pending', label: 'pending · ждут разбора' },
  { value: '', label: 'Все статусы' },
  { value: 'confirmed', label: 'confirmed · зачислено' },
  { value: 'rejected', label: 'rejected · отклонено' },
]

const PERIOD_OPTIONS: { value: PeriodFilter; label: string }[] = [
  { value: 'all', label: 'all · всё время' },
  { value: 'day', label: 'day · 24 часа' },
  { value: 'week', label: 'week · 7 дней' },
  { value: 'month', label: 'month · 30 дней' },
]

const thStyle: CSSProperties = {
  textAlign: 'left',
  padding: '8px 10px',
  borderBottom: '1px solid rgba(190, 255, 226, 0.24)',
  color: '#8aac9d',
  fontSize: '10px',
  letterSpacing: '0.08em',
  textTransform: 'uppercase',
}

const tdStyle: CSSProperties = {
  padding: '8px 10px',
  borderBottom: '1px solid rgba(190, 255, 226, 0.08)',
  color: '#dff8eb',
  verticalAlign: 'top',
}

const tableStyle: CSSProperties = {
  width: '100%',
  borderCollapse: 'collapse',
  fontSize: '12px',
  fontFamily: '"IBM Plex Mono", monospace',
}

function formatDate(value: string | null): string {
  if (!value) return '—'
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString('ru-RU')
}

function shorten(value: string | null | undefined, head = 9, tail = 6): string {
  if (!value) return '—'
  return value.length > head + tail + 1
    ? `${value.slice(0, head)}…${value.slice(-tail)}`
    : value
}

export function DepositsSection({
  onOpenPlayer,
}: {
  // Переход в карточку игрока: из поступления админ должен попадать к тому,
  // кому это пополнение принадлежит.
  onOpenPlayer?: (playerId: string) => void
} = {}) {
  const [deposits, setDeposits] = useState<AdminDeposit[]>([])
  const [total, setTotal] = useState(0)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [actionMsg, setActionMsg] = useState('')
  // По умолчанию — pending: это очередь разбора, ради которой экран и нужен.
  const [statusFilter, setStatusFilter] = useState<StatusFilter>('pending')
  const [playerIdFilter, setPlayerIdFilter] = useState('')
  const [periodFilter, setPeriodFilter] = useState<PeriodFilter>('all')
  const [offset, setOffset] = useState(0)
  const [reload, setReload] = useState(0)
  const [acting, setActing] = useState(false)
  // Инлайн-форма сопоставления: playerId руками вводить неудобно, поэтому
  // показываем поля прямо под выбранной строкой.
  const [matchDepositId, setMatchDepositId] = useState<string | null>(null)
  const [matchPlayerId, setMatchPlayerId] = useState('')
  const [matchReason, setMatchReason] = useState('')

  useEffect(() => {
    let cancelled = false
    setLoading(true)
    setError('')

    listDeposits({
      status: statusFilter === '' ? undefined : statusFilter,
      playerId: playerIdFilter.trim() || undefined,
      period: periodFilter,
      limit: PAGE_SIZE,
      offset,
    })
      .then((data) => {
        if (!cancelled) {
          setDeposits(data.deposits)
          setTotal(data.total)
        }
      })
      .catch((requestError) => {
        if (!cancelled) {
          setError(
            requestError instanceof Error
              ? requestError.message
              : 'Не удалось загрузить поступления.',
          )
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })

    return () => {
      cancelled = true
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [statusFilter, playerIdFilter, periodFilter, offset, reload])

  const applyFilters = () => {
    setOffset(0)
    setReload((tick) => tick + 1)
  }

  const startMatch = (deposit: AdminDeposit) => {
    setMatchDepositId(deposit.id)
    setMatchPlayerId('')
    setMatchReason('')
    setError('')
    setActionMsg('')
  }

  const cancelMatch = () => {
    setMatchDepositId(null)
    setMatchPlayerId('')
    setMatchReason('')
  }

  const handleMatch = async (deposit: AdminDeposit) => {
    if (matchPlayerId.trim() === '') {
      setError('Укажите Player ID игрока, которому зачислить.')
      return
    }
    if (matchReason.trim() === '') {
      setError('Укажите причину зачисления.')
      return
    }
    setActing(true)
    setError('')
    setActionMsg('')
    try {
      const result = await matchDeposit(
        deposit.id,
        matchPlayerId.trim(),
        matchReason.trim(),
      )
      setActionMsg(
        `Зачислено ${result.amountRoot} ROOT игроку ${
          result.playerNickname ?? result.playerId
        }.`,
      )
      cancelMatch()
      setReload((tick) => tick + 1)
    } catch (requestError) {
      setError(
        requestError instanceof Error
          ? requestError.message
          : 'Не удалось зачислить поступление.',
      )
    } finally {
      setActing(false)
    }
  }

  const handleReject = async (deposit: AdminDeposit) => {
    const reason = window.prompt(`Причина отклонения поступления ${deposit.id}:`)
    if (reason === null) return
    if (reason.trim() === '') {
      setError('Укажите причину отклонения.')
      return
    }
    setActing(true)
    setError('')
    setActionMsg('')
    try {
      const result = await rejectDeposit(deposit.id, reason.trim())
      setActionMsg(`Поступление ${result.id} отклонено: ${result.status}.`)
      setReload((tick) => tick + 1)
    } catch (requestError) {
      setError(
        requestError instanceof Error
          ? requestError.message
          : 'Не удалось отклонить поступление.',
      )
    } finally {
      setActing(false)
    }
  }

  const shownFrom = total === 0 ? 0 : offset + 1
  const shownTo = total === 0 ? 0 : Math.min(offset + PAGE_SIZE, total)

  return (
    <>
      <div className="admin-editor-title">
        <div>
          <p className="admin-kicker">CHIMERA PROTOCOL / DEPOSITS</p>
          <h2>Пополнения ROOT</h2>
          <p className="admin-muted">
            Входящие ROOT-jetton: разбор застрявших переводов и зачисление
            вручную.
          </p>
        </div>
        <span
          className="admin-muted"
          style={{ fontSize: 11, maxWidth: 340, textAlign: 'right' }}
        >
          `pending` — перевод пришёл, но адрес отправителя не привязан к
          игроку. Зачисление создаёт immutable-проводку; повторное
          зачисление того же перевода запрещено.
        </span>
      </div>

      <section className="admin-editor" style={{ marginTop: '24px' }}>
        <p className="admin-kicker">DEPOSITS / FILTERS</p>
        <h2 style={{ marginTop: '4px', marginBottom: '16px' }}>Фильтры</h2>

        <div
          style={{
            display: 'flex',
            flexWrap: 'wrap',
            alignItems: 'end',
            gap: '12px',
            marginBottom: '16px',
          }}
        >
          <label style={{ flex: '0 0 210px' }}>
            Статус
            <select
              value={statusFilter}
              onChange={(event) => {
                setStatusFilter(event.target.value as StatusFilter)
                setOffset(0)
              }}
            >
              {STATUS_OPTIONS.map((option) => (
                <option key={option.value} value={option.value}>
                  {option.label}
                </option>
              ))}
            </select>
          </label>
          <label style={{ flex: '1 1 220px' }}>
            Player ID
            <input
              type="text"
              value={playerIdFilter}
              onChange={(event) => {
                setPlayerIdFilter(event.target.value)
                setOffset(0)
              }}
              placeholder="например, player-3ab12cd4ef"
            />
          </label>
          <label style={{ flex: '0 0 190px' }}>
            Период
            <select
              value={periodFilter}
              onChange={(event) => {
                setPeriodFilter(event.target.value as PeriodFilter)
                setOffset(0)
              }}
            >
              {PERIOD_OPTIONS.map((option) => (
                <option key={option.value} value={option.value}>
                  {option.label}
                </option>
              ))}
            </select>
          </label>
          <button
            className="admin-primary"
            onClick={applyFilters}
            disabled={loading}
          >
            Применить
          </button>
        </div>

        {loading && <p className="admin-muted">Загрузка поступлений…</p>}

        {error && <p className="admin-alert admin-error">{error}</p>}
        {actionMsg && <p className="admin-alert admin-notice">{actionMsg}</p>}

        {!loading && deposits.length === 0 && !error && (
          <p className="admin-muted">Поступлений не найдено.</p>
        )}

        {!loading && deposits.length > 0 && (
          <div style={{ overflowX: 'auto' }}>
            <table style={tableStyle}>
              <thead>
                <tr>
                  <th style={thStyle}>ID</th>
                  <th style={thStyle}>Игрок</th>
                  <th style={thStyle}>Amount</th>
                  <th style={thStyle}>Отправитель</th>
                  <th style={thStyle}>Статус</th>
                  <th style={thStyle}>TxHash</th>
                  <th style={thStyle}>Создано</th>
                  <th style={thStyle} />
                </tr>
              </thead>
              <tbody>
                {deposits.map((deposit) => (
                  <tr key={deposit.id}>
                    <td style={tdStyle}>{shorten(deposit.id)}</td>
                    <td style={tdStyle}>
                      {deposit.playerId ? (
                        <button
                          type="button"
                          onClick={() => onOpenPlayer?.(deposit.playerId!)}
                          title={deposit.playerId}
                          style={{
                            background: 'none',
                            border: 'none',
                            padding: 0,
                            font: 'inherit',
                            color: '#8affc1',
                            textDecoration: 'underline',
                            textDecorationStyle: 'dotted',
                            textUnderlineOffset: '3px',
                            cursor: 'pointer',
                          }}
                        >
                          {deposit.playerNickname ??
                            shorten(deposit.playerId)}
                        </button>
                      ) : (
                        <span className="admin-muted">не сопоставлен</span>
                      )}
                    </td>
                    <td style={tdStyle}>
                      {formatRootFromNano(deposit.amountNano)}
                    </td>
                    <td style={tdStyle}>
                      {shorten(deposit.fromAddress, 7, 5)}
                    </td>
                    <td style={tdStyle}>
                      {deposit.status}
                      {/* Причина, записанная deposit_service: без неё
                          rejected не отличить от «чужого jetton» или
                          «ниже минимума». */}
                      {deposit.reason && (
                        <div
                          style={{
                            marginTop: 4,
                            fontSize: 11,
                            maxWidth: 260,
                            color: '#ff9d9d',
                            wordBreak: 'break-word',
                          }}
                          title={deposit.reason}
                        >
                          {deposit.reason}
                        </div>
                      )}
                    </td>
                    <td style={tdStyle}>{shorten(deposit.txHash)}</td>
                    <td style={tdStyle}>{formatDate(deposit.createdAt)}</td>
                    <td style={tdStyle}>
                      {deposit.status === 'pending' && (
                        <div
                          style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}
                        >
                          <button
                            type="button"
                            className="admin-secondary"
                            onClick={() => startMatch(deposit)}
                            disabled={acting}
                          >
                            Зачислить
                          </button>
                          <button
                            type="button"
                            className="admin-secondary"
                            onClick={() => handleReject(deposit)}
                            disabled={acting}
                          >
                            Отклонить
                          </button>
                        </div>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}

        {/* Инлайн-форма сопоставления: два поля + подтверждение. */}
        {matchDepositId && (
          <div
            style={{
              marginTop: '16px',
              padding: '14px',
              border: '1px solid rgba(190, 255, 226, 0.24)',
              borderRadius: '8px',
            }}
          >
            <p className="admin-kicker">DEPOSITS / MATCH</p>
            <p className="admin-muted" style={{ marginTop: 4 }}>
              Поступление {shorten(matchDepositId)} будет зачислено выбранному
              игроку. Действие необратимо: создаётся immutable-проводка.
            </p>
            <div
              style={{
                display: 'flex',
                flexWrap: 'wrap',
                alignItems: 'end',
                gap: '12px',
                marginTop: '12px',
              }}
            >
              <label style={{ flex: '1 1 240px' }}>
                Player ID
                <input
                  type="text"
                  value={matchPlayerId}
                  onChange={(event) => setMatchPlayerId(event.target.value)}
                  placeholder="player-3ab12cd4ef"
                />
              </label>
              <label style={{ flex: '1 1 240px' }}>
                Причина
                <input
                  type="text"
                  value={matchReason}
                  onChange={(event) => setMatchReason(event.target.value)}
                  placeholder="например, игрок прислал адрес в поддержку"
                />
              </label>
              <button
                className="admin-primary"
                onClick={() => {
                  const deposit = deposits.find(
                    (row) => row.id === matchDepositId,
                  )
                  if (deposit) void handleMatch(deposit)
                }}
                disabled={acting}
              >
                {acting ? 'Зачисляем…' : 'Зачислить'}
              </button>
              <button
                className="admin-secondary"
                onClick={cancelMatch}
                disabled={acting}
              >
                Отмена
              </button>
            </div>
          </div>
        )}

        <div
          style={{
            display: 'flex',
            flexWrap: 'wrap',
            alignItems: 'center',
            gap: '14px',
            marginTop: '18px',
          }}
        >
          <button
            className="admin-secondary"
            onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}
            disabled={loading || offset === 0}
          >
            ← Назад
          </button>
          <span className="admin-muted">
            Показано {shownFrom}–{shownTo} из {total}
          </span>
          <button
            className="admin-secondary"
            onClick={() => setOffset(offset + PAGE_SIZE)}
            disabled={loading || offset + PAGE_SIZE >= total}
          >
            Вперёд →
          </button>
        </div>
      </section>
    </>
  )
}
