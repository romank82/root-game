import { useCallback, useEffect, useState, type CSSProperties } from 'react'
import {
  changeSupportTicketStatus,
  createSupportTelegramLink,
  getSupportTelegramStatus,
  getSupportTicket,
  listSupportTickets,
  replySupportTicket,
  unlinkSupportTelegram,
  type AdminSupportTicket,
  type AdminUser,
} from '../../api/adminApi'

// Раздел «Поддержка»: обращения игроков из Telegram-бота.
//
// Игрок пишет боту /support, выбирает тему кнопкой и отправляет вопрос.
// Обращение попадает сюда; ответ уходит игроку в чат.
//
// Устройство экрана: список слева, переписка справа. Так админ видит, есть
// ли непрочитанные, и не теряет контекст при переключении.

type SupportSectionProps = {
  admin: AdminUser | null
  canWrite: boolean
  onError: (message: string) => void
  onNotice: (message: string) => void
}

const STATUS_LABELS: Record<string, string> = {
  open: 'Новое',
  in_progress: 'В работе',
  closed: 'Закрыто',
}

const STATUS_COLORS: Record<string, string> = {
  open: '#ffcf8a',
  in_progress: '#9fb6ff',
  closed: '#8aac9d',
}

const FILTERS = [
  { value: '', label: 'Все' },
  { value: 'open', label: 'Новые' },
  { value: 'in_progress', label: 'В работе' },
  { value: 'closed', label: 'Закрытые' },
] as const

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
}

const bubbleStyle = (isAdmin: boolean): CSSProperties => ({
  padding: '8px 10px',
  borderRadius: '6px',
  marginBottom: '8px',
  background: isAdmin ? 'rgba(159, 182, 255, 0.12)' : 'rgba(0, 0, 0, 0.28)',
  border: `1px solid ${
    isAdmin ? 'rgba(159, 182, 255, 0.28)' : 'rgba(190, 255, 226, 0.12)'
  }`,
  color: '#dff8eb',
  fontSize: '12px',
  whiteSpace: 'pre-wrap',
  wordBreak: 'break-word',
})

function formatDate(value: string | null): string {
  if (!value) return '—'
  // Показываем локальное время: админ смотрит на «когда пришло», а не на UTC.
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  return date.toLocaleString()
}

export function SupportSection({
  admin,
  canWrite,
  onError,
  onNotice,
}: SupportSectionProps) {
  const [tickets, setTickets] = useState<AdminSupportTicket[]>([])
  const [loading, setLoading] = useState(true)
  const [filter, setFilter] = useState<string>('')
  const [selected, setSelected] = useState<AdminSupportTicket | null>(null)
  const [reply, setReply] = useState('')
  const [busy, setBusy] = useState(false)
  // Уведомления в Telegram: без них админ узнаёт об обращении, только если
  // сам откроет раздел. Игрок при этом ждёт.
  const [telegramLinked, setTelegramLinked] = useState<boolean | null>(null)
  const [linkUrl, setLinkUrl] = useState<string | null>(null)
  const [linkBusy, setLinkBusy] = useState(false)

  const loadTickets = useCallback(
    async (status: string) => {
      setLoading(true)
      try {
        setTickets(await listSupportTickets({ status: status || undefined }))
      } catch (err) {
        onError((err as Error).message)
      } finally {
        setLoading(false)
      }
    },
    [onError],
  )

  useEffect(() => {
    let cancelled = false
    void (async () => {
      try {
        const status = await getSupportTelegramStatus()
        if (!cancelled) setTelegramLinked(status.linked)
      } catch {
        // Статус уведомлений не критичен для работы раздела: молча
        // оставляем неизвестным, список обращений грузим дальше.
        if (!cancelled) setTelegramLinked(null)
      }
    })()
    return () => {
      cancelled = true
    }
  }, [])

  async function connectTelegram() {
    setLinkBusy(true)
    try {
      const result = await createSupportTelegramLink()
      setLinkUrl(result.link)
      onNotice(
        `Ссылка действует ${result.ttlMinutes} мин. Нажмите её — бот привяжет этот чат.`,
      )
    } catch (err) {
      onError((err as Error).message)
    } finally {
      setLinkBusy(false)
    }
  }

  async function disconnectTelegram() {
    setLinkBusy(true)
    try {
      await unlinkSupportTelegram()
      setTelegramLinked(false)
      setLinkUrl(null)
      onNotice('Уведомления в Telegram отключены.')
    } catch (err) {
      onError((err as Error).message)
    } finally {
      setLinkBusy(false)
    }
  }

  useEffect(() => {
    let cancelled = false
    void (async () => {
      try {
        const data = await listSupportTickets({
          status: filter || undefined,
        })
        if (!cancelled) setTickets(data)
      } catch (err) {
        if (!cancelled) onError((err as Error).message)
      } finally {
        if (!cancelled) setLoading(false)
      }
    })()
    return () => {
      cancelled = true
    }
  }, [filter, onError])

  async function openTicket(ticketId: string) {
    setBusy(true)
    try {
      setSelected(await getSupportTicket(ticketId))
      // Открытие отмечает тикет прочитанным — обновляем список, чтобы
      // счётчик непрочитанных не врал.
      await loadTickets(filter)
    } catch (err) {
      onError((err as Error).message)
    } finally {
      setBusy(false)
    }
  }

  async function sendReply() {
    if (!selected) return
    const body = reply.trim()
    if (!body) return

    setBusy(true)
    try {
      const updated = await replySupportTicket(selected.id, body)
      setReply('')
      setSelected(await getSupportTicket(updated.id))
      await loadTickets(filter)
      onNotice(
        updated.delivered
          ? 'Ответ отправлен игроку в Telegram.'
          : 'Ответ сохранён. Доставить в Telegram не удалось — игрок увидит его в следующий раз.',
      )
    } catch (err) {
      onError((err as Error).message)
    } finally {
      setBusy(false)
    }
  }

  async function changeStatus(status: 'in_progress' | 'closed' | 'open') {
    if (!selected) return
    setBusy(true)
    try {
      await changeSupportTicketStatus(selected.id, status)
      setSelected(await getSupportTicket(selected.id))
      await loadTickets(filter)
      onNotice(`Статус изменён: ${STATUS_LABELS[status] ?? status}.`)
    } catch (err) {
      onError((err as Error).message)
    } finally {
      setBusy(false)
    }
  }

  const rows = tickets.map((ticket) => (
    <tr
      key={ticket.id}
      onClick={() => void openTicket(ticket.id)}
      style={{
        cursor: 'pointer',
        background:
          selected?.id === ticket.id ? 'rgba(159, 182, 255, 0.08)' : undefined,
      }}
    >
      <td style={tdStyle}>
        <span
          style={{
            color: STATUS_COLORS[ticket.status] ?? '#dff8eb',
            fontFamily: '"JetBrains Mono", monospace',
          }}
        >
          {STATUS_LABELS[ticket.status] ?? ticket.status}
        </span>
      </td>
      <td style={tdStyle}>
        <div>{ticket.playerName ?? ticket.playerId}</div>
        <div className="admin-muted">{ticket.categoryTitle}</div>
      </td>
      <td style={tdStyle}>
        <div>№{ticket.number}</div>
        <div className="admin-muted">{formatDate(ticket.lastMessageAt)}</div>
      </td>
      <td style={tdStyle}>
        {ticket.unreadForAdmin > 0 ? (
          <span style={{ color: '#ffcf8a', fontWeight: 600 }}>
            {ticket.unreadForAdmin}
          </span>
        ) : (
          <span className="admin-muted">—</span>
        )}
      </td>
    </tr>
  ))

  return (
    <section className="admin-editor">
      <div className="admin-section-heading">
        <h2>Поддержка</h2>
        <button
          type="button"
          className="admin-secondary"
          onClick={() => void loadTickets(filter)}
          disabled={loading}
        >
          Обновить
        </button>
      </div>

      <p className="admin-muted">
        Обращения из Telegram-бота. Игрок пишет боту <code>/support</code>,
        ответ приходит ему в чат.
      </p>

      <div
        style={{
          padding: '10px 12px',
          marginBottom: '14px',
          borderRadius: '6px',
          border: '1px solid rgba(190, 255, 226, 0.16)',
          background: 'rgba(0, 0, 0, 0.2)',
          fontSize: '12px',
        }}
      >
        <div style={{ marginBottom: '8px', color: '#dff8eb' }}>
          Уведомления в Telegram:{' '}
          {telegramLinked === null ? (
            <span className="admin-muted">проверяем…</span>
          ) : telegramLinked ? (
            <span style={{ color: '#9fe0c0' }}>подключены</span>
          ) : (
            <span style={{ color: '#ffcf8a' }}>не подключены</span>
          )}
        </div>

        {telegramLinked === false && (
          <p className="admin-muted" style={{ margin: '0 0 8px' }}>
            Без уведомлений вы узнаете о новом обращении, только открыв этот
            раздел. Игрок при этом ждёт ответа.
          </p>
        )}

        {linkUrl && (
          <p style={{ margin: '0 0 8px' }}>
            <a
              href={linkUrl}
              target="_blank"
              rel="noreferrer"
              style={{ color: '#9fb6ff', wordBreak: 'break-all' }}
            >
              Нажмите, чтобы подключить уведомления
            </a>
          </p>
        )}

        <div style={{ display: 'flex', gap: '6px', flexWrap: 'wrap' }}>
          {telegramLinked === false && (
            <button
              type="button"
              className="admin-primary"
              onClick={() => void connectTelegram()}
              disabled={linkBusy}
            >
              {linkBusy ? 'Готовим ссылку…' : 'Подключить уведомления'}
            </button>
          )}
          {telegramLinked === true && (
            <button
              type="button"
              className="admin-secondary"
              onClick={() => void disconnectTelegram()}
              disabled={linkBusy}
            >
              Отключить уведомления
            </button>
          )}
        </div>
      </div>

      <div style={{ display: 'flex', gap: '6px', marginBottom: '12px' }}>
        {FILTERS.map((item) => (
          <button
            key={item.value || 'all'}
            type="button"
            className={
              filter === item.value ? 'admin-primary' : 'admin-secondary'
            }
            onClick={() => {
              setFilter(item.value)
              setSelected(null)
            }}
          >
            {item.label}
          </button>
        ))}
      </div>

      {loading ? (
        <p className="admin-muted">Загрузка…</p>
      ) : rows.length === 0 ? (
        <p className="admin-muted">Обращений нет.</p>
      ) : (
        <table style={tableStyle}>
          <thead>
            <tr>
              <th style={thStyle}>Статус</th>
              <th style={thStyle}>Игрок</th>
              <th style={thStyle}>Обращение</th>
              <th style={thStyle}>Новых</th>
            </tr>
          </thead>
          <tbody>{rows}</tbody>
        </table>
      )}

      {selected && (
        <div style={{ marginTop: '20px' }}>
          <div className="admin-section-heading">
            <h3>
              Обращение №{selected.number} · {selected.categoryTitle}
            </h3>
            <button
              type="button"
              className="admin-secondary"
              onClick={() => setSelected(null)}
            >
              Закрыть карточку
            </button>
          </div>

          <p className="admin-muted">
            Игрок: {selected.playerName ?? selected.playerId}
            {' · '}
            Статус: {STATUS_LABELS[selected.status] ?? selected.status}
          </p>

          <div style={{ marginBottom: '12px' }}>
            {(selected.messages ?? []).map((message) => (
              <div key={message.id}>
                <div className="admin-muted" style={{ fontSize: '10px' }}>
                  {message.authorType === 'admin'
                    ? `Админ${message.authorName ? ` · ${message.authorName}` : ''}`
                    : 'Игрок'}{' '}
                  · {formatDate(message.createdAt)}
                </div>
                <div style={bubbleStyle(message.authorType === 'admin')}>
                  {message.body}
                </div>
              </div>
            ))}
          </div>

          {selected.status !== 'closed' && (
            <>
              <label style={{ display: 'block', marginBottom: '8px' }}>
                Ответ игроку
                <textarea
                  value={reply}
                  onChange={(event) => setReply(event.target.value)}
                  disabled={!canWrite || busy}
                  rows={4}
                  style={{
                    width: '100%',
                    background: 'rgba(0,0,0,0.3)',
                    border: '1px solid rgba(190,255,226,0.24)',
                    color: '#dff8eb',
                    padding: '8px',
                    borderRadius: '4px',
                    fontFamily: 'inherit',
                    fontSize: '12px',
                    resize: 'vertical',
                  }}
                  placeholder="Что ответить игроку…"
                />
              </label>
              <div style={{ display: 'flex', gap: '6px', flexWrap: 'wrap' }}>
                <button
                  type="button"
                  className="admin-primary"
                  onClick={() => void sendReply()}
                  disabled={!canWrite || busy || !reply.trim()}
                >
                  Отправить
                </button>
                {selected.status === 'open' && (
                  <button
                    type="button"
                    className="admin-secondary"
                    onClick={() => void changeStatus('in_progress')}
                    disabled={!canWrite || busy}
                  >
                    Взять в работу
                  </button>
                )}
                <button
                  type="button"
                  className="admin-danger"
                  onClick={() => void changeStatus('closed')}
                  disabled={!canWrite || busy}
                >
                  Закрыть обращение
                </button>
              </div>
            </>
          )}

          {selected.status === 'closed' && (
            <div style={{ display: 'flex', gap: '6px', alignItems: 'center' }}>
              <p className="admin-muted" style={{ margin: 0 }}>
                Обращение закрыто. Новое сообщение игрока создаст новый тикет.
              </p>
              <button
                type="button"
                className="admin-secondary"
                onClick={() => void changeStatus('open')}
                disabled={!canWrite || busy}
              >
                Переоткрыть
              </button>
            </div>
          )}

          {admin === null && (
            <p className="admin-muted">
              Нужны права на раздел «Поддержка».
            </p>
          )}
        </div>
      )}
    </section>
  )
}
