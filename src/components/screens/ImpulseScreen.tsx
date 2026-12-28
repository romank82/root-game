import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { TFunction } from 'i18next'
import type { EngineMission, MissionSubmission } from '../../api/engineApi'
import type { Screen } from '../../types/game'
import { useActiveMission, type MissionLayer } from '../../hooks/useActiveMission'
import { MissionTimer } from '../MissionTimer'
import { MinigameReady } from '../MinigameReady'
import { ImpulseGame } from '../ImpulseGame'

// «Импульс»: серверная последовательность вспышек, которую игрок повторяет.
// Экран-клон MemoryScreen: подготовка сессии, таймер попытки, отправка ответа
// и финальные состояния. Игровая логика — в ImpulseGame.

type ImpulseSession = {
  sequence: number[]
  nodeCount: number
  flashDurationMs: number | null
  gapMs: number | null
  timeLimitSeconds: number | null
} | null

interface ImpulseContent {
  label: string | null
  instruction: string | null
  sequence: number[]
  nodeCount: number
  flashDurationMs: number
  gapMs: number
  timeLimitSeconds: number | null
  successTitle: string | null
  successText: string | null
  wrongAnswerText: string | null
}

interface ImpulseScreenProps {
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

// ---------- Хелперы чтения контента ----------

function asRecord(value: unknown): Record<string, unknown> | null {
  if (value === null || typeof value !== 'object' || Array.isArray(value)) {
    return null
  }
  return value as Record<string, unknown>
}

function asText(value: unknown): string | null {
  return typeof value === 'string' && value.trim() ? value : null
}

function asNumber(
  value: unknown,
  minimum: number,
  maximum: number,
): number | null {
  if (
    typeof value !== 'number' ||
    !Number.isFinite(value) ||
    value < minimum ||
    value > maximum
  ) {
    return null
  }
  return value
}

function parseImpulseContent(mission: EngineMission): ImpulseContent | null {
  if ((mission.minigameType ?? mission.missionType) !== 'impulse') return null

  const ui = asRecord(asRecord(mission.content)?.ui)
  const session: ImpulseSession = mission.impulseSession ?? null
  const sessionSequence = session?.sequence
  const nodeCount = asNumber(session?.nodeCount, 4, 9)

  if (
    nodeCount === null ||
    (nodeCount !== 4 && nodeCount !== 6 && nodeCount !== 9) ||
    !Array.isArray(sessionSequence) ||
    sessionSequence.length < 3 ||
    sessionSequence.length > 12 ||
    !sessionSequence.every(
      (value) =>
        typeof value === 'number' &&
        Number.isInteger(value) &&
        value >= 0 &&
        value < nodeCount,
    )
  ) {
    return null
  }

  const flashDurationMs = asNumber(session?.flashDurationMs, 180, 900) ?? 420
  const gapMs = asNumber(session?.gapMs, 60, 600) ?? 180
  const sessionTimeLimit = session?.timeLimitSeconds
  const timeLimitRaw = sessionTimeLimit ?? ui?.timeLimitSeconds
  const timeLimitSeconds =
    timeLimitRaw === null || timeLimitRaw === undefined
      ? null
      : asNumber(timeLimitRaw, 1, 3600)

  return {
    label: asText(ui?.label),
    instruction: asText(ui?.instruction),
    sequence: sessionSequence,
    nodeCount,
    flashDurationMs,
    gapMs,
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

  return parts.length > 0
    ? parts.join(' · ')
    : t('impulse:success.noAwards')
}

export function ImpulseScreen({
  missions,
  onScreenChange,
  onSubmitMission,
  onStartAttempt,
  onExpireMission,
  selectedLayer,
}: ImpulseScreenProps) {
  const { t } = useTranslation(['impulse', 'common'])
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

  const impulseMissions = missions.filter((m) => (m.minigameType ?? m.missionType) === 'impulse')
  const mission = useActiveMission(
    impulseMissions,
    null,
    selectedLayer ?? undefined,
  )
  const content = mission ? parseImpulseContent(mission) : null

  const impulseSessionKey = mission
    ? `${mission.id}:${mission.attemptCount}:${
        mission.impulseSession?.sequence.join(',') ?? 'legacy'
      }`
    : null
  const attemptKey = mission ? `${mission.id}:${mission.attemptCount}` : null

  useEffect(() => {
    const active = mission ? parseImpulseContent(mission) : null
    if (!active) {
      lastSessionKeyRef.current = null
      return
    }
    if (lastSessionKeyRef.current === impulseSessionKey) return
    lastSessionKeyRef.current = impulseSessionKey
    setResetSignal((value) => value + 1)
    setError(null)
    setSuccessAward(null)
    setSuccessTitle(null)
    setSuccessText(null)
    setSubmitting(false)
    setTimedOut(false)
  }, [mission, impulseSessionKey])

  // Таймер попытки стартует после «ГОТОВ» (start-attempt), как в
  // cipher/memory. Пока сервер не отдал attemptDeadlineAt — показываем загрузку.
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
      setError(t('impulse:errors.serverUnavailable'))
      return
    }
    if (!response.accepted) {
      setError(
        response.message ??
          content?.wrongAnswerText ??
          t('impulse:game.wrongFallback'),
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
        <p className="eyebrow">{t('impulse:header.completedEyebrow')}</p>
        <section className="mission-success-card">
          <span className="file-label">{t('impulse:success.label')}</span>
          <div className="mission-success-symbol">✓</div>
          <h3>{successTitle ?? t('impulse:success.titleFallback')}</h3>
          <p>{successText ?? t('impulse:success.textFallback')}</p>
          <div className="mission-reward-grid">
            <div>
              <span>{t('impulse:success.receivedLabel')}</span>
              <strong>{successAward}</strong>
            </div>
          </div>
          <button
            className="repair-submit-button"
            onClick={() => onScreenChange('terminal')}
          >
            {t('impulse:buttons.backToContour')}
          </button>
        </section>
      </section>
    )
  }

  if (timedOut) {
    return (
      <section className="segment-screen">
        <p className="eyebrow">{t('impulse:header.timeUpEyebrow')}</p>
        <section className="mission-success-card">
          <span className="file-label">{t('impulse:timeUp.label')}</span>
          <div className="mission-success-symbol">!</div>
          <h3>{t('impulse:timeUp.title')}</h3>
          <p>{content?.wrongAnswerText ?? t('impulse:timeUp.wrongFallback')}</p>
          <button
            className="repair-submit-button"
            onClick={() => onScreenChange('terminal')}
          >
            {t('impulse:buttons.backToContour')}
          </button>
        </section>
      </section>
    )
  }

  if (!mission || !content) {
    return (
      <section className="segment-screen">
        <p className="eyebrow">{t('impulse:errors.noMissionEyebrow')}</p>
        <section className="location-status">
          <span className="location-status-icon">⌖</span>
          <div>
            <strong>{t('impulse:errors.noMissionTitle')}</strong>
            <p>{t('impulse:errors.noMissionBody')}</p>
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
        code="IMPULSE"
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
        <p className="eyebrow">{t('impulse:header.activeMissionEyebrow')}</p>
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
      ? `${t('impulse:timer.attemptOfMax', {
          current: currentAttempt,
          max: maxAttempts,
        })}${isLastAttempt ? t('impulse:timer.attemptLastMark') : ''}`
      : t('impulse:timer.attemptCurrent', { current: currentAttempt })

  return (
    <section className="segment-screen">
      <p className="eyebrow">{t('impulse:header.activeMissionEyebrow')}</p>

      {mission.deadlineAt && (
        <MissionTimer
          deadlineAt={mission.deadlineAt}
          label={t('impulse:header.timerLabel')}
          onClick={() => onExpireMission(mission.id)}
        />
      )}

      <button className="back-button" onClick={() => onScreenChange('terminal')}>
        {t('common:backToContour')}
      </button>

      <div className="segment-heading">
        <div>
          <span className="segment-type">IMPULSE</span>
          <h2>{mission.title}</h2>
        </div>
      </div>

      <div className="cipher-timer">{attemptLabel}</div>

      <ImpulseGame
        sequence={content.sequence}
        nodeCount={content.nodeCount}
        flashDurationMs={content.flashDurationMs}
        gapMs={content.gapMs}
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
