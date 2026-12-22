export type AdPlacement = 'earn_root' | 'entry' | 'mission'
export type AdContext = { placement: AdPlacement; event_id: string; language: string }
export type AdOffer = {
  campaign_id: string; name: string; required: boolean; media_type: 'image' | 'video'; media_url: string
  click_required: boolean; view_required: boolean; view_seconds: number; reward_nano: string
}
export type AdSession = { session_id: string; status: string; remaining_seconds: number; reward_nano: string; click_recorded?: boolean }

export class AdRequestError extends Error {
  readonly status: number

  constructor(status: number) {
    super(`Ads HTTP ${status}`)
    this.name = 'AdRequestError'
    this.status = status
  }
}

export async function adsRequest<T>(path: string, body?: object, keepalive = false): Promise<T> {
  // Older Telegram WebViews may expose AbortController but not AbortSignal.timeout.
  const controller = new AbortController()
  const timer = setTimeout(() => controller.abort(), 8_000)
  try {
    const response = await fetch(`/api/v1/ads/${path}`, {
      credentials: 'same-origin', signal: controller.signal,
      ...(body && { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body), keepalive }),
    })
    if (!response.ok) throw new AdRequestError(response.status)
    return await response.json() as T
  } finally {
    clearTimeout(timer)
  }
}

export function externalAdUrl(raw: string): string | null {
  try {
    const url = new URL(raw)
    return url.protocol === 'https:' && !url.username && !url.password ? url.href : null
  } catch { return null }
}

export function formatAdRoot(nano: string): string {
  const digits = nano.padStart(9, '0')
  const fraction = digits.slice(-8).replace(/0+$/, '')
  return `${digits.slice(0, -8)}${fraction ? `.${fraction}` : ''} ROOT`
}
