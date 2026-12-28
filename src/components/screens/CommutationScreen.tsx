import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { TFunction } from 'i18next'
import type { EngineMission, MissionSubmission } from '../../api/engineApi'
import type { Screen } from '../../types/game'
import { useActiveMission, type MissionLayer } from '../../hooks/useActiveMission'
import { MissionTimer } from '../MissionTimer'
import { MinigameReady } from '../MinigameReady'
import { CommutationGame } from '../CommutationGame'

// «Коммутация»: серверная схема-остовное дерево, которую игрок «собирает»
// поворотами плиток. Экран-клон ImpulseScreen: подготовка сессии, таймер
// попытки, отправка поворотов и финальные состояния.

type CommutationSession = {
  gridSize: number
  base: number[]
  startRotation: number[]
  timeLimitSeconds: number | null
} | null

interface CommutationContent {
  label: string | null
  instruction: string | null
  gridSize: number
  base: number[]
  startRotation: number[]
  timeLimitSeconds: number | null
  successTitle: string | null
  successText: string | null
  wrongAnswerText: string | null
}

interface CommutationScreenProps {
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

function parseCommutationContent(
  mission: EngineMission,
): CommutationContent | null {
  if ((mission.minigameType ?? mission.missionType) !== 'commutation') return null

  const ui = asRecord(asRecord(mission.content)?.ui)
  const session: CommutationSession = mission.commutationSession ?? null
  const gridSize = session?.gridSize
  const base = session?.base
  const startRotation = session?.startRotation

  if (gridSize !== 4 && gridSize !== 5 && gridSize !== 6) return null
  const total = gridSize * gridSize
  if (!Array.isArray(base) || base.length !== total) return null
  if (!base.every((mask) => Number.isInteger(mask) && mask >= 0 && mask <= 15)) {
    return null
  }
  if (!Array.isArray(startRotation) || startRotation.length !== total) {
    return null
  }
  if (
    !startRotation.every(
      (value) => Number.isInteger(value) && value >= 0 && value <= 3,
    )
  ) {
    return null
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
    base,
    startRotation,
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
  return parts.length > 0 ? parts.join(' · ') : t('commutation:success.noAwards')
}

export function CommutationScreen({
  missions,
  onScreenChange,
  onSubmitMission,
  onStartAttempt,
  onExpireMission,
  selectedLayer,
}: CommutationScreenProps) {
  const { t } = useTranslation(['commutation', 'common'])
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

  const commutationMissions = missions.filter(
    (mission) => (mission.minigameType ?? mission.missionType) === 'commutation',
  )
  const mission = useActiveMission(
    commutationMissions,
    null,
    selectedLayer ?? undefined,
  )
  const content = mission ? parseCommutationContent(mission) : null

  const commutationSessionKey =
    mission && mission.commutationSession
      ? `${mission.id}:${mission.attemptCount}:${mission.commutationSession.gridSize}:${mission.commutationSession.base.join(',')}:${mission.commutationSession.startRotation.join(',')}`
      : null
  const attemptKey = mission ? `${mission.id}:${mission.attemptCount}` : null

  useEffect(() => {
    const active = mission ? parseCommutationContent(mission) : null
    if (!active) {
      lastSessionKeyRef.current = null
      return
    }
    if (lastSessionKeyRef.current === commutationSessionKey) return
    lastSessionKeyRef.current = commutationSessionKey
    setResetSignal((value) => value + 1)
    setError(null)
    setSuccessAward(null)
    setSuccessTitle(null)
    setSuccessText(null)
    setSubmitting(false)
    setTimedOut(false)
  }, [mission, commutationSessionKey])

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
      setError(t('commutation:errors.serverUnavailable'))
      return
    }
    if (!response.accepted) {
      setError(
        response.message ??
          content?.wrongAnswerText ??
          t('commutation:game.wrongFallback'),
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
        <p className="eyebrow">{t('commutation:header.completedEyebrow')}</p>
        <section className="mission-success-card">
          <span className="file-label">{t('commutation:success.label')}</span>
          <div className="mission-success-symbol">✓</div>
          <h3>{successTitle ?? t('commutation:success.titleFallback')}</h3>
          <p>{successText ?? t('commutation:success.textFallback')}</p>
          <div className="mission-reward-grid">
            <div>
              <span>{t('commutation:success.receivedLabel')}</span>
              <strong>{successAward}</strong>
            </div>
          </div>
          <button
            className="repair-submit-button"
            onClick={() => onScreenChange('terminal')}
          >
            {t('commutation:buttons.backToContour')}
          </button>
        </section>
      </section>
    )
  }

  if (timedOut) {
    return (
      <section className="segment-screen">
        <p className="eyebrow">{t('commutation:header.timeUpEyebrow')}</p>
        <section className="mission-success-card">
          <span className="file-label">{t('commutation:timeUp.label')}</span>
          <div className="mission-success-symbol">!</div>
          <h3>{t('commutation:timeUp.title')}</h3>
          <p>
            {content?.wrongAnswerText ?? t('commutation:timeUp.wrongFallback')}
          </p>
          <button
            className="repair-submit-button"
            onClick={() => onScreenChange('terminal')}
          >
            {t('commutation:buttons.backToContour')}
          </button>
        </section>
      </section>
    )
  }

  if (!mission || !content) {
    return (
      <section className="segment-screen">
        <p className="eyebrow">{t('commutation:errors.noMissionEyebrow')}</p>
        <section className="location-status">
          <span className="location-status-icon">⌖</span>
          <div>
            <strong>{t('commutation:errors.noMissionTitle')}</strong>
            <p>{t('commutation:errors.noMissionBody')}</p>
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
        code="COMMUTATION"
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
        <p className="eyebrow">{t('commutation:header.activeMissionEyebrow')}</p>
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
      ? `${t('commutation:timer.attemptOfMax', {
          current: currentAttempt,
          max: maxAttempts,
        })}${isLastAttempt ? t('commutation:timer.attemptLastMark') : ''}`
      : t('commutation:timer.attemptCurrent', { current: currentAttempt })

  return (
    <section className="segment-screen">
      <p className="eyebrow">{t('commutation:header.activeMissionEyebrow')}</p>

      {mission.deadlineAt && (
        <MissionTimer
          deadlineAt={mission.deadlineAt}
          label={t('commutation:header.timerLabel')}
          onClick={() => onExpireMission(mission.id)}
        />
      )}

      <button className="back-button" onClick={() => onScreenChange('terminal')}>
        {t('common:backToContour')}
      </button>

      <div className="segment-heading">
        <div>
          <span className="segment-type">COMMUTATION</span>
          <h2>{mission.title}</h2>
        </div>
      </div>

      <div className="cipher-timer">{attemptLabel}</div>

      <CommutationGame
        gridSize={content.gridSize}
        base={content.base}
        startRotation={content.startRotation}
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
