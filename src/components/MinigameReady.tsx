import type { EngineMission } from '../api/engineApi'
import { useTranslation } from 'react-i18next'
import { MissionTimer } from './MissionTimer'
import './MinigameReady.css'

interface MinigameReadyProps {
  mission: EngineMission
  code: string
  label: string | null
  instruction: string | null
  timeLimitSeconds: number | null
  onReady: () => void
  onBack: () => void
  onExpire: () => void
}

/**
 * Предстартовый экран мини-игры. Показывается до запроса start-attempt:
 * игрок успевает прочитать описание, увидеть дедлайн миссии, лимит попытки
 * и оставшиеся попытки, затем сам нажимает «ГОТОВ».
 */
export function MinigameReady({
  mission,
  code,
  label,
  instruction,
  timeLimitSeconds,
  onReady,
  onBack,
  onExpire,
}: MinigameReadyProps) {
  const { t } = useTranslation(['common'])

  const currentAttempt = mission.attemptCount + 1
  const maxAttempts = mission.maxAttempts ?? null
  const attemptsLeft = maxAttempts === null
    ? null
    : Math.max(0, maxAttempts - mission.attemptCount)

  return (
    <section className="segment-screen minigame-ready">
      <p className="eyebrow">{t('common:minigameReady.eyebrow')}</p>

      {mission.deadlineAt && (
        <MissionTimer
          deadlineAt={mission.deadlineAt}
          label={t('common:minigameReady.missionDeadline')}
          onClick={onExpire}
        />
      )}

      <div className="segment-heading">
        <div>
          <span className="segment-type">{code}</span>
          <h2>{mission.title}</h2>
          <p>{mission.description}</p>
        </div>
      </div>

      <section className="minigame-ready-card">
        {label && <span className="file-label">{label}</span>}
        {instruction && <p className="minigame-ready-instruction">{instruction}</p>}

        <dl className="minigame-ready-stats">
          <div>
            <dt>{t('common:minigameReady.timeLimit')}</dt>
            <dd>
              {timeLimitSeconds === null
                ? t('common:minigameReady.noLimit')
                : t('common:minigameReady.seconds', { seconds: timeLimitSeconds })}
            </dd>
          </div>
          <div>
            <dt>{t('common:minigameReady.attemptLabel')}</dt>
            <dd>
              {maxAttempts === null
                ? t('common:minigameReady.attemptCurrent', { current: currentAttempt })
                : t('common:minigameReady.attemptOfMax', {
                    current: currentAttempt,
                    max: maxAttempts,
                  })}
            </dd>
          </div>
          <div>
            <dt>{t('common:minigameReady.attemptsLeft')}</dt>
            <dd>
              {attemptsLeft === null
                ? t('common:minigameReady.noLimit')
                : attemptsLeft}
            </dd>
          </div>
        </dl>

        <button
          type="button"
          className="minigame-ready-button"
          onClick={onReady}
        >
          {t('common:minigameReady.ready')}
        </button>
      </section>

      <button type="button" className="back-button" onClick={onBack}>
        {t('common:backToContour')}
      </button>
    </section>
  )
}
