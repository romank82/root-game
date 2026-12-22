import i18n from '../i18n'


export type EngineMissionStatus =
  | 'locked'
  | 'available'
  | 'in_progress'
  | 'completed'
  | 'cancelled'
  | 'expired'
  // Игрок сам отказался в льготном окне — НЕ поражение (см. expire).
  | 'abandoned'

export type EngineMissionSpawn = {
  latitude: number
  longitude: number
  searchRadiusMeters: number
  zoneRadiusMeters: number | null
  arObjectId: string | null
  generatedFromLat: number | null
  generatedFromLng: number | null
  generatedAt: string
}

export type EngineReward = {
  type: string // 'currency' | 'item'
  amount: number | null
  itemId: string | null
  // Sprint 8.x: человекочитаемый код предмета (Item.code, например
  // TEST_KEY_003) — его же показывает магазин; null у не-item наград
  // и если предмет не найден. В UI предпочтителен над itemId.
  itemCode: string | null
}

export type EngineMission = {
  id: string
  slug: string
  missionType: 'text_answer' | 'code_repair' | string
  // Эффективная мини-игра: у random-миссии — выбранная при взятии игра;
  // null у типов без мини-игры и у random до первого accept.
  minigameType?: string | null
  missionLayer: string
  title: string
  description: string
  content: Record<string, unknown>
  // Sprint 8.17 (шаг 6-7): сгенерированная backend-сессия cipher-игры.
  // Барабаны и правильный код создаются при accept и пересоздаются при
  // каждом промахе. У старых миссий отсутствует → фронт использует
  // content.ui как fallback до миграции (шаг 8.17.10).
  cipherSession?: {
    drums: string[][]
    correctCode: string[]
    // 8.17-timer: лимит времени на попытку cipher (null = без лимита).
    timeLimitSeconds: number | null
  } | null
  // Sprint Memory-2b: сгенерированная backend-сессия memory-игры (Memory-2a).
  // Раскладка карточек и размер сетки создаются при accept и пересоздаются при
  // каждом промахе. Без сессии экран memory неиграбелен (legacy-пути нет).
  memorySession?: {
    gridSize: number
    // Значение каждой карточки: gridSize * gridSize элементов, каждый id 2 раза.
    pairs: number[]
    // Лимит времени на попытку memory (null = без лимита).
    timeLimitSeconds: number | null
  } | null
  // Impulse: серверная последовательность вспышек (индексы узлов) и параметры
  // показа. Создаётся при accept и пересоздаётся после промаха; без неё экран
  // импульса неиграбелен.
  impulseSession?: {
    sequence: number[]
    nodeCount: number
    flashDurationMs: number | null
    gapMs: number | null
    timeLimitSeconds: number | null
  } | null
  // Commutation: базовые связи (битовые маски N=1,E=2,S=4,W=8) и стартовые
  // повороты. Создаётся при accept и пересоздаётся после промаха.
  commutationSession?: {
    gridSize: number
    base: number[]
    startRotation: number[]
    timeLimitSeconds: number | null
  } | null
  // Laser: позиции зеркал и стартовые ориентации (0 = '/', 1 = '\').
  // Решение (solution) сервер не отдаёт; проверка траектории — по сессии.
  laserSession?: {
    gridSize: number
    sourceRow: number
    targetRow: number
    mirrors: { row: number; col: number }[]
    initial: number[]
    timeLimitSeconds: number | null
  } | null
  geoZoneId: string | null
  arObjectId: string | null
  spawn: EngineMissionSpawn | null
  status: EngineMissionStatus
  attemptCount: number
  maxAttempts: number | null
  // Sprint 8.x-attempt-deadline: абсолютный момент окончания ТЕКУЩЕЙ попытки
  // мини-игры (ISO-строка с сервера, ставится при accept и при выдаче новой
  // сессии после провала). null — лимита попытки нет (legacy-миссия или
  // MinigameProfile без timeLimitSeconds) → фронт считает по timeLimitSeconds.
  attemptDeadlineAt: string | null
  startedAt: string | null
  completedAt: string | null
  executionTimeLimitSeconds: number | null
  deadlineAt: string | null
  availableAgainAt: string | null
  // Sprint 8.x: публичные данные published runtime policy (цена входа в atomic
  // ROOT и требуемые ключи). Отдаются движком в bootstrap для показа в карточке
  // миссии ДО accept; у старых ответов отсутствуют → поля опциональны.
  entryRoot?: number | null
  // Sprint 11.8 NanoROOT (этап 2C): параллельное дробное значение entryRoot
  // в nano (1 ROOT = 10^8 nano). Опционально — старые ответы без поля.
  entryRootNano?: number | null
  requiredItems?: {
    itemId: string
    // Sprint 8.x: человекочитаемый код ключа (Item.code, например
    // TEST_KEY_003). null, если предмет не найден; в UI предпочтителен над itemId.
    itemCode: string | null
    quantity: number
  }[]
  // Sprint 8.x: публичные награды миссии из MissionReward (currency ROOT /
  // item) для блока «Возможные награды» в карточке.
  rewards?: EngineReward[]
  // Командные миссии (7.1): X/Y-счётчик состава в карточке активной
  // миссии. sessionMemberCount — активные участники командной сессии игрока
  // на эту миссию; maxMembers — лимит состава (validationConfig.team.maxMembers
  // на бэкенде). Для индивидуальных миссий — 0 / null; отсутствуют у старых
  // ответов → опциональны.
  sessionMemberCount?: number
  maxMembers?: number
  // sessionStatus — статус активной командной сессии игрока на эту миссию
  // ('collecting' | 'ready_to_start' | 'active'); sessionCreatedAt — время её
  // создания (клиент строит по нему окно отказа createdAt + 3 мин, как solo
  // по startedAt). Для индивидуальных миссий и без сессии — null.
  sessionStatus?: string | null
  sessionCreatedAt?: string | null
  // myReadyAt — ready_at в активной командной сессии (момент оплаты/Ready
  // самого игрока), отдаётся бэкендом в bootstrap (mission_engine.py).
  // null — игрок ещё не Ready (взнос не списан) либо миссия не командная.
  myReadyAt?: string | null
  // Sprint 8.x-4-refuse-fix: id активной командной сессии игрока на эту миссию
  // (team-session-...). Нужен для leave_team_session (эндпоинт ждёт sessionId,
  // а не mission.id). Для индивидуальных миссий и без сессии — null.
  sessionId?: string | null
}

export type EngineAcceptMissionResponse = {
  accepted: boolean
  mission: {
    id: string
    slug: string
    title: string
    missionType: string
  }
  spawn: EngineMissionSpawn
  status: string
  startedAt: string | null
}
export type EngineMissionQrPayload = {
  missionId: string
  payload: string
  hmac: string
  expiresAt: string
  ttlSeconds: number
}

export type EngineMissionScanResult = {
  accepted: boolean
  missionId: string
  scannedAt: string
  miniGame: {
    missionType: string
    content: Record<string, unknown>
  }
}

export type EngineInventoryItem = {
  id: string
  slug: string
  code: string
  title: string
  description: string
  symbol: string
  category: string
  rarity: string
  quantity: number
}

export type EngineBootstrap = {
  player: {
    id: string
    displayName: string
    rootBalance: number
    // Sprint 11.8 NanoROOT (этап 2C): параллельное значение в nano.
    rootBalanceNano?: number | null
  }
  wallet: {
    currency: string
    availableBalance: number
    // Sprint 11.8 NanoROOT (этап 2C): параллельные значения в nano.
    availableBalanceNano?: number | null
    lockedBalance: number
    lockedBalanceNano?: number | null
  }
  // 10.4-j-0: баланс газа — строка (дробный Numeric(18,4) с бэка).
  gasBalance: string
  missions: EngineMission[]
  inventory: EngineInventoryItem[]
}

export type MissionSubmission = {
  accepted: boolean
  alreadyCompleted: boolean
  missionId: string
  missionStatus: EngineMissionStatus
  message?: string
  awarded: {
    root: number
    items: Array<{
      id: string
      code: string
      title: string
      quantity: number
    }>
  }
  bootstrap: EngineBootstrap
}

export type TelegramAuthResult = {
  authenticated: true
  player: {
    id: string
    displayName: string | null
    telegramUsername: string | null
  }
}

export type FallbackOfferItem = {
  id: string
  slug: string
  code: string
  title: string
  symbol: string | null
  category: string
  rarity: string
}

export type FallbackOffer = {
  missionId: string
  entitlementId: string
  missionSlug: string
  missionTitle: string
  offerId: string
  priceRoot: number
  // Sprint 11.8 NanoROOT (этап 2C): параллельное значение цены в nano.
  priceRootNano?: number | null
  quotaLimit: number
  consumedCount: number
  remainingQuota: number
  status: 'available' | 'disabled' | 'exhausted'
  item: FallbackOfferItem | null
}

export type FallbackPurchaseResult = {
  purchased: boolean
  entitlementId: string
  consumedCount: number
  remainingQuota: number
  status: string
  priceRoot: number
  // Sprint 11.8 NanoROOT (этап 2C): параллельные значения в nano.
  priceRootNano?: number | null
  rootBalance: number
  rootBalanceNano?: number | null
  item: FallbackOfferItem | null
}

type SubmitPayload = {
  answer?: string
  sequence?: string[]
}

const API_BASE_URL = import.meta.env.VITE_API_BASE_URL ?? ''

// Sprint E-2: последний correlation_id из тела ошибки бэкенда. Бэкенд кладёт
// его в тело каждого ответа об ошибке (E-0.1), поэтому фронт может показать
// игроку «Код для поддержки» без чтения заголовка (CORS-expose не нужен).
let lastCorrelationId: string | null = null

export function getLastErrorCorrelationId(): string | null {
  return lastCorrelationId
}

export function clearLastErrorCorrelationId(): void {
  lastCorrelationId = null
}

async function readError(response: Response): Promise<string> {
  try {
    const body = (await response.json()) as {
      detail?: string | unknown
      correlation_id?: string | null
    }
    if (body.correlation_id) {
      lastCorrelationId = body.correlation_id
    }
    const detail = body.detail
    // detail может быть массивом/объектом (Pydantic 422) — не рендерим как есть.
    if (Array.isArray(detail) || (detail !== null && typeof detail === 'object')) {
      return `HTTP ${response.status}`
    }
    return (detail as string | undefined) ?? `HTTP ${response.status}`
  } catch {
    return `HTTP ${response.status}`
  }
}

async function apiFetch(
  path: string,
  options: RequestInit = {},
): Promise<Response> {
  return fetch(`${API_BASE_URL}${path}`, {
    ...options,
    credentials: 'same-origin',
  })
}

export async function authenticateTelegram(
  initData: string,
): Promise<TelegramAuthResult> {
  const response = await apiFetch('/api/v1/auth/telegram', {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
    },
    body: JSON.stringify({ init_data: initData }),
  })

  if (!response.ok) {
    throw new Error(await readError(response))
  }

  return response.json() as Promise<TelegramAuthResult>
}

export async function getEngineBootstrap(): Promise<EngineBootstrap> {
  // Sprint Trans-4b: язык контента (title/description/content.ui) приходит
  // с бэкенда уже переведённым (Trans-4a). i18n — модульный синглтон, поэтому
  // читаем язык напрямую (хук в обычной функции недоступен).
  const lang = (i18n.language || 'ru').split('-')[0]
  const response = await apiFetch(
    `/api/v1/engine/bootstrap?lang=${encodeURIComponent(lang)}`,
  )

  if (!response.ok) {
    throw new Error(await readError(response))
  }

  return response.json() as Promise<EngineBootstrap>
}

export async function submitEngineMission(
  missionId: string,
  payload: SubmitPayload,
): Promise<MissionSubmission> {
  const response = await apiFetch(
    `/api/v1/engine/missions/${missionId}/submit`,
    {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
      },
      body: JSON.stringify(payload),
    },
  )

  if (!response.ok) {
    throw new Error(await readError(response))
  }

  return response.json() as Promise<MissionSubmission>
}

export type AcceptMissionPayload = {
  ad_break_id?: string
  latitude: number
  longitude: number
  accuracy?: number | null
}

export async function acceptEngineMission(
  missionId: string,
  payload: AcceptMissionPayload,
): Promise<EngineAcceptMissionResponse> {
  const response = await apiFetch(
    `/api/v1/engine/missions/${missionId}/accept`,
    {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
      },
      body: JSON.stringify(payload),
    },
  )

  if (!response.ok) {
    throw new Error(await readError(response))
  }

  return response.json() as Promise<EngineAcceptMissionResponse>
}

export type EngineExpireMissionResponse = {
  expired: boolean
  // true — отказ в льготном окне: не поражение, перерыва нет.
  cancelled?: boolean
  status: string
  availableAgainAt: string | null
}

export type EngineStartAttemptResponse = {
  missionId: string
  attemptDeadlineAt: string | null
  missionStatus: EngineMissionStatus
  bootstrap: EngineBootstrap
}

// Запуск серверного таймера ТЕКУЩЕЙ попытки мини-игры. Клиент вызывает при
// входе в экран cipher/memory. Идемпотентно: повторный вход не продлевает
// уже идущий таймер. Для миссий без лимита attemptDeadlineAt = null.
export async function startEngineMissionAttempt(
  missionId: string,
): Promise<EngineStartAttemptResponse> {
  const response = await apiFetch(
    `/api/v1/engine/missions/${missionId}/start-attempt`,
    { method: 'POST' },
  )

  if (!response.ok) {
    throw new Error(await readError(response))
  }

  return response.json() as Promise<EngineStartAttemptResponse>
}

export async function expireEngineMission(
  missionId: string,
): Promise<EngineExpireMissionResponse> {
  const response = await apiFetch(
    `/api/v1/engine/missions/${missionId}/expire`,
    { method: 'POST' },
  )

  if (!response.ok) {
    throw new Error(await readError(response))
  }

  return response.json() as Promise<EngineExpireMissionResponse>
}

export async function listFallbackOffers(): Promise<FallbackOffer[]> {
  const response = await apiFetch('/api/v1/engine/fallback-offers')

  if (!response.ok) {
    throw new Error(await readError(response))
  }

  const body = (await response.json()) as { offers: FallbackOffer[] }
  return body.offers
}

export async function purchaseFallbackOffer(
  entitlementId: string,
): Promise<FallbackPurchaseResult> {
  const response = await apiFetch(
    `/api/v1/engine/fallback-offers/${encodeURIComponent(
      entitlementId,
    )}/purchases`,
    {
      method: 'POST',
    },
  )

  if (!response.ok) {
    throw new Error(await readError(response))
  }

  return response.json() as Promise<FallbackPurchaseResult>
}

export type ShopCatalogItem = {
  itemId: string
  code: string
  title: string
  symbol: string | null
  category: string
  rarity: string
  priceRoot: number
  owned: number
}

export async function listShopItems(): Promise<{ items: ShopCatalogItem[] }> {
  const response = await apiFetch('/api/v1/engine/shop/items')

  if (!response.ok) {
    throw new Error(await readError(response))
  }

  return response.json() as Promise<{ items: ShopCatalogItem[] }>
}

export type ShopPurchaseResult = {
  purchased: boolean
  itemId: string
  code: string
  title: string
  priceRoot: number
  rootBalance: number
  owned: number
}

export async function purchaseShopItem(
  itemId: string,
): Promise<ShopPurchaseResult> {
  const response = await apiFetch(
    `/api/v1/engine/shop/items/${encodeURIComponent(itemId)}/purchases`,
    {
      method: 'POST',
    },
  )

  if (!response.ok) {
    throw new Error(await readError(response))
  }

  return response.json() as Promise<ShopPurchaseResult>
}

export type MyProfile = {
  id: string
  nickname: string | null
  country: string | null
  country_source: string | null
  gender: string | null
  age: number | null
}

export type MyProfilePayload = {
  country?: string | null
  gender?: string | null
  age?: number | null
}

export async function getMyProfile(): Promise<{ player: MyProfile }> {
  const response = await apiFetch('/api/v1/engine/me/profile')

  if (!response.ok) {
    throw new Error(await readError(response))
  }

  return response.json() as Promise<{ player: MyProfile }>
}

export async function saveMyProfile(
  payload: MyProfilePayload,
): Promise<{ player: MyProfile }> {
  const response = await apiFetch('/api/v1/engine/me/profile', {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })

  if (!response.ok) {
    throw new Error(await readError(response))
  }

  return response.json() as Promise<{ player: MyProfile }>
}

// Sprint Referral R-7: карточка рефералки игрока (GET /me/referral).
// shareLink собирает бэкенд (t.me/<bot>?start=ref_<playerId>) — фронт имени
// бота не знает и не хардкодит; null — если TELEGRAM_BOT_USERNAME не задан.
export type MyReferralInfo = {
  enabled: boolean
  rewardRoot: number
  // Sprint 11.8 NanoROOT (этап 2C): параллельное значение награды в nano.
  rewardRootNano?: number | null
  shareLink: string | null
  referredBy: string | null
}

export async function getMyReferralInfo(): Promise<MyReferralInfo> {
  const response = await apiFetch('/api/v1/engine/me/referral')

  if (!response.ok) {
    throw new Error(await readError(response))
  }

  return response.json() as Promise<MyReferralInfo>
}

export type SearchPlayerHit = {
  id: string
  nickname: string | null
  country: string | null
}

export type SearchPlayersResponse = {
  players: SearchPlayerHit[]
  total: number
  limit: number
}

// 10.0.1: игровой поиск игроков по нику (для переводов 10.1+).
// q >= 3 символа (иначе 422), rate limit 10/min, кука уходит сама.
export async function searchPlayers(
  query: string,
  limit = 20,
): Promise<SearchPlayersResponse> {
  const params = new URLSearchParams()
  params.set('q', query)
  params.set('limit', String(limit))
  const response = await apiFetch(
    `/api/v1/players/search?${params.toString()}`,
  )
  if (!response.ok) throw new Error(await readError(response))
  return response.json() as Promise<SearchPlayersResponse>
}

// 10.1+: перевод ROOT. Тело — snake_case (1:1 с бэком:
// TransferPayload в main.py). Ответ — camelCase (как отдаёт
// transfer_service.py).
export type TransferPayload = {
  to_player_id: string
  // Sprint 8.x-fractional-transfer (шаг B): передаём ровно одно из двух.
  // amount — целые ROOT (старый контракт), amount_nano — наноROOT
  // (дробный ввод 0.5/10.5). При дробном вводе шлём amount_nano.
  amount?: number
  amount_nano?: number
  request_id: string
}

export type TransferResponse = {
  transferId: string
  fromPlayerId: string
  toPlayerId: string
  amount: number
  // Sprint 8.x-fractional-transfer (шаг B): точные наноROOT-значения
  // (additive; бэкенд отдаёт их с шага B, старые поля сохранены).
  amountNano?: number
  status: string
  fromBalance: number
  toBalance: number
  fromBalanceNano?: number
  toBalanceNano?: number
}

// 10.1+: перевод ROOT другому игроку. request_id — клиентский
// (uuid) для идемпотентности: повторный запрос с тем же request_id
// возвращает первый результат без второго перевода.
export async function transferRoot(
  payload: TransferPayload,
): Promise<TransferResponse> {
  const response = await apiFetch('/api/v1/players/transfer', {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
    },
    body: JSON.stringify(payload),
  })
  if (!response.ok) {
    throw new Error(await readError(response))
  }
  return response.json() as Promise<TransferResponse>
}

// 10.4-j-0/j-1: инвойс Stars на покупку газа (POST /api/v1/engine/gas/invoice).
export type GasInvoiceResponse = {
  invoiceLink: string
  referenceId: string
  gasAmount: number
  amountStars: number
}

export async function createGasInvoice(
  gasAmount: number,
): Promise<GasInvoiceResponse> {
  const response = await apiFetch('/api/v1/engine/gas/invoice', {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
    },
    body: JSON.stringify({ gas_amount: gasAmount }),
  })

  if (!response.ok) {
    throw new Error(await readError(response))
  }

  return response.json() as Promise<GasInvoiceResponse>
}

// 10.4-fix-b: инвойс Stars в чат с ботом (POST /api/v1/engine/gas/invoice/send).
// Обход бага Android (WebView openInvoice не доставляет pre_checkout_query).
export type GasInvoiceSendResponse = {
  referenceId: string
  gasAmount: number
  amountStars: number
  chatId: string
}

export async function sendGasInvoice(
  gasAmount: number,
): Promise<GasInvoiceSendResponse> {
  const response = await apiFetch('/api/v1/engine/gas/invoice/send', {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
    },
    body: JSON.stringify({ gas_amount: gasAmount }),
  })

  if (!response.ok) {
    throw new Error(await readError(response))
  }

  return response.json() as Promise<GasInvoiceSendResponse>
}

// 11.0-a/b: TON-кошелёк игрока (GET/POST/DELETE /api/v1/me/ton-wallet).
export type MyTonWallet = {
  address: string | null
  status: string | null
}

export async function getMyTonWallet(): Promise<MyTonWallet> {
  const response = await apiFetch('/api/v1/me/ton-wallet')

  if (!response.ok) {
    throw new Error(await readError(response))
  }

  return response.json() as Promise<MyTonWallet>
}

export async function saveMyTonWallet(
  address: string,
): Promise<MyTonWallet> {
  const response = await apiFetch('/api/v1/me/ton-wallet', {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
    },
    body: JSON.stringify({ address }),
  })

  if (!response.ok) {
    throw new Error(await readError(response))
  }

  return response.json() as Promise<MyTonWallet>
}

export async function deleteMyTonWallet(): Promise<{ deleted: boolean }> {
  const response = await apiFetch('/api/v1/me/ton-wallet', {
    method: 'DELETE',
  })

  if (!response.ok) {
    throw new Error(await readError(response))
  }

  return response.json() as Promise<{ deleted: boolean }>
}

// 11.7-b: вывод ROOT → TON (POST/GET /api/v1/me/withdrawals) — создание
// заявки и список своих заявок. Поля — игровые, в статусе строки из
// бэкенд-контракта (pending/approved/rejected/processing/confirmed/failed).
export type PlayerWithdrawal = {
  withdrawalId: string
  amountRoot: number
  // Sprint 11.8 NanoROOT (этап 2C): параллельное значение суммы в nano.
  amountRootNano?: number | null
  toAddress: string
  status: string
  tonTxHash: string | null
  reason: string | null
  createdAt: string | null
  updatedAt: string | null
}

export type WithdrawalsListResponse = {
  withdrawals: PlayerWithdrawal[]
  total: number
  limit: number
  offset: number
}

export type CreateWithdrawalResult = {
  withdrawalId: string
  amountRoot: number
  // Sprint 11.8 NanoROOT (этап 2C): параллельное значение суммы в nano.
  amountRootNano?: number | null
  toAddress: string
  status: string
}

export async function createWithdrawal(
  amountRoot: number,
  toAddress: string,
  requestId: string,
): Promise<CreateWithdrawalResult> {
  const response = await apiFetch('/api/v1/me/withdrawals', {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
    },
    // Контракт бэкенда (WithdrawalPayload): поля snake_case.
    // request_id — A10 idempotency key: повтор с тем же ключом не создаёт
    // вторую заявку и не списывает ROOT повторно.
    body: JSON.stringify({
      amount_root: amountRoot,
      to_address: toAddress,
      request_id: requestId,
    }),
  })

  if (!response.ok) {
    throw new Error(await readError(response))
  }

  return response.json() as Promise<CreateWithdrawalResult>
}

export async function listMyWithdrawals(
  limit = 50,
  offset = 0,
): Promise<WithdrawalsListResponse> {
  const response = await apiFetch(
    `/api/v1/me/withdrawals?limit=${limit}&offset=${offset}`,
  )

  if (!response.ok) {
    throw new Error(await readError(response))
  }

  return response.json() as Promise<WithdrawalsListResponse>
}

// ============================================================================
// Пополнение ROOT из TON (P1-4): GET /api/v1/me/deposit и /api/v1/me/deposits.
//
// depositAddress — адрес ВЛАДЕЛЬЦА сейфа: на него игрок отправляет ROOT-jetton
// из своего кошелька. Бэкенд слушает jetton-кошелёк этого владельца (туда
// приходит internal_transfer), но игроку нужен обычный адрес.
//
// status поступления: pending — перевод пришёл, но кошелёк не сопоставлен с
// игроком (разбирает админ); confirmed — зачислено; rejected — отклонено.
export type MyDeposit = {
  id: string
  amountNano: number
  amountRoot: number
  status: string
  txHash: string
  createdAt: string | null
  confirmedAt: string | null
}

export type MyDepositInfo = {
  enabled: boolean
  // null, когда пополнение выключено или адрес не задан: показывать адрес,
  // на который не зачислят, нельзя.
  address: string | null
  // Адрес минтера ROOT (user-friendly). Нужен, чтобы deeplink в Tonkeeper
  // открывал перевод с предвыбранным токеном: иначе игрок отправит обычные
  // TON, и они не будут зачислены.
  jettonMaster?: string | null
  // Код для комментария к переводу. Основной способ опознать платёж: работает
  // с любого кошелька, в отличие от привязки адреса отправителя.
  memoCode?: string | null
  minAmountRoot: number
  deposits: MyDeposit[]
}

export type DepositsListResponse = {
  deposits: MyDeposit[]
  total: number
  limit: number
  offset: number
}

export async function getMyDeposit(): Promise<MyDepositInfo> {
  const response = await apiFetch('/api/v1/me/deposit')

  if (!response.ok) {
    throw new Error(await readError(response))
  }

  return response.json() as Promise<MyDepositInfo>
}

export async function listMyDeposits(
  limit = 20,
  offset = 0,
): Promise<DepositsListResponse> {
  const response = await apiFetch(
    `/api/v1/me/deposits?limit=${limit}&offset=${offset}`,
  )

  if (!response.ok) {
    throw new Error(await readError(response))
  }

  return response.json() as Promise<DepositsListResponse>
}

// ============================================================================
// Teams (этап 6.4) и командные сессии (этап 7.1) — player-facing endpoints.
// Контракты соответствуют сериализаторам бэкенда: _serialize_team
// (teams_service.py) и _serialize_team_session (team_missions_service.py):
// поля team — camelCase, у сессии часть полей snake_case (mission_id,
// started_at) — это реальный контракт сервера.
// ============================================================================

export type EngineTeamStatus = 'active' | 'disbanded'
export type EngineTeamJoinPolicy = 'open' | 'by_request' | 'invite_only'
export type EngineTeamMemberRole = 'leader' | 'member'

export type EngineTeam = {
  id: string
  name: string
  description: string | null
  emblemUrl: string | null
  status: EngineTeamStatus
  joinPolicy: EngineTeamJoinPolicy
  maxMembers: number | null
  memberCount: number
  leader: {
    id: string
    displayName: string | null
  }
  members: Array<{
    id: string
    role: EngineTeamMemberRole
    joinedAt: string | null
  }>
}

export type EngineTeamSessionStatus =
  | 'collecting'
  | 'ready_to_start'
  | 'active'
  | 'succeeded'
  | 'failed'
  | 'expired'
  | 'cancelled_before_start'

export type EngineTeamSessionMyStatus =
  | 'joined'
  | 'ready'
  | 'left'
  | 'removed'
  | 'settled'

// Sprint 8.x-3: статус текущей cipher-волны командной мини-игры (тот же набор
// значений отдаёт бэкенд и в EngineTeamSession.waveStatus, и в
// EngineTeamWaveSubmitResult.waveStatus).
export type EngineTeamWaveStatus = 'playing' | 'passed' | 'failed'

export type EngineTeamSession = {
  id: string
  mission_id: string
  missionTitle: string | null
  status: EngineTeamSessionStatus
  started_at: string | null
  createdAt: string | null
  memberCount: number
  myStatus: EngineTeamSessionMyStatus | null
  myReadyAt: string | null
  // Sprint 8.x-3: игровое состояние волн командной мини-игры для
  // TeamSessionScreen. Бэкенд отдаёт всегда (поля с server_default в БД,
  // миграция c8a4e2b6f9d3) → поля required.
  currentWave: number
  maxWaves: number
  waveStatus: EngineTeamWaveStatus
  wavePlayedCount: number
  myWavePlayed: boolean
  // cipher-сессия текущей волны для мини-игры (барабаны + правильный код +
  // лимит времени, ключи в camelCase — стиль фронта). null после финализации.
  cipherSession: {
    correctCode: string[]
    drums: string[][]
    timeLimitSeconds: number | null
  } | null
}

export type EngineTeamAwarded = {
  root: number
  items: Array<{
    id: string
    code: string
    title: string
    quantity: number
  }>
}

// Sprint 8.x-2b: ответ POST submit-wave. Успех и провал волны (неверная
// комбинация) приходят в одной форме. message — только при accepted:false;
// missionRunId/awarded — только при accepted:true.
export type EngineTeamWaveSubmitResult = {
  sessionId: string
  waveStatus: EngineTeamWaveStatus
  currentWave: number
  maxWaves: number
  sessionStatus: EngineTeamSessionStatus
  accepted: boolean
  message?: string
  missionRunId?: string
  awarded?: EngineTeamAwarded
}

export type CreateTeamPayload = {
  name: string
  description?: string | null
  emblem_url?: string | null
  join_policy?: EngineTeamJoinPolicy
  max_members?: number | null
}

export async function createTeam(
  name: string,
  description?: string | null,
  joinPolicy?: EngineTeamJoinPolicy,
  maxMembers?: number | null,
): Promise<EngineTeam> {
  const response = await apiFetch('/api/v1/engine/teams', {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
    },
    // Контракт бэкенда (TeamCreatePayload): поля snake_case.
    body: JSON.stringify({
      name,
      description: description ?? null,
      emblem_url: null,
      join_policy: joinPolicy ?? 'by_request',
      max_members: maxMembers ?? null,
    }),
  })

  if (!response.ok) {
    throw new Error(await readError(response))
  }

  return response.json() as Promise<EngineTeam>
}

export async function getMyTeam(): Promise<EngineTeam | null> {
  const response = await apiFetch('/api/v1/engine/teams/me')

  // Бэкенд отвечает 404 «Вы не состоите в команде.» — трактуем как null,
  // чтобы вызывающий код отличал «нет команды» от настоящей ошибки.
  if (response.status === 404) {
    return null
  }

  if (!response.ok) {
    throw new Error(await readError(response))
  }

  return response.json() as Promise<EngineTeam>
}

export async function getTeam(teamId: string): Promise<EngineTeam> {
  const response = await apiFetch(`/api/v1/engine/teams/${teamId}`)

  if (!response.ok) {
    throw new Error(await readError(response))
  }

  return response.json() as Promise<EngineTeam>
}

export async function joinTeam(teamId: string): Promise<EngineTeam> {
  const response = await apiFetch(`/api/v1/engine/teams/${teamId}/join`, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
    },
  })

  if (!response.ok) {
    throw new Error(await readError(response))
  }

  return response.json() as Promise<EngineTeam>
}


export async function leaveTeam(teamId: string): Promise<void> {
  const response = await apiFetch(`/api/v1/engine/teams/${teamId}/leave`, {
    method: 'POST',
  })

  if (!response.ok) {
    throw new Error(await readError(response))
  }
}

export async function disbandTeam(teamId: string): Promise<void> {
  const response = await apiFetch(`/api/v1/engine/teams/${teamId}/disband`, {
    method: 'POST',
  })

  if (!response.ok) {
    throw new Error(await readError(response))
  }
}

export async function getTeamSessions(): Promise<{
  sessions: EngineTeamSession[]
}> {
  const response = await apiFetch(
    '/api/v1/engine/team-missions/sessions/me',
  )

  if (!response.ok) {
    throw new Error(await readError(response))
  }

  return response.json() as Promise<{ sessions: EngineTeamSession[] }>
}

// Sprint 8.x-4-join-gps: подвкладка «Активные» (чужие лобби в сборе).
// Контракт бэкенда: GET /api/v1/engine/team-missions/sessions/active
// ?latitude=..&longitude=.. → {sessions: [...]}. GPS идёт query-параметрами:
// бэкенд по нему фильтрует по стране и считает максимальное расстояние до
// участников (distanceKm); в БД координаты игрока не пишутся.
export type EngineActiveTeamSession = {
  id: string
  mission_id: string
  missionTitle: string | null
  description: string | null
  status: string
  createdAt: string | null
  memberCount: number
  maxMembers: number | null
  // Свободные места (maxMembers - memberCount); null — лимит не задан.
  freeSlots: number | null
  // Максимальное расстояние до участников лобби («до команды: X км»).
  distanceKm: number | null
}

export async function getActiveTeamSessions(
  latitude: number,
  longitude: number,
): Promise<{ sessions: EngineActiveTeamSession[] }> {
  const query = new URLSearchParams({
    latitude: String(latitude),
    longitude: String(longitude),
  })
  const response = await apiFetch(
    `/api/v1/engine/team-missions/sessions/active?${query.toString()}`,
  )

  if (!response.ok) {
    throw new Error(await readError(response))
  }

  return response.json() as Promise<{ sessions: EngineActiveTeamSession[] }>
}

// Sprint 8.x-4-final-status-2: последняя терминальная сессия игрока
// (succeeded/failed) + его награды. Контракт бэкенда:
// GET /api/v1/engine/team-missions/sessions/last → {"session": {...} | null}.
// session — EngineTeamSession + awarded (награды ИГРОКА из его
// awarded_snapshot: root/items; null, если наград не было).
// Вызывается ОДИН раз при sessionEnded (поллинг вернул []), не каждые 3 сек.
export type EngineTeamLastSessionResult = {
  session:
    | (EngineTeamSession & { awarded?: EngineTeamAwarded | null })
    | null
}

export async function getLastTeamSession(): Promise<EngineTeamLastSessionResult> {
  const response = await apiFetch(
    '/api/v1/engine/team-missions/sessions/last',
  )

  if (!response.ok) {
    throw new Error(await readError(response))
  }

  return response.json() as Promise<EngineTeamLastSessionResult>
}

export async function createTeamSession(
  missionId: string,
  latitude: number,
  longitude: number,
  accuracy: number | null = null,
): Promise<EngineTeamSession> {
  const response = await apiFetch('/api/v1/engine/team-missions/sessions', {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
    },
    // Контракт бэкенда (TeamSessionCreatePayload): mission_id/latitude/
    // longitude/accuracy (snake_case). GPS обязателен: бэкенд определяет
    // страну/город создателя и проверяет «рядом» при вступлении (409).
    body: JSON.stringify({
      mission_id: missionId,
      latitude,
      longitude,
      accuracy,
    }),
  })

  if (!response.ok) {
    throw new Error(await readError(response))
  }

  return response.json() as Promise<EngineTeamSession>
}

export async function markTeamSessionReady(
  sessionId: string,
): Promise<EngineTeamSession> {
  const response = await apiFetch(
    `/api/v1/engine/team-missions/sessions/${sessionId}/ready`,
    {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
      },
    },
  )

  if (!response.ok) {
    throw new Error(await readError(response))
  }

  return response.json() as Promise<EngineTeamSession>
}

export async function joinTeamSession(
  sessionId: string,
  latitude: number,
  longitude: number,
  accuracy: number | null = null,
): Promise<EngineTeamSession> {
  const response = await apiFetch(
    `/api/v1/engine/team-missions/sessions/${sessionId}/join`,
    {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
      },
      // Контракт бэкенда (TeamSessionJoinPayload): latitude/longitude/accuracy
      // (snake_case). GPS обязателен: до списания entry fee бэкенд проверяет
      // «одна страна» и «рядом ≤ 50 км до всех участников» (409).
      body: JSON.stringify({
        latitude,
        longitude,
        accuracy,
      }),
    },
  )

  if (!response.ok) {
    throw new Error(await readError(response))
  }

  return response.json() as Promise<EngineTeamSession>
}

export async function leaveTeamSession(
  sessionId: string,
): Promise<{ left: boolean; refunded: boolean }> {
  const response = await apiFetch(
    `/api/v1/engine/team-missions/sessions/${sessionId}/leave`,
    { method: 'POST' },
  )

  if (!response.ok) {
    throw new Error(await readError(response))
  }

  return response.json() as Promise<{ left: boolean; refunded: boolean }>
}

// Sprint 8.x-2b: ответ игрока на cipher-волну командной мини-игры. Контракт
// бэкенда: POST /api/v1/engine/team-missions/sessions/{sessionId}/submit-wave,
// body { sequence }. Вызывается только в TeamSessionScreen (шаг 8.x-4b-2).
export async function submitTeamWave(
  sessionId: string,
  sequence: string[],
): Promise<EngineTeamWaveSubmitResult> {
  const response = await apiFetch(
    `/api/v1/engine/team-missions/sessions/${sessionId}/submit-wave`,
    {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
      },
      // Контракт бэкенда (submit_wave_route): ключ "sequence" (camelCase).
      body: JSON.stringify({ sequence }),
    },
  )

  if (!response.ok) {
    throw new Error(await readError(response))
  }

  return response.json() as Promise<EngineTeamWaveSubmitResult>
}

// Sprint 8.x-4-location-ui: отметка гео-присутствия игрока в командной сессии.
// Контракт бэкенда: POST /api/v1/engine/team-missions/sessions/{sessionId}/location,
// body { latitude, longitude, accuracy_meters } — Verified LocationProof
// (свежий proof нужен для активации сессии при всех готовых участниках).
export type EngineTeamLocationSubmitResult = {
  sessionId: string
  zoneId: string
  verified: boolean
  expiresAt: string
}

export async function submitTeamLocation(
  sessionId: string,
  latitude: number,
  longitude: number,
  accuracyMeters: number,
): Promise<EngineTeamLocationSubmitResult> {
  const response = await apiFetch(
    `/api/v1/engine/team-missions/sessions/${sessionId}/location`,
    {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
      },
      body: JSON.stringify({
        latitude,
        longitude,
        accuracy_meters: accuracyMeters,
      }),
    },
  )

  if (!response.ok) {
    throw new Error(await readError(response))
  }

  return response.json() as Promise<EngineTeamLocationSubmitResult>
}

// Sprint 8.5-3: solo location-proof. Контракт бэкенда:
// POST /api/v1/engine/missions/{missionId}/location-proof,
// body { latitude, longitude, accuracy_meters } -> { missionId, zoneId,
// verified, expiresAt }. Сырые координаты на сервере не сохраняются, только
// проекция результата (LocationProof). Гейт включается CMS-ключом
// geo.solo_proof_mode=enforce; при off запрос просто пишет proof.
export type EngineSoloLocationProofResult = {
  missionId: string
  zoneId: string
  verified: boolean
  expiresAt: string
}

export async function submitSoloLocationProof(
  missionId: string,
  latitude: number,
  longitude: number,
  accuracyMeters: number,
): Promise<EngineSoloLocationProofResult> {
  const response = await apiFetch(
    `/api/v1/engine/missions/${missionId}/location-proof`,
    {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
      },
      body: JSON.stringify({
        latitude,
        longitude,
        accuracy_meters: accuracyMeters,
      }),
    },
  )

  if (!response.ok) {
    throw new Error(await readError(response))
  }

  return response.json() as Promise<EngineSoloLocationProofResult>
}

// Sprint 6.6-a/6.6-b: чат КОМАНДНОЙ СЕССИИ (только внутри TeamSession — не в
// Team). Контракт бэкенда (app/team_session_chat_service.py):
//   GET  .../sessions/{sessionId}/messages?limit=50&before=<ISO>  →
//        { messages: [{id, playerId, displayName, text, createdAt}],
//          hasMore, limit }
//   POST .../sessions/{sessionId}/messages  body { text } → сообщение
// Доступ: только участники сессии (joined/ready) и только пока сессия в
// collecting/ready_to_start/active; после финала бэкенд отвечает 409.
// Выдача — новые сверху; before — createdAt самого старого загруженного.
export type EngineTeamMessage = {
  id: string
  playerId: string
  displayName: string | null
  text: string
  createdAt: string
}

export type EngineTeamMessagesResult = {
  messages: EngineTeamMessage[]
  hasMore: boolean
  limit: number
}

export async function getTeamSessionMessages(
  sessionId: string,
  limit = 50,
  before: string | null = null,
): Promise<EngineTeamMessagesResult> {
  const params = new URLSearchParams({ limit: String(limit) })
  if (before) params.set('before', before)

  const response = await apiFetch(
    `/api/v1/engine/team-missions/sessions/${sessionId}/messages?${params.toString()}`,
  )

  if (!response.ok) {
    throw new Error(await readError(response))
  }

  return response.json() as Promise<EngineTeamMessagesResult>
}

export async function sendTeamSessionMessage(
  sessionId: string,
  text: string,
): Promise<EngineTeamMessage> {
  const response = await apiFetch(
    `/api/v1/engine/team-missions/sessions/${sessionId}/messages`,
    {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
      },
      // Контракт бэкенда (send_session_message_route): ключ "text".
      body: JSON.stringify({ text }),
    },
  )

  if (!response.ok) {
    throw new Error(await readError(response))
  }

  return response.json() as Promise<EngineTeamMessage>
}

// ---------- Раздел «Риск» (docs/risk-section-contract.md) ----------
// Только контейнер: состояние доступа и разовая оплата газом.
// Мини-игры раздела здесь не реализуются.

export type EngineRiskState = 'hidden' | 'locked' | 'unlocked'

export type EngineRiskAccess = {
  state: EngineRiskState
  unlocked: boolean
  // Газ — Numeric(18,4) на сервере, поэтому строка, а не number.
  gasCost: string
  gasBalance: string
  mode: string
}

export async function getRiskState(): Promise<EngineRiskAccess> {
  const response = await apiFetch('/api/v1/risk/state')
  if (!response.ok) {
    throw new Error(await readError(response))
  }
  return response.json() as Promise<EngineRiskAccess>
}

// Разовая оплата газом. Повторный вызов после успеха газ не двигает:
// сервер возвращает уже открытое состояние.
export async function unlockRiskSection(): Promise<EngineRiskAccess> {
  const response = await apiFetch('/api/v1/risk/unlock', {
    method: 'POST',
  })
  if (!response.ok) {
    throw new Error(await readError(response))
  }
  return response.json() as Promise<EngineRiskAccess>
}

// ============================================================================
// Ставки ROOT в разделе «Риск» — контракт: docs/risk-wager-contract.md.
//
// Здесь ТОЛЬКО транспорт. Вероятности, множители и исход раунда считает
// сервер: клиент присылает выбор (направление, цель, режим) и рисует то, что
// вернулось. Ни одна формула выплаты не дублируется во фронтенде — иначе UI и
// ledger начнут расходиться, а расхождение тут стоит настоящих ROOT.
// ============================================================================

export type RiskWagerBetInput = {
  input: Record<string, string>
  nWin: number
  nTotal: number
  // Готовый множитель с сервера ('2.080000'). null — ставка недоступна.
  ratio: string | null
  available: boolean
}

export type RiskWagerStepOutcome = {
  won?: boolean
  bust?: boolean
  card?: string
  cardIndex?: number
  bet?: string
  dice?: number[]
  sum?: number
  target?: number
  sector?: number
  multiplierMilli?: number
  slot?: number
  path?: number[]
}

export type RiskWagerStep = {
  stepIndex: number
  input: Record<string, string>
  outcome: RiskWagerStepOutcome
  multiplierBefore: string
  multiplierAfter: string
  capped: boolean
}

export type RiskWagerRound = {
  roundId: string
  gameType: string
  state: 'active' | 'settled' | 'busted'
  // НаноROOT приходят строками: 1 ROOT = 10^8.
  stakeRootNano: string
  multiplier: string
  stepCount: number
  payoutRootNano: string | null
  payoutIfCashOutNano: string | null
  gameState: Record<string, unknown>
  betInputs?: RiskWagerBetInput[]
  // Пока раунд активен, seed скрыт: есть только хэш.
  serverSeedHash?: string
  serverSeed?: string
  rootBalanceNano?: string
  maxSteps: number
  multiplierCapMilli: number
  expiresAt: string
  step?: RiskWagerStep
  steps?: RiskWagerStep[]
}

export type RiskWagerConfig = {
  enabled: boolean
  games: string[]
  minStakeRoot: number
  maxStakeRoot: number
  houseEdgeBps: number
  multiplierCapMilli: number
  maxSteps: number
  roundTtlSeconds: number
  diceTargets: number[]
  diceMinMultiplier: string
  wheelLayout: number[]
  plinkoRows: number
  plinkoPaytables: Record<string, number[]>
  rootBalanceNano: string
}

export async function getRiskWagerConfig(): Promise<RiskWagerConfig> {
  const response = await apiFetch('/api/v1/risk/wager/config')
  if (!response.ok) {
    throw new Error(await readError(response))
  }
  return response.json() as Promise<RiskWagerConfig>
}

// Активный раунд или null. Ставка активного раунда уже списана, поэтому
// после перезапуска Mini App его надо восстановить, а не начинать заново.
export async function getActiveRiskWagerRound(): Promise<RiskWagerRound | null> {
  const response = await apiFetch('/api/v1/risk/wager/rounds/active')
  if (!response.ok) {
    throw new Error(await readError(response))
  }
  const body = (await response.json()) as RiskWagerRound | null
  return body ?? null
}

export async function startRiskWagerRound(payload: {
  gameType: string
  stakeRoot: number
  requestId: string
  params?: Record<string, unknown>
}): Promise<RiskWagerRound> {
  const response = await apiFetch('/api/v1/risk/wager/rounds', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      game_type: payload.gameType,
      stake_root: payload.stakeRoot,
      request_id: payload.requestId,
      params: payload.params ?? null,
    }),
  })
  if (!response.ok) {
    throw new Error(await readError(response))
  }
  return response.json() as Promise<RiskWagerRound>
}

// Один шаг. stepIndex — ключ идемпотентности: повтор с тем же индексом вернёт
// сохранённый исход и НЕ сделает новый бросок.
export async function stepRiskWagerRound(
  roundId: string,
  stepIndex: number,
  input: Record<string, string>,
): Promise<RiskWagerRound> {
  const response = await apiFetch(
    `/api/v1/risk/wager/rounds/${encodeURIComponent(roundId)}/steps`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ step_index: stepIndex, input }),
    },
  )
  if (!response.ok) {
    throw new Error(await readError(response))
  }
  return response.json() as Promise<RiskWagerRound>
}

export async function cashOutRiskWagerRound(
  roundId: string,
): Promise<RiskWagerRound> {
  const response = await apiFetch(
    `/api/v1/risk/wager/rounds/${encodeURIComponent(roundId)}/cashout`,
    { method: 'POST' },
  )
  if (!response.ok) {
    throw new Error(await readError(response))
  }
  return response.json() as Promise<RiskWagerRound>
}

// --- Форматирование сумм ---------------------------------------------------

const RISK_NANO_PER_ROOT = 100_000_000

// НаноROOT (строка) -> ROOT без хвостовых нулей. Суммы в ROOT точны до 0.01,
// поэтому больше двух знаков не показываем; ровные значения — без дробной
// части, как в превью («ЗАБРАТЬ (11.52 ROOT)», «Ставка 10»).
export function formatRootFromNano(nano: string | null | undefined): string {
  if (!nano) return '0'
  const value = Number(nano) / RISK_NANO_PER_ROOT
  if (!Number.isFinite(value)) return '0'
  const rounded = Math.round(value * 100) / 100
  return Number.isInteger(rounded) ? String(rounded) : rounded.toFixed(2)
}

// Множитель с сервера ('2.080000') -> '×2.08'.
export function formatRiskMultiplier(
  ratio: string | null | undefined,
): string {
  if (!ratio) return '—'
  const value = Number(ratio)
  if (!Number.isFinite(value)) return '—'
  return `×${value.toFixed(2)}`
}

// Вероятность по числам исходов: 6 из 13 -> 46%. Клиент не считает выплату,
// но показать долю выигрышных исходов — это деление, а не экономика.
export function formatChance(nWin: number, nTotal: number): string {
  if (!nTotal) return '—'
  return `${Math.round((nWin / nTotal) * 100)}%`
}
