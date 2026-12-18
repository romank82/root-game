import { useEffect, useMemo, useRef, useState } from 'react'
import type { MouseEvent as ReactMouseEvent } from 'react'
import {
  createAdminMission,
  getMissionRuntimePolicyByMission,
  listAdminMissions,
  listSeasons,
  publishAdminMission,
  publishMissionRuntimePolicy,
  unpublishAdminMission,
  updateAdminMission,
  upsertMissionRuntimePolicy,
  type AdminARObject,
  type AdminGeoZone,
  type AdminMinigameProfile,
  type AdminMission,
  type AdminMissionPayload,
  type AdminSeason,
  type AdminUser,
  type KeyItem,
  type MissionRuntimePolicy,
} from '../../api/adminApi'
import { MissionsTranslationsModal } from './MissionsTranslationsModal'

type RewardForm = {
  rewardType: string
  amount: string
  itemId: string
  sortOrder: string
}

export type MissionForm = {
  seasonId: string
  geoZoneId: string
  arObjectId: string
  minigameProfileId: string
  randomMinigameProfileIds: string[]
  slug: string
  missionType: string
  missionCategory: string
  missionLayer: string
  executionTimeLimitSeconds: string
  reentryCooldownSeconds: string
  unlockAfterMissionId: string
  unlockCondition: 'after_any_outcome' | 'after_completed'
  title: string
  description: string
  content: string
  contentLabel: string
  contentQuestion: string
  contentInputPlaceholder: string
  contentSuccessTitle: string
  contentSuccessText: string
  contentInstruction: string
  contentBlocks: string[]
  contentLineNumber: string
  contentPlaceholder: string
  contentWrongAnswerText: string
  contentDrumCount: string
  contentAlphabet: string[]
  contentFalseChoicesPerDrum: string
  contentCombination: string
  contentTimeLimitSeconds: string
  validationConfig: string
  validationValidator: string
  validationAcceptedAnswers: string[]
  validationCorrectSequence: string[]
  validationCorrectCombination: string[]
  // Поля командного конфига (missionType === 'team'). validation_config
  // собирается из них в formToPayload (geo_team_contract); остальные настройки
  // (цена входа, свежесть, дедлайн, попытки, fallback) берутся из других
  // полей формы / значений по умолчанию.
  teamMinMembers: string
  teamMaxMembers: string
  // CMS-поле validation_config.geo.joinProximityMeters (optional, метры):
  // лимит «рядом» при create/join; отсутствие ключа — runtime-фолбэк 50000.
  teamJoinProximityMeters: string
  sortOrder: string
  rewards: RewardForm[]
}

// Игры, доступные для random-миссии (совпадает с backend minigame_types).
const RANDOM_MINIGAME_GAME_TYPES = [
  'cipher',
  'memory',
  'impulse',
  'commutation',
  'laser',
]

const emptyReward = (): RewardForm => ({
  rewardType: 'currency',
  amount: '1',
  itemId: '',
  sortOrder: '0',
})

const emptyForm = (): MissionForm => ({
  seasonId: '',
  geoZoneId: '',
  arObjectId: '',
  minigameProfileId: '',
  randomMinigameProfileIds: [],
  slug: '',
  // Новая миссия — мини-игра cipher (как старые заполненные миссии).
  // text_answer/code_repair — тестовые типы, у игрока для них нет экрана.
  missionType: 'cipher',
  missionCategory: 'solo',
  missionLayer: 'solo',
  executionTimeLimitSeconds: '',
  reentryCooldownSeconds: '0',
  unlockAfterMissionId: '',
  unlockCondition: 'after_any_outcome',
  title: '',
  description: '',
  content: '{}',
  contentLabel: '',
  contentQuestion: '',
  contentInputPlaceholder: '',
  contentSuccessTitle: '',
  contentSuccessText: '',
  contentInstruction: '',
  contentBlocks: [''],
  contentLineNumber: '',
  contentPlaceholder: '',
  contentWrongAnswerText: '',
  contentDrumCount: '4',
  contentAlphabet: ['R', 'O', 'T', 'G', 'A', 'M', 'E'],
  contentFalseChoicesPerDrum: '2',
  contentCombination: '',
  contentTimeLimitSeconds: '',
  validationConfig:
    '{"validator":"normalized_text_match","acceptedAnswers":[]}',
  validationValidator: 'cipher_match',
  validationAcceptedAnswers: [''],
  validationCorrectSequence: [''],
  validationCorrectCombination: [''],
  teamMinMembers: '2',
  teamMaxMembers: '4',
  teamJoinProximityMeters: '50000',
  sortOrder: '0',
  rewards: [emptyReward()],
})

function prettyJson(value: Record<string, unknown>): string {
  return JSON.stringify(value, null, 2)
}

// --- Хелперы чтения validation_config команды --------------------------------
// validation_config лежит в mission.validationConfig (Record<string, unknown>).
// Возвращают значения по умолчанию, если путь отсутствует или неверного типа.

function isTeamConfigObject(
  value: unknown,
): value is Record<string, unknown> {
  return value !== null && typeof value === 'object' && !Array.isArray(value)
}

function getNestedNumber(
  root: Record<string, unknown>,
  path: string[],
  fallback: number,
): number {
  let current: unknown = root
  for (const key of path) {
    if (!isTeamConfigObject(current)) return fallback
    current = current[key]
  }
  if (typeof current !== 'number' || !Number.isFinite(current)) return fallback
  return current
}

function getMissionValidationConfig(
  mission: AdminMission,
): Record<string, unknown> {
  if (
    mission.validationConfig !== null &&
    typeof mission.validationConfig === 'object' &&
    !Array.isArray(mission.validationConfig)
  ) {
    return mission.validationConfig as Record<string, unknown>
  }
  return {}
}

function formFromMission(mission: AdminMission): MissionForm {
  const isTextAnswer = mission.missionType === 'text_answer'
  const isCodeRepair = mission.missionType === 'code_repair'
  const isCipher = mission.missionType === 'cipher'
  const isTeam = mission.missionType === 'team'
  // Sprint Memory-2c: missionType memory (пары карточек).
  const isMemory = mission.missionType === 'memory'
  const isImpulse = mission.missionType === 'impulse'
  const isCommutation = mission.missionType === 'commutation'
  const isLaser = mission.missionType === 'laser'
  const isRandom = mission.missionType === 'random'
  const hasContentObject =
    (isTextAnswer || isCodeRepair || isCipher || isTeam || isMemory || isImpulse || isCommutation || isLaser || isRandom) &&
    mission.content !== null &&
    typeof mission.content === 'object'
  const ui =
    hasContentObject &&
    typeof (mission.content as Record<string, unknown>).ui === 'object' &&
    (mission.content as Record<string, unknown>).ui !== null
      ? ((mission.content as Record<string, unknown>).ui as Record<
          string,
          unknown
        >)
      : {}
  const uiEntry = (key: string): string => {
    const value = ui[key]
    return typeof value === 'string' ? value : ''
  }

  const blocksRaw = isCodeRepair && Array.isArray(ui.blocks) ? ui.blocks : []
  const cleanBlocks = blocksRaw.filter(
    (b): b is string => typeof b === 'string' && b.trim().length > 0,
  )

  const cipherAlphabetRaw =
    isCipher && Array.isArray(ui.alphabet) ? ui.alphabet : []
  const cleanCipherAlphabet = cipherAlphabetRaw.filter(
    (a): a is string => typeof a === 'string' && a.trim().length > 0,
  )
  const cipherAlphabetFallback = ['R', 'O', 'T', 'G', 'A', 'M', 'E']

  const isStructuredValidation =
    mission.missionType === 'text_answer' ||
    mission.missionType === 'code_repair' ||
    mission.missionType === 'cipher' ||
    mission.missionType === 'memory' ||
    mission.missionType === 'impulse' ||
    mission.missionType === 'commutation' ||
    mission.missionType === 'laser' ||
    mission.missionType === 'random'

  let validationConfig: string
  let validationValidator: string
  let validationAcceptedAnswers: string[]
  let validationCorrectSequence: string[]
  let validationCorrectCombination: string[]

  if (isStructuredValidation) {
    const cfg =
      mission.validationConfig !== null &&
      typeof mission.validationConfig === 'object'
        ? (mission.validationConfig as Record<string, unknown>)
        : {}

    validationValidator =
      typeof cfg.validator === 'string'
        ? cfg.validator
        : mission.missionType === 'code_repair'
          ? 'ordered_blocks_match'
          : mission.missionType === 'cipher'
            ? 'cipher_match'
            : mission.missionType === 'memory'
              ? 'memory_match'
              : mission.missionType === 'impulse'
                ? 'impulse_match'
                : mission.missionType === 'commutation'
                  ? 'commutation_match'
                  : mission.missionType === 'laser'
                    ? 'laser_match'
                    : mission.missionType === 'random'
                      ? 'random_match'
                      : 'normalized_text_match'

    const acceptedRaw = Array.isArray(cfg.acceptedAnswers)
      ? cfg.acceptedAnswers
      : []
    const accepted = acceptedRaw.filter(
      (a): a is string => typeof a === 'string' && a.trim().length > 0,
    )
    validationAcceptedAnswers = accepted.length > 0 ? accepted : ['']

    const sequenceRaw = Array.isArray(cfg.correctSequence)
      ? cfg.correctSequence
      : []
    const sequence = sequenceRaw.filter(
      (s): s is string => typeof s === 'string' && s.trim().length > 0,
    )
    validationCorrectSequence = sequence.length > 0 ? sequence : ['']

    if (isCipher && cfg.validator === 'cipher_match') {
      const combinationRaw = Array.isArray(cfg.correctCombination)
        ? cfg.correctCombination
        : []
      const combination = combinationRaw.filter(
        (c): c is string => typeof c === 'string' && c.trim().length > 0,
      )
      validationCorrectCombination =
        combination.length > 0 ? combination : ['']
    } else {
      validationCorrectCombination = ['']
    }

    validationConfig = ''
  } else {
    validationConfig = prettyJson(mission.validationConfig)
    validationValidator = 'normalized_text_match'
    validationAcceptedAnswers = ['']
    validationCorrectSequence = ['']
    validationCorrectCombination = ['']
  }

  return {
    seasonId: mission.seasonId,
    geoZoneId: mission.geoZoneId ?? '',
    arObjectId: mission.arObjectId ?? '',
    minigameProfileId: mission.minigameProfileId ?? '',
    randomMinigameProfileIds: mission.randomMinigameProfileIds ?? [],
    slug: mission.slug,
    missionType: mission.missionType,
    // Категория участия определяется форматом миссии (backend проверяет
    // то же правило): team-формат — команда, остальные — один игрок.
    missionCategory: mission.missionType === 'team' ? 'team' : 'solo',
    missionLayer: mission.missionLayer ?? 'solo',
    executionTimeLimitSeconds:
      mission.executionTimeLimitSeconds === null ||
      mission.executionTimeLimitSeconds === undefined
        ? ''
        : String(mission.executionTimeLimitSeconds),
    reentryCooldownSeconds: String(mission.reentryCooldownSeconds ?? 0),
    unlockAfterMissionId: mission.unlockAfterMissionId ?? '',
    unlockCondition: mission.unlockCondition ?? 'after_any_outcome',
    title: mission.title,
    description: mission.description ?? '',
    content:
      isTextAnswer || isCodeRepair || isCipher || isTeam || isMemory
        ? '{}'
        : prettyJson(mission.content),
    contentLabel: uiEntry('label'),
    contentQuestion: uiEntry('question'),
    contentInputPlaceholder: uiEntry('inputPlaceholder'),
    contentSuccessTitle: uiEntry('successTitle'),
    contentSuccessText: uiEntry('successText'),
    contentInstruction:
      isCodeRepair || isCipher || isTeam || isMemory || isImpulse || isCommutation || isLaser || isRandom
        ? uiEntry('instruction')
        : '',
    contentBlocks:
      isCodeRepair && cleanBlocks.length > 0 ? cleanBlocks : [''],
    contentLineNumber: isCodeRepair ? uiEntry('lineNumber') : '',
    contentPlaceholder: isCodeRepair ? uiEntry('placeholder') : '',
    contentWrongAnswerText:
      isTeam
        ? (uiEntry('failureText') || uiEntry('wrongAnswerText'))
        : isCodeRepair || isCipher || isMemory || isImpulse || isCommutation || isLaser || isRandom
          ? uiEntry('wrongAnswerText')
          : '',
    contentDrumCount:
      isCipher && ui.drumCount !== undefined ? String(ui.drumCount) : '4',
    contentAlphabet: isCipher ? cleanCipherAlphabet : cipherAlphabetFallback,
    contentFalseChoicesPerDrum:
      isCipher && ui.falseChoicesPerDrum !== undefined
        ? String(ui.falseChoicesPerDrum)
        : '2',
    contentCombination: isCipher ? uiEntry('combination') : '',
    contentTimeLimitSeconds:
      isCipher &&
      ui.timeLimitSeconds !== undefined &&
      ui.timeLimitSeconds !== null
        ? String(ui.timeLimitSeconds)
        : '',
    validationConfig,
    validationValidator,
    validationAcceptedAnswers,
    validationCorrectSequence,
    validationCorrectCombination,
    teamMinMembers: String(
      getNestedNumber(
        getMissionValidationConfig(mission),
        ['team', 'minMembers'],
        2,
      ),
    ),
    teamMaxMembers: String(
      getNestedNumber(
        getMissionValidationConfig(mission),
        ['team', 'maxMembers'],
        4,
      ),
    ),
    // Optional-ключ: у старых миссий его нет — дефолт 50000 (fallback рантайма).
    teamJoinProximityMeters: String(
      getNestedNumber(
        getMissionValidationConfig(mission),
        ['geo', 'joinProximityMeters'],
        50000,
      ),
    ),
    sortOrder: String(mission.sortOrder),
    rewards: mission.rewards.map((reward) => ({
      rewardType: reward.rewardType,
      amount: reward.amount === null ? '' : String(reward.amount),
      itemId: reward.itemId ?? '',
      sortOrder: String(reward.sortOrder),
    })),
  }
}

function parseObject(value: string, label: string): Record<string, unknown> {
  let parsed: unknown

  try {
    parsed = JSON.parse(value)
  } catch {
    throw new Error(`${label}: введите корректный JSON.`)
  }

  if (!parsed || Array.isArray(parsed) || typeof parsed !== 'object') {
    throw new Error(`${label}: ожидается JSON-объект.`)
  }

  return parsed as Record<string, unknown>
}

function buildRewardPreview(
  rewards: RewardForm[],
  keyItems: KeyItem[],
): string {
  const parts: string[] = []
  for (const reward of rewards) {
    const rewardType = reward.rewardType.trim()
    if (rewardType === 'currency') {
      const amount = reward.amount.trim()
      if (amount === '' || !Number.isFinite(Number(amount))) continue
      parts.push(`${Number(amount)} ROOT`)
    } else if (rewardType === 'item') {
      const itemId = reward.itemId.trim()
      if (itemId === '') continue
      const item = keyItems.find((entry) => entry.id === itemId)
      parts.push(`предмет: ${item?.title ?? itemId}`)
    }
  }
  return parts.join(', ')
}

function formToPayload(
  form: MissionForm,
  keyItems: KeyItem[],
  geoZones: AdminGeoZone[],
  // Цена входа из блока «Взятие миссии» (policyFee) — используется в
  // валидации командной миссии (validationConfig.economy.entryFeeRootAtomic).
  entryFeeRootAtomic: number,
): AdminMissionPayload {
  const rewards = form.rewards.map((reward) => ({
    reward_type: reward.rewardType.trim(),
    amount: reward.amount.trim() ? Number(reward.amount) : null,
    item_id: reward.itemId.trim() || null,
    reward_value: reward.rewardType === 'currency' ? { currency: 'ROOT' } : {},
    sort_order: Number(reward.sortOrder || 0),
  }))

  if (
    form.missionType === 'random' &&
    form.randomMinigameProfileIds.length < 2
  ) {
    throw new Error(
      'Для случайной миссии выберите минимум два профиля мини-игр.',
    )
  }

  let content: Record<string, unknown>
  if (form.missionType === 'text_answer') {
    content = {
      schemaVersion: 1,
      ui: {
        label: form.contentLabel.trim(),
        question: form.contentQuestion.trim(),
        inputPlaceholder: form.contentInputPlaceholder.trim(),
        successTitle: form.contentSuccessTitle.trim(),
        successText: form.contentSuccessText.trim(),
      },
    }
  } else if (form.missionType === 'code_repair') {
    const cleanBlocks = form.contentBlocks
      .map((b) => b.trim())
      .filter((b) => b.length > 0)
    content = {
      schemaVersion: 1,
      ui: {
        label: form.contentLabel.trim(),
        instruction: form.contentInstruction.trim(),
        blocks: cleanBlocks,
        maxBlocks: cleanBlocks.length,
        lineNumber: form.contentLineNumber.trim(),
        placeholder: form.contentPlaceholder.trim(),
        wrongAnswerText: form.contentWrongAnswerText.trim(),
      },
    }
  } else if (form.missionType === 'cipher') {
    const cleanAlphabet = form.contentAlphabet
      .map((s) => s.trim())
      .filter((s) => s.length > 0)
    content = {
      schemaVersion: 1,
      ui: {
        label: form.contentLabel.trim(),
        instruction: form.contentInstruction.trim(),
        // 8.17.18: для cipher настройки (drumCount/alphabet/falseChoicesPerDrum/
        // combination/timeLimitSeconds) в content.ui НЕ отправляются — они живут
        // в профиле мини-игры. Код сборки сохранён за условием (см. 8.17.16).
        ...(form.missionType !== 'cipher'
          ? {
              drumCount: Number(form.contentDrumCount),
              alphabet: cleanAlphabet,
              falseChoicesPerDrum: Number(form.contentFalseChoicesPerDrum),
              combination: form.contentCombination.trim(),
              timeLimitSeconds: form.contentTimeLimitSeconds.trim()
                ? Number(form.contentTimeLimitSeconds)
                : null,
            }
          : {}),
        successTitle: form.contentSuccessTitle.trim(),
        successText: form.contentSuccessText.trim(),
        wrongAnswerText: form.contentWrongAnswerText.trim(),
      },
    }
  } else if (form.missionType === 'memory') {
    // Sprint Memory-2c: контент memory — только тексты; сложность
    // (grid_size/time_limit_seconds) живёт в профиле мини-игры и серверной
    // сессии (memorySession), а не в content.ui.
    content = {
      schemaVersion: 1,
      ui: {
        label: form.contentLabel.trim(),
        instruction: form.contentInstruction.trim(),
        successTitle: form.contentSuccessTitle.trim(),
        successText: form.contentSuccessText.trim(),
        wrongAnswerText: form.contentWrongAnswerText.trim(),
      },
    }
  } else if (form.missionType === 'impulse') {
    // Impulse: контент — только тексты; длина/узлы/скорость/лимит живут в
    // профиле мини-игры и серверной сессии (impulseSession).
    content = {
      schemaVersion: 1,
      ui: {
        label: form.contentLabel.trim(),
        instruction: form.contentInstruction.trim(),
        successTitle: form.contentSuccessTitle.trim(),
        successText: form.contentSuccessText.trim(),
        wrongAnswerText: form.contentWrongAnswerText.trim(),
      },
    }
  } else if (form.missionType === 'commutation') {
    // Commutation: контент — только тексты; сетка и лимит живут в профиле
    // мини-игры и серверной сессии (commutationSession).
    content = {
      schemaVersion: 1,
      ui: {
        label: form.contentLabel.trim(),
        instruction: form.contentInstruction.trim(),
        successTitle: form.contentSuccessTitle.trim(),
        successText: form.contentSuccessText.trim(),
        wrongAnswerText: form.contentWrongAnswerText.trim(),
      },
    }
  } else if (form.missionType === 'laser') {
    // Laser: контент — только тексты; сетка и лимит живут в профиле
    // мини-игры и серверной сессии (laserSession).
    content = {
      schemaVersion: 1,
      ui: {
        label: form.contentLabel.trim(),
        instruction: form.contentInstruction.trim(),
        successTitle: form.contentSuccessTitle.trim(),
        successText: form.contentSuccessText.trim(),
        wrongAnswerText: form.contentWrongAnswerText.trim(),
      },
    }
  } else if (form.missionType === 'random') {
    // Random: общие тексты; конкретная игра и её настройки выбираются сервером
    // из набора профилей миссии.
    content = {
      schemaVersion: 1,
      ui: {
        label: form.contentLabel.trim(),
        instruction: form.contentInstruction.trim(),
        successTitle: form.contentSuccessTitle.trim(),
        successText: form.contentSuccessText.trim(),
        wrongAnswerText: form.contentWrongAnswerText.trim(),
      },
    }
  } else if (form.missionType === 'team') {
    // Контракт team-контента (content_contract.team): content.ui допускает
    // label, instruction, successTitle, failureText (успех/провал команды).
    // Валидатор-поля и cipher-параметры для команды не применяются.
    content = {
      schemaVersion: 1,
      ui: {
        label: form.contentLabel.trim(),
        instruction: form.contentInstruction.trim(),
        successTitle: form.contentSuccessTitle.trim(),
        failureText: form.contentWrongAnswerText.trim(),
      },
    }
  } else {
    content = parseObject(form.content, 'Content')
  }

  // Награды — единый источник истины: content.ui.rewardPreview подставляется
  // автоматически, чтобы админ не дублировал их вручную.
  const rewardPreview = buildRewardPreview(form.rewards, keyItems)
  const isStructuredContent =
    form.missionType === 'text_answer' ||
    form.missionType === 'code_repair' ||
    form.missionType === 'cipher' ||
    form.missionType === 'memory' ||
    form.missionType === 'impulse' ||
    form.missionType === 'commutation' ||
    form.missionType === 'laser' ||
    form.missionType === 'random' ||
    // Командная миссия тоже использует структурированные поля контента:
    // Заголовок, Инструкция, Текст при успехе/провале (content.ui).
    form.missionType === 'team'
  if (rewardPreview !== '' && isStructuredContent) {
    const ui = content.ui
    if (typeof ui === 'object' && ui !== null && !Array.isArray(ui)) {
      ;(ui as Record<string, unknown>).rewardPreview = { text: rewardPreview }
    }
  }

  const isStructuredValidation =
    form.missionType === 'text_answer' ||
    form.missionType === 'code_repair' ||
    form.missionType === 'cipher' ||
    form.missionType === 'memory' ||
    form.missionType === 'impulse' ||
    form.missionType === 'commutation' ||
    form.missionType === 'laser' ||
    form.missionType === 'random'
  // team НЕ попадает в isStructuredValidation: validation-config для команды
  // собирается не из validator-полей, а из JSON (гео-конфиг команды, см.
  // admin_missions._validate_team_mission_config).

  let validation_config: Record<string, unknown>
  if (form.missionType === 'team') {
    // Командный конфиг собирается из структурированных полей формы
    // (geo_team_contract.validate_team_mission_validation_config).
    // zoneId — slug выбранной геозоны (движок ищет GeoZone по slug).
    const selectedZone = geoZones.find((z) => z.id === form.geoZoneId) ?? null
    if (!selectedZone) {
      throw new Error('Для командной миссии выберите геозону.')
    }
    const minMembers = parseInt(form.teamMinMembers, 10)
    const maxMembers = parseInt(form.teamMaxMembers, 10)
    if (!Number.isFinite(minMembers) || minMembers < 2) {
      throw new Error('Мин. состав команды — целое ≥ 2.')
    }
    if (!Number.isFinite(maxMembers) || maxMembers < 2 || maxMembers < minMembers) {
      throw new Error(
        'Макс. состав команды — целое ≥ 2 и не меньше минимального.',
      )
    }
    const joinProximityMeters = parseInt(form.teamJoinProximityMeters, 10)
    if (
      !Number.isFinite(joinProximityMeters) ||
      joinProximityMeters < 1000 ||
      joinProximityMeters > 100000
    ) {
      throw new Error(
        'Радиус сбора (joinProximityMeters) — целое от 1000 до 100000 метров.',
      )
    }
    // Остальные настройки — из других полей формы или фиксированные дефолты
    // контракта: цена входа = policyFee («Цена входа (ROOT)»), попытки = 3,
    // свежесть = 120 c, дедлайн = 300 c, fallback выключен.
    const entryFee =
      Number.isFinite(entryFeeRootAtomic) && entryFeeRootAtomic >= 0
        ? entryFeeRootAtomic
        : 0
    const maxAttempts = 3
    const proofFreshness = 120
    const deadlineSeconds = 300
    // rewardMultipliers: 1.0 * первый, далее невозрастающие (0.5^n).
    const rewardMultipliers = Array.from(
      { length: maxAttempts },
      (_, index) => Math.pow(0.5, index),
    )
    validation_config = {
      schemaVersion: 1,
      team: {
        matchmakingMode: 'local_matchmaking',
        minMembers,
        maxMembers,
      },
      economy: {
        entryFeeRootAtomic: entryFee,
        requiredItems: [],
      },
      attempts: {
        maxAttempts,
        rewardMultipliers,
      },
      geo: {
        zoneId: selectedZone.slug,
        proofFreshnessSeconds: proofFreshness,
        pairwiseProximityMeters: 40,
        joinProximityMeters,
        periodicCheckPolicy: { mode: 'none', intervalSeconds: 0 },
      },
      activation: {
        challengeType: 'cipher',
        deadlineSeconds,
        qrMode: 'protected_qr_v1',
      },
      fallback: {
        enabled: false,
        quotaPerPlayer: 0,
      },
    }
  } else if (isStructuredValidation) {
    if (form.validationValidator === 'ordered_blocks_match') {
      validation_config = {
        validator: 'ordered_blocks_match',
        correctSequence: form.validationCorrectSequence
          .map((s) => s.trim())
          .filter((s) => s.length > 0),
      }
    } else if (form.validationValidator === 'cipher_match') {
      validation_config = {
        validator: 'cipher_match',
        // 8.17.18: для cipher correctCombination в validation_config НЕ
        // отправляется (правильный код генерируется на backend). Код сборки
        // сохранён за условием (см. 8.17.16).
        ...(form.missionType !== 'cipher'
          ? {
              correctCombination: form.validationCorrectCombination
                .map((s) => s.trim())
                .filter((s) => s.length > 0),
            }
          : {}),
      }
    } else if (form.validationValidator === 'memory_match') {
      // Sprint Memory-2c: у memory нет настраиваемых параметров проверки —
      // порядок открытий сервер сверяет с progress.memory_session.
      validation_config = {
        validator: 'memory_match',
      }
    } else if (form.missionType === 'impulse') {
      // Impulse: порядок вспышек сверяется с progress.impulse_session,
      // настраиваемых полей в validation_config нет.
      validation_config = {
        validator: 'impulse_match',
      }
    } else if (form.missionType === 'commutation') {
      // Commutation: связность схемы сверяется с progress.commutation_session.
      validation_config = {
        validator: 'commutation_match',
      }
    } else if (form.missionType === 'laser') {
      // Laser: траектория луча сверяется с progress.laser_session.
      validation_config = {
        validator: 'laser_match',
      }
    } else if (form.missionType === 'random') {
      // Random: валидатор выбранной игры определяется сервером по сессии.
      validation_config = {
        validator: 'random_match',
      }
    } else {
      validation_config = {
        validator: 'normalized_text_match',
        acceptedAnswers: form.validationAcceptedAnswers
          .map((s) => s.trim())
          .filter((s) => s.length > 0),
      }
    }
  } else {
    validation_config = parseObject(form.validationConfig, 'Validation config')
  }

  return {
    season_id: form.seasonId.trim(),
    geo_zone_id: form.geoZoneId.trim() || null,
    ar_object_id: form.arObjectId.trim() || null,
    minigame_profile_id:
      form.missionType === 'random'
        ? null
        : form.minigameProfileId.trim() || null,
    random_minigame_profile_ids:
      form.missionType === 'random' ? form.randomMinigameProfileIds : [],
    mission_type: form.missionType.trim(),
    mission_category: form.missionCategory,
    mission_layer: form.missionLayer,
    execution_time_limit_seconds: (() => {
      const raw = form.executionTimeLimitSeconds.trim()
      if (raw === '') return null
      const n = Number.parseInt(raw, 10)
      if (!Number.isFinite(n) || n < 0) return null
      return n
    })(),
    reentry_cooldown_seconds: (() => {
      const raw = form.reentryCooldownSeconds.trim()
      if (raw === '') return 0
      const n = Number.parseInt(raw, 10)
      if (!Number.isFinite(n) || n < 0) return 0
      return n
    })(),
    unlock_after_mission_id: form.unlockAfterMissionId.trim() || null,
    unlock_condition: form.unlockCondition,
    title: form.title.trim(),
    description: form.description.trim() || null,
    content,
    validation_config,
    sort_order: Number(form.sortOrder || 0),
    rewards,
  }
}

// --- Черновик формы миссии --------------------------------------------------
// Хранится в localStorage по ключу `draft_mission_<id>`. Компонент сам
// сохраняет изменённую форму, восстанавливает её при повторном открытии
// миссии и удаляет после успешного сохранения/публикации.
function saveDraft<T>(key: string, value: T) {
  try {
    localStorage.setItem(key, JSON.stringify(value))
  } catch {
    // localStorage недоступен (приватный режим/SSR) — черновик не сохранится.
  }
}

function loadDraft<T>(key: string): T | null {
  try {
    const raw = localStorage.getItem(key)
    return raw === null ? null : (JSON.parse(raw) as T)
  } catch {
    return null
  }
}

function removeDraft(key: string) {
  try {
    localStorage.removeItem(key)
  } catch {
    // localStorage недоступен — чистить нечего.
  }
}

function draftKeyFor(id: string): string {
  return `draft_mission_${id}`
}

// Ключ черновика ещё не созданной миссии (selectedId === null): стабильный,
// чтобы введённые данные переживали переключение вкладок и перезагрузку
// страницы до первого успешного создания.
const NEW_MISSION_DRAFT_KEY = 'draft_mission_new'

type MissionsSectionProps = {
  admin: AdminUser | null
  canWrite: boolean
  onError: (message: string) => void
  onNotice: (message: string) => void
  // Общие списки: загружаются в AdminApp и используются в форме миссии.
  keyItems: KeyItem[]
  loadingKeyItems: boolean
  geoZones: AdminGeoZone[]
  arObjects: AdminARObject[]
  minigameProfiles: AdminMinigameProfile[]
  // Внешний выбор миссии (например, из дерева структуры в AdminTree).
  editingId?: string | null
  // Режим создания миссии из дерева структуры: предвыбранный сезон (seasonId).
  // Если задан и editingId не передан — открываем форму новой миссии с
  // предзаполненным seasonId.
  initialSeasonId?: string | null
  // Очистка черновика (draft_mission_<id>) после успешного сохранения
  // или публикации миссии. Дублирует внутреннюю очистку (идемпотентно).
  onDraftClear?: (id: string) => void
}

// Предупреждение о сломанной цепочке: предусловие ещё не опубликовано.
//
// Публикация такой миссии отклоняется сервером (admin_missions.py,
// _validate_for_publish), но узнать об этом лучше сразу в форме, а не
// при нажатии «Опубликовать». Черновик предусловия означает, что игроки
// его не видят и пройти не могут — значит, эта миссия не откроется никогда.
function unlockPrerequisiteWarning(
  missions: AdminMission[],
  prerequisiteId: string,
) {
  if (!prerequisiteId) return null
  const prerequisite = missions.find((m) => m.id === prerequisiteId)
  if (!prerequisite || prerequisite.status === 'published') return null
  return (
    <small className="admin-error">
      ⚠ Миссия «{prerequisite.title}» в статусе {prerequisite.status}: игроки
      её не видят, поэтому эта миссия не откроется. Опубликуйте
      предусловие — иначе публикация будет отклонена.
    </small>
  )
}

export function MissionsSection({
  admin: _admin,
  canWrite,
  onError,
  onNotice,
  keyItems,
  loadingKeyItems,
  geoZones,
  arObjects,
  minigameProfiles,
  editingId,
  initialSeasonId,
  onDraftClear,
}: MissionsSectionProps) {
  const [loadingMissions, setLoadingMissions] = useState(false)
  const [missions, setMissions] = useState<AdminMission[]>([])
  const [seasons, setSeasons] = useState<AdminSeason[]>([])
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [form, setForm] = useState<MissionForm>(emptyForm)
  const [isDirty, setIsDirty] = useState(false)
  // Показывает, что черновик уже применён для текущей миссии. Сбрасывается
  // при выборе другой миссии (selectMission/startNewMission), чтобы для новой
  // миссии черновик мог восстановиться заново.
  const isDraftRestoredRef = useRef(false)
  const [submitting, setSubmitting] = useState(false)
  const [missionPolicy, setMissionPolicy] = useState<MissionRuntimePolicy | null>(null)
  const [loadingMissionPolicy, setLoadingMissionPolicy] = useState(false)
  const [policyFee, setPolicyFee] = useState('0')
  const [policyItems, setPolicyItems] = useState<Array<{ itemId: string; quantity: string }>>([])
  const [savingPolicy, setSavingPolicy] = useState(false)
  const [policyError, setPolicyError] = useState<string | null>(null)
  const [policyNotice, setPolicyNotice] = useState<string | null>(null)
  const [publishingPolicy, setPublishingPolicy] = useState(false)
  // Sprint Trans-3b: модалка ручного перевода контента миссии.
  const [translationsModalOpen, setTranslationsModalOpen] = useState(false)

  // Sprint Admin-CSS-Fix-2: split-pane для списка миссий (sidebar / редактор).
  // Ширина колонки списка в px, инициализация из localStorage, перетаскивание
  // разделителя, clamp 240..500 (значения вне диапазона игнорируются).
  const [sidebarWidth, setSidebarWidth] = useState<number>(() => {
    try {
      const stored = Number(localStorage.getItem('adminMissionsSidebarWidth'))
      return Number.isFinite(stored) && stored >= 240 && stored <= 500
        ? stored
        : 310
    } catch {
      return 310
    }
  })
  const sidebarDragRef = useRef<{ startX: number; startWidth: number } | null>(
    null,
  )

  const handleSidebarResizeStart = (event: ReactMouseEvent<HTMLDivElement>) => {
    event.preventDefault()
    sidebarDragRef.current = { startX: event.clientX, startWidth: sidebarWidth }
    let latest = sidebarWidth
    const onMove = (moveEvent: MouseEvent) => {
      if (sidebarDragRef.current === null) return
      const delta = moveEvent.clientX - sidebarDragRef.current.startX
      latest = Math.min(
        500,
        Math.max(240, sidebarDragRef.current.startWidth + delta),
      )
      setSidebarWidth(latest)
    }
    const onUp = () => {
      document.removeEventListener('mousemove', onMove)
      document.removeEventListener('mouseup', onUp)
      sidebarDragRef.current = null
      try {
        localStorage.setItem('adminMissionsSidebarWidth', String(latest))
      } catch {
        // localStorage недоступен — ширина не сохранится, но drag работает.
      }
    }
    document.addEventListener('mousemove', onMove)
    document.addEventListener('mouseup', onUp)
  }

  const selectedMission = useMemo(
    () => missions.find((mission) => mission.id === selectedId) ?? null,
    [missions, selectedId],
  )

  // Пользовательское изменение любого поля/списка формы. Помечает форму
  // «грязной»: только такие изменения попадают в черновик. «Чистые»
  // пересборки формы из базы (selectMission / сохранение / публикация)
  // черновик не трогают.
  function setDraftForm(
    next: MissionForm | ((current: MissionForm) => MissionForm),
  ) {
    setForm(next)
    setIsDirty(true)
  }

  async function refreshMissions() {
    setLoadingMissions(true)

    try {
      const nextMissions = await listAdminMissions()
      setMissions(nextMissions)
    } catch (requestError) {
      onError(
        requestError instanceof Error
          ? requestError.message
          : 'Не удалось загрузить миссии.',
      )
    } finally {
      setLoadingMissions(false)
    }
  }

  useEffect(() => {
    refreshMissions()
    // Загрузка на mount секции (в оригинале вызывалась из AdminApp при входе).
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  useEffect(() => {
    let cancelled = false
    listSeasons()
      .then((data) => {
        if (!cancelled) setSeasons(data)
      })
      .catch((requestError) => {
        if (!cancelled) {
          onError(
            requestError instanceof Error ? requestError.message : 'Не удалось загрузить сезоны.',
          )
        }
      })
    return () => {
      cancelled = true
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  useEffect(() => {
    if (selectedId === null) {
      setMissionPolicy(null)
      setPolicyFee('0')
      setPolicyItems([])
      setPolicyError(null)
      setPolicyNotice(null)
      return
    }
    let cancelled = false
    setLoadingMissionPolicy(true)
    getMissionRuntimePolicyByMission(selectedId)
      .then((p) => {
        if (!cancelled) {
          setMissionPolicy(p)
          if (p) {
            setPolicyFee(String(p.entryRootAtomic))
            const items = ((p.requiredItemsJson as { items?: Array<{ itemId: string; quantity: number }> }).items ?? [])
            setPolicyItems(items.map((it) => ({ itemId: it.itemId, quantity: String(it.quantity) })))
          } else {
            setPolicyFee('0')
            setPolicyItems([])
          }
          setPolicyError(null)
          setPolicyNotice(null)
        }
      })
      .catch((err: unknown) => {
        // 8.18: критично — ошибка политики неотличима от «политики нет»
        // → риск перезаписать существующую политику (вход/ключи/множители).
        console.error('[MissionsSection] getMissionRuntimePolicyByMission failed', err)
        if (!cancelled) {
          setMissionPolicy(null)
          setPolicyError(
            err instanceof Error
              ? err.message
              : 'Не удалось загрузить политику миссии.',
          )
        }
      })
      .finally(() => {
        if (!cancelled) setLoadingMissionPolicy(false)
      })
    return () => {
      cancelled = true
    }
  }, [selectedId])

  async function handleSavePolicy() {
    if (selectedId === null) return
    const fee = Number.parseInt(policyFee, 10)
    if (!Number.isFinite(fee) || fee < 0) {
      setPolicyError('Цена входа должна быть неотрицательным целым.')
      return
    }
    const items: Array<{ itemId: string; quantity: number }> = []
    const seen = new Set<string>()
    for (const raw of policyItems) {
      if (!raw.itemId) continue
      if (seen.has(raw.itemId)) {
        setPolicyError('Ключи не должны повторяться.')
        return
      }
      const q = Number.parseInt(raw.quantity, 10)
      if (!Number.isFinite(q) || q < 1) {
        setPolicyError('Количество ключа — целое число ≥ 1.')
        return
      }
      seen.add(raw.itemId)
      items.push({ itemId: raw.itemId, quantity: q })
    }
    setSavingPolicy(true)
    setPolicyError(null)
    setPolicyNotice(null)
    try {
      const saved = await upsertMissionRuntimePolicy(selectedId, {
        entry_root_atomic: fee,
        required_items_json: { schemaVersion: 1, items },
      })
      setMissionPolicy(saved)
      setPolicyNotice('Сохранено.')
    } catch (err) {
      setPolicyError((err as Error).message)
    } finally {
      setSavingPolicy(false)
    }
  }

  async function handlePublishPolicy() {
    if (missionPolicy === null) return
    setPublishingPolicy(true)
    setPolicyError(null)
    setPolicyNotice(null)
    try {
      const published = await publishMissionRuntimePolicy(missionPolicy.id)
      setMissionPolicy(published)
      setPolicyNotice('Опубликовано. Правила входа активны для игроков.')
    } catch (err) {
      setPolicyError((err as Error).message)
    } finally {
      setPublishingPolicy(false)
    }
  }

  function selectMission(mission: AdminMission) {
    setSelectedId(mission.id)
    setForm(formFromMission(mission))
    setIsDirty(false)
    isDraftRestoredRef.current = false
    onError('')
    onNotice('')
  }

  function startNewMission() {
    // Если в localStorage есть черновик новой миссии, отличающийся от пустой
    // формы (игнорируя seasonId — он может различаться законно) — предупреждаем
    // перед его удалением. При отказе выходим, не трогая форму.
    const existing = loadDraft<MissionForm>(NEW_MISSION_DRAFT_KEY)
    const hasUnsaved =
      existing !== null &&
      JSON.stringify({ ...existing, seasonId: '' }) !==
        JSON.stringify({ ...emptyForm(), seasonId: '' })
    if (
      hasUnsaved &&
      !window.confirm(
        'Несохранённый черновик новой миссии будет удалён. Продолжить?',
      )
    ) {
      return
    }
    setSelectedId(null)
    setForm({ ...emptyForm(), seasonId: form.seasonId || initialSeasonId || '' })
    setIsDirty(false)
    isDraftRestoredRef.current = false
    // «Новый черновик» начинает с чистого листа: старый черновик новой миссии
    // удаляем, иначе восстановление тут же вернуло бы его обратно.
    removeDraft(NEW_MISSION_DRAFT_KEY)
    onError('')
    onNotice('')
  }

  // Черновик: сохраняем форму в localStorage только после реальных правок
  // пользователя (isDirty). Чистая форма из базы при открытии/сохранении
  // черновик НЕ перезаписывает. У новой миссии (selectedId === null) — свой
  // стабильный ключ, чтобы режим создания переживал переключение вкладок
  // и перезагрузку страницы.
  useEffect(() => {
    if (!isDirty) return
    const key =
      selectedId === null ? NEW_MISSION_DRAFT_KEY : draftKeyFor(selectedId)
    saveDraft(key, form)
  }, [form, selectedId, isDirty])

  // Восстановление черновика при открытии СУЩЕСТВУЮЩЕЙ миссии: данные из
  // localStorage накладываются поверх формы из базы (merge). Для новой миссии
  // (selectedId === null) восстановление делает эффект initialSeasonId ниже,
  // чтобы базовая форма и черновик собирались в одном коммите (без гонки).
  // Применяется один раз на выбранную миссию (isDraftRestoredRef); флаг
  // сбрасывается в selectMission/startNewMission и в эффекте initialSeasonId.
  // form в зависимостях — чтобы эффект срабатывал и тогда, когда selectedId
  // не менялся, но форма была заново собрана из базы (повторный selectMission
  // той же миссии после обновления списка).
  useEffect(() => {
    if (selectedId === null || isDraftRestoredRef.current) return
    // Черновик восстанавливаем только для миссии, выбранной в дереве.
    // Если форма показывает не ту миссию (selectedId !== editingId),
    // восстановление пропускаем, чтобы черновик не попал под чужой ключ.
    if (
      editingId !== null &&
      editingId !== undefined &&
      selectedId !== editingId
    )
      return
    const restored = loadDraft<MissionForm>(draftKeyFor(selectedId))
    if (restored === null) return
    const merged: MissionForm = { ...form, ...restored }
    setForm(merged)
    setIsDirty(true)
    isDraftRestoredRef.current = true
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedId, form])

  // Внешний выбор миссии (editingId из дерева структуры). После загрузки
  // списка открываем нужную миссию в форме, не трогая обычный ручной выбор.
  useEffect(() => {
    if (editingId === null || editingId === undefined) return
    const mission = missions.find((m) => m.id === editingId)
    if (mission) selectMission(mission)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [editingId, missions])

  // Режим создания миссии на уровне сезона: editingId не задан, а
  // initialSeasonId предвыбирает сезон для новой миссии. Единственный эффект,
  // который собирает форму новой миссии: базовая форма + черновик (если он
  // относится к этому сезону) — в одном коммите, без второго setForm ниже.
  useEffect(() => {
    if (editingId !== null && editingId !== undefined) return
    if (initialSeasonId === null || initialSeasonId === undefined) return
    setSelectedId(null)
    isDraftRestoredRef.current = false
    onError('')
    onNotice('')

    let nextForm: MissionForm = { ...emptyForm(), seasonId: initialSeasonId }
    const restored = loadDraft<MissionForm>(NEW_MISSION_DRAFT_KEY)
    // Пустой seasonId у черновика означает «без привязки к сезону» (название
    // начали печатать до выбора сезона) — применяем такой черновик в любом
    // сезоне, подставляя initialSeasonId. «Чужим» считаем только непустой и
    // реально отличающийся seasonId.
    const restoredSeasonId =
      restored !== null && typeof restored.seasonId === 'string'
        ? restored.seasonId
        : ''
    const matchesSeason =
      restoredSeasonId === '' || restoredSeasonId === initialSeasonId
    if (restored !== null && matchesSeason) {
      // Черновик относится к этому сезону (или без привязки) — накладываем
      // поверх базовой формы (seasonId оставляем из initialSeasonId).
      nextForm = { ...nextForm, ...restored, seasonId: initialSeasonId }
      // Черновик мог сохраниться до фикса дефолта (missionType text_answer) —
      // новая миссия всегда мини-игра, устаревший тип не возвращаем.
      if (
        nextForm.missionType !== 'cipher' &&
        nextForm.missionType !== 'memory' &&
        nextForm.missionType !== 'impulse' &&
        nextForm.missionType !== 'commutation' &&
        nextForm.missionType !== 'laser' &&
        nextForm.missionType !== 'random' &&
        nextForm.missionType !== 'team'
      ) {
        nextForm = {
          ...nextForm,
          missionType: 'cipher',
          validationValidator: 'cipher_match',
        }
      }
      setIsDirty(true)
      isDraftRestoredRef.current = true
    } else if (restored !== null) {
      // Черновик относится к другому сезону — молча не применяем, но
      // сообщаем админу, чтобы данные не попали в чужой сезон.
      onNotice(
        'Черновик новой миссии относится к другому сезону и не применён.',
      )
      setIsDirty(false)
    } else {
      setIsDirty(false)
    }
    setForm(nextForm)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [editingId, initialSeasonId])

  function changeReward(
    index: number,
    field: keyof RewardForm,
    value: string,
  ) {
    setDraftForm((current) => ({
      ...current,
      rewards: current.rewards.map((reward, rewardIndex) =>
        rewardIndex === index ? { ...reward, [field]: value } : reward,
      ),
    }))
  }

  function addReward() {
    setDraftForm((current) => ({
      ...current,
      rewards: [...current.rewards, emptyReward()],
    }))
  }

  function removeReward(index: number) {
    setDraftForm((current) => ({
      ...current,
      rewards: current.rewards.filter(
        (_, rewardIndex) => rewardIndex !== index,
      ),
    }))
  }

  function changeAcceptedAnswer(index: number, value: string) {
    setDraftForm((current) => ({
      ...current,
      validationAcceptedAnswers: current.validationAcceptedAnswers.map((a, i) =>
        i === index ? value : a,
      ),
    }))
  }

  function addAcceptedAnswer() {
    setDraftForm((current) => ({
      ...current,
      validationAcceptedAnswers: [...current.validationAcceptedAnswers, ''],
    }))
  }

  function removeAcceptedAnswer(index: number) {
    setDraftForm((current) => ({
      ...current,
      validationAcceptedAnswers: current.validationAcceptedAnswers.filter(
        (_, i) => i !== index,
      ),
    }))
  }

  function changeCorrectSequence(index: number, value: string) {
    setDraftForm((current) => ({
      ...current,
      validationCorrectSequence: current.validationCorrectSequence.map((s, i) =>
        i === index ? value : s,
      ),
    }))
  }

  function addCorrectSequence() {
    setDraftForm((current) => ({
      ...current,
      validationCorrectSequence: [...current.validationCorrectSequence, ''],
    }))
  }

  function removeCorrectSequence(index: number) {
    setDraftForm((current) => ({
      ...current,
      validationCorrectSequence: current.validationCorrectSequence.filter(
        (_, i) => i !== index,
      ),
    }))
  }

  function changeContentBlock(index: number, value: string) {
    setDraftForm((current) => ({
      ...current,
      contentBlocks: current.contentBlocks.map((b, i) =>
        i === index ? value : b,
      ),
    }))
  }

  function addContentBlock() {
    setDraftForm((current) => ({
      ...current,
      contentBlocks: [...current.contentBlocks, ''],
    }))
  }

  function removeContentBlock(index: number) {
    setDraftForm((current) => ({
      ...current,
      contentBlocks: current.contentBlocks.filter((_, i) => i !== index),
    }))
  }

  function changeContentAlphabet(index: number, value: string) {
    setDraftForm((current) => ({
      ...current,
      contentAlphabet: current.contentAlphabet.map((a, i) =>
        i === index ? value : a,
      ),
    }))
  }

  function addContentAlphabet() {
    setDraftForm((current) => ({
      ...current,
      contentAlphabet: [...current.contentAlphabet, ''],
    }))
  }

  function removeContentAlphabet(index: number) {
    setDraftForm((current) => ({
      ...current,
      contentAlphabet: current.contentAlphabet.filter((_, i) => i !== index),
    }))
  }

  function changeValidationCorrectCombination(index: number, value: string) {
    setDraftForm((current) => ({
      ...current,
      validationCorrectCombination:
        current.validationCorrectCombination.map((c, i) =>
          i === index ? value : c,
        ),
    }))
  }

  function addValidationCorrectCombination() {
    setDraftForm((current) => ({
      ...current,
      validationCorrectCombination: [
        ...current.validationCorrectCombination,
        '',
      ],
    }))
  }

  function removeValidationCorrectCombination(index: number) {
    setDraftForm((current) => ({
      ...current,
      validationCorrectCombination:
        current.validationCorrectCombination.filter((_, i) => i !== index),
    }))
  }

  async function persistMission(): Promise<AdminMission | null> {
    onError('')
    onNotice('')
    setSubmitting(true)

    try {
      const fee = Number.parseInt(policyFee, 10)
      const payload = formToPayload(
        form,
        keyItems,
        geoZones,
        Number.isFinite(fee) && fee >= 0 ? fee : 0,
      )

      if (!payload.season_id || !payload.title) {
        throw new Error('Заполните сезон и название миссии.')
      }

      const wasNew = !selectedMission
      const mission = selectedMission
        ? await updateAdminMission(selectedMission.id, payload)
        : await createAdminMission(payload)

      setMissions((current) => {
        const exists = current.some((entry) => entry.id === mission.id)
        const next = exists
          ? current.map((entry) => (entry.id === mission.id ? mission : entry))
          : [...current, mission]

        return [...next].sort((first, second) =>
          first.status === second.status
            ? first.sortOrder - second.sortOrder
            : first.status.localeCompare(second.status),
        )
      })

      setSelectedId(mission.id)
      setForm(formFromMission(mission))
      removeDraft(draftKeyFor(mission.id))
      if (wasNew) {
        // Новая миссия создана — черновик «новой миссии» больше не нужен.
        removeDraft(NEW_MISSION_DRAFT_KEY)
      }
      onDraftClear?.(mission.id)
      setIsDirty(false)
      onNotice(
        wasNew
          ? 'Черновик миссии создан. Дальше: «Перевести» и «Опубликовать».'
          : 'Изменения сохранены.',
      )
      return mission
    } catch (requestError) {
      onError(
        requestError instanceof Error
          ? requestError.message
          : 'Не удалось сохранить миссию.',
      )
      return null
    } finally {
      setSubmitting(false)
    }
  }

  async function saveMission() {
    await persistMission()
  }

  async function changePublication(action: 'publish' | 'unpublish') {
    if (!selectedMission) {
      return
    }

    let targetMission = selectedMission
    // Публикация должна видеть актуальные поля формы: иначе добавленный
    // AR-объект (или другое изменение) останется только в UI, а publish
    // проверит старую сохранённую версию и снова вернёт ошибку.
    if (action === 'publish' && isDirty) {
      const savedMission = await persistMission()
      if (!savedMission) {
        return
      }
      targetMission = savedMission
    }

    if (
      action === 'publish' &&
      (targetMission.translationStatus ?? 'none') !== 'complete'
    ) {
      onError('')
      onNotice(
        'Для публикации нужны переводы (en, zh). Завершите их и нажмите «Опубликовать» ещё раз.',
      )
      setTranslationsModalOpen(true)
      return
    }

    onError('')
    onNotice('')
    setSubmitting(true)

    try {
      const mission =
        action === 'publish'
          ? await publishAdminMission(targetMission.id)
          : await unpublishAdminMission(targetMission.id)

      setMissions((current) =>
        current.map((entry) => (entry.id === mission.id ? mission : entry)),
      )
      setForm(formFromMission(mission))
      removeDraft(draftKeyFor(targetMission.id))
      onDraftClear?.(targetMission.id)
      setIsDirty(false)
      onNotice(
        action === 'publish'
          ? 'Миссия опубликована.'
          : 'Миссия возвращена в черновики.',
      )
    } catch (requestError) {
      onError(
        requestError instanceof Error
          ? requestError.message
          : 'Не удалось изменить статус публикации.',
      )
    } finally {
      setSubmitting(false)
    }
  }

  // Внешний выбор из дерева (editingId задан) — список миссий не показываем,
  // открываем сразу форму выбранной миссии.
  const showMissionList = editingId === null || editingId === undefined

  return (
    <div className="admin-layout" style={{ gap: 0 }}>
      {showMissionList && (
      <aside
        className="admin-sidebar"
        style={{
          width: sidebarWidth,
          flex: '0 0 auto',
          minWidth: 240,
          maxWidth: 500,
        }}
      >
          <button
            className="admin-primary"
            onClick={startNewMission}
            disabled={!canWrite}
          >
            + Новая миссия
          </button>

          <button
            className="admin-refresh"
            onClick={refreshMissions}
            disabled={loadingMissions}
          >
            {loadingMissions ? 'Обновление…' : '↻ Обновить список'}
          </button>

          <div className="admin-mission-list">
            {missions.map((mission) => (
              <button
                className={`admin-mission-row ${
                  selectedId === mission.id ? 'is-active' : ''
                }`}
                key={mission.id}
                onClick={() => selectMission(mission)}
              >
                <span
                  className={`admin-status admin-status-${mission.status}`}
                >
                  {mission.status}
                </span>
                <strong>{mission.title}</strong>
                <small>{mission.slug}</small>
              </button>
            ))}

            {!loadingMissions && missions.length === 0 && (
              <p className="admin-muted">Миссий пока нет.</p>
            )}
          </div>
        </aside>
      )}
      {showMissionList && (
        <div
          className="admin-resize-handle"
          role="separator"
          aria-orientation="vertical"
          title="Перетащите, чтобы изменить ширину списка"
          onMouseDown={handleSidebarResizeStart}
        />
      )}
      <section className="admin-editor">
        <div className="admin-editor-title">
            <div>
              <p className="admin-kicker">
                {selectedMission ? selectedMission.id : 'НОВЫЙ ЧЕРНОВИК'}
              </p>
              <h2>
                {selectedMission ? 'Редактирование миссии' : 'Создание миссии'}
              </h2>
            </div>

            {selectedMission && (
              <span
                className={`admin-status admin-status-${selectedMission.status}`}
              >
                {selectedMission.status}
              </span>
            )}
          </div>

          {!canWrite && (
            <p className="admin-readonly">
              Роль viewer позволяет просматривать миссии, но не изменять их.
            </p>
          )}
        <div className="admin-grid">
          <label>
              Сезон *
              <select
                value={form.seasonId}
                disabled={!canWrite}
                onChange={(event) =>
                  setDraftForm({
                    ...form,
                    seasonId: event.target.value,
                    unlockAfterMissionId: '',
                  })
                }
              >
                <option value="">— Выберите сезон —</option>
                {seasons
                  .filter((s) => s.status !== 'archived')
                  .map((s) => (
                    <option key={s.id} value={s.id}>
                      {s.title} ({s.slug})
                    </option>
                  ))}
              </select>
            </label>

            <label>
              Геозона *
              <select
                value={form.geoZoneId}
                disabled={!canWrite}
                onChange={(event) =>
                  setDraftForm({ ...form, geoZoneId: event.target.value })
                }
              >
                <option value="">— не выбрано —</option>
                {form.geoZoneId && !geoZones.some((z) => z.id === form.geoZoneId) && (
                  <option value={form.geoZoneId}>
                    (нет в списке: {form.geoZoneId})
                  </option>
                )}
                {geoZones.map((z) => (
                  <option key={z.id} value={z.id}>
                    {z.title} · {z.slug} [{z.status}]
                  </option>
                ))}
              </select>
            </label>

            <label>
              AR-объект *
              <select
                value={form.arObjectId}
                disabled={!canWrite}
                onChange={(event) =>
                  setDraftForm({ ...form, arObjectId: event.target.value })
                }
              >
                <option value="">— не выбрано —</option>
                {form.arObjectId && !arObjects.some((o) => o.id === form.arObjectId) && (
                  <option value={form.arObjectId}>
                    (нет в списке: {form.arObjectId})
                  </option>
                )}
                {arObjects.map((o) => (
                  <option key={o.id} value={o.id}>
                    {o.title} · {o.slug} [{o.status}]
                  </option>
                ))}
              </select>
            </label>

            {form.missionType === 'random' ? (
              <div className="admin-span-2">
                <div className="admin-section-heading">
                  <h4>Игры для случайного выбора *</h4>
                </div>
                <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                  {minigameProfiles
                    .filter(
                      (p) =>
                        form.randomMinigameProfileIds.includes(p.id) ||
                        RANDOM_MINIGAME_GAME_TYPES.includes(p.gameType),
                    )
                    .map((p) => {
                      const checked = form.randomMinigameProfileIds.includes(p.id)
                      // Выбрать можно только опубликованный профиль.
                      // Черновики/архив показываем, чтобы было видно, что они
                      // есть, но недоступны до публикации.
                      const selectable =
                        p.status === 'published' || checked
                      return (
                        <label
                          key={p.id}
                          style={{
                            display: 'flex',
                            gap: 8,
                            alignItems: 'center',
                            opacity: selectable ? 1 : 0.55,
                          }}
                        >
                          <input
                            type="checkbox"
                            checked={checked}
                            disabled={!canWrite || !selectable}
                            onChange={() => {
                              setDraftForm((current) => {
                                const selected =
                                  current.randomMinigameProfileIds
                                if (selected.includes(p.id)) {
                                  return {
                                    ...current,
                                    randomMinigameProfileIds: selected.filter(
                                      (id) => id !== p.id,
                                    ),
                                  }
                                }
                                // Один профиль на игру: при выборе нового
                                // снимаем уже отмеченный профиль того же
                                // gameType (без затирания остальных выборов).
                                const sameGameIds = minigameProfiles
                                  .filter(
                                    (candidate) =>
                                      selected.includes(candidate.id) &&
                                      candidate.gameType === p.gameType,
                                  )
                                  .map((candidate) => candidate.id)
                                return {
                                  ...current,
                                  randomMinigameProfileIds: [
                                    ...selected.filter(
                                      (id) => !sameGameIds.includes(id),
                                    ),
                                    p.id,
                                  ],
                                }
                              })
                            }}
                          />
                          {p.name} · {p.gameType}
                          {p.status !== 'published' ? ` [${p.status}]` : ''}
                        </label>
                      )
                    })}
                </div>
                <small className="admin-muted">
                  Отметьте минимум два профиля, по одному на игру. Выбрать
                  можно только опубликованные профили; черновики и архив
                  показаны для справки. Игра выбирается один раз при взятии
                  миссии и не меняется между попытками.
                </small>
              </div>
            ) : (
              <label>
                Профиль мини-игры *
                <select
                  value={form.minigameProfileId}
                  disabled={!canWrite}
                  onChange={(event) =>
                    setDraftForm({
                      ...form,
                      minigameProfileId: event.target.value,
                    })
                  }
                >
                  <option value="">— не выбрано —</option>
                  {form.minigameProfileId &&
                    !minigameProfiles.some(
                      (p) => p.id === form.minigameProfileId,
                    ) && (
                      <option value={form.minigameProfileId}>
                        (нет в списке: {form.minigameProfileId})
                      </option>
                    )}
                  {minigameProfiles
                    .filter(
                      (p) =>
                        p.status === 'published' &&
                        // Командная миссия — всегда шифр (geo_team_contract:
                        // activation.challengeType === 'cipher'), поэтому для
                        // missionType 'team' показываем cipher-профили.
                        (form.missionType === 'team'
                          ? p.gameType === 'cipher'
                          : p.gameType === form.missionType),
                    )
                    .map((p) => (
                      <option key={p.id} value={p.id}>
                        {p.name} · {p.gameType}
                      </option>
                    ))}
                </select>
                {form.missionType === 'team' && (
                  <small className="admin-muted">
                    Для командной миссии используется профиль шифра (cipher).
                  </small>
                )}
              </label>
            )}

            <label>
              Slug (генерируется из названия)
              <input
                value={form.slug}
                disabled={!canWrite}
                readOnly
                placeholder="сгенерируется автоматически"
                onChange={(event) =>
                  setDraftForm({ ...form, slug: event.target.value })
                }
              />
            </label>
          <label>
              Формат (как решает игрок)
              <select
                value={form.missionType}
                disabled={!canWrite}
                onChange={(event) => {
                  const nextType = event.target.value
                  // Авто-выбор validator под тип миссии. Админ может
                  // переопределить вручную после, но дефолт согласован с типом.
                  const defaultValidator =
                    nextType === 'code_repair'
                      ? 'ordered_blocks_match'
                      : nextType === 'cipher'
                        ? 'cipher_match'
                        : nextType === 'memory'
                          ? 'memory_match'
                          : nextType === 'impulse'
                            ? 'impulse_match'
                            : nextType === 'commutation'
                              ? 'commutation_match'
                              : nextType === 'laser'
                                ? 'laser_match'
                                : nextType === 'random'
                                  ? 'random_match'
                                  : 'normalized_text_match'
                  // Бэкенд требует согласованность: слой team ⟺ тип team
                  // (admin_missions.py). При выборе команды синхронизируем слой.
                  const currentProfile = minigameProfiles.find(
                    (p) => p.id === form.minigameProfileId,
                  )
                  const expectedProfileType =
                    nextType === 'team' ? 'cipher' : nextType
                  const profileMatches =
                    currentProfile !== undefined &&
                    currentProfile.status === 'published' &&
                    currentProfile.gameType === expectedProfileType
                  setDraftForm({
                    ...form,
                    missionType: nextType,
                    missionLayer:
                      nextType === 'team'
                        ? 'team'
                        : form.missionLayer === 'team'
                          ? 'solo'
                          : form.missionLayer,
                    missionCategory: nextType === 'team' ? 'team' : 'solo',
                    // Профиль другого типа/статуса backend отклонит при
                    // сохранении — сбрасываем выбор, чтобы админ выбрал новый.
                    minigameProfileId: profileMatches
                      ? form.minigameProfileId
                      : '',
                    validationValidator: defaultValidator,
                    randomMinigameProfileIds:
                      nextType === 'random'
                        ? form.randomMinigameProfileIds
                        : [],
                  })
                }}
              >
                {form.missionType !== 'cipher' &&
                  form.missionType !== 'memory' &&
                  form.missionType !== 'impulse' &&
                  form.missionType !== 'commutation' &&
                  form.missionType !== 'laser' &&
                  form.missionType !== 'random' &&
                  form.missionType !== 'team' && (
                    <option value={form.missionType} disabled>
                      {form.missionType} — устаревший тип
                    </option>
                  )}
                <option value="cipher">cipher — кодовый замок</option>
                <option value="memory">memory — память / пары карточек</option>
                <option value="impulse">impulse — импульс / последовательность</option>
                <option value="commutation">commutation — коммутация / плитки-провода</option>
                <option value="laser">laser — лазер / зеркала и луч</option>
                <option value="random">random — случайная мини-игра</option>
                <option value="team">team — командная миссия</option>
              </select>
            </label>

            <label>
              Категория (определяется форматом)
              <select value={form.missionCategory} disabled>
                <option value="solo">solo — один игрок</option>
                <option value="team">team — команда</option>
              </select>
              <small className="admin-muted">
                team-формат — команда, остальные — один игрок.
              </small>
            </label>

            <label>
              Слой (где в интерфейсе)
              <select
                value={form.missionLayer}
                disabled={!canWrite}
                onChange={(event) => {
                  const nextLayer = event.target.value
                  // Бэкенд требует согласованность: слой team ⟺ тип team,
                  // а категория следует за форматом (admin_missions.py).
                  // Уходя с командного слоя, возвращаем поддерживаемый cipher.
                  const nextType =
                    nextLayer === 'team'
                      ? 'team'
                      : form.missionType === 'team'
                        ? 'cipher'
                        : form.missionType
                  const currentProfile = minigameProfiles.find(
                    (p) => p.id === form.minigameProfileId,
                  )
                  const expectedProfileType =
                    nextType === 'team' ? 'cipher' : nextType
                  const profileMatches =
                    currentProfile !== undefined &&
                    currentProfile.status === 'published' &&
                    currentProfile.gameType === expectedProfileType
                  setDraftForm({
                    ...form,
                    missionLayer: nextLayer,
                    missionType: nextType,
                    missionCategory: nextType === 'team' ? 'team' : 'solo',
                    validationValidator:
                      nextType === 'cipher' &&
                      form.missionType === 'team'
                        ? 'cipher_match'
                        : form.validationValidator,
                    minigameProfileId: profileMatches
                      ? form.minigameProfileId
                      : '',
                    randomMinigameProfileIds:
                      nextType === 'random' ? form.randomMinigameProfileIds : [],
                  })
                }}
              >
                <option value="solo">solo — индивидуальные</option>
                <option value="team">team — командные</option>
                <option value="story">story — сюжетные</option>
              </select>
            </label>

            <label className="admin-span-2">
              Название *
              <input
                value={form.title}
                disabled={!canWrite}
                onChange={(event) =>
                  setDraftForm({ ...form, title: event.target.value })
                }
              />
            </label>

            <label className="admin-span-2">
              Описание
              <textarea
                value={form.description}
                disabled={!canWrite}
                onChange={(event) =>
                  setDraftForm({ ...form, description: event.target.value })
                }
              />
            </label>

            <label>
              Порядок сортировки
              <input
                type="number"
                value={form.sortOrder}
                disabled={!canWrite}
                onChange={(event) =>
                  setDraftForm({ ...form, sortOrder: event.target.value })
                }
              />
            </label>

            <label>
              Время на выполнение
              <select
                value={form.executionTimeLimitSeconds}
                disabled={!canWrite}
                onChange={(event) =>
                  setDraftForm({ ...form, executionTimeLimitSeconds: event.target.value })
                }
              >
                <option value="">— без лимита —</option>
                <option value="300">5 минут</option>
                <option value="900">15 минут</option>
                <option value="3600">1 час</option>
                <option value="21600">6 часов</option>
                <option value="86400">24 часа</option>
                <option value="604800">7 дней</option>
              </select>
            </label>

            <label>
              Повторное взятие
              <select
                value={form.reentryCooldownSeconds}
                disabled={!canWrite}
                onChange={(event) =>
                  setDraftForm({ ...form, reentryCooldownSeconds: event.target.value })
                }
              >
                <option value="0">Одноразовая</option>
                <option value="300">Через 5 минут</option>
                <option value="3600">Через 1 час</option>
                <option value="21600">Через 6 часов</option>
                <option value="86400">Через 24 часа</option>
                <option value="604800">Через 7 дней</option>
              </select>
              <small className="admin-muted">
                «Одноразовая» — после завершения или провала миссия больше не появляется.
              </small>
            </label>

            <label className="admin-span-2">
              Разблокируется после
              <select
                value={form.unlockAfterMissionId}
                disabled={!canWrite || !form.seasonId}
                onChange={(event) =>
                  setDraftForm({ ...form, unlockAfterMissionId: event.target.value })
                }
              >
                <option value="">— без зависимости (доступна сразу) —</option>
                {!form.seasonId && (
                  <option value="">Сначала выберите сезон</option>
                )}
                {missions
                  .filter((m) => m.id !== selectedMission?.id)
                  .filter((m) => form.seasonId && m.seasonId === form.seasonId)
                  .map((m) => (
                    <option key={m.id} value={m.id}>
                      {m.title} · {m.slug} [{m.status}]
                    </option>
                  ))}
              </select>
              <small className="admin-muted">
                Миссия станет доступной игроку только после выполнения выбранной.
              </small>
              {unlockPrerequisiteWarning(missions, form.unlockAfterMissionId)}
            </label>

            {form.unlockAfterMissionId && (
              <label className="admin-span-2">
                Открывать следующую миссию
                <select
                  value={form.unlockCondition}
                  disabled={!canWrite}
                  onChange={(event) =>
                    setDraftForm({
                      ...form,
                      unlockCondition: event.target.value as
                        | 'after_any_outcome'
                        | 'after_completed',
                    })
                  }
                >
                  <option value="after_any_outcome">
                    После любого исхода (рекомендуется)
                  </option>
                  <option value="after_completed">Только после успеха</option>
                </select>
                <small className="admin-muted">
                  {form.unlockCondition === 'after_any_outcome'
                    ? 'Провал или отмена предыдущей миссии тоже откроет эту. '
                      + 'Награды за проваленную миссию теряются, но игрок '
                      + 'не застрянет навсегда.'
                    : 'Эта миссия откроется только если предыдущую удалось '
                      + 'пройти. ВНИМАНИЕ: если предыдущая одноразовая и игрок '
                      + 'её провалит — путь будет закрыт навсегда.'}
                </small>
              </label>
            )}
        </div>
        {form.missionType === 'team' ? (
            <>
              <label className="admin-span-2">
                Заголовок (командная миссия)
                <input
                  value={form.contentLabel}
                  disabled={!canWrite}
                  onChange={(e) =>
                    setDraftForm({ ...form, contentLabel: e.target.value })
                  }
                />
              </label>

              <label className="admin-span-2">
                Инструкция
                <textarea
                  value={form.contentInstruction}
                  disabled={!canWrite}
                  onChange={(e) =>
                    setDraftForm({ ...form, contentInstruction: e.target.value })
                  }
                />
              </label>

              <label className="admin-span-2">
                Заголовок при успехе
                <input
                  value={form.contentSuccessTitle}
                  disabled={!canWrite}
                  onChange={(e) =>
                    setDraftForm({ ...form, contentSuccessTitle: e.target.value })
                  }
                />
              </label>

              <label className="admin-span-2">
                Текст при провале (failureText)
                <textarea
                  value={form.contentWrongAnswerText}
                  disabled={!canWrite}
                  onChange={(e) =>
                    setDraftForm({ ...form, contentWrongAnswerText: e.target.value })
                  }
                />
              </label>
            </>
          ) : form.missionType === 'text_answer' ? (
            <>
              <label className="admin-span-2">
                Текст на кнопке (label)
                <input
                  value={form.contentLabel}
                  disabled={!canWrite}
                  onChange={(event) =>
                    setDraftForm({ ...form, contentLabel: event.target.value })
                  }
                />
              </label>

              <label className="admin-span-2">
                Вопрос
                <textarea
                  value={form.contentQuestion}
                  disabled={!canWrite}
                  onChange={(event) =>
                    setDraftForm({ ...form, contentQuestion: event.target.value })
                  }
                />
              </label>

              <label>
                Placeholder поля ввода
                <input
                  value={form.contentInputPlaceholder}
                  disabled={!canWrite}
                  onChange={(event) =>
                    setDraftForm({
                      ...form,
                      contentInputPlaceholder: event.target.value,
                    })
                  }
                />
              </label>

              <label>
                Заголовок при успехе
                <input
                  value={form.contentSuccessTitle}
                  disabled={!canWrite}
                  onChange={(event) =>
                    setDraftForm({
                      ...form,
                      contentSuccessTitle: event.target.value,
                    })
                  }
                />
              </label>

              <label className="admin-span-2">
                Текст при успехе
                <textarea
                  value={form.contentSuccessText}
                  disabled={!canWrite}
                  onChange={(event) =>
                    setDraftForm({
                      ...form,
                      contentSuccessText: event.target.value,
                    })
                  }
                />
              </label>
            </>
          ) : form.missionType === 'code_repair' ? (
            <>
              <label className="admin-span-2">
                Текст на кнопке (label)
                <input
                  value={form.contentLabel}
                  disabled={!canWrite}
                  onChange={(event) =>
                    setDraftForm({ ...form, contentLabel: event.target.value })
                  }
                />
              </label>

              <label className="admin-span-2">
                Инструкция
                <textarea
                  value={form.contentInstruction}
                  disabled={!canWrite}
                  onChange={(event) =>
                    setDraftForm({ ...form, contentInstruction: event.target.value })
                  }
                />
              </label>

              <div className="admin-validation-list">
                <div className="admin-section-heading">
                  <h4>Блоки кода (публичные)</h4>
                  <button
                    className="admin-secondary"
                    onClick={addContentBlock}
                    disabled={!canWrite}
                  >
                    + Добавить блок
                  </button>
                </div>

                {form.contentBlocks.map((block, index) => (
                  <div className="admin-validation-row" key={index}>
                    <input
                      value={block}
                      disabled={!canWrite}
                      onChange={(event) =>
                        changeContentBlock(index, event.target.value)
                      }
                    />
                    <button
                      className="admin-danger"
                      onClick={() => removeContentBlock(index)}
                      disabled={!canWrite || form.contentBlocks.length <= 1}
                    >
                      Удалить
                    </button>
                  </div>
                ))}
              </div>

              <label>
                Номер строки (lineNumber)
                <input
                  value={form.contentLineNumber}
                  disabled={!canWrite}
                  onChange={(event) =>
                    setDraftForm({ ...form, contentLineNumber: event.target.value })
                  }
                />
              </label>

              <label>
                Placeholder окна кода
                <input
                  value={form.contentPlaceholder}
                  disabled={!canWrite}
                  onChange={(event) =>
                    setDraftForm({ ...form, contentPlaceholder: event.target.value })
                  }
                />
              </label>

              <label className="admin-span-2">
                Текст при неверной сборке
                <textarea
                  value={form.contentWrongAnswerText}
                  disabled={!canWrite}
                  onChange={(event) =>
                    setDraftForm({
                      ...form,
                      contentWrongAnswerText: event.target.value,
                    })
                  }
                />
              </label>
            </>
          ) : form.missionType === 'cipher' ||
            form.missionType === 'memory' ||
            form.missionType === 'impulse' ||
            form.missionType === 'commutation' ||
            form.missionType === 'laser' ||
            form.missionType === 'random' ? (
            <>
              <label className="admin-span-2">
                Заголовок
                <input
                  value={form.contentLabel}
                  disabled={!canWrite}
                  onChange={(e) => setDraftForm({ ...form, contentLabel: e.target.value })}
                />
              </label>

              <label className="admin-span-2">
                Инструкция
                <textarea
                  value={form.contentInstruction}
                  disabled={!canWrite}
                  onChange={(e) => setDraftForm({ ...form, contentInstruction: e.target.value })}
                />
              </label>

              {form.missionType !== 'cipher' &&
                form.missionType !== 'memory' &&
                form.missionType !== 'impulse' &&
                form.missionType !== 'commutation' &&
                form.missionType !== 'laser' &&
                form.missionType !== 'random' && (
                <>
                  <label>
                    Количество барабанов
                    <input
                      type="number"
                      min={2}
                      max={12}
                      value={form.contentDrumCount}
                      disabled={!canWrite}
                      onChange={(e) => setDraftForm({ ...form, contentDrumCount: e.target.value })}
                    />
                  </label>

                  <label>
                    Ложных символов на барабан
                    <input
                      type="number"
                      min={0}
                      max={10}
                      value={form.contentFalseChoicesPerDrum}
                      disabled={!canWrite}
                      onChange={(e) => setDraftForm({ ...form, contentFalseChoicesPerDrum: e.target.value })}
                    />
                  </label>

                  <label className="admin-span-2">
                    Правильная комбинация
                    <input
                      value={form.contentCombination}
                      disabled={!canWrite}
                      placeholder="Например: ROOT"
                      onChange={(e) => setDraftForm({ ...form, contentCombination: e.target.value })}
                    />
                  </label>

                  <label className="admin-span-2">
                    Время на решение (сек, пусто = без лимита)
                    <input
                      type="number"
                      min={1}
                      max={3600}
                      value={form.contentTimeLimitSeconds}
                      disabled={!canWrite}
                      onChange={(e) => setDraftForm({ ...form, contentTimeLimitSeconds: e.target.value })}
                    />
                  </label>
                </>
              )}

              <label className="admin-span-2">
                Заголовок при успехе
                <input
                  value={form.contentSuccessTitle}
                  disabled={!canWrite}
                  onChange={(e) => setDraftForm({ ...form, contentSuccessTitle: e.target.value })}
                />
              </label>

              <label className="admin-span-2">
                Текст при успехе
                <textarea
                  value={form.contentSuccessText}
                  disabled={!canWrite}
                  onChange={(e) => setDraftForm({ ...form, contentSuccessText: e.target.value })}
                />
              </label>

              <label className="admin-span-2">
                Текст при ошибке
                <textarea
                  value={form.contentWrongAnswerText}
                  disabled={!canWrite}
                  onChange={(e) => setDraftForm({ ...form, contentWrongAnswerText: e.target.value })}
                />
              </label>

              {form.missionType !== 'cipher' &&
                form.missionType !== 'memory' &&
                form.missionType !== 'impulse' &&
                form.missionType !== 'commutation' &&
                form.missionType !== 'laser' &&
                form.missionType !== 'random' && (
                <div className="admin-validation-list">
                  <div className="admin-section-heading">
                    <h4>Алфавит символов (публичный)</h4>
                    <button
                      className="admin-secondary"
                      onClick={addContentAlphabet}
                      disabled={!canWrite}
                    >
                      + Добавить символ
                    </button>
                  </div>
                  {form.contentAlphabet.map((symbol, index) => (
                    <div className="admin-validation-row" key={index}>
                      <input
                        value={symbol}
                        disabled={!canWrite}
                        onChange={(e) => changeContentAlphabet(index, e.target.value)}
                      />
                      <button
                        className="admin-danger"
                        onClick={() => removeContentAlphabet(index)}
                        disabled={!canWrite || form.contentAlphabet.length <= 1}
                      >
                        Удалить
                      </button>
                    </div>
                  ))}
                </div>
              )}
            </>
          ) : (
            <label className="admin-json-field">
              Content (JSON)
              <textarea
                spellCheck={false}
                value={form.content}
                disabled={!canWrite}
                onChange={(event) =>
                  setDraftForm({ ...form, content: event.target.value })
                }
              />
            </label>
          )}
        {form.missionType === 'team' ? (
            <section className="admin-validation-config">
              <div className="admin-section-heading">
                <h3>Состав команды</h3>
                <p className="admin-muted">
                  Зона берётся из выбранной геозоны (по её slug). Остальные
                  настройки (цена входа, попытки, свежесть, дедлайн) — из
                  блока «Взятие миссии» и значений по умолчанию.
                </p>
              </div>

              <label className="admin-field">
                <span>Мин. состав команды</span>
                <input
                  type="number"
                  min={2}
                  value={form.teamMinMembers}
                  disabled={!canWrite}
                  onChange={(e) =>
                    setDraftForm({ ...form, teamMinMembers: e.target.value })
                  }
                />
              </label>

              <label className="admin-field">
                <span>Макс. состав команды</span>
                <input
                  type="number"
                  min={2}
                  value={form.teamMaxMembers}
                  disabled={!canWrite}
                  onChange={(e) =>
                    setDraftForm({ ...form, teamMaxMembers: e.target.value })
                  }
                />
              </label>

              <label className="admin-field">
                <span>Радиус сбора, м (joinProximityMeters)</span>
                <input
                  type="number"
                  min={1000}
                  max={100000}
                  step={1000}
                  value={form.teamJoinProximityMeters}
                  disabled={!canWrite}
                  onChange={(e) =>
                    setDraftForm({
                      ...form,
                      teamJoinProximityMeters: e.target.value,
                    })
                  }
                />
              </label>
            </section>
          ) : form.missionType === 'text_answer' ||
            form.missionType === 'code_repair' ||
            form.missionType === 'cipher' ||
            form.missionType === 'memory' ||
            form.missionType === 'impulse' ||
            form.missionType === 'commutation' ||
            form.missionType === 'laser' ||
            form.missionType === 'random' ? (
            <section className="admin-validation-config">
              <div className="admin-section-heading">
                <h3>Правила проверки ответа</h3>
              </div>

              <label>
                Тип проверки
                <select
                  value={form.validationValidator}
                  disabled={!canWrite}
                  onChange={(event) =>
                    setDraftForm({
                      ...form,
                      validationValidator: event.target.value,
                    })
                  }
                >
                  <option value="normalized_text_match">
                    normalized_text_match — сравнить текст ответа
                  </option>
                  <option value="ordered_blocks_match">
                    ordered_blocks_match — собрать правильную последовательность
                  </option>
                  <option value="cipher_match">cipher_match</option>
                  <option value="memory_match">memory_match</option>
                  <option value="impulse_match">impulse_match</option>
                  <option value="commutation_match">commutation_match</option>
                  <option value="laser_match">laser_match</option>
                  <option value="random_match">random_match</option>
                </select>
              </label>

              {form.validationValidator === 'normalized_text_match' && (
                <div className="admin-validation-list">
                  <div className="admin-section-heading">
                    <h4>Принятые ответы</h4>
                    <button
                      className="admin-secondary"
                      onClick={addAcceptedAnswer}
                      disabled={!canWrite}
                    >
                      + Добавить ответ
                    </button>
                  </div>

                  {form.validationAcceptedAnswers.map((answer, index) => (
                    <div className="admin-validation-row" key={index}>
                      <input
                        value={answer}
                        disabled={!canWrite}
                        onChange={(event) =>
                          changeAcceptedAnswer(index, event.target.value)
                        }
                      />
                      <button
                        className="admin-danger"
                        onClick={() => removeAcceptedAnswer(index)}
                        disabled={
                          !canWrite ||
                          form.validationAcceptedAnswers.length <= 1
                        }
                      >
                        Удалить
                      </button>
                    </div>
                  ))}
                </div>
              )}

              {form.validationValidator === 'ordered_blocks_match' && (
                <div className="admin-validation-list">
                  <div className="admin-section-heading">
                    <h4>Правильная последовательность</h4>
                    <button
                      className="admin-secondary"
                      onClick={addCorrectSequence}
                      disabled={!canWrite}
                    >
                      + Добавить блок
                    </button>
                  </div>

                  {form.validationCorrectSequence.map((block, index) => (
                    <div className="admin-validation-row" key={index}>
                      <input
                        value={block}
                        disabled={!canWrite}
                        onChange={(event) =>
                          changeCorrectSequence(index, event.target.value)
                        }
                      />
                      <button
                        className="admin-danger"
                        onClick={() => removeCorrectSequence(index)}
                        disabled={
                          !canWrite ||
                          form.validationCorrectSequence.length <= 1
                        }
                      >
                        Удалить
                      </button>
                    </div>
                  ))}
                </div>
              )}

              {form.missionType !== 'cipher' &&
              form.validationValidator === 'cipher_match' && (
                <div className="admin-validation-list">
                  <div className="admin-section-heading">
                    <h4>Правильная комбинация</h4>
                    <button
                      className="admin-secondary"
                      onClick={addValidationCorrectCombination}
                      disabled={!canWrite}
                    >
                      + Добавить символ
                    </button>
                  </div>
                  {form.validationCorrectCombination.map((symbol, index) => (
                    <div className="admin-validation-row" key={index}>
                      <input
                        value={symbol}
                        disabled={!canWrite}
                        onChange={(e) => changeValidationCorrectCombination(index, e.target.value)}
                      />
                      <button
                        className="admin-danger"
                        onClick={() => removeValidationCorrectCombination(index)}
                        disabled={
                          !canWrite ||
                          form.validationCorrectCombination.length <= 1
                        }
                      >
                        Удалить
                      </button>
                    </div>
                  ))}
                </div>
              )}
            </section>
          ) : (
            <label className="admin-json-field">
              Validation config (JSON, закрытые данные)
              <textarea
                spellCheck={false}
                value={form.validationConfig}
                disabled={!canWrite}
                onChange={(event) =>
                  setDraftForm({ ...form, validationConfig: event.target.value })
                }
              />
            </label>
          )}
        <section className="admin-runtime-policy">
            <div className="admin-section-heading">
              <h3>Взятие миссии — цена и ключи</h3>
            </div>
            <p className="admin-muted" style={{ marginBottom: 10 }}>
              Здесь настраиваются только условия взятия: цена в ROOT и
              требуемые ключи. Публикация самой миссии — кнопкой
              «Опубликовать» внизу формы, под наградами.
            </p>

            {loadingMissionPolicy && (
              <p className="admin-muted">Загрузка правил…</p>
            )}

            {!loadingMissionPolicy && (
              <>
                {policyError && <p className="admin-alert admin-error">{policyError}</p>}
                {policyNotice && <p className="admin-alert admin-notice">{policyNotice}</p>}

                {missionPolicy !== null && (
                  <p className="admin-muted" style={{ marginBottom: 10 }}>
                    Статус правил: <b>{missionPolicy.status}</b>
                    {missionPolicy.version > 0 && ` · v${missionPolicy.version}`}
                    {missionPolicy.status === 'draft' && ' — не активны для игроков'}
                    {missionPolicy.status === 'published' && ' — активны для игроков'}
                  </p>
                )}

                {missionPolicy !== null && (
                  <p className="admin-muted" style={{ marginBottom: 10 }}>
                    Правила входа уже сохранены для этой миссии.
                  </p>
                )}

                <label className="admin-field">
                  <span>Цена входа (ROOT)</span>
                  <input
                    type="number"
                    min={0}
                    value={policyFee}
                    onChange={(e) => setPolicyFee(e.target.value)}
                    disabled={savingPolicy}
                  />
                </label>

                <label className="admin-field">
                  <span>Требуемые ключи</span>
                </label>

                <div className="admin-required-items-edit">
                  {policyItems.map((row, idx) => (
                    <div className="admin-required-item-row" key={idx}>
                      <select
                        value={row.itemId}
                        onChange={(e) => {
                          const next = [...policyItems]
                          next[idx] = { ...next[idx], itemId: e.target.value }
                          setPolicyItems(next)
                        }}
                        disabled={savingPolicy}
                      >
                        <option value="">— выберите ключ —</option>
                        {keyItems.map((k) => (
                          <option key={k.id} value={k.id}>
                            {k.symbol ? `${k.symbol} ` : ''}{k.title} · {k.code}
                          </option>
                        ))}
                      </select>
                      <input
                        type="number"
                        min={1}
                        value={row.quantity}
                        onChange={(e) => {
                          const next = [...policyItems]
                          next[idx] = { ...next[idx], quantity: e.target.value }
                          setPolicyItems(next)
                        }}
                        disabled={savingPolicy}
                        placeholder="шт"
                      />
                      <button
                        type="button"
                        className="admin-multiplier-remove"
                        onClick={() => setPolicyItems(policyItems.filter((_, i) => i !== idx))}
                        disabled={savingPolicy}
                      >
                        ×
                      </button>
                    </div>
                  ))}

                  <button
                    type="button"
                    className="admin-multiplier-add"
                    onClick={() => setPolicyItems([...policyItems, { itemId: '', quantity: '1' }])}
                    disabled={savingPolicy || keyItems.length === 0}
                  >
                    + Добавить ключ
                  </button>
                </div>

                {selectedId !== null ? (
                  <div className="admin-actions" style={{ marginTop: 16 }}>
                    <button
                      className="admin-primary"
                      onClick={handleSavePolicy}
                      disabled={savingPolicy}
                    >
                      {savingPolicy ? 'Сохранение…' : 'Сохранить правила входа'}
                    </button>

                    {missionPolicy !== null && missionPolicy.status === 'draft' && (
                      <button
                        className="admin-secondary"
                        onClick={handlePublishPolicy}
                        disabled={publishingPolicy || savingPolicy}
                      >
                        {publishingPolicy
                          ? 'Публикация…'
                          : 'Опубликовать правила входа'}
                      </button>
                    )}
                  </div>
                ) : (
                  <p className="admin-muted" style={{ marginTop: 12 }}>
                    Сначала сохраните миссию — затем здесь можно будет
                    настроить цену входа и ключи.
                  </p>
                )}
              </>
            )}
          </section>
        <section className="admin-rewards">
            <div className="admin-section-heading">
              <h3>Награды</h3>
              <button
                className="admin-secondary"
                onClick={addReward}
                disabled={!canWrite}
              >
                + Награда
              </button>
            </div>

            {form.rewards.map((reward, index) => (
              <div className="admin-reward-card" key={index}>
                <label>
                  Тип
                  <select
                    value={reward.rewardType}
                    disabled={!canWrite}
                    onChange={(event) =>
                      changeReward(index, 'rewardType', event.target.value)
                    }
                  >
                    <option value="currency">currency</option>
                    <option value="item">item</option>
                  </select>
                </label>

                <label>
                  Amount
                  <input
                    type="number"
                    value={reward.amount}
                    disabled={!canWrite}
                    onChange={(event) =>
                      changeReward(index, 'amount', event.target.value)
                    }
                  />
                </label>

                {reward.rewardType === 'item' && (
                  <label>
                    Ключ (item)
                    <select
                      value={reward.itemId}
                      disabled={!canWrite || loadingKeyItems}
                      onChange={(e) =>
                        changeReward(index, 'itemId', e.target.value)
                      }
                    >
                      <option value="">
                        {loadingKeyItems ? 'Загрузка…' : '— не выбрано —'}
                      </option>
                      {reward.itemId &&
                        !keyItems.some((ki) => ki.id === reward.itemId) && (
                          <option value={reward.itemId}>
                            (нет в каталоге: {reward.itemId})
                          </option>
                        )}
                      {keyItems.map((ki) => (
                        <option key={ki.id} value={ki.id}>
                          {ki.symbol ? `${ki.symbol} ` : ''}
                          {ki.title} · {ki.code}
                        </option>
                      ))}
                    </select>
                  </label>
                )}

                <label>
                  Sort
                  <input
                    type="number"
                    value={reward.sortOrder}
                    disabled={!canWrite}
                    onChange={(event) =>
                      changeReward(index, 'sortOrder', event.target.value)
                    }
                  />
                </label>

                <button
                  className="admin-danger"
                  onClick={() => removeReward(index)}
                  disabled={!canWrite}
                >
                  Удалить
                </button>
              </div>
            ))}
          </section>

          <div className="admin-section-heading" style={{ marginTop: 28 }}>
            <h3>Сохранение и публикация миссии</h3>
          </div>
          <div className="admin-actions" style={{ marginTop: 12 }}>
            <button
              className="admin-primary"
              onClick={saveMission}
              disabled={!canWrite || submitting}
            >
              {submitting ? 'Сохранение…' : 'Сохранить'}
            </button>

            {selectedMission && (
              <button
                className="admin-secondary"
                onClick={() => setTranslationsModalOpen(true)}
                disabled={!canWrite || submitting}
              >
                Перевести
              </button>
            )}

            {selectedMission?.status === 'draft' && (
              <button
                className="admin-publish"
                onClick={() => changePublication('publish')}
                disabled={!canWrite || submitting}
                title={
                  (selectedMission.translationStatus ?? 'none') !== 'complete'
                    ? 'Перед публикацией нужно завершить переводы (en, zh).'
                    : undefined
                }
              >
                Опубликовать
              </button>
            )}

            {selectedMission?.status === 'published' && (
              <button
                className="admin-secondary"
                onClick={() => changePublication('unpublish')}
                disabled={!canWrite || submitting}
              >
                Снять с публикации
              </button>
            )}

            {selectedMission?.status === 'draft' &&
              (selectedMission.translationStatus ?? 'none') !== 'complete' && (
                <p className="admin-muted" style={{ width: '100%', margin: 0 }}>
                  Публикация станет доступна после переводов (en, zh): нажмите
                  «Перевести» или «Опубликовать» — откроется окно переводов.
                </p>
              )}
          </div>
      </section>

      {translationsModalOpen && selectedMission && (
        <MissionsTranslationsModal
          missionId={selectedMission.id}
          missionTitle={selectedMission.title}
          missionDescription={selectedMission.description}
          missionContentUi={(selectedMission.content?.ui as Record<string, string | string[]>) || {}}
          onClose={() => setTranslationsModalOpen(false)}
          onSaved={(status) => {
            setMissions((current) =>
              current.map((mission) =>
                mission.id === selectedMission.id
                  ? { ...mission, translationStatus: status }
                  : mission,
              ),
            )
            setTranslationsModalOpen(false)
          }}
        />
      )}
    </div>
  )
}