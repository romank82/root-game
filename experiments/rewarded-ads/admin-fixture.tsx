import { createRoot } from 'react-dom/client'
import { AdsSection } from '../../src/components/admin/AdsSection'
import '../../src/AdminApp.css'

const advertiser = { id: 'fixture-advertiser', name: 'Тестовый рекламодатель', contact_name: null, telegram_contact: null }
const campaign = {
  id: 'fixture-campaign', advertiser_id: advertiser.id, advertiser_name: advertiser.name,
  advertiser_telegram_contact: advertiser.telegram_contact, name: 'Тестовая кампания',
  starts_at: '2026-12-01T00:00:00Z', ends_at: '2027-12-01T00:00:00Z', updated_at: '2026-12-01T00:00:00Z',
  placements: ['earn_root'], language: 'ru', countries: null, required: false, media_type: 'image',
  media_url: 'https://example.invalid/image.png', click_url: null, completion_mode: 'view', view_seconds: 5,
  reward_nano: '0', price_nano: '0', payment_received: false, cooldown_seconds: 0, player_limit: 1,
  status: 'draft', display_status: 'draft', budget_nano: '0', spent_nano: '0', reserved_nano: '0', available_nano: '0',
}
const campaignOption = {
  id: campaign.id, name: campaign.name, advertiser_id: campaign.advertiser_id,
  advertiser_name: campaign.advertiser_name, advertiser_telegram_contact: campaign.advertiser_telegram_contact,
  status: campaign.status, display_status: campaign.display_status,
  starts_at: campaign.starts_at, ends_at: campaign.ends_at, language: campaign.language,
}
const page = (items: unknown[]) => ({ items, total: items.length, limit: 25, offset: 0 })
const archivedCampaign = {
  ...campaign, id: 'fixture-archived-campaign', name: 'Архивная кампания',
  starts_at: '2026-11-01T00:00:00Z', ends_at: '2026-12-20T00:00:00Z',
  status: 'archived', display_status: 'archived',
}
let archivedState = { ...archivedCampaign }
window.fetch = async (input, init) => {
  const url = new URL(String(input), window.location.origin)
  const method = (init?.method ?? 'GET').toUpperCase()
  if (url.origin !== window.location.origin) throw new Error('External requests are disabled')
  const prefix = '/api/v1/admin/ads'
  const path = url.pathname.slice(prefix.length)
  if (method !== 'GET') {
    const target = '/campaigns/fixture-archived-campaign'
    if (path === target && method === 'PUT') {
      const body = JSON.parse(String(init?.body))
      archivedState = { ...archivedState, ...body, updated_at: new Date().toISOString() }
      document.documentElement.dataset.fixtureArchivedSaved = `${archivedState.starts_at}|${archivedState.ends_at}`
      return Response.json(archivedState)
    }
    if (path === target + '/status' && method === 'POST') {
      const action = JSON.parse(String(init?.body)).action
      if (action === 'restore' && archivedState.status === 'archived') {
        archivedState = { ...archivedState, status: 'draft', display_status: 'draft' }
      } else if (action === 'publish' && archivedState.status === 'draft' && new Date(archivedState.ends_at) > new Date()) {
        archivedState = { ...archivedState, status: 'scheduled', display_status: 'scheduled' }
      } else {
        return Response.json({ detail: 'Переход статуса недоступен' }, { status: 409 })
      }
      return Response.json(archivedState)
    }
    throw new Error('Writes and external requests are disabled')
  }
  if (path === '/campaigns') {
    const archived = url.searchParams.get('archived') === 'true'
    const q = (url.searchParams.get('q') ?? '').trim().toLowerCase()
    const rows = (archived ? (archivedState.status === 'archived' ? [archivedState] : []) : [campaign]).filter(row => !q
      || row.name.toLowerCase().includes(q) || row.advertiser_name.toLowerCase().includes(q) || row.id.toLowerCase().includes(q))
    return Response.json(page(rows))
  }
  const routes: Record<string, unknown> = {
    '/access': { read: true, manage: true, reports: true, budget: true, report_delivery: true },
    '/countries': { items: ['RU', 'US'] },
    '/placements': { earn_root: true, entry: true, mission: true },
    '/advertisers': page([advertiser]),
    '/campaigns/options': page([campaignOption]),
    '/campaigns/fixture-campaign': campaign,
    '/campaigns/fixture-campaign/stats': { impressions: 0, unique_viewers: 0, completed: 0, clicks: 0 },
    '/campaigns/fixture-campaign/budget-history': [],
    '/campaigns/fixture-archived-campaign': archivedState,
    '/campaigns/fixture-archived-campaign/stats': { impressions: 0, unique_viewers: 0, completed: 0, clicks: 0 },
    '/campaigns/fixture-archived-campaign/budget-history': [],
    '/reports/advertisers/fixture-advertiser/recipients': [],
    '/reports/fixture-campaign/deliveries': [], '/reports/fixture-campaign/subscriptions': [],
  }
  const data = url.pathname.startsWith(prefix) ? routes[path] : undefined
  return data === undefined ? new Response(null, { status: 404 }) : Response.json(data)
}

createRoot(document.getElementById('root')!).render(<div className="admin-shell"><AdsSection /></div>)

async function verify() {
  window.confirm = () => true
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
  // EasyList really contains ##.ads-list and ##.ads-row. Simulate an enabled
  // blocker so regressions to those class names fail this smoke immediately.
  const blocker = document.createElement('style')
  blocker.textContent = '.ads-list,.ads-row,.ads-card,.ads-item{display:none!important}'
  document.head.append(blocker)
  require(![...document.querySelectorAll<HTMLButtonElement>('.ads-nav button')].some(button => button.textContent === 'Пул наград'), 'Removed pool tab is still present')
  await choose('Кампании')
  const campaignRow = [...document.querySelectorAll<HTMLElement>('.admin-record')].find(row =>
    row.getClientRects().length > 0 && row.textContent?.includes('Тестовая кампания'))
  require(campaignRow, 'Campaign row is missing or hidden')
  require(visible('[name=starts_at]') && !visible('[name=contact_name]'), 'Campaign layout mixes advertiser fields')
  const search = [...document.querySelectorAll<HTMLInputElement>('.ads-admin input[placeholder="Название, рекламодатель или ID"]')]
    .find(input => input.getClientRects().length > 0)
  require(search, 'Missing campaign search input')
  const setInput = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!
  setInput.call(search, 'тест')
  search.dispatchEvent(new Event('input', { bubbles: true }))
  await new Promise(resolve => setTimeout(resolve, 500))
  const result = [...document.querySelectorAll<HTMLButtonElement>('.ads-admin .admin-record h4 button')]
    .find(button => button.getClientRects().length > 0 && button.textContent?.includes('Тестовая кампания'))
  require(result, 'Campaign search result is not shown')
  result!.click()
  await new Promise(resolve => setTimeout(resolve, 80))
  const openedName = [...document.querySelectorAll<HTMLInputElement>('.ads-admin input[name=name]')].find(input => input.getClientRects().length > 0)
  require(openedName?.value === 'Тестовая кампания', 'Search result did not open the campaign')
  const placementLabels = [...document.querySelectorAll<HTMLElement>('.ads-checklist label')].filter(label => label.getClientRects().length > 0)
  require(placementLabels.length === 3, 'Campaign card must expose all three placements')
  require(['Заработать ROOT', 'Вход', 'До миссии'].every(title => placementLabels.some(label => label.textContent?.includes(title))), 'Campaign card is missing a placement checkbox')
  for (const title of ['Вход', 'До миссии']) {
    const checkbox = placementLabels.find(label => label.textContent?.includes(title))?.querySelector<HTMLInputElement>('input[type=checkbox]')
    require(checkbox, `Missing placement toggle ${title}`)
    checkbox!.click()
    await new Promise(resolve => setTimeout(resolve, 20))
    require(checkbox!.checked, `Placement toggle ${title} did not respond`)
  }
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
  const reportSelect = [...document.querySelectorAll<HTMLSelectElement>('.ads-admin select:not([name])')]
    .find(select => select.getClientRects().length > 0)
  require(reportSelect, 'Missing report campaign picker')
  reportSelect.value = 'fixture-campaign'
  reportSelect.dispatchEvent(new Event('change', { bubbles: true }))
  await new Promise(resolve => setTimeout(resolve, 60))
  require(visible('[name=recipient_id]') && !visible('[name=starts_at]'), 'Report view mixes campaign fields')
  await choose('Кампании')
  const archiveSearch = [...document.querySelectorAll<HTMLInputElement>('.ads-admin input[placeholder="Название, рекламодатель или ID"]')]
    .find(input => input.getClientRects().length > 0)
  require(archiveSearch, 'Missing campaign search input for archive jump')
  setInput.call(archiveSearch, 'Архивная')
  archiveSearch.dispatchEvent(new Event('input', { bubbles: true }))
  await new Promise(resolve => setTimeout(resolve, 500))
  const archiveJump = [...document.querySelectorAll<HTMLButtonElement>('.ads-admin button')]
    .find(button => button.getClientRects().length > 0 && button.textContent === 'Искать в архиве')
  require(archiveJump, 'Archive jump button is missing')
  archiveJump!.click()
  await new Promise(resolve => setTimeout(resolve, 500))
  const archiveTab = [...document.querySelectorAll<HTMLButtonElement>('.ads-nav button')].find(button => button.textContent === 'Архив')
  require(archiveTab?.getAttribute('aria-pressed') === 'true', 'Archive tab did not open')
  const archivedRow = [...document.querySelectorAll<HTMLElement>('.admin-record')].find(row => row.getClientRects().length > 0 && row.textContent?.includes('Архивная кампания'))
  require(archivedRow, 'Archived campaign is missing from archive search')
  const openArchived = [...archivedRow!.querySelectorAll<HTMLButtonElement>('button')].find(button => button.textContent === 'Открыть')
  require(openArchived, 'Archived search result has no open action')
  openArchived!.click()
  await new Promise(resolve => setTimeout(resolve, 60))
  const campaignsTab = [...document.querySelectorAll<HTMLButtonElement>('.ads-nav button')].find(button => button.textContent === 'Кампании')
  require(campaignsTab?.getAttribute('aria-pressed') === 'true', 'Open from archive did not switch to campaigns')
  const openedArchiveName = [...document.querySelectorAll<HTMLInputElement>('.ads-admin input[name=name]')].find(input => input.getClientRects().length > 0)
  require(openedArchiveName?.value === 'Архивная кампания', 'Archived campaign was not opened in the campaign editor')
  require([...document.querySelectorAll<HTMLButtonElement>('.ads-admin button')].some(button => button.getClientRects().length > 0 && button.textContent === 'Восстановить из архива'), 'Open archived campaign has no restore action')
  const restore = [...document.querySelectorAll<HTMLButtonElement>('.ads-admin button')].find(button => button.getClientRects().length > 0 && button.textContent === 'Восстановить из архива')
  restore!.click()
  await new Promise(resolve => setTimeout(resolve, 80))
  const setDate = (name: string, value: string) => {
    const input = [...document.querySelectorAll<HTMLInputElement>(`.ads-admin input[name=${name}]`)].find(item => item.getClientRects().length > 0)
    require(input, `Missing date field ${name}`)
    setInput.call(input, value)
    input!.dispatchEvent(new Event('input', { bubbles: true }))
  }
  // Restored campaign still has the old expired ending. Edit only the form,
  // then publish directly: the click must persist the new dates first.
  setDate('starts_at', '2027-01-01T12:00')
  setDate('ends_at', '2027-01-02T12:00')
  const publish = [...document.querySelectorAll<HTMLButtonElement>('.ads-admin button')].find(button => button.getClientRects().length > 0 && button.textContent === 'Опубликовать / возобновить')
  require(publish, 'Restored draft has no publish action')
  require(!publish!.disabled, 'Publish is disabled for a future-dated restored campaign')
  publish!.click()
  await new Promise(resolve => setTimeout(resolve, 120))
  require([...document.querySelectorAll<HTMLButtonElement>('.ads-admin button')].some(button => button.getClientRects().length > 0 && button.textContent === 'Приостановить'), 'Publish without a separate Save did not schedule the restored campaign')
  require(document.documentElement.dataset.fixtureArchivedSaved?.includes('2027-01-01') && document.documentElement.dataset.fixtureArchivedSaved?.includes('2027-01-02'), 'Publish did not persist the edited dates before changing status')
  document.documentElement.dataset.adminSmoke = 'passed'
}
void verify().catch(error => { document.documentElement.dataset.adminSmoke = String(error) })
