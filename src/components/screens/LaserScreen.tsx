import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { TFunction } from 'i18next'
import type { EngineMission, MissionSubmission } from '../../api/engineApi'
import type { Screen } from '../../types/game'
import { useActiveMission, type MissionLayer } from '../../hooks/useActiveMission'
import { MissionTimer } from '../MissionTimer'
import { MinigameReady } from '../MinigameReady'
import { LaserGame } from '../LaserGame'

// «Лазер»: серверная схема с зеркалами, которую игрок настраивает, чтобы луч
// попал в приёмник. Экран-клон ImpulseScreen/CommutationScreen: подготовка
// сессии, таймер попытки, отправка ориентаций и финальные состояния.

type LaserSession = {
  gridSize: number
  sourceRow: number
  targetRow: number
  mirrors: { row: number; col: number }[]
  initial: number[]
  timeLimitSeconds: number | null
} | null

interface LaserContent {
  label: string | null
  instruction: string | null
  gridSize: number
  sourceRow: number
  targetRow: number
  mirrors: { row: number; col: number }[]
  initial: number[]
  timeLimitSeconds: number | null
  successTitle: string | null
  successText: string | null
  wrongAnswerText: string | null
}

interface LaserScreenProps {
  missions: EngineMission[]
  onScreenChange: (screen: Screen) => void
  onSubmitMission: (
    missionId: string,
    payload: { sequence?: string[] },
  ) => Promise<MissionSubmission | null>
  onStartAttempt: (missionId: string) => Promise<unknown>
  onExpireMission: (missionId: string) => void
  selectedLayer: MissionLayer | null
}

function asRecord(value: unknown): Record<string, unknown> | null {
  if (value === null || typeof value !== 'object' || Array.isArray(value)) {
    return null
  }
  return value as Record<string, unknown>
}

function asText(value: unknown): string | null {
  return typeof value === 'string' && value.trim() ? value : null
}

function parseLaserContent(mission: EngineMission): LaserContent | null {
  if ((mission.minigameType ?? mission.missionType) !== 'laser') return null

  const ui = asRecord(asRecord(mission.content)?.ui)
  const session: LaserSession = mission.laserSession ?? null
  const gridSize = session?.gridSize
  if (gridSize !== 5 && gridSize !== 6 && gridSize !== 7) return null

  const sourceRow = session?.sourceRow
  const targetRow = session?.targetRow
  if (
    typeof sourceRow !== 'number' ||
    !Number.isInteger(sourceRow) ||
    sourceRow < 0 ||
    sourceRow >= gridSize
  ) {
    return null
  }
  if (
    typeof targetRow !== 'number' ||
    !Number.isInteger(targetRow) ||
    targetRow < 0 ||
    targetRow >= gridSize
  ) {
    return null
  }

  const mirrors = session?.mirrors
  const initial = session?.initial
  if (!Array.isArray(mirrors) || mirrors.length === 0) return null
  if (!Array.isArray(initial) || initial.length !== mirrors.length) return null
  if (!initial.every((value) => value === 0 || value === 1)) return null

  for (const mirror of mirrors) {
    if (
      typeof mirror?.row !== 'number' ||
      !Number.isInteger(mirror.row) ||
      mirror.row < 0 ||
      mirror.row >= gridSize ||
      typeof mirror?.col !== 'number' ||
      !Number.isInteger(mirror.col) ||
      mirror.col < 0 ||
      mirror.col >= gridSize
    ) {
      return null
    }
  }

  const rawTimeLimit = session?.timeLimitSeconds
  const timeLimitSeconds =
    rawTimeLimit === null || rawTimeLimit === undefined
      ? null
      : Number.isInteger(rawTimeLimit) && rawTimeLimit >= 1 && rawTimeLimit <= 3600
        ? rawTimeLimit
        : null

  return {
    label: asText(ui?.label),
    instruction: asText(ui?.instruction),
    gridSize,
    sourceRow,
    targetRow,
    mirrors,
    initial,
    timeLimitSeconds,
    successTitle: asText(ui?.successTitle),
    successText: asText(ui?.successText),
    wrongAnswerText: asText(ui?.wrongAnswerText),
  }
}

function formatAwarded(response: MissionSubmission, t: TFunction): string {
  const parts: string[] = []
  if (response.awarded.root > 0) {
    parts.push(`${response.awarded.root} ROOT`)
  }
  for (const item of response.awarded.items) {
    parts.push(`${item.title} ×${item.quantity}`)
  }
  return parts.length > 0 ? parts.join(' · ') : t('laser:success.noAwards')
}

export function LaserScreen({
  missions,
  onScreenChange,
  onSubmitMission,
  onStartAttempt,
  onExpireMission,
  selectedLayer,
}: LaserScreenProps) {
  const { t } = useTranslation(['laser', 'common'])
  const [resetSignal, setResetSignal] = useState(0)
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [successAward, setSuccessAward] = useState<string | null>(null)
  const [successTitle, setSuccessTitle] = useState<string | null>(null)
  const [successText, setSuccessText] = useState<string | null>(null)
  const [timedOut, setTimedOut] = useState(false)
  const [attemptReady, setAttemptReady] = useState(false)
  // Новую попытку запускает только явное нажатие «ГОТОВ».
  const [confirmedAttemptKey, setConfirmedAttemptKey] = useState<string | null>(null)
  const startedAttemptKeyRef = useRef<string | null>(null)
  const lastSessionKeyRef = useRef<string | null>(null)

  const laserMissions = missions.filter(
    (mission) => (mission.minigameType ?? mission.missionType) === 'laser',
  )
  const mission = useActiveMission(
    laserMissions,
    null,
    selectedLayer ?? undefined,
  )
  const content = mission ? parseLaserContent(mission) : null

  const laserSessionKey =
    mission && mission.laserSession
      ? `${mission.id}:${mission.attemptCount}:${mission.laserSession.gridSize}:${mission.laserSession.sourceRow}:${mission.laserSession.targetRow}:${mission.laserSession.mirrors.map((m) => `${m.row},${m.col}`).join('|')}:${mission.laserSession.initial.join(',')}`
      : null
  const attemptKey = mission ? `${mission.id}:${mission.attemptCount}` : null

  useEffect(() => {
    const active = mission ? parseLaserContent(mission) : null
    if (!active) {
      lastSessionKeyRef.current = null
      return
    }
    if (lastSessionKeyRef.current === laserSessionKey) return
    lastSessionKeyRef.current = laserSessionKey
    setResetSignal((value) => value + 1)
    setError(null)
    setSuccessAward(null)
    setSuccessTitle(null)
    setSuccessText(null)
    setSubmitting(false)
    setTimedOut(false)
  }, [mission, laserSessionKey])

  useEffect(() => {
    if (!mission || timedOut || successAward) return
    if (mission.attemptDeadlineAt) {
      setAttemptReady(true)
      return
    }
    if (!attemptKey || confirmedAttemptKey !== attemptKey) return
    if (startedAttemptKeyRef.current === attemptKey) return
    startedAttemptKeyRef.current = attemptKey
    setAttemptReady(false)
    let active = true
    void onStartAttempt(mission.id).finally(() => {
      if (active) setAttemptReady(true)
    })
    return () => {
      active = false
    }
  }, [attemptKey, mission, timedOut, successAward, onStartAttempt, confirmedAttemptKey])

  async function handleSubmit(sequence: string[]) {
    if (!mission) return
    setSubmitting(true)
    setError(null)
    const response = await onSubmitMission(mission.id, { sequence })
    setSubmitting(false)
    if (!response) {
      setError(t('laser:errors.serverUnavailable'))
      return
    }
    if (!response.accepted) {
      setError(
        response.message ??
          content?.wrongAnswerText ??
          t('laser:game.wrongFallback'),
      )
      setTimedOut(false)
      setResetSignal((value) => value + 1)
      return
    }
    setSuccessAward(formatAwarded(response, t))
    setSuccessTitle(content?.successTitle ?? null)
    setSuccessText(content?.successText ?? null)
  }

  if (successAward) {
    return (
      <section className="segment-screen">
        <p className="eyebrow">{t('laser:header.completedEyebrow')}</p>
        <section className="mission-success-card">
          <span className="file-label">{t('laser:success.label')}</span>
          <div className="mission-success-symbol">✓</div>
          <h3>{successTitle ?? t('laser:success.titleFallback')}</h3>
          <p>{successText ?? t('laser:success.textFallback')}</p>
          <div className="mission-reward-grid">
            <div>
              <span>{t('laser:success.receivedLabel')}</span>
              <strong>{successAward}</strong>
            </div>
          </div>
          <button
            className="repair-submit-button"
            onClick={() => onScreenChange('terminal')}
          >
            {t('laser:buttons.backToContour')}
          </button>
        </section>
      </section>
    )
  }

  if (timedOut) {
    return (
      <section className="segment-screen">
        <p className="eyebrow">{t('laser:header.timeUpEyebrow')}</p>
        <section className="mission-success-card">
          <span className="file-label">{t('laser:timeUp.label')}</span>
          <div className="mission-success-symbol">!</div>
          <h3>{t('laser:timeUp.title')}</h3>
          <p>{content?.wrongAnswerText ?? t('laser:timeUp.wrongFallback')}</p>
          <button
            className="repair-submit-button"
            onClick={() => onScreenChange('terminal')}
          >
            {t('laser:buttons.backToContour')}
          </button>
        </section>
      </section>
    )
  }

  if (!mission || !content) {
    return (
      <section className="segment-screen">
        <p className="eyebrow">{t('laser:errors.noMissionEyebrow')}</p>
        <section className="location-status">
          <span className="location-status-icon">⌖</span>
          <div>
            <strong>{t('laser:errors.noMissionTitle')}</strong>
            <p>{t('laser:errors.noMissionBody')}</p>
          </div>
        </section>
        <button className="back-button" onClick={() => onScreenChange('terminal')}>
          {t('common:backToContour')}
        </button>
      </section>
    )
  }

  // Новая попытка не стартует сама: сначала показываем «ГОТОВ» с описанием,
  // дедлайном миссии, лимитом попытки и оставшимися попытками. Только после
  // подтверждения таймер и мини-игра начинаются. Если сервер уже поставил
  // attemptDeadlineAt (повторный вход в идущую попытку), гейт пропускаем.
  if (!mission.attemptDeadlineAt && confirmedAttemptKey !== attemptKey) {
    return (
      <MinigameReady
        mission={mission}
        code="LASER"
        label={content.label}
        instruction={content.instruction}
        timeLimitSeconds={content.timeLimitSeconds}
        onReady={() => {
          setAttemptReady(false)
          setConfirmedAttemptKey(attemptKey)
        }}
        onBack={() => onScreenChange('terminal')}
        onExpire={() => void onExpireMission(mission.id)}
      />
    )
  }

  if (!attemptReady) {
    return (
      <section className="segment-screen">
        <p className="eyebrow">{t('laser:header.activeMissionEyebrow')}</p>
        <p>{t('common:loading')}</p>
        <button
          className="back-button"
          onClick={() => onScreenChange('terminal')}
        >
          {t('common:backToContour')}
        </button>
      </section>
    )
  }

  const currentAttempt = mission.attemptCount + 1
  const maxAttempts = mission.maxAttempts ?? null
  const isLastAttempt = maxAttempts !== null && currentAttempt === maxAttempts

  const attemptLabel =
    maxAttempts !== null
      ? `${t('laser:timer.attemptOfMax', {
          current: currentAttempt,
          max: maxAttempts,
        })}${isLastAttempt ? t('laser:timer.attemptLastMark') : ''}`
      : t('laser:timer.attemptCurrent', { current: currentAttempt })

  return (
    <section className="segment-screen">
      <p className="eyebrow">{t('laser:header.activeMissionEyebrow')}</p>

      {mission.deadlineAt && (
        <MissionTimer
          deadlineAt={mission.deadlineAt}
          label={t('laser:header.timerLabel')}
          onClick={() => onExpireMission(mission.id)}
        />
      )}

      <button className="back-button" onClick={() => onScreenChange('terminal')}>
        {t('common:backToContour')}
      </button>

      <div className="segment-heading">
        <div>
          <span className="segment-type">LASER</span>
          <h2>{mission.title}</h2>
        </div>
      </div>

      <div className="cipher-timer">{attemptLabel}</div>

      <LaserGame
        gridSize={content.gridSize}
        sourceRow={content.sourceRow}
        targetRow={content.targetRow}
        mirrors={content.mirrors}
        initial={content.initial}
        timeLimitSeconds={content.timeLimitSeconds}
        attemptDeadlineAt={mission.attemptDeadlineAt}
        onSubmit={handleSubmit}
        isSubmitting={submitting}
        resetSignal={resetSignal}
        onTimeout={() => setTimedOut(true)}
        error={error}
      />
    </section>
  )
}