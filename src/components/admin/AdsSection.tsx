import { useEffect, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import './AdsSection.css'

const root = (import.meta.env.VITE_API_BASE_URL ?? '') + '/api/v1/admin/ads'
const formats = ['xlsx', 'pdf'] as const
const PAGE_LIMIT = 25
const ADVERTISER_PICKER_LIMIT = 50

type Access = { read: boolean; manage: boolean; budget: boolean; reports: boolean; report_delivery: boolean }
type Advertiser = {
  id: string; name: string; contact_name: string | null; telegram_contact: string | null
  created_at?: string; updated_at?: string
}
type AdvertiserOption = Pick<Advertiser, 'id' | 'name'>
type AdvertiserList = { items: Advertiser[]; total: number; limit: number; offset: number }
type Campaign = {
  id: string; advertiser_id: string; advertiser_name: string; advertiser_telegram_contact: string | null
  name: string; starts_at: string; ends_at: string; updated_at: string
  language: string; placements: string[]; countries: string[] | null; required: boolean
  media_type: 'image' | 'video'; media_url: string; click_url: string | null
  completion_mode: string; view_seconds: number; reward_nano: string; price_nano: string
  payment_received: boolean; player_limit: number | null; period_limit: number | null
  period_seconds: number | null; campaign_limit: number | null; cooldown_seconds: number
  status: string; display_status: string; budget_nano: string; spent_nano: string; reserved_nano: string; available_nano: string
}
type CampaignList = { items: Campaign[]; total: number; limit: number; offset: number }
type CampaignOption = {
  id: string; name: string; advertiser_id: string; advertiser_name: string
  advertiser_telegram_contact: string | null; status: string; display_status: string
  starts_at: string; ends_at: string; language: string
}
type ReportCampaign = Pick<CampaignOption, 'id' | 'advertiser_id' | 'advertiser_telegram_contact' | 'starts_at' | 'name'>
type RewardPool = { budget_nano: string; spent_nano: string; reserved_nano: string; available_nano: string; earn_enabled: boolean; credits_enabled: boolean; entry_enabled: boolean; mission_enabled: boolean }
type Stats = { impressions: number; unique_viewers: number; completed: number; clicks: number }
type History = { id: string; actor_id: string; old_budget_nano: string; new_budget_nano: string; created_at: string }
type Recipient = { id: string; chat_id: number; confirmed_at: string }
type Delivery = { id: string; status: string; format: string; period_start: string; period_end: string; error_code: string | null }
type Subscription = { id: string; recipient_id: string; frequency: string; format: string; enabled: boolean }
const stages: Record<string, string> = { draft: 'Черновик', active: 'Активна', paused: 'Приостановлена', scheduled: 'Запланирована', completed: 'Завершена', archived: 'Архив', budget_exhausted: 'Бюджет исчерпан', budget_reserved: 'Остаток зарезервирован' }
const placementsList = [['earn_root', 'Заработать ROOT'], ['entry', 'Вход'], ['mission', 'До миссии']] as const
type PlacementKey = typeof placementsList[number][0]
type PlacementAvailability = Record<PlacementKey, boolean>

function pad2(value: number) { return String(value).padStart(2, '0') }
function utcOffsetLabel() {
  const offset = -new Date().getTimezoneOffset()
  const sign = offset >= 0 ? '+' : '-'
  const minutes = Math.abs(offset)
  return `UTC${sign}${pad2(Math.floor(minutes / 60))}:${pad2(minutes % 60)}`
}
const timeZoneName = Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC'
const timeZoneLabel = `${timeZoneName} (${utcOffsetLabel()})`
const regionNames = (() => {
  try { return new Intl.DisplayNames(['ru'], { type: 'region' }) } catch { return null }
})()
function countryName(code: string) {
  try {
    const name = regionNames?.of(code)
    return name && name !== code ? name : code
  } catch {
    return code
  }
}
function utcToLocalInput(value: string) {
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return ''
  return `${date.getFullYear()}-${pad2(date.getMonth() + 1)}-${pad2(date.getDate())}T${pad2(date.getHours())}:${pad2(date.getMinutes())}`
}
function localInputToUtc(value: string) {
  if (!value) throw new Error('Введите дату и время')
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) throw new Error('Некорректная дата и время')
  return date.toISOString()
}
function utcPreview(value: string) {
  try { return `${localInputToUtc(value).slice(0, 16).replace('T', ' ')} UTC` } catch { return '—' }
}
function localDateString(date: Date) { return `${date.getFullYear()}-${pad2(date.getMonth() + 1)}-${pad2(date.getDate())}` }
function utcToLocalDate(value: string) {
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return ''
  return localDateString(date)
}
function localDateToUtcIso(value: string) {
  if (!value) throw new Error('Укажите дату')
  const date = new Date(`${value}T00:00:00`)
  if (Number.isNaN(date.getTime())) throw new Error('Некорректная дата')
  return date.toISOString()
}
function localDateUtcPreview(value: string) {
  try { return `${localDateToUtcIso(value).slice(0, 16).replace('T', ' ')} UTC` } catch { return '—' }
}
function formatLocal(value: string) {
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  return date.toLocaleString('ru-RU', { day: '2-digit', month: '2-digit', year: 'numeric', hour: '2-digit', minute: '2-digit' })
}
function useDebounced(value: string, delay = 300) {
  const [debounced, setDebounced] = useState(value)
  useEffect(() => {
    const timer = window.setTimeout(() => setDebounced(value), delay)
    return () => window.clearTimeout(timer)
  }, [value, delay])
  return debounced
}
function listQuery(params: Record<string, string | number | undefined>) {
  const search = new URLSearchParams()
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== '') search.set(key, String(value))
  }
  const result = search.toString()
  return result ? `?${result}` : ''
}

async function request(path: string, options?: RequestInit) {
  const response = await fetch(root + path, { credentials: 'same-origin', ...options })
  if (!response.ok) {
    if (path === '/media' && response.status === 413) throw new Error('Сервер отклонил размер файла (HTTP 413). Лимиты: 5 МиБ для изображения, 20 МиБ для MP4. Если файл меньше, проверьте настройки прокси.')
    const error = await response.json().catch(() => null)
    throw new Error(typeof error?.detail === 'string' ? error.detail : `Ошибка HTTP ${response.status}: проверьте данные и права`)
  }
  return response
}
async function load<T>(path: string): Promise<T> { return (await request(path)).json() }
async function send(path: string, method: string, body: unknown) {
  return (await request(path, { method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })).json()
}
function asNano(value: string) {
  const input = value.trim().replace(',', '.')
  if (!/^\d{1,12}(\.\d{1,8})?$/.test(input)) throw new Error('Введите сумму ROOT, не более 8 знаков после точки')
  const [whole, fraction = ''] = input.split('.')
  return (BigInt(whole) * 100000000n + BigInt(fraction.padEnd(8, '0'))).toString()
}
function rootAmount(nano = '0') {
  const raw = BigInt(nano)
  const value = raw < 0n ? -raw : raw
  const decimals = (value % 100000000n).toString().padStart(8, '0').replace(/0+$/, '')
  return `${raw < 0n ? '-' : ''}${value / 100000000n}${decimals ? '.' + decimals : ''}`
}

function Pagination({ offset, limit, total, busy, onChange }: {
  offset: number; limit: number; total: number; busy: boolean; onChange: (offset: number) => void
}) {
  const from = total ? Math.min(offset + 1, total) : 0
  const to = Math.min(offset + limit, total)
  return <div className="ads-pagination">
    <p>Показано {from}–{to} из {total}</p>
    <button type="button" disabled={busy || offset <= 0} onClick={() => onChange(Math.max(0, offset - limit))}>Назад</button>
    <button type="button" disabled={busy || offset + limit >= total} onClick={() => onChange(offset + limit)}>Вперёд</button>
  </div>
}

export function AdsSection() {
  const [tab, setTab] = useState<'campaigns' | 'advertisers' | 'pool' | 'archive' | 'reports'>('campaigns')
  const [access, setAccess] = useState<Access | null>(null)

  const [advertisers, setAdvertisers] = useState<Advertiser[]>([])
  const [advertisersTotal, setAdvertisersTotal] = useState(0)
  const [advertiserQuery, setAdvertiserQuery] = useState('')
  const [advertiserOffset, setAdvertiserOffset] = useState(0)
  const [advertisersVersion, setAdvertisersVersion] = useState(0)
  const [advertisersLoading, setAdvertisersLoading] = useState(false)
  const [selectedAdvertiser, setSelectedAdvertiser] = useState<Advertiser | null>(null)

  const [campaigns, setCampaigns] = useState<Campaign[]>([])
  const [campaignsTotal, setCampaignsTotal] = useState(0)
  const [campaignQuery, setCampaignQuery] = useState('')
  const [campaignStatus, setCampaignStatus] = useState('')
  const [campaignOffset, setCampaignOffset] = useState(0)
  const [campaignsVersion, setCampaignsVersion] = useState(0)
  const [campaignsLoading, setCampaignsLoading] = useState(false)
  const [selectedCampaign, setSelectedCampaign] = useState<Campaign | null>(null)

  const [archiveCampaigns, setArchiveCampaigns] = useState<Campaign[]>([])
  const [archiveTotal, setArchiveTotal] = useState(0)
  const [archiveQuery, setArchiveQuery] = useState('')
  const [archiveOffset, setArchiveOffset] = useState(0)
  const [archiveVersion, setArchiveVersion] = useState(0)
  const [archiveLoading, setArchiveLoading] = useState(false)

  const [formAdvertiserQuery, setFormAdvertiserQuery] = useState('')
  const [formAdvertiserOptions, setFormAdvertiserOptions] = useState<AdvertiserOption[]>([])
  const [advertiserOptionsVersion, setAdvertiserOptionsVersion] = useState(0)

  const [reportQuery, setReportQuery] = useState('')
  const [reportOptions, setReportOptions] = useState<CampaignOption[]>([])
  const [reportCampaign, setReportCampaign] = useState<CampaignOption | null>(null)
  const [reportOptionsVersion, setReportOptionsVersion] = useState(0)
  const [campaignOptions, setCampaignOptions] = useState<CampaignOption[]>([])

  const [countryCodes, setCountryCodes] = useState<string[]>([])
  const [selectedCountries, setSelectedCountries] = useState<string[]>([])
  const [countrySearch, setCountrySearch] = useState('')

  const [mediaType, setMediaType] = useState<Campaign['media_type']>('image')
  const [mediaUrl, setMediaUrl] = useState('')
  const [uploadMessage, setUploadMessage] = useState<{ text: string; error: boolean } | null>(null)
  const [startsLocal, setStartsLocal] = useState('')
  const [endsLocal, setEndsLocal] = useState('')
  const [placementAvailability, setPlacementAvailability] = useState<PlacementAvailability>({ earn_root: true, entry: false, mission: false })
  const [placementVersion, setPlacementVersion] = useState(0)
  const [selectedPlacements, setSelectedPlacements] = useState<PlacementKey[]>(['earn_root'])
  const [requiredPlacement, setRequiredPlacement] = useState(false)
  const [stats, setStats] = useState<Stats | null>(null)
  const [history, setHistory] = useState<History[]>([])
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const campaignFormRef = useRef<HTMLFormElement>(null)

  const debouncedAdvertiserQuery = useDebounced(advertiserQuery)
  const debouncedCampaignQuery = useDebounced(campaignQuery)
  const debouncedArchiveQuery = useDebounced(archiveQuery)
  const debouncedFormAdvertiserQuery = useDebounced(formAdvertiserQuery)
  const debouncedReportQuery = useDebounced(reportQuery)

  const selected = selectedCampaign
  const advertiser = selectedAdvertiser
  const canEdit = Boolean(access?.manage && (!selected || ['draft', 'paused'].includes(selected.status)))
  const ended = selected ? new Date(selected.ends_at).getTime() <= Date.now() : false
  const hasReserved = selected ? BigInt(selected.reserved_nano) > 0n : false
  const publishCandidate = Boolean(selected && ['draft', 'paused'].includes(selected.status))
  const publishShortfall = publishCandidate && selected ? BigInt(selected.reward_nano) - BigInt(selected.available_nano) : 0n
  const publishBlocked = publishCandidate && publishShortfall > 0n
  const canArchiveSelected = Boolean(selected && !hasReserved && (
    ['draft', 'completed'].includes(selected.status)
    || (ended && ['active', 'scheduled', 'paused'].includes(selected.status))
  ))
  const selectedAdvertiserForForm: AdvertiserOption | null = selected
    ? { id: selected.advertiser_id, name: selected.advertiser_name }
    : advertiser ? { id: advertiser.id, name: advertiser.name } : null
  const advertiserOptions = selectedAdvertiserForForm && !formAdvertiserOptions.some(option => option.id === selectedAdvertiserForForm.id)
    ? [selectedAdvertiserForForm, ...formAdvertiserOptions]
    : formAdvertiserOptions
  const reportOptionsWithSelected = reportCampaign && !reportOptions.some(option => option.id === reportCampaign.id)
    ? [reportCampaign, ...reportOptions]
    : reportOptions
  const currentCampaignOptions: CampaignOption[] = campaigns.map(row => ({
    id: row.id, name: row.name, advertiser_id: row.advertiser_id,
    advertiser_name: row.advertiser_name, advertiser_telegram_contact: row.advertiser_telegram_contact,
    status: row.status, display_status: row.display_status,
    starts_at: row.starts_at, ends_at: row.ends_at, language: row.language,
  }))
  const campaignOptionMap = new Map<string, CampaignOption>()
  for (const option of [
    ...(selected ? [{
      id: selected.id, name: selected.name, advertiser_id: selected.advertiser_id,
      advertiser_name: selected.advertiser_name, advertiser_telegram_contact: selected.advertiser_telegram_contact,
      status: selected.status, display_status: selected.display_status,
      starts_at: selected.starts_at, ends_at: selected.ends_at, language: selected.language,
    }] : []),
    ...campaignOptions,
    ...currentCampaignOptions,
  ]) campaignOptionMap.set(option.id, option)
  const campaignOptionsWithSelected = Array.from(campaignOptionMap.values())
  const availableCountries = Array.from(new Set([...countryCodes, ...selectedCountries]))
  const countryFilter = countrySearch.trim().toLowerCase()
  const filteredCountries = availableCountries.filter(code => !countryFilter
    || code.toLowerCase().includes(countryFilter)
    || countryName(code).toLowerCase().includes(countryFilter))

  useEffect(() => {
    void load<Access>('/access').then(value => { setAccess(value) }).catch(err => setError(err.message))
  }, [])

  useEffect(() => {
    if (!access?.read) return
    let active = true
    load<{ items: string[] }>('/countries')
      .then(result => { if (active) setCountryCodes(result.items) })
      .catch(err => { if (active) setError(err.message) })
    return () => { active = false }
  }, [access?.read])

  useEffect(() => {
    if (!access?.read) return
    let active = true
    setAdvertisersLoading(true)
    load<AdvertiserList>(`/advertisers${listQuery({ q: debouncedAdvertiserQuery, limit: PAGE_LIMIT, offset: advertiserOffset })}`)
      .then(result => {
        if (!active) return
        setAdvertisers(result.items)
        setAdvertisersTotal(result.total)
        if (advertiserOffset >= result.total && advertiserOffset > 0) {
          setAdvertiserOffset(Math.max(0, Math.floor((Math.max(result.total, 1) - 1) / PAGE_LIMIT) * PAGE_LIMIT))
        }
      })
      .catch(err => { if (active) setError(err.message) })
      .finally(() => { if (active) setAdvertisersLoading(false) })
    return () => { active = false }
  }, [access?.read, debouncedAdvertiserQuery, advertiserOffset, advertisersVersion])

  useEffect(() => {
    if (!access?.read) return
    let active = true
    setCampaignsLoading(true)
    load<CampaignList>(`/campaigns${listQuery({ q: debouncedCampaignQuery, status: campaignStatus, archived: 'false', limit: PAGE_LIMIT, offset: campaignOffset })}`)
      .then(result => {
        if (!active) return
        setCampaigns(result.items)
        setCampaignsTotal(result.total)
        if (campaignOffset >= result.total && campaignOffset > 0) {
          setCampaignOffset(Math.max(0, Math.floor((Math.max(result.total, 1) - 1) / PAGE_LIMIT) * PAGE_LIMIT))
        }
      })
      .catch(err => { if (active) setError(err.message) })
      .finally(() => { if (active) setCampaignsLoading(false) })
    return () => { active = false }
  }, [access?.read, debouncedCampaignQuery, campaignStatus, campaignOffset, campaignsVersion])

  useEffect(() => {
    if (!access?.read) return
    let active = true
    setArchiveLoading(true)
    load<CampaignList>(`/campaigns${listQuery({ q: debouncedArchiveQuery, archived: 'true', limit: PAGE_LIMIT, offset: archiveOffset })}`)
      .then(result => {
        if (!active) return
        setArchiveCampaigns(result.items)
        setArchiveTotal(result.total)
        if (archiveOffset >= result.total && archiveOffset > 0) {
          setArchiveOffset(Math.max(0, Math.floor((Math.max(result.total, 1) - 1) / PAGE_LIMIT) * PAGE_LIMIT))
        }
      })
      .catch(err => { if (active) setError(err.message) })
      .finally(() => { if (active) setArchiveLoading(false) })
    return () => { active = false }
  }, [access?.read, debouncedArchiveQuery, archiveOffset, archiveVersion])

  useEffect(() => {
    if (!access?.read) return
    let active = true
    load<AdvertiserList>(`/advertisers${listQuery({ q: debouncedFormAdvertiserQuery, limit: ADVERTISER_PICKER_LIMIT, offset: 0 })}`)
      .then(result => { if (active) setFormAdvertiserOptions(result.items.map(item => ({ id: item.id, name: item.name }))) })
      .catch(err => { if (active) setError(err.message) })
    return () => { active = false }
  }, [access?.read, debouncedFormAdvertiserQuery, advertiserOptionsVersion])

  useEffect(() => {
    if (!access?.reports) return
    let active = true
    load<{ items: CampaignOption[] }>(`/campaigns/options${listQuery({ q: debouncedReportQuery })}`)
      .then(result => {
        if (!active) return
        setReportOptions(result.items)
        setReportCampaign(current => {
          if (!current) return null
          const found = result.items.find(item => item.id === current.id)
          if (found) return found
          // A non-empty search may merely hide the selected campaign. An
          // unfiltered response that lacks it means it is archived/deleted.
          return debouncedReportQuery ? current : null
        })
      })
      .catch(err => { if (active) setError(err.message) })
    return () => { active = false }
  }, [access?.reports, debouncedReportQuery, reportOptionsVersion])

  useEffect(() => {
    if (!access?.read) return
    let active = true
    load<{ items: CampaignOption[] }>('/campaigns/options')
      .then(result => { if (active) setCampaignOptions(result.items) })
      .catch(err => { if (active) setError(err.message) })
    return () => { active = false }
  }, [access?.read, campaignsVersion])

  useEffect(() => {
    if (!access?.read) return
    let active = true
    load<PlacementAvailability>('/placements')
      .then(result => { if (active) setPlacementAvailability(result) })
      .catch(err => { if (active) setError(err.message) })
    return () => { active = false }
  }, [access?.read, placementVersion])

  useEffect(() => {
    setStartsLocal(selected ? utcToLocalInput(selected.starts_at) : '')
    setEndsLocal(selected ? utcToLocalInput(selected.ends_at) : '')
    setSelectedCountries(selected?.countries ?? [])
    setMediaType(selected?.media_type ?? 'image')
    setMediaUrl(selected?.media_url ?? '')
    setUploadMessage(null)
    setCountrySearch('')
  }, [selected])

  useEffect(() => {
    const saved = (selected?.placements ?? ['earn_root']).filter((placement): placement is PlacementKey =>
      placement in placementAvailability && placementAvailability[placement as PlacementKey])
    setSelectedPlacements(saved.length > 0 ? saved : ['earn_root'])
    setRequiredPlacement(Boolean(selected?.required && saved.some(placement => placement !== 'earn_root')))
  }, [selected, placementAvailability])

  useEffect(() => {
    setStats(null)
    setHistory([])
    if (!selected) return
    let active = true
    void Promise.all([
      load<Stats>(`/campaigns/${selected.id}/stats`),
      load<History[]>(`/campaigns/${selected.id}/budget-history`),
    ]).then(([summary, changes]) => {
      if (active) { setStats(summary); setHistory(changes) }
    }).catch(err => { if (active) setError(err.message) })
    return () => { active = false }
  }, [selected])

  async function perform(action: () => Promise<void>) {
    setBusy(true); setError(''); setNotice('')
    try { await action() } catch (err) { setError(err instanceof Error ? err.message : 'Неизвестная ошибка') }
    finally { setBusy(false) }
  }

  function chooseCampaign(row: Campaign) {
    setUploadMessage(null)
    setCountrySearch('')
    setFormAdvertiserQuery('')
    setSelectedCampaign(row)
  }
  function openArchivedCampaign(row: Campaign) {
    chooseCampaign(row)
    setTab('campaigns')
    window.requestAnimationFrame(() => window.requestAnimationFrame(() => {
      document.querySelector<HTMLElement>('.ads-admin form.admin-form')?.scrollIntoView({ block: 'start' })
    }))
  }
  function selectCampaignFromList(id: string) {
    if (!id) {
      openNewCampaign()
      return
    }
    if (selected?.id === id) return
    void perform(async () => {
      const row = await load<Campaign>(`/campaigns/${id}`)
      chooseCampaign(row)
    })
  }
  function openNewCampaign() {
    setSelectedCampaign(null)
    setStartsLocal(''); setEndsLocal(''); setSelectedCountries([]); setCountrySearch('')
    setMediaType('image'); setMediaUrl(''); setUploadMessage(null)
    setFormAdvertiserQuery('')
    setStats(null); setHistory([])
  }
  function toggleCountry(code: string) {
    const normalized = code.toUpperCase()
    setSelectedCountries(current => current.some(value => value.toUpperCase() === normalized)
      ? current.filter(value => value.toUpperCase() !== normalized)
      : [...current, normalized].sort())
  }
  function togglePlacement(placement: PlacementKey) {
    setSelectedPlacements(current => {
      if (current.includes(placement)) return current.length > 1 ? current.filter(value => value !== placement) : current
      return [...current, placement]
    })
  }
  function selectReportCampaign(id: string) {
    if (!id) { setReportCampaign(null); return }
    setReportCampaign(reportOptionsWithSelected.find(option => option.id === id) ?? null)
  }

  function saveAdvertiser(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); const form = new FormData(event.currentTarget)
    const editing = advertiser
    void perform(async () => {
      const result: Advertiser = await send('/advertisers' + (editing ? `/${editing.id}` : ''), editing ? 'PUT' : 'POST', {
        name: form.get('name'), contact_name: form.get('contact_name') || null, telegram_contact: form.get('telegram_contact') || null,
      })
      setSelectedAdvertiser(result)
      setSelectedCampaign(current => current && current.advertiser_id === result.id
        ? { ...current, advertiser_name: result.name, advertiser_telegram_contact: result.telegram_contact }
        : current)
      setReportCampaign(current => current && current.advertiser_id === result.id
        ? { ...current, advertiser_name: result.name, advertiser_telegram_contact: result.telegram_contact }
        : current)
      setAdvertisersVersion(value => value + 1)
      setAdvertiserOptionsVersion(value => value + 1)
      setCampaignsVersion(value => value + 1)
      setReportOptionsVersion(value => value + 1)
      setNotice('Рекламодатель сохранён')
    })
  }

  function campaignPayload(form: FormData, editing: Campaign | null) {
    const text = (key: string) => String(form.get(key) ?? '').trim()
    const opt = (key: string) => text(key) ? Number(text(key)) : null
    const startsAt = localInputToUtc(text('starts_at'))
    const endsAt = localInputToUtc(text('ends_at'))
    if (new Date(startsAt) >= new Date(endsAt)) throw new Error('Окончание должно быть позже начала')
    return {
      name: text('name'), advertiser_id: text('advertiser_id'), starts_at: startsAt, ends_at: endsAt,
      language: text('language'), placements: selectedPlacements, countries: selectedCountries.length ? selectedCountries.map(code => code.toUpperCase()) : null,
      media_type: mediaType, media_url: mediaUrl, click_url: text('click_url') || null, completion_mode: text('completion_mode'),
      required: requiredPlacement && selectedPlacements.some(placement => placement !== 'earn_root'), view_seconds: text('completion_mode') === 'click' ? 0 : Number(text('view_seconds')),
      reward_nano: access?.budget ? asNano(text('reward')) : editing?.reward_nano ?? '0',
      price_nano: access?.budget ? asNano(text('price')) : editing?.price_nano ?? '0',
      payment_received: access?.budget ? form.has('payment_received') : editing?.payment_received ?? false,
      player_limit: opt('player_limit'), period_limit: opt('period_limit'), period_seconds: opt('period_seconds'), campaign_limit: opt('campaign_limit'), cooldown_seconds: Number(text('cooldown_seconds')),
    }
  }

  function saveCampaign(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); const form = new FormData(event.currentTarget)
    const editing = selected
    void perform(async () => {
      const result: Campaign = await send('/campaigns' + (editing ? `/${editing.id}` : ''), editing ? 'PUT' : 'POST', campaignPayload(form, editing))
      setSelectedCampaign(result)
      setCampaignsVersion(value => value + 1)
      setReportOptionsVersion(value => value + 1)
      setNotice('Кампания сохранена')
    })
  }

  function publishCampaign() {
    const editing = selected
    if (!editing || !['draft', 'paused'].includes(editing.status)) return
    if (!window.confirm(`Опубликовать / возобновить: «${editing.name}»?`)) return
    const form = campaignFormRef.current ? new FormData(campaignFormRef.current) : null
    void perform(async () => {
      if (form) {
        // Publish works with persisted dates and limits. Save the form first so
        // a freshly edited schedule is not ignored by the status endpoint.
        const saved: Campaign = await send(`/campaigns/${editing.id}`, 'PUT', campaignPayload(form, editing))
        setSelectedCampaign(saved)
        setCampaignsVersion(value => value + 1)
        setReportOptionsVersion(value => value + 1)
      }
      const result: Campaign = await send(`/campaigns/${editing.id}/status`, 'POST', { action: 'publish' })
      setCampaignsVersion(value => value + 1)
      setReportOptionsVersion(value => value + 1)
      setSelectedCampaign(result)
      setNotice('Статус кампании обновлён.')
    })
  }

  function saveBudget(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); const form = new FormData(event.currentTarget)
    const editing = selected
    if (!editing) return
    void perform(async () => {
      const result: Campaign = await send(`/campaigns/${editing.id}/budget`, 'PATCH', { budget_nano: asNano(String(form.get('budget'))) })
      setSelectedCampaign(result)
      setCampaignsVersion(value => value + 1)
      setNotice('Бюджет обновлён')
    })
  }

  function changeCampaignStatus(action: 'publish' | 'pause' | 'complete' | 'archive') {
    const editing = selected
    if (!editing) return
    const titles: Record<typeof action, string> = { publish: 'Опубликовать / возобновить', pause: 'Приостановить', complete: 'Завершить', archive: 'Отправить в архив' }
    if (!window.confirm(`${titles[action]}: «${editing.name}»?`)) return
    void perform(async () => {
      const result: Campaign = await send(`/campaigns/${editing.id}/status`, 'POST', { action })
      setCampaignsVersion(value => value + 1)
      setReportOptionsVersion(value => value + 1)
      if (action === 'archive') {
        setSelectedCampaign(null)
        setArchiveVersion(value => value + 1)
        setAdvertisersVersion(value => value + 1)
        setReportCampaign(current => current?.id === result.id ? null : current)
        setNotice('Кампания отправлена в архив.')
      } else {
        setSelectedCampaign(result)
        setNotice('Статус кампании обновлён.')
      }
    })
  }

  function restoreCampaign(row: Campaign) {
    if (!window.confirm(`Восстановить кампанию «${row.name}» в черновик?`)) return
    void perform(async () => {
      const result: Campaign = await send(`/campaigns/${row.id}/status`, 'POST', { action: 'restore' })
      setSelectedCampaign(current => current?.id === row.id ? result : current)
      setArchiveVersion(value => value + 1)
      setCampaignsVersion(value => value + 1)
      setAdvertisersVersion(value => value + 1)
      setReportOptionsVersion(value => value + 1)
      setNotice('Кампания восстановлена в черновик.')
    })
  }

  return <section className="admin-panel ads-admin" aria-label="Реклама">
    <h2>Реклама</h2>
    <p>Создавайте кампании, управляйте бюджетами и смотрите отчёты. Сохранение черновика не запускает показы.</p>
    {error && <p role="alert">{error}</p>}{notice && <p role="status">{notice}</p>}
    {!access && !error && <p>Загрузка…</p>}
    {access && !access.read && <p>Для просмотра рекламного раздела требуется право ads.read.</p>}
    {access?.read && <>
      <nav className="ads-nav" aria-label="Разделы рекламы">
        {([['campaigns', 'Кампании'], ['advertisers', 'Рекламодатели'], ['pool', 'Пул наград'], ['archive', 'Архив'], ['reports', 'Отчёты']] as const)
          .filter(([id]) => id !== 'reports' || access.reports)
          .map(([id, label]) => <button key={id} type="button" aria-pressed={tab === id} onClick={() => setTab(id)}>{label}</button>)}
      </nav>

      {tab === 'pool' && <RewardPoolSection canEdit={access.budget} onAvailabilityChanged={() => setPlacementVersion(value => value + 1)} />}

      <div hidden={tab !== 'advertisers'}>
        <h3>Рекламодатели</h3>
        <div className="ads-filters">
          <label>Поиск рекламодателя <input value={advertiserQuery} onChange={event => { setAdvertiserQuery(event.target.value); setAdvertiserOffset(0) }} placeholder="Название" /></label>
          <button type="button" disabled={busy} onClick={() => setSelectedAdvertiser(null)}>Новый рекламодатель</button>
        </div>
        <div className="admin-records">
          {advertisers.map(row => <article key={row.id} className={`admin-record${advertiser?.id === row.id ? ' is-selected' : ''}`}>
            <div>
              <h4>{row.name}</h4>
              <p>{row.contact_name || 'Контактное лицо не указано'} · {row.telegram_contact || 'Telegram не указан'}</p>
            </div>
            <button type="button" disabled={busy} onClick={() => setSelectedAdvertiser(row)}>Открыть</button>
          </article>)}
        </div>
        {advertisersLoading && <p className="ads-hint">Загрузка…</p>}
        {!advertisersLoading && advertisers.length === 0 && <p className="ads-hint">Рекламодатели не найдены.</p>}
        <Pagination offset={advertiserOffset} limit={PAGE_LIMIT} total={advertisersTotal} busy={busy || advertisersLoading} onChange={setAdvertiserOffset} />
        <form className="admin-form" key={`${advertiser?.id ?? 'new'}:${advertiser?.updated_at ?? ''}`} onSubmit={saveAdvertiser}>
          <fieldset className="ads-group" disabled={!access.manage || busy}><legend>{advertiser ? 'Контактные данные' : 'Новый рекламодатель'}</legend>
            <label>Название <input name="name" defaultValue={advertiser?.name} required maxLength={200} /></label>
            <label>Контактное лицо <input name="contact_name" defaultValue={advertiser?.contact_name ?? ''} maxLength={200} /></label>
            <label>Контакт в Telegram (справочно) <input name="telegram_contact" defaultValue={advertiser?.telegram_contact ?? ''} maxLength={200} /></label>
            <button type="submit">Сохранить рекламодателя</button>
          </fieldset>
        </form>
      </div>

      <div hidden={tab !== 'campaigns'}>
        <h3>Кампании</h3>
        <p className="ads-hint">Расписание показано в вашем местном времени: {timeZoneLabel}.</p>
        <p className="ads-hint">Архивные кампании не входят в этот список и в его поиск — они находятся во вкладке «Архив».</p>
        <div className="ads-filters">
          <label>Кампания (все неархивные)
            <select value={selected?.id ?? ''} disabled={busy} onChange={event => selectCampaignFromList(event.target.value)}>
              <option value="">Выберите кампанию из списка…</option>
              {campaignOptionsWithSelected.map(option => <option key={option.id} value={option.id}>{option.name} · {stages[option.display_status] ?? option.display_status} — {option.advertiser_name}</option>)}
            </select>
          </label>
          <label>Поиск кампании <input value={campaignQuery} onChange={event => { setCampaignQuery(event.target.value); setCampaignOffset(0) }} placeholder="Название, рекламодатель или ID" /></label>
          <label>Статус <select value={campaignStatus} onChange={event => { setCampaignStatus(event.target.value); setCampaignOffset(0) }}>
            <option value="">Все</option>
            <option value="draft">Черновики</option>
            <option value="scheduled">Запланированы</option>
            <option value="active">Активны</option>
            <option value="paused">Приостановлены</option>
            <option value="completed">Завершены</option>
          </select></label>
          <button type="button" disabled={busy} onClick={openNewCampaign}>Новая кампания</button>
        </div>
        <div className="admin-records">
          {campaigns.map(row => <article key={row.id} className={`admin-record${selected?.id === row.id ? ' is-selected' : ''}`}>
            <div>
              <h4><button type="button" className="admin-record-name" disabled={busy} onClick={() => chooseCampaign(row)}>{row.name}</button></h4>
              <p>{row.advertiser_name} · {stages[row.display_status] ?? row.display_status}</p>
              <p>{formatLocal(row.starts_at)} — {formatLocal(row.ends_at)}</p>
            </div>
            <button type="button" disabled={busy} onClick={() => chooseCampaign(row)}>Открыть</button>
          </article>)}
        </div>
        {campaignsLoading && <p className="ads-hint">Загрузка…</p>}
        {!campaignsLoading && campaigns.length === 0 && <div className="ads-archive-hint">
          <span>Кампании не найдены.</span>
          {campaignQuery.trim() && <button type="button" onClick={() => { setArchiveQuery(campaignQuery); setArchiveOffset(0); setTab('archive') }}>Искать в архиве</button>}
        </div>}

        <Pagination offset={campaignOffset} limit={PAGE_LIMIT} total={campaignsTotal} busy={busy || campaignsLoading} onChange={setCampaignOffset} />

        <form ref={campaignFormRef} className="admin-form" key={`${selected?.id ?? 'new'}:${selected?.updated_at ?? ''}:${selected ? '' : advertiser?.id ?? ''}`} onSubmit={saveCampaign}>
          <fieldset className="ads-group" disabled={busy || !canEdit}><legend>Кампания и расписание</legend>
            <p className="ads-hint ads-span">Часовой пояс: {timeZoneLabel}. Время в полях — местное; сервер хранит его в UTC.</p>
            <label>Название <input name="name" defaultValue={selected?.name} required maxLength={200} /></label>
            <label>Поиск рекламодателя <input value={formAdvertiserQuery} onChange={event => setFormAdvertiserQuery(event.target.value)} placeholder="Название" /></label>
            <label>Рекламодатель <select name="advertiser_id" defaultValue={selected?.advertiser_id ?? advertiser?.id ?? ''} required>
              <option value="">Выберите</option>
              {advertiserOptions.map(option => <option key={option.id} value={option.id}>{option.name}</option>)}
            </select></label>
            <label>Начало (ваше местное время)
              <input name="starts_at" type="datetime-local" value={startsLocal} onChange={event => setStartsLocal(event.target.value)} required />
              <small className="ads-hint">В UTC: {utcPreview(startsLocal)}</small>
            </label>
            <label>Окончание (ваше местное время)
              <input name="ends_at" type="datetime-local" value={endsLocal} onChange={event => setEndsLocal(event.target.value)} required />
              <small className="ads-hint">В UTC: {utcPreview(endsLocal)}</small>
            </label>
          </fieldset>
          <fieldset className="ads-group" disabled={busy || !canEdit}><legend>Аудитория и площадки</legend>
            <label>Язык <select name="language" defaultValue={selected?.language ?? 'ru'}><option value="ru">Русский</option><option value="en">Английский</option><option value="zh">Китайский</option></select></label>
            <div className="ads-span ads-country-picker">
              <p><strong>Страны показа</strong></p>
              <p className="ads-hint">{selectedCountries.length === 0 ? 'Весь мир (страны не выбраны)' : `Выбрано стран: ${selectedCountries.length}`}</p>
              {selectedCountries.length > 0 && <div className="ads-chips">
                {selectedCountries.map(code => <span className="ads-chip" key={code}>
                  {countryName(code)} ({code})
                  <button type="button" aria-label={`Убрать ${code}`} onClick={() => toggleCountry(code)}>×</button>
                </span>)}
              </div>}
              <label>Поиск страны <input value={countrySearch} onChange={event => setCountrySearch(event.target.value)} placeholder="Название или ISO-код" /></label>
              <div className="ads-country-list">
                {filteredCountries.map(code => <button key={code} type="button" aria-pressed={selectedCountries.includes(code)} onClick={() => toggleCountry(code)}>
                  {countryName(code)} ({code})
                </button>)}
              </div>
              {filteredCountries.length === 0 && <p className="ads-hint">Страна не найдена. Проверьте название или ISO-код.</p>}
            </div>
            <div className="ads-checklist ads-span"><p>Площадки показа</p>
              {placementsList.filter(([placement]) => placementAvailability[placement]).map(([placement, title]) => <label key={placement}>
                <input type="checkbox" checked={selectedPlacements.includes(placement)} onChange={() => togglePlacement(placement)} />{title}
              </label>)}
              {(!placementAvailability.entry || !placementAvailability.mission) && <p className="ads-hint ads-span">Показы при входе и перед миссией доступны только в тестовом окружении и при включённом флаге площадки.</p>}
            </div>
            {selectedPlacements.some(placement => placement !== 'earn_root') && <label><input type="checkbox" checked={requiredPlacement} onChange={event => setRequiredPlacement(event.target.checked)} />Обязательная при входе/до миссии</label>}
          </fieldset>
          <fieldset className="ads-group" disabled={busy || !canEdit}><legend>Материал и условия просмотра</legend>
            <label>Материал <select value={mediaType} onChange={e => { setMediaType(e.target.value as Campaign['media_type']); setMediaUrl(''); setUploadMessage(null) }}><option value="image">Изображение</option><option value="video">Видео MP4</option></select></label>
            <label>Файл или разрешённый HTTPS-адрес <input value={mediaUrl} onChange={e => setMediaUrl(e.target.value)} required maxLength={2048} /></label>
            <label>Загрузить медиа <input type="file" accept={mediaType === 'image' ? 'image/png,image/jpeg' : 'video/mp4'} onChange={event => {
              const file = event.currentTarget.files?.[0]
              event.currentTarget.value = ''
              if (!file) return
              const limit = mediaType === 'image' ? 5 : 20
              if (file.size > limit * 1024 ** 2) {
                setUploadMessage({ text: `Файл превышает лимит ${limit} МиБ. Выберите файл меньшего размера.`, error: true })
                return
              }
              setUploadMessage({ text: 'Загрузка файла…', error: false })
              void perform(async () => {
                try {
                  const result: { url: string; media_type: Campaign['media_type'] } = await (await request('/media', { method: 'POST', headers: { 'Content-Type': file.type }, body: file })).json()
                  setMediaType(result.media_type); setMediaUrl(result.url)
                  setUploadMessage({ text: 'Файл загружен, адрес материала заполнен.', error: false })
                } catch (error) {
                  setUploadMessage({ text: error instanceof Error ? error.message : 'Не удалось загрузить файл.', error: true })
                }
              })
            }} /></label>
            {uploadMessage && <p role={uploadMessage.error ? 'alert' : 'status'}>{uploadMessage.text}</p>}
            <label>Действие <select name="completion_mode" defaultValue={selected?.completion_mode ?? 'view'}><option value="view">Только просмотр</option><option value="click">Только переход</option><option value="view_and_click">Просмотр и переход</option></select></label>
            <label>Секунды просмотра (для видео — полная длительность, с округлением вверх) <input name="view_seconds" type="number" min={0} max={600} defaultValue={selected?.view_seconds ?? 10} required /></label>
            <label>Ссылка рекламодателя (HTTPS) <input name="click_url" type="url" defaultValue={selected?.click_url ?? ''} /></label>
          </fieldset>
          <fieldset className="ads-group" disabled={busy || !canEdit}><legend>Вознаграждение и стоимость</legend>
            <label>Награда ROOT <input name="reward" inputMode="decimal" disabled={!access.budget} defaultValue={rootAmount(selected?.reward_nano)} required /></label>
            <label>Стоимость для заказчика (ROOT, учёт) <input name="price" inputMode="decimal" disabled={!access.budget} defaultValue={rootAmount(selected?.price_nano)} required /></label>
            <label><input type="checkbox" name="payment_received" disabled={!access.budget} defaultChecked={selected?.payment_received} />Оплата отмечена вручную</label>
          </fieldset>
          <fieldset className="ads-group" disabled={busy || !canEdit}><legend>Лимиты и повторы</legend>
            <label>Лимит игрока <input name="player_limit" type="number" min={1} defaultValue={selected ? selected.player_limit ?? '' : 1} /></label>
            <label>Лимит игрока за период <input name="period_limit" type="number" min={1} defaultValue={selected?.period_limit ?? ''} /></label>
            <label>Размер периода, секунд <input name="period_seconds" type="number" min={1} defaultValue={selected?.period_seconds ?? ''} /></label>
            <label>Общая квота кампании <input name="campaign_limit" type="number" min={1} defaultValue={selected?.campaign_limit ?? ''} /></label>
            <label>Интервал между просмотрами, секунд <input name="cooldown_seconds" type="number" min={0} defaultValue={selected?.cooldown_seconds ?? 0} required /></label>
            <button type="submit">Сохранить условия</button>
          </fieldset>
        </form>

        {selected && <div className="ads-overview">
          <h3>Бюджет и состояние кампании</h3>
          <p>«Активна» означает, что кампания опубликована и действует по расписанию. Показы в игре также зависят от переключателей в «Пуле наград», языка, страны и лимитов просмотра. Показы при входе и перед миссией пока доступны только в тестовом окружении.</p>
          <p>Бюджет кампании — её собственный лимит внутри общего пула наград.</p>
          <dl className="ads-metrics">
            {([['Бюджет', selected.budget_nano], ['Начислено', selected.spent_nano], ['В резерве', selected.reserved_nano], ['Доступно', selected.available_nano]] as const)
              .map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{rootAmount(value)} ROOT</dd></div>)}
          </dl>
          {access.budget && !ended && !['completed', 'archived'].includes(selected.status) && <form key={`${selected.id}:${selected.budget_nano}`} onSubmit={saveBudget}><label>Новый бюджет ROOT <input name="budget" inputMode="decimal" defaultValue={rootAmount(selected.budget_nano)} required /></label><button disabled={busy}>Обновить бюджет</button></form>}
          {access.manage && <>
            {error && <p role="alert" className="ads-hint ads-span">{error}</p>}
            {publishCandidate && ended && <p className="ads-hint ads-span">Сохранённое окончание кампании уже прошло. Измените дату окончания в форме — при публикации она сохранится автоматически.</p>}
            {publishCandidate && !ended && publishShortfall > 0n && <p className="ads-hint ads-span">Для публикации не хватает {rootAmount(publishShortfall.toString())} ROOT бюджета. Увеличьте бюджет кампании выше.</p>}
            {['draft', 'paused'].includes(selected.status) && <button type="button" disabled={busy || publishBlocked} onClick={publishCampaign}>Опубликовать / возобновить</button>}
            {['active', 'scheduled'].includes(selected.status) && <button type="button" disabled={busy} onClick={() => changeCampaignStatus('pause')}>Приостановить</button>}
            {['active', 'paused', 'scheduled'].includes(selected.status) && <button type="button" disabled={busy} onClick={() => changeCampaignStatus('complete')}>Завершить</button>}
            {selected.status === 'archived' && <button type="button" disabled={busy} onClick={() => restoreCampaign(selected)}>Восстановить из архива</button>}
            {canArchiveSelected && <button type="button" disabled={busy} onClick={() => changeCampaignStatus('archive')}>Отправить в архив</button>}
            {hasReserved && <p className="ads-hint ads-span">Архив недоступен, пока есть активные просмотры (в резерве {rootAmount(selected.reserved_nano)} ROOT). Дождитесь их завершения.</p>}
          </>}
          {stats && <p>Показы: {stats.impressions} · Уникальные зрители: {stats.unique_viewers} · Завершения: {stats.completed} · Переходы: {stats.clicks}</p>}
          {history.length > 0 && <details><summary>История изменений бюджета</summary><ul>{history.map(row => <li key={row.id}>{formatLocal(row.created_at)}: {rootAmount(row.old_budget_nano)} → {rootAmount(row.new_budget_nano)} ROOT · {row.actor_id}</li>)}</ul></details>}
        </div>}
      </div>

      <div hidden={tab !== 'archive'}>
        <h3>Архив кампаний</h3>
        <p className="ads-hint">Архивные кампании не показываются в обычных списках, выборе кампаний для отчётов и доставках. Данные и история сохраняются. Расписание указано в вашем местном времени: {timeZoneLabel}.</p>
        <div className="ads-filters">
          <label>Поиск по архиву <input value={archiveQuery} onChange={event => { setArchiveQuery(event.target.value); setArchiveOffset(0) }} placeholder="Название, рекламодатель или ID" /></label>
        </div>
        <div className="admin-records">
          {archiveCampaigns.map(row => <article key={row.id} className={`admin-record${selected?.id === row.id ? ' is-selected' : ''}`}>
            <div>
              <h4><button type="button" className="admin-record-name" disabled={busy} onClick={() => openArchivedCampaign(row)}>{row.name}</button></h4>
              <p>{row.advertiser_name} · {stages[row.display_status] ?? row.display_status}</p>
              <p>{formatLocal(row.starts_at)} — {formatLocal(row.ends_at)}</p>
            </div>
            <button type="button" disabled={busy} onClick={() => openArchivedCampaign(row)}>Открыть</button>
            {access.manage && <button type="button" disabled={busy} onClick={() => restoreCampaign(row)}>Восстановить</button>}
          </article>)}
        </div>
        {archiveLoading && <p className="ads-hint">Загрузка…</p>}
        {!archiveLoading && archiveCampaigns.length === 0 && <p className="ads-hint">Архив пуст или ничего не найдено.</p>}
        <Pagination offset={archiveOffset} limit={PAGE_LIMIT} total={archiveTotal} busy={busy || archiveLoading} onChange={setArchiveOffset} />
      </div>

      <div hidden={tab !== 'reports'}>
        {access.reports && <>
          <h3>Отчёты</h3>
          <div className="ads-filters">
            <label>Поиск кампании для отчёта <input value={reportQuery} onChange={event => setReportQuery(event.target.value)} placeholder="Название или рекламодатель" /></label>
            <label>Кампания (все неархивные) <select value={reportCampaign?.id ?? ''} onChange={event => selectReportCampaign(event.target.value)}>
              <option value="">Выберите кампанию</option>
              {reportOptionsWithSelected.map(option => <option key={option.id} value={option.id}>{option.name} · {stages[option.display_status] ?? option.display_status} — {option.advertiser_name}</option>)}
            </select></label>
          </div>
          {reportCampaign
            ? <ReportTools key={reportCampaign.id} campaign={reportCampaign} canManage={access.reports} deliveryEnabled={access.report_delivery === true} />
            : <p>Найдите и выберите кампанию, чтобы открыть отчёты.</p>}
        </>}
      </div>
    </>}
  </section>
}

function RewardPoolSection({ canEdit, onAvailabilityChanged }: { canEdit: boolean; onAvailabilityChanged?: () => void }) {
  const [pool, setPool] = useState<RewardPool | null>(null)
  const [busy, setBusy] = useState(true)
  const [message, setMessage] = useState<{ error: boolean; text: string } | null>(null)

  useEffect(() => {
    let active = true
    load<RewardPool>('/pool')
      .then(result => { if (active) setPool(result) })
      .catch(err => { if (active) setMessage({ error: true, text: err.message }) })
      .finally(() => { if (active) setBusy(false) })
    return () => { active = false }
  }, [])

  async function update(action: () => Promise<RewardPool>, success?: string) {
    setBusy(true)
    setMessage(null)
    try {
      setPool(await action())
      onAvailabilityChanged?.()
      if (success) setMessage({ error: false, text: success })
    } catch (err) {
      setMessage({ error: true, text: err instanceof Error ? err.message : 'Не удалось обновить пул наград.' })
    } finally {
      setBusy(false)
    }
  }

  function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!canEdit || busy || !pool) return
    const value = String(new FormData(event.currentTarget).get('pool_budget') ?? '')
    void update(() => send('/pool', 'PATCH', { budget_nano: asNano(value) }), 'Лимит пула сохранён.')
  }

  function changeControl(key: 'earn_enabled' | 'credits_enabled' | 'entry_enabled' | 'mission_enabled', enabled: boolean) {
    if (!pool || !canEdit || busy || pool[key] === enabled) return
    if (key === 'credits_enabled' && enabled && !window.confirm(
      'Разрешить начисление ROOT за рекламу? Убедитесь, что лимит пула покрывается средствами проекта. Активные кампании с положительной наградой смогут начислять ROOT в пределах обоих бюджетов.',
    )) return
    const success = key === 'earn_enabled'
      ? enabled ? 'Раздел «Заработать ROOT» включён.' : 'Раздел «Заработать ROOT» выключен.'
      : key === 'credits_enabled'
        ? enabled ? 'Начисления ROOT включены.' : 'Начисления ROOT остановлены. Уже выданные награды не изменились.'
        : key === 'entry_enabled'
          ? enabled ? 'Показ при входе включён.' : 'Показ при входе выключен.'
          : enabled ? 'Показ перед миссией включён.' : 'Показ перед миссией выключен.'
    void update(() => send('/controls', 'PATCH', { [key]: enabled }), success)
  }

  return <section className="ads-overview" aria-label="Общий пул наград">
    <h3>Общий пул наград</h3>
    <p>Учётный лимит на награды всех рекламных кампаний. Изменение лимита не переводит ROOT и не включает выплаты. Стоимость рекламы для заказчика не пополняет пул; у каждой кампании остаётся свой бюджет.</p>
    {pool && <>
      <fieldset className="ads-group" disabled={busy || !canEdit}>
        <legend>Доступность и начисления</legend>
        <div>
          <p><strong>«Заработать ROOT»</strong> · {pool.earn_enabled ? 'включён' : 'выключен'}</p>
          <p>Чтобы открыть раздел, игрок выбирает «Ещё». Если раздел выключен, новых предложений в нём не будет.</p>
          {canEdit && <button type="button" onClick={() => changeControl('earn_enabled', !pool.earn_enabled)}>
            {pool.earn_enabled ? 'Скрыть раздел' : 'Открыть раздел для игроков'}
          </button>}
        </div>
        <div>
          <p><strong>Показ при входе</strong> · {pool.entry_enabled ? 'включён' : 'выключен'}</p>
          <p>Контекстная реклама перед входом в игру. Переключатель действует сразу и не требует смены окружения; применяйте для настройки и проверки сценария.</p>
          {canEdit && <button type="button" onClick={() => changeControl('entry_enabled', !pool.entry_enabled)}>
            {pool.entry_enabled ? 'Выключить показ при входе' : 'Включить показ при входе'}
          </button>}
        </div>
        <div>
          <p><strong>Показ перед миссией</strong> · {pool.mission_enabled ? 'включён' : 'выключен'}</p>
          <p>Контекстная реклама перед поддерживаемыми одиночными и сюжетными миссиями. Командные миссии остаются на исходном маршруте.</p>
          {canEdit && <button type="button" onClick={() => changeControl('mission_enabled', !pool.mission_enabled)}>
            {pool.mission_enabled ? 'Выключить показ перед миссией' : 'Включить показ перед миссией'}
          </button>}
        </div>
        <div>
          <p><strong>Начисления ROOT</strong> · {pool.credits_enabled ? 'разрешены' : 'остановлены'}</p>
          <p>Без начислений кампании с положительной наградой не предлагаются. Уже выданные награды не отзываются.</p>
          {canEdit && <button type="button" onClick={() => changeControl('credits_enabled', !pool.credits_enabled)}>
            {pool.credits_enabled ? 'Остановить начисления' : 'Разрешить начисления'}
          </button>}
        </div>
        {!canEdit && <p>Чтобы изменить эти настройки, нужно право <code>ads.budget</code>.</p>}
      </fieldset>
      <dl className="ads-metrics">
        {([['Лимит пула', pool.budget_nano], ['Начислено', pool.spent_nano], ['В резерве', pool.reserved_nano], ['Доступно', pool.available_nano]] as const)
          .map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{rootAmount(value)} ROOT</dd></div>)}
      </dl>
      {canEdit && <form key={pool.budget_nano} onSubmit={save}>
        <label>Новый лимит пула, ROOT <input name="pool_budget" inputMode="decimal" defaultValue={rootAmount(pool.budget_nano)} disabled={busy} required /></label>
        <button type="submit" disabled={busy}>Сохранить лимит</button>
      </form>}
    </>}
    {!pool && busy && <p role="status">Загрузка пула…</p>}
    {message && <p role={message.error ? 'alert' : 'status'}>{message.text}</p>}
    <button type="button" disabled={busy} onClick={() => void update(() => load<RewardPool>('/pool'))}>Обновить остаток</button>
  </section>
}

function ReportTools({ campaign, canManage, deliveryEnabled }: { campaign: ReportCampaign; canManage: boolean; deliveryEnabled: boolean }) {
  const [pendingSend, setPendingSend] = useState<{ fingerprint: string; id: string } | null>(null)
  const [recipients, setRecipients] = useState<Recipient[]>([])
  const [selectedRecipientId, setSelectedRecipientId] = useState('')
  const [result, setResult] = useState('')
  const [deliveries, setDeliveries] = useState<Delivery[]>([])
  const [subscriptions, setSubscriptions] = useState<Subscription[]>([])
  const [summary, setSummary] = useState<Stats | null>(null)
  const [busy, setBusy] = useState(false)
  const [startDate, setStartDate] = useState(() => utcToLocalDate(campaign.starts_at))
  const [endDate, setEndDate] = useState(() => {
    const date = new Date()
    date.setDate(date.getDate() + 1)
    return localDateString(date)
  })
  const path = `/reports/${campaign.id}`
  const advertiserPath = `/reports/advertisers/${campaign.advertiser_id}`

  function applyReportState(next: { recipients: Recipient[]; deliveries: Delivery[]; subscriptions: Subscription[] }) {
    setRecipients(next.recipients)
    setDeliveries(next.deliveries)
    setSubscriptions(next.subscriptions)
    setSelectedRecipientId(current => {
      if (current && next.recipients.some(recipient => recipient.id === current)) return current
      return next.recipients.length === 1 ? next.recipients[0].id : ''
    })
  }
  async function loadReportState() {
    const [currentRecipients, currentDeliveries, currentSubscriptions] = await Promise.all([
      load<Recipient[]>(`${advertiserPath}/recipients`),
      load<Delivery[]>(`${path}/deliveries`),
      load<Subscription[]>(`${path}/subscriptions`),
    ])
    return { recipients: currentRecipients, deliveries: currentDeliveries, subscriptions: currentSubscriptions }
  }
  async function refreshReportState() {
    applyReportState(await loadReportState())
  }

  useEffect(() => {
    let active = true
    setBusy(true)
    setResult('')
    setSummary(null)
    setPendingSend(null)
    setSelectedRecipientId('')
    loadReportState()
      .then(state => { if (active) applyReportState(state) })
      .catch(err => { if (active) setResult(err instanceof Error ? err.message : 'Не удалось загрузить данные отчёта') })
      .finally(() => { if (active) setBusy(false) })
    return () => { active = false }
  }, [campaign.id])

  async function perform(action: () => Promise<void>) {
    setBusy(true)
    setResult('')
    try { await action() } catch (err) { setResult(err instanceof Error ? err.message : 'Неизвестная ошибка') }
    finally { setBusy(false) }
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    const format = String(form.get('format'))
    const recipientId = String(form.get('recipient_id') ?? '')
    const action = (event.nativeEvent as SubmitEvent).submitter?.getAttribute('value') ?? 'summary'
    void perform(async () => {
      const start = localDateToUtcIso(String(form.get('start') ?? ''))
      const end = localDateToUtcIso(String(form.get('end') ?? ''))
      if (new Date(start) >= new Date(end)) throw new Error('Дата окончания должна быть позже даты начала')
      if (action === 'send' || action === 'subscription') {
        if (!deliveryEnabled) throw new Error('Доставка отчётов в Telegram сейчас недоступна (APP_ENV=test).')
        if (!recipientId) throw new Error('Выберите подтверждённого получателя')
        if (action === 'send') {
          const details = { recipient_id: recipientId, start, end, format }
          const fingerprint = JSON.stringify(details)
          const id = pendingSend?.fingerprint === fingerprint ? pendingSend.id : crypto.randomUUID()
          setPendingSend({ fingerprint, id })
          const response = await send(`${path}/deliveries`, 'POST', { ...details, request_id: id })
          // Keep the idempotency key until the list refresh succeeds. If it
          // fails after the queue accepted the job, a retry must reuse the key
          // instead of creating a second delivery.
          await refreshReportState()
          setPendingSend(null)
          setResult(`Задание ${response.id}: ${response.status}`)
        } else {
          await send(`${path}/subscriptions`, 'POST', { recipient_id: recipientId, format, frequency: form.get('frequency'), enabled: form.has('enabled') })
          setResult('Расписание сохранено')
          await refreshReportState()
        }
      } else if (action === 'summary') {
        setSummary(await load<Stats>(`${path}?${new URLSearchParams({ start, end })}`))
      } else {
        const query = new URLSearchParams({ start, end, format })
        const data = await (await request(`${path}?${query}`)).blob()
        const link = document.createElement('a'); link.href = URL.createObjectURL(data); link.download = `chimera-ad-report.${format}`; link.click()
        setTimeout(() => URL.revokeObjectURL(link.href), 1000)
      }
    })
  }

  return <section className="ads-overview"><h3>Отчёты</h3>
    <p><strong>Контакт рекламодателя в Telegram (справочно):</strong> {campaign.advertiser_telegram_contact || 'не указан'}</p>
    <p className="ads-hint">Контакт из карточки — только справка. Доставка отчёта возможна только подтверждённому получателю: бот не может отправить файл по @username. Получатель подтверждает доступ по одноразовому приглашению.</p>
    {!deliveryEnabled && <p className="ads-hint" role="status">Отправка отчётов в Telegram сейчас недоступна: воркер рассылки разрешён только при APP_ENV=test. Ручной экспорт работает; постановка доставки и расписание заблокированы до отдельного разрешения.</p>}
    <div className="ads-actions">
      <button type="button" disabled={busy} onClick={() => void perform(refreshReportState)}>Обновить получателей, расписание и доставки</button>
      {canManage && <button type="button" disabled={busy} onClick={() => void perform(async () => {
        const invite = await send(`${advertiserPath}/invite`, 'POST', {})
        setResult(`Одноразовое приглашение (до ${invite.expires_at}): ${invite.invite_url}`)
      })}>Пригласить получателя</button>}
    </div>
    {recipients.length === 0 && <p className="ads-hint">{canManage
      ? 'Подтверждённых получателей пока нет. Создайте одноразовое приглашение и отправьте его рекламодателю.'
      : 'Подтверждённых получателей пока нет. Приглашение может создать администратор с правом работы с отчётами.'}</p>}
    <form className="admin-form" onSubmit={submit}><fieldset className="ads-group"><legend>Период и экспорт</legend>
      <p className="ads-hint ads-span">Ваш часовой пояс: {timeZoneLabel}. Границы периода в UTC: {localDateUtcPreview(startDate)} — {localDateUtcPreview(endDate)}</p>
      <label>Начало отчёта (местная дата) <input required type="date" name="start" value={startDate} onChange={event => setStartDate(event.target.value)} /></label>
      <label>До (не включительно, местная дата) <input required type="date" name="end" value={endDate} onChange={event => setEndDate(event.target.value)} /></label>
      <label>Формат <select name="format">{formats.map(f => <option key={f}>{f}</option>)}</select></label>
      <button type="submit" disabled={busy} value="summary">Сводка за период</button>
      <button type="submit" disabled={busy} value="download">Скачать</button>
      </fieldset><fieldset className="ads-group"><legend>Доставка в Telegram</legend>
      <label>Получатель <select name="recipient_id" value={selectedRecipientId} onChange={event => setSelectedRecipientId(event.target.value)}><option value="">Выберите получателя</option>{recipients.map(recipient => <option key={recipient.id} value={recipient.id}>Telegram ID: {recipient.chat_id} · подтверждён {recipient.confirmed_at}</option>)}</select></label>
      <button type="submit" disabled={busy || !deliveryEnabled} value="send">Поставить отправку в очередь</button>
      <label>Расписание <select name="frequency"><option value="daily">Ежедневно</option><option value="weekly">Еженедельно</option><option value="monthly">Ежемесячно</option><option value="final">После завершения</option></select></label>
      <label><input type="checkbox" name="enabled" defaultChecked />Включить расписание</label>
      <button type="submit" disabled={busy || !deliveryEnabled} value="subscription" formNoValidate>Сохранить расписание</button>
      </fieldset>
    </form>
    {summary && <p>За период: показы {summary.impressions} · уникальные {summary.unique_viewers} · завершения {summary.completed} · переходы {summary.clicks}</p>}
    {recipients.length > 0 && <details><summary>Получатели</summary><ul>{recipients.map(r => <li key={r.id}>Telegram ID: {r.chat_id} · подтверждён {r.confirmed_at} <button type="button" disabled={busy} onClick={() => {
      if (window.confirm('Отозвать доступ получателя к отчётам?')) void perform(async () => {
        await request(`${advertiserPath}/recipients/${r.id}`, { method: 'DELETE' }); await refreshReportState()
      })
    }}>Отозвать</button></li>)}</ul></details>}
    {subscriptions.length > 0 && <details><summary>Расписание</summary><ul>{subscriptions.map(row => <li key={row.id}>{row.recipient_id} · {row.frequency} · {row.format} · {row.enabled ? 'Включено' : 'Отключено'}</li>)}</ul></details>}
    {deliveries.length > 0 && <details><summary>Доставки</summary><ul>{deliveries.map(row => <li key={row.id}><code>{row.id}</code> · {row.period_start} — {row.period_end} · {row.format} · {row.status}{row.error_code ? ` (${row.error_code})` : ''}</li>)}</ul></details>}
    {result && <p role="status">{result}</p>}
  </section>
}
