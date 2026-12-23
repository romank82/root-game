import { useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import './AdsSection.css'

const root = (import.meta.env.VITE_API_BASE_URL ?? '') + '/api/v1/admin/ads'
const formats = ['xlsx', 'pdf'] as const
type Access = { read: boolean; manage: boolean; budget: boolean; reports: boolean }
type Advertiser = { id: string; name: string; contact_name: string | null; telegram_contact: string | null }
type Campaign = {
  id: string; advertiser_id: string; name: string; starts_at: string; ends_at: string; updated_at: string
  language: string; placements: string[]; countries: string[] | null; required: boolean
  media_type: 'image' | 'video'; media_url: string; click_url: string | null
  completion_mode: string; view_seconds: number; reward_nano: string; price_nano: string
  payment_received: boolean; player_limit: number | null; period_limit: number | null
  period_seconds: number | null; campaign_limit: number | null; cooldown_seconds: number
  status: string; display_status: string; budget_nano: string; spent_nano: string; reserved_nano: string; available_nano: string
}
type RewardPool = { budget_nano: string; spent_nano: string; reserved_nano: string; available_nano: string; earn_enabled: boolean; credits_enabled: boolean }
type Stats = { impressions: number; unique_viewers: number; completed: number; clicks: number }
type History = { id: string; actor_id: string; old_budget_nano: string; new_budget_nano: string; created_at: string }
type Recipient = { id: string; confirmed_at: string }
type Delivery = { id: string; status: string; format: string; period_start: string; period_end: string; error_code: string | null }
type Subscription = { id: string; recipient_id: string; frequency: string; format: string; enabled: boolean }
const stages: Record<string, string> = { draft: 'Черновик', active: 'Активна', paused: 'Приостановлена', scheduled: 'Запланирована', completed: 'Завершена', archived: 'Архив', budget_exhausted: 'Бюджет исчерпан', budget_reserved: 'Остаток зарезервирован' }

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
function utcField(value: string) { return new Date(value).toISOString().slice(0, 16) }
function dateField(value: string) { return new Date(`${value}Z`).toISOString() }

export function AdsSection() {
  const [tab, setTab] = useState<'campaigns' | 'advertisers' | 'pool' | 'reports'>('campaigns')
  const [access, setAccess] = useState<Access | null>(null)
  const [advertisers, setAdvertisers] = useState<Advertiser[]>([])
  const [campaigns, setCampaigns] = useState<Campaign[]>([])
  const [advertiserId, setAdvertiserId] = useState('')
  const [campaignId, setCampaignId] = useState('')
  const [mediaType, setMediaType] = useState<Campaign['media_type']>('image')
  const [mediaUrl, setMediaUrl] = useState('')
  const [uploadMessage, setUploadMessage] = useState<{ text: string; error: boolean } | null>(null)
  const [stats, setStats] = useState<Stats | null>(null)
  const [history, setHistory] = useState<History[]>([])
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const selected = campaigns.find(c => c.id === campaignId)
  const advertiser = advertisers.find(a => a.id === advertiserId)
  const canEdit = access?.manage && (!selected || ['draft', 'paused'].includes(selected.status))
  async function refresh() {
    const [a, c] = await Promise.all([load<Advertiser[]>('/advertisers'), load<Campaign[]>('/campaigns')])
    setAdvertisers(a); setCampaigns(c)
  }
  useEffect(() => {
    void load<Access>('/access').then(value => { setAccess(value); if (value.read) return refresh() }).catch(err => setError(err.message))
  }, [])
  useEffect(() => {
    setStats(null); setHistory([])
    if (!campaignId) return
    let active = true
    void Promise.all([load<Stats>(`/campaigns/${campaignId}/stats`), load<History[]>(`/campaigns/${campaignId}/budget-history`)])
      .then(([summary, changes]) => { if (active) { setStats(summary); setHistory(changes) } })
      .catch(err => { if (active) setError(err.message) })
    return () => { active = false }
  }, [campaignId, campaigns])
  function chooseCampaign(id: string) {
    const row = campaigns.find(c => c.id === id)
    setUploadMessage(null); setCampaignId(id); setMediaUrl(row?.media_url ?? ''); setMediaType(row?.media_type ?? 'image')
  }
  async function perform(action: () => Promise<void>) {
    setBusy(true); setError(''); setNotice('')
    try { await action() } catch (err) { setError(err instanceof Error ? err.message : 'Неизвестная ошибка') }
    finally { setBusy(false) }
  }
  function saveAdvertiser(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); const form = new FormData(event.currentTarget)
    void perform(async () => {
      const result: Advertiser = await send('/advertisers' + (advertiserId ? `/${advertiserId}` : ''), advertiserId ? 'PUT' : 'POST', {
        name: form.get('name'), contact_name: form.get('contact_name') || null, telegram_contact: form.get('telegram_contact') || null,
      })
      await refresh(); setAdvertiserId(result.id); setNotice('Рекламодатель сохранён')
    })
  }
  function saveCampaign(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); const form = new FormData(event.currentTarget)
    const text = (key: string) => String(form.get(key) ?? '').trim()
    const opt = (key: string) => text(key) ? Number(text(key)) : null
    void perform(async () => {
      const result: Campaign = await send('/campaigns' + (campaignId ? `/${campaignId}` : ''), campaignId ? 'PUT' : 'POST', {
        name: text('name'), advertiser_id: text('advertiser_id'), starts_at: dateField(text('starts_at')), ends_at: dateField(text('ends_at')),
        language: text('language'), placements: form.getAll('placements'), countries: text('countries') ? text('countries').toUpperCase().split(/[\s,]+/) : null,
        media_type: mediaType, media_url: mediaUrl, click_url: text('click_url') || null, completion_mode: text('completion_mode'),
        required: form.has('required'), view_seconds: text('completion_mode') === 'click' ? 0 : Number(text('view_seconds')),
        reward_nano: access?.budget ? asNano(text('reward')) : selected?.reward_nano ?? '0',
        price_nano: access?.budget ? asNano(text('price')) : selected?.price_nano ?? '0',
        payment_received: access?.budget ? form.has('payment_received') : selected?.payment_received ?? false,
        player_limit: opt('player_limit'), period_limit: opt('period_limit'), period_seconds: opt('period_seconds'), campaign_limit: opt('campaign_limit'), cooldown_seconds: Number(text('cooldown_seconds')),
      })
      await refresh(); setCampaignId(result.id); setNotice('Кампания сохранена')
    })
  }
  function saveBudget(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); const form = new FormData(event.currentTarget)
    void perform(async () => { await send(`/campaigns/${campaignId}/budget`, 'PATCH', { budget_nano: asNano(String(form.get('budget'))) }); await refresh(); setNotice('Бюджет обновлён') })
  }
  return <section className="admin-panel ads-admin" aria-label="Реклама">
    <h2>Реклама</h2>
    <p>Создавайте кампании, управляйте бюджетами и смотрите отчёты. Сохранение черновика не запускает показы.</p>
    {error && <p role="alert">{error}</p>}{notice && <p role="status">{notice}</p>}
    {!access && !error && <p>Загрузка…</p>}
    {access && !access.read && <p>Для просмотра рекламного раздела требуется право ads.read.</p>}
    {access?.read && <>
      <nav className="ads-nav" aria-label="Разделы рекламы">
        {([['campaigns', 'Кампании'], ['advertisers', 'Рекламодатели'], ['pool', 'Пул наград'], ['reports', 'Отчёты']] as const)
          .filter(([id]) => id !== 'reports' || access.reports)
          .map(([id, label]) => <button key={id} type="button" aria-pressed={tab === id} onClick={() => setTab(id)}>{label}</button>)}
      </nav>
      <div hidden={tab !== 'advertisers'}>
      <h3>Рекламодатели</h3>
      <label>Выберите рекламодателя <select value={advertiserId} disabled={busy} onChange={event => setAdvertiserId(event.target.value)}><option value="">Новый рекламодатель</option>{advertisers.map(a => <option key={a.id} value={a.id}>{a.name}</option>)}</select></label>
      <form className="admin-form" key={advertiserId} onSubmit={saveAdvertiser}>
        <fieldset className="ads-group" disabled={!access.manage || busy}><legend>Контактные данные</legend>
          <label>Название <input name="name" defaultValue={advertiser?.name} required maxLength={200} /></label>
          <label>Контактное лицо <input name="contact_name" defaultValue={advertiser?.contact_name ?? ''} maxLength={200} /></label>
          <label>Контакт в Telegram (справочно) <input name="telegram_contact" defaultValue={advertiser?.telegram_contact ?? ''} maxLength={200} /></label>
          <button type="submit">Сохранить рекламодателя</button>
        </fieldset>
      </form>
      </div>
      {tab === 'pool' && <RewardPoolSection canEdit={access.budget} />}
      <div hidden={tab === 'advertisers' || tab === 'pool'}>
      <h3>Выбор кампании</h3>
      <label>Кампания <select value={campaignId} disabled={busy} onChange={event => chooseCampaign(event.target.value)}><option value="">Новая кампания</option>{campaigns.map(c => <option key={c.id} value={c.id}>{c.name} · {stages[c.display_status]}</option>)}</select></label>
      <form hidden={tab !== 'campaigns'} className="admin-form" key={`${campaignId}:${selected?.updated_at ?? advertiserId}`} onSubmit={saveCampaign}>
        <fieldset className="ads-group" disabled={busy || !canEdit}><legend>Кампания и расписание</legend>
          <label>Название <input name="name" defaultValue={selected?.name} required maxLength={200} /></label>
          <label>Рекламодатель <select name="advertiser_id" defaultValue={selected?.advertiser_id ?? advertiserId} required><option value="">Выберите</option>{advertisers.map(a => <option key={a.id} value={a.id}>{a.name}</option>)}</select></label>
          <label>Начало (UTC) <input name="starts_at" type="datetime-local" defaultValue={selected ? utcField(selected.starts_at) : ''} required /></label>
          <label>Окончание (UTC) <input name="ends_at" type="datetime-local" defaultValue={selected ? utcField(selected.ends_at) : ''} required /></label>
          </fieldset>
          <fieldset className="ads-group" disabled={busy || !canEdit}><legend>Аудитория и площадки</legend>
          <label>Язык <select name="language" defaultValue={selected?.language ?? 'ru'}><option value="ru">Русский</option><option value="en">Английский</option><option value="zh">Китайский</option></select></label>
          <label>Страны ISO через запятую (пусто — весь мир) <input name="countries" defaultValue={selected?.countries?.join(', ') ?? ''} /></label>
          <div className="ads-checklist"><p>Площадки показа</p>{([['earn_root', 'Заработать ROOT'], ['entry', 'Вход'], ['mission', 'До миссии']] as const).map(([p, title]) => <label key={p}><input type="checkbox" name="placements" value={p} defaultChecked={(selected?.placements ?? ['earn_root']).includes(p)} />{title}</label>)}</div>
          <label><input type="checkbox" name="required" defaultChecked={selected?.required} />Обязательная при входе/до миссии</label>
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
      <div hidden={tab !== 'campaigns'}>{selected && <div className="ads-overview">
        <h3>Бюджет и состояние кампании</h3>
        <p>«Активна» означает, что кампания опубликована и действует по расписанию. Показы в игре также зависят от переключателей в «Пуле наград», языка, страны и лимитов просмотра. Показы при входе и перед миссией пока доступны только в тестовом окружении.</p>
        <p>Бюджет кампании — её собственный лимит внутри общего пула наград.</p>
        <dl className="ads-metrics">
          {([['Бюджет', selected.budget_nano], ['Начислено', selected.spent_nano], ['В резерве', selected.reserved_nano], ['Доступно', selected.available_nano]] as const)
            .map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{rootAmount(value)} ROOT</dd></div>)}
        </dl>
        {access.budget && !['completed', 'archived'].includes(selected.status) && <form key={`${selected.id}:${selected.budget_nano}`} onSubmit={saveBudget}><label>Новый бюджет ROOT <input name="budget" inputMode="decimal" defaultValue={rootAmount(selected.budget_nano)} required /></label><button disabled={busy}>Обновить бюджет</button></form>}
        {access.manage && (Object.entries({ publish: 'Опубликовать / возобновить', pause: 'Приостановить', complete: 'Завершить', archive: 'В архив' }) as [string, string][]).filter(([action]) => ({ publish: ['draft','paused'], pause: ['active','scheduled'], complete: ['active','paused','scheduled'], archive: ['draft','completed'] }[action] ?? []).includes(selected.status) || (action === 'archive' && selected.ends_at <= new Date().toISOString() && selected.status !== 'archived')).map(([action, title]) => <button key={action} type="button" disabled={busy} onClick={() => {
          if (!window.confirm(`${title}: «${selected.name}»?`)) return
          void perform(async () => { await send(`/campaigns/${campaignId}/status`, 'POST', { action }); await refresh() })
        }}>{title}</button>)}
        {stats && <p>Показы: {stats.impressions} · Уникальные зрители: {stats.unique_viewers} · Завершения: {stats.completed} · Переходы: {stats.clicks}</p>}
        {history.length > 0 && <details><summary>История изменений бюджета</summary><ul>{history.map(row => <li key={row.id}>{row.created_at}: {rootAmount(row.old_budget_nano)} → {rootAmount(row.new_budget_nano)} ROOT · {row.actor_id}</li>)}</ul></details>}
      </div>}</div>
      <div hidden={tab !== 'reports'}>{access.reports && (selected ? <ReportTools key={selected.id} campaign={selected} /> : <p>Выберите кампанию, чтобы открыть отчёты.</p>)}</div>
      </div>
    </>}
  </section>
}

function RewardPoolSection({ canEdit }: { canEdit: boolean }) {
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

  function changeControl(key: 'earn_enabled' | 'credits_enabled', enabled: boolean) {
    if (!pool || !canEdit || busy || pool[key] === enabled) return
    if (key === 'credits_enabled' && enabled && !window.confirm(
      'Разрешить начисление ROOT за рекламу? Убедитесь, что лимит пула покрывается средствами проекта. Активные кампании с положительной наградой смогут начислять ROOT в пределах обоих бюджетов.',
    )) return
    const success = key === 'earn_enabled'
      ? enabled ? 'Раздел «Заработать ROOT» включён.' : 'Раздел «Заработать ROOT» выключен.'
      : enabled ? 'Начисления ROOT включены.' : 'Начисления ROOT остановлены. Уже выданные награды не изменились.'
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

function ReportTools({ campaign }: { campaign: Campaign }) {
  const [pendingSend, setPendingSend] = useState<{ fingerprint: string; id: string } | null>(null)
  const [recipients, setRecipients] = useState<Recipient[]>([])
  const [result, setResult] = useState('')
  const [deliveries, setDeliveries] = useState<Delivery[]>([])
  const [subscriptions, setSubscriptions] = useState<Subscription[]>([])
  const [summary, setSummary] = useState<Stats | null>(null)
  const [busy, setBusy] = useState(false)
  const path = `/reports/${campaign.id}`
  const advertiserPath = `/reports/advertisers/${campaign.advertiser_id}`
  async function refreshReportState() {
    const [currentRecipients, currentDeliveries, currentSubscriptions] = await Promise.all([
      load<Recipient[]>(`${advertiserPath}/recipients`), load<Delivery[]>(`${path}/deliveries`), load<Subscription[]>(`${path}/subscriptions`),
    ])
    setRecipients(currentRecipients); setDeliveries(currentDeliveries); setSubscriptions(currentSubscriptions)
  }
  async function perform(action: () => Promise<void>) {
    setBusy(true); setResult('')
    try { await action() } catch (err) { setResult(err instanceof Error ? err.message : 'Неизвестная ошибка') }
    finally { setBusy(false) }
  }
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); const form = new FormData(event.currentTarget)
    const start = String(form.get('start')) + 'T00:00:00Z', end = String(form.get('end')) + 'T00:00:00Z', format = String(form.get('format'))
    const recipient_id = String(form.get('recipient_id'))
    const action = (event.nativeEvent as SubmitEvent).submitter?.getAttribute('value') ?? 'summary'
    void perform(async () => {
      if (action === 'send' || action === 'subscription') {
        if (!recipient_id) throw new Error('Выберите подтверждённого получателя')
        if (action === 'send') {
          const details = { recipient_id, start, end, format }
          const fingerprint = JSON.stringify(details)
          const id = pendingSend?.fingerprint === fingerprint ? pendingSend.id : crypto.randomUUID()
          setPendingSend({ fingerprint, id })
          const response = await send(`${path}/deliveries`, 'POST', { ...details, request_id: id })
          setPendingSend(null)
          setResult(`Задание ${response.id}: ${response.status}`)
        } else {
          await send(`${path}/subscriptions`, 'POST', { recipient_id, format, frequency: form.get('frequency'), enabled: form.has('enabled') })
          setResult('Расписание сохранено')
        }
        await refreshReportState()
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
  return <section className="ads-overview"><h3>Отчёты</h3><div className="ads-actions">
    <button disabled={busy} onClick={() => void perform(refreshReportState)}>Обновить получателей, расписание и доставки</button>
    <button disabled={busy} onClick={() => void perform(async () => {
      const invite = await send(`${advertiserPath}/invite`, 'POST', {})
      setResult(`Одноразовое приглашение (до ${invite.expires_at}): ${invite.invite_url}`)
    })}>Пригласить получателя</button></div>
    <form className="admin-form" onSubmit={submit}><fieldset className="ads-group"><legend>Период и экспорт</legend>
      <label>Начало отчёта (UTC) <input required type="date" name="start" defaultValue={utcField(campaign.starts_at).slice(0, 10)} /></label>
      <label>До (не включительно, UTC) <input required type="date" name="end" defaultValue={new Date(Date.now() + 86400000).toISOString().slice(0, 10)} /></label>
      <label>Формат <select name="format">{formats.map(f => <option key={f}>{f}</option>)}</select></label>
      <button type="submit" disabled={busy} value="summary">Сводка за период</button>
      <button type="submit" disabled={busy} value="download">Скачать</button>
      </fieldset><fieldset className="ads-group"><legend>Доставка в Telegram</legend>
      <label>Получатель <select name="recipient_id"><option value="">Выберите получателя</option>{recipients.map(recipient => <option key={recipient.id} value={recipient.id}>{recipient.id} · {recipient.confirmed_at}</option>)}</select></label>
      <button type="submit" disabled={busy} value="send">Поставить отправку в очередь</button>
      <label>Расписание <select name="frequency"><option value="daily">Ежедневно</option><option value="weekly">Еженедельно</option><option value="monthly">Ежемесячно</option><option value="final">После завершения</option></select></label>
      <label><input type="checkbox" name="enabled" defaultChecked />Включить расписание</label>
      <button type="submit" disabled={busy} value="subscription" formNoValidate>Сохранить расписание</button>
      </fieldset>
    </form>
    {summary && <p>За период: показы {summary.impressions} · уникальные {summary.unique_viewers} · завершения {summary.completed} · переходы {summary.clicks}</p>}
    {recipients.length > 0 && <details><summary>Получатели</summary><ul>{recipients.map(r => <li key={r.id}>{r.id} · подтверждён {r.confirmed_at} <button disabled={busy} onClick={() => {
      if (window.confirm('Отозвать доступ получателя к отчётам?')) void perform(async () => {
        await request(`${advertiserPath}/recipients/${r.id}`, { method: 'DELETE' }); await refreshReportState()
      })
    }}>Отозвать</button></li>)}</ul></details>}
    {subscriptions.length > 0 && <details><summary>Расписание</summary><ul>{subscriptions.map(row => <li key={row.id}>{row.recipient_id} · {row.frequency} · {row.format} · {row.enabled ? 'Включено' : 'Отключено'}</li>)}</ul></details>}
    {deliveries.length > 0 && <details><summary>Доставки</summary><ul>{deliveries.map(row => <li key={row.id}><code>{row.id}</code> · {row.period_start} — {row.period_end} · {row.format} · {row.status}{row.error_code ? ` (${row.error_code})` : ''}</li>)}</ul></details>}
    {result && <p role="status">{result}</p>}
  </section>
}
