import { useCallback, useEffect, useState, type CSSProperties } from 'react'
import {
  approveApproval,
  cancelApproval,
  executeSensitiveSettingApproval,
  listApprovals,
  rejectApproval,
  type AdminApprovalRequest,
  type AdminUser,
} from '../../api/adminApi'

// Раздел «Заявки (approvals)». До этого раздела в админке не было вовсе:
// бэкенд давал /admin/approvals (список, approve/reject/cancel) и
// /admin/system-settings/{key}/approval-requests (создать заявку на
// sensitive-настройку) + .../execute (применить), но фронт не обращался к
// этим эндпоинтам ни разу. Итог: описанный в документации approval-процесс
// для sensitive-настроек был недостижим из админки — админ без прав
// super-admin упирался в сообщение «требуется approval супер-админа» без
// возможности что-либо сделать.
//
// Правила (server-side, admin_approvals.py):
//   * одобрить/отклонить может super-admin, и он не может одобрить СВОЮ
//     же заявку (requestor != reviewer);
//   * sensitive-настройку применяет (execute) super-admin;
//   * отменить заявку может её инициатор;
//   * заявка истекает по expiresAt.

type ApprovalsSectionProps = {
  admin: AdminUser | null
  canWrite: boolean
  onError: (message: string) => void
  onNotice: (message: string) => void
}

const STATUS_COLORS: Record<string, string> = {
  pending: '#ffcf8a',
  approved: '#8affc1',
  rejected: '#ff9f9f',
  cancelled: '#8aac9d',
  expired: '#8aac9d',
  executed: '#9fb6ff',
  failed: '#ff9f9f',
}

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

export function ApprovalsSection({
  admin,
  canWrite,
  onError,
  onNotice,
}: ApprovalsSectionProps) {
  const [approvals, setApprovals] = useState<AdminApprovalRequest[]>([])
  const [loading, setLoading] = useState(true)
  const [busyId, setBusyId] = useState<string | null>(null)
  const [comment, setComment] = useState<Record<string, string>>({})

  const isSuperAdmin = admin?.isSuperAdmin ?? false
  const adminId = admin?.id ?? ''

  const reload = useCallback(async () => {
    setLoading(true)
    try {
      setApprovals(await listApprovals())
    } catch (err) {
      onError((err as Error).message)
    } finally {
      setLoading(false)
    }
  }, [onError])

  useEffect(() => {
    let cancelled = false
    void (async () => {
      try {
        const data = await listApprovals()
        if (!cancelled) setApprovals(data)
      } catch (err) {
        if (!cancelled) onError((err as Error).message)
      } finally {
        if (!cancelled) setLoading(false)
      }
    })()
    return () => {
      cancelled = true
    }
  }, [onError])

  async function run(
    id: string,
    action: () => Promise<AdminApprovalRequest>,
    successMessage: string,
  ) {
    setBusyId(id)
    try {
      await action()
      onNotice(successMessage)
      await reload()
    } catch (err) {
      onError((err as Error).message)
    } finally {
      setBusyId(null)
    }
  }

  const rows = approvals.map((approval) => {
    const isOwn = approval.requestedByAdminId === adminId
    const canReview =
      isSuperAdmin && !isOwn && approval.status === 'pending'
    const canExecute =
      isSuperAdmin &&
      approval.status === 'approved' &&
      approval.actionType === 'system_setting.change'
    const canCancel = isOwn && approval.status === 'pending'
    const busy = busyId === approval.id

    return (
      <tr key={approval.id}>
        <td style={tdStyle}>
          <span
            style={{
              color: STATUS_COLORS[approval.status] ?? '#dff8eb',
              fontFamily: '"JetBrains Mono", monospace',
            }}
          >
            {approval.status}
          </span>
        </td>
        <td style={tdStyle}>
          <div>{approval.actionType}</div>
          <div className="admin-muted">{approval.targetEntityType}</div>
          <div style={{ wordBreak: 'break-all' }}>
            {approval.targetEntityId}
          </div>
        </td>
        <td style={tdStyle}>
          <div>{approval.reason ?? '—'}</div>
          {approval.approvalComment && (
            <div className="admin-muted">Решение: {approval.approvalComment}</div>
          )}
          {approval.rejectionComment && (
            <div className="admin-muted">
              Отклонено: {approval.rejectionComment}
            </div>
          )}
          <div className="admin-muted">
            Заявитель: {approval.requestedByAdminId} · до{' '}
            {approval.expiresAt ?? '—'}
          </div>
        </td>
        <td style={tdStyle}>
          {canReview && (
            <div style={{ display: 'flex', gap: '6px', flexWrap: 'wrap' }}>
              <input
                value={comment[approval.id] ?? ''}
                placeholder="Комментарий"
                onChange={(event) =>
                  setComment((prev) => ({
                    ...prev,
                    [approval.id]: event.target.value,
                  }))
                }
                style={{
                  background: 'rgba(0,0,0,0.3)',
                  border: '1px solid rgba(190,255,226,0.24)',
                  color: '#dff8eb',
                  padding: '4px 6px',
                  borderRadius: '4px',
                  minWidth: '120px',
                }}
              />
              <button
                type="button"
                className="admin-primary"
                disabled={busy || !canWrite}
                onClick={() =>
                  void run(
                    approval.id,
                    () =>
                      approveApproval(
                        approval.id,
                        comment[approval.id]?.trim() || undefined,
                      ),
                    'Заявка одобрена.',
                  )
                }
              >
                Одобрить
              </button>
              <button
                type="button"
                className="admin-danger"
                disabled={busy || !canWrite}
                onClick={() =>
                  void run(
                    approval.id,
                    () =>
                      rejectApproval(
                        approval.id,
                        comment[approval.id]?.trim() || undefined,
                      ),
                    'Заявка отклонена.',
                  )
                }
              >
                Отклонить
              </button>
            </div>
          )}
          {canExecute && (
            <button
              type="button"
              className="admin-primary"
              disabled={busy || !canWrite}
              onClick={() =>
                void run(
                  approval.id,
                  () => executeSensitiveSettingApproval(approval.id),
                  'Настройка применена.',
                )
              }
            >
              Применить настройку
            </button>
          )}
          {canCancel && (
            <button
              type="button"
              className="admin-secondary"
              disabled={busy || !canWrite}
              onClick={() =>
                void run(
                  approval.id,
                  () =>
                    cancelApproval(
                      approval.id,
                      comment[approval.id]?.trim() || 'Отменено инициатором',
                    ),
                  'Заявка отменена.',
                )
              }
            >
              Отменить
            </button>
          )}
          {!canReview && !canExecute && !canCancel && (
            <span className="admin-muted">—</span>
          )}
        </td>
      </tr>
    )
  })

  return (
    <section className="admin-editor">
      <div className="admin-section-heading">
        <h2>Заявки (approvals)</h2>
        <button
          type="button"
          className="admin-secondary"
          onClick={() => void reload()}
          disabled={loading}
        >
          Обновить
        </button>
      </div>

      {!isSuperAdmin && (
        <p className="admin-muted">
          Одобрять и применять sensitive-настройки может только super-admin.
          Вы можете видеть свои заявки и отменять их.
        </p>
      )}

      {loading ? (
        <p className="admin-muted">Загрузка…</p>
      ) : rows.length === 0 ? (
        <p className="admin-muted">Заявок нет.</p>
      ) : (
        <table style={tableStyle}>
          <thead>
            <tr>
              <th style={thStyle}>Статус</th>
              <th style={thStyle}>Действие</th>
              <th style={thStyle}>Детали</th>
              <th style={thStyle}>Операции</th>
            </tr>
          </thead>
          <tbody>{rows}</tbody>
        </table>
      )}
    </section>
  )
}
