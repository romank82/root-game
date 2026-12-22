import { createRoot } from 'react-dom/client'
import { AdsSection } from '../../src/components/admin/AdsSection'
import '../../src/AdminApp.css'

const advertiser = { id: 'fixture-advertiser', name: 'Тестовый рекламодатель', contact_name: null, telegram_contact: null }
const campaign = {
  id: 'fixture-campaign', advertiser_id: advertiser.id, name: 'Тестовая кампания',
  starts_at: '2026-12-01T00:00:00Z', ends_at: '2027-12-01T00:00:00Z', updated_at: '2026-12-01T00:00:00Z',
  placements: ['earn_root'], language: 'ru', countries: null, required: false, media_type: 'image',
  media_url: 'https://example.invalid/image.png', click_url: null, completion_mode: 'view', view_seconds: 5,
  reward_nano: '0', price_nano: '0', payment_received: false, cooldown_seconds: 0, player_limit: 1,
  status: 'draft', display_status: 'draft', budget_nano: '0', spent_nano: '0', reserved_nano: '0', available_nano: '0',
}
window.fetch = async (input, init) => {
  const url = new URL(String(input), window.location.origin)
  if (url.origin !== window.location.origin || (init?.method && init.method !== 'GET')) throw new Error('Writes and external requests are disabled')
  const routes: Record<string, unknown> = {
    '/access': { read: true, manage: true, reports: true, budget: true },
    '/advertisers': [advertiser], '/campaigns': [campaign],
    '/campaigns/fixture-campaign/stats': { impressions: 0, unique_viewers: 0, completed: 0, clicks: 0 },
    '/campaigns/fixture-campaign/budget-history': [],
  }
  const prefix = '/api/v1/admin/ads'
  const data = url.pathname.startsWith(prefix) ? routes[url.pathname.slice(prefix.length)] : undefined
  return data === undefined ? new Response(null, { status: 404 }) : Response.json(data)
}

createRoot(document.getElementById('root')!).render(<div className="admin-shell"><AdsSection /></div>)

async function verify() {
  const until = performance.now() + 5000
  while (!document.querySelector('.ads-nav') && performance.now() < until) await new Promise(resolve => setTimeout(resolve, 25))
  const visible = (selector: string) => Boolean(document.querySelector<HTMLElement>(selector)?.getClientRects().length)
  const require = (value: unknown, message: string) => { if (!value) throw new Error(message) }
  const choose = async (label: string) => {
    const tab = [...document.querySelectorAll<HTMLButtonElement>('.ads-nav button')].find(button => button.textContent === label)
    require(tab, `Missing tab ${label}`)
    tab!.click()
    await new Promise(resolve => setTimeout(resolve, 30))
    require(tab!.getAttribute('aria-pressed') === 'true', `Inactive tab ${label}`)
  }
  await choose('Кампании')
  require(visible('[name=starts_at]') && !visible('[name=contact_name]'), 'Campaign layout mixes advertiser fields')
  const draft = document.querySelector<HTMLInputElement>('.ads-admin input[name=name]:not([value])')
  const campaignName = document.querySelector<HTMLInputElement>('.ads-admin form input[name=starts_at]')?.closest('form')?.querySelector<HTMLInputElement>('input[name=name]') ?? draft
  require(campaignName, 'Missing campaign name field')
  campaignName!.value = 'Несохранённый черновик'
  await choose('Рекламодатели')
  require(visible('[name=contact_name]') && !visible('[name=starts_at]'), 'Advertiser fields should be isolated')
  await choose('Кампании')
  require(campaignName!.value === 'Несохранённый черновик', 'Tab switching lost draft input')
  const picker = document.querySelector<HTMLSelectElement>('.ads-admin select:not([name]) option[value=fixture-campaign]')?.parentElement as HTMLSelectElement | null
  require(picker, 'Missing campaign picker')
  picker!.value = 'fixture-campaign'
  picker!.dispatchEvent(new Event('change', { bubbles: true }))
  await choose('Отчёты')
  require(visible('[name=recipient_id]') && !visible('[name=starts_at]'), 'Report view mixes campaign fields')
  document.documentElement.dataset.adminSmoke = 'passed'
}
void verify().catch(error => { document.documentElement.dataset.adminSmoke = String(error) })
