/**
 * API торговли ROOT: продавец выставляет заявку, покупатель платит в TON.
 *
 * Отдельный файл, а не дополнение к engineApi: у торговли свои типы и свои
 * ошибки, а engineApi уже большой. Запросы идут теми же путями, что у сайта
 * (/api/v1/trade/...), и с той же cookie — поэтому страница /trade/<код> и
 * игра видят один и тот же аккаунт.
 */

const API_BASE = ''

export type TradeOfferStatus =
  | 'open'
  | 'reserved'
  | 'completed'
  | 'cancelled'
  | 'expired'

export type TradeSellerStats = {
  soldCount: number
  boughtCount: number
  cancelledCount: number
  disputeCount: number
}

export type TradeOffer = {
  code: string
  link: string
  amountNano: number
  amountRoot: number
  priceNano: number
  priceTon: number
  payoutAddress: string
  status: TradeOfferStatus
  expiresAt: string | null
  reservedUntil: string | null
  createdAt: string | null
  seller?: TradeSellerStats
  sellerName?: string
  /** Покупатель держит резерв: показываем экран оплаты, а не «занято». */
  reservedByYou?: boolean
  /** Процент газа за продажу на момент создания (из настроек). */
  gasFeePercent?: number
  /** Сколько газа списано за заявку, строкой (дробный газ). */
  gasFee?: string
  comment?: string
  payload?: string
}

export type TradeConfig = {
  enabled: boolean
  botUsername: string | null
  /** Процент газа, который спишется с продавца за заявку. */
  gasFeePercent?: number
}

/** Условия оплаты, которые отдаёт резерв. */
export type TradeReservation = {
  dealId: string
  code: string
  amountNano: number
  priceNano: number
  payoutAddress: string
  comment: string
  /** Готовое тело сообщения для TON Connect (BOC, base64). */
  payload: string
  reservedUntil: string
  expiresAt: string | null
}

export type TradePaymentResult = {
  status: 'completed' | 'pending' | 'rejected'
  reason: string | null
  txHash?: string
}

async function request(
  path: string,
  options: RequestInit = {},
): Promise<Response> {
  return fetch(`${API_BASE}${path}`, {
    ...options,
    credentials: 'same-origin',
  })
}

async function readError(response: Response): Promise<string> {
  try {
    const body = (await response.json()) as { detail?: unknown }
    const detail = body?.detail
    if (typeof detail === 'string') return detail
    // Pydantic 422 отдаёт массив — не рендерим его как есть.
    if (detail !== null && typeof detail === 'object') {
      return `HTTP ${response.status}`
    }
  } catch {
    /* тело не JSON */
  }
  return `HTTP ${response.status}`
}

export async function getTradeConfig(): Promise<TradeConfig> {
  const response = await request('/api/v1/trade/config')
  if (!response.ok) throw new Error(await readError(response))
  return response.json() as Promise<TradeConfig>
}

/** Свои заявки: все статусы, свежие сверху. */
export async function listMyOffers(): Promise<TradeOffer[]> {
  const response = await request('/api/v1/trade/offers/mine')
  if (!response.ok) throw new Error(await readError(response))
  const data = (await response.json()) as { offers: TradeOffer[] }
  return data.offers ?? []
}

/**
 * Выставить ROOT на продажу. ROOT уходит в эскроу сразу — поэтому сумма
 * списывается с доступного баланса, и вызывающий обязан обновить bootstrap.
 */
export async function createOffer(
  amountNano: number,
  priceNano: number,
): Promise<TradeOffer> {
  const response = await request('/api/v1/trade/offers', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ amountNano, priceNano }),
  })
  if (!response.ok) throw new Error(await readError(response))
  return response.json() as Promise<TradeOffer>
}

export async function cancelOffer(code: string): Promise<TradeOffer> {
  const response = await request(
    `/api/v1/trade/offer/${encodeURIComponent(code)}/cancel`,
    { method: 'POST' },
  )
  if (!response.ok) throw new Error(await readError(response))
  return response.json() as Promise<TradeOffer>
}

export async function getOffer(code: string): Promise<TradeOffer> {
  const response = await request(
    `/api/v1/trade/offer/${encodeURIComponent(code)}`,
  )
  if (!response.ok) throw new Error(await readError(response))
  return response.json() as Promise<TradeOffer>
}

export async function reserveOffer(code: string): Promise<TradeReservation> {
  const response = await request(
    `/api/v1/trade/offer/${encodeURIComponent(code)}/reserve`,
    { method: 'POST' },
  )
  if (!response.ok) throw new Error(await readError(response))
  return response.json() as Promise<TradeReservation>
}

export async function submitPayment(
  code: string,
  txHash: string | null,
): Promise<TradePaymentResult> {
  const response = await request(
    `/api/v1/trade/offer/${encodeURIComponent(code)}/pay`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ txHash }),
    },
  )
  if (!response.ok) throw new Error(await readError(response))
  return response.json() as Promise<TradePaymentResult>
}

/** Публичная ссылка на заявку — её продавец отправляет покупателю. */
export function offerLink(code: string): string {
  return `https://himeraprotocol.pro/trade/${code}`
}
