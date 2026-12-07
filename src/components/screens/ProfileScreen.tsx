import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { Screen } from '../../types/game'
import {
  createGasInvoice,
  createWithdrawal,
  deleteMyTonWallet,
  getEngineBootstrap,
  getMyDeposit,
  getMyProfile,
  getMyReferralInfo,
  getMyTonWallet,
  listMyDeposits,
  listMyWithdrawals,
  saveMyProfile,
  saveMyTonWallet,
  sendGasInvoice,
  type MyDeposit,
  type MyDepositInfo,
  type MyProfile,
  type MyProfilePayload,
  type MyReferralInfo,
  type MyTonWallet,
  type PlayerWithdrawal,
} from '../../api/engineApi'
import { ErrorWithCode } from '../ErrorWithCode'
import { formatRootFromNano } from '../../utils/formatRoot'

interface ProfileScreenProps {
  onScreenChange: (screen: Screen) => void
}

// Sprint 11.8 NanoROOT (этап 2C): 1 ROOT = 10^8 наноROOT.
// Fallback, если ответ пришёл без *_nano (legacy).
const NANO_PER_ROOT = 100_000_000

// Черновик анкеты: age хранится строкой (инпут type="number"),
// в число парсится только при сохранении.
type DraftState = {
  country: string
  gender: string
  age: string
}

// Значения gender — контракт backend-схемы (admin_players.VALID_GENDERS):
// {"male", "female", "other", "unspecified"}.
const GENDER_OPTIONS: { value: string; labelKey: string }[] = [
  { value: 'male', labelKey: 'profile:genderOptions.male' },
  { value: 'female', labelKey: 'profile:genderOptions.female' },
  { value: 'other', labelKey: 'profile:genderOptions.other' },
  { value: 'unspecified', labelKey: 'profile:genderOptions.unspecified' },
]
// Полный официальный список ISO 3166-1 alpha-2 (249 стран и территорий)
// с русскими названиями (источник: CLDR ru). Сначала — самые частые страны,
// дальше — в алфавитном порядке (по русскому названию).
const COUNTRY_OPTIONS: { value: string; label: string }[] = [
  { value: 'RU', label: 'Россия' },
  { value: 'KZ', label: 'Казахстан' },
  { value: 'BY', label: 'Беларусь' },
  { value: 'UA', label: 'Украина' },
  { value: 'US', label: 'США' },
  { value: 'DE', label: 'Германия' },
  { value: 'FR', label: 'Франция' },
  { value: 'GB', label: 'Великобритания' },
  { value: 'TR', label: 'Турция' },
  { value: 'AE', label: 'ОАЭ' },
  { value: 'AU', label: 'Австралия' },
  { value: 'AT', label: 'Австрия' },
  { value: 'AZ', label: 'Азербайджан' },
  { value: 'AX', label: 'Аландские острова' },
  { value: 'AL', label: 'Албания' },
  { value: 'DZ', label: 'Алжир' },
  { value: 'AS', label: 'Американское Самоа' },
  { value: 'AI', label: 'Ангилья' },
  { value: 'AO', label: 'Ангола' },
  { value: 'AD', label: 'Андорра' },
  { value: 'AQ', label: 'Антарктида' },
  { value: 'AG', label: 'Антигуа и Барбуда' },
  { value: 'AR', label: 'Аргентина' },
  { value: 'AM', label: 'Армения' },
  { value: 'AW', label: 'Аруба' },
  { value: 'AF', label: 'Афганистан' },
  { value: 'BS', label: 'Багамы' },
  { value: 'BD', label: 'Бангладеш' },
  { value: 'BB', label: 'Барбадос' },
  { value: 'BH', label: 'Бахрейн' },
  { value: 'BZ', label: 'Белиз' },
  { value: 'BE', label: 'Бельгия' },
  { value: 'BJ', label: 'Бенин' },
  { value: 'BM', label: 'Бермудские острова' },
  { value: 'BG', label: 'Болгария' },
  { value: 'BO', label: 'Боливия' },
  { value: 'BQ', label: 'Бонэйр, Синт-Эстатиус и Саба' },
  { value: 'BA', label: 'Босния и Герцеговина' },
  { value: 'BW', label: 'Ботсвана' },
  { value: 'BR', label: 'Бразилия' },
  { value: 'IO', label: 'Британская территория в Индийском океане' },
  { value: 'BN', label: 'Бруней' },
  { value: 'BF', label: 'Буркина-Фасо' },
  { value: 'BI', label: 'Бурунди' },
  { value: 'BT', label: 'Бутан' },
  { value: 'VU', label: 'Вануату' },
  { value: 'VA', label: 'Ватикан' },
  { value: 'HU', label: 'Венгрия' },
  { value: 'VE', label: 'Венесуэла' },
  { value: 'VG', label: 'Виргинские острова (Великобритания)' },
  { value: 'VI', label: 'Виргинские острова (США)' },
  { value: 'UM', label: 'Внешние малые острова (США)' },
  { value: 'TL', label: 'Восточный Тимор' },
  { value: 'VN', label: 'Вьетнам' },
  { value: 'GA', label: 'Габон' },
  { value: 'HT', label: 'Гаити' },
  { value: 'GY', label: 'Гайана' },
  { value: 'GM', label: 'Гамбия' },
  { value: 'GH', label: 'Гана' },
  { value: 'GP', label: 'Гваделупа' },
  { value: 'GT', label: 'Гватемала' },
  { value: 'GN', label: 'Гвинея' },
  { value: 'GW', label: 'Гвинея-Бисау' },
  { value: 'GG', label: 'Гернси' },
  { value: 'GI', label: 'Гибралтар' },
  { value: 'HN', label: 'Гондурас' },
  { value: 'HK', label: 'Гонконг' },
  { value: 'GD', label: 'Гренада' },
  { value: 'GL', label: 'Гренландия' },
  { value: 'GR', label: 'Греция' },
  { value: 'GE', label: 'Грузия' },
  { value: 'GU', label: 'Гуам' },
  { value: 'DK', label: 'Дания' },
  { value: 'JE', label: 'Джерси' },
  { value: 'DJ', label: 'Джибути' },
  { value: 'DM', label: 'Доминика' },
  { value: 'DO', label: 'Доминиканская Республика' },
  { value: 'EG', label: 'Египет' },
  { value: 'ZM', label: 'Замбия' },
  { value: 'EH', label: 'Западная Сахара' },
  { value: 'ZW', label: 'Зимбабве' },
  { value: 'IL', label: 'Израиль' },
  { value: 'IN', label: 'Индия' },
  { value: 'ID', label: 'Индонезия' },
  { value: 'JO', label: 'Иордания' },
  { value: 'IQ', label: 'Ирак' },
  { value: 'IR', label: 'Иран' },
  { value: 'IE', label: 'Ирландия' },
  { value: 'IS', label: 'Исландия' },
  { value: 'ES', label: 'Испания' },
  { value: 'IT', label: 'Италия' },
  { value: 'YE', label: 'Йемен' },
  { value: 'CV', label: 'Кабо-Верде' },
  { value: 'KH', label: 'Камбоджа' },
  { value: 'CM', label: 'Камерун' },
  { value: 'CA', label: 'Канада' },
  { value: 'QA', label: 'Катар' },
  { value: 'KE', label: 'Кения' },
  { value: 'CY', label: 'Кипр' },
  { value: 'KG', label: 'Киргизия' },
  { value: 'KI', label: 'Кирибати' },
  { value: 'CN', label: 'Китай' },
  { value: 'KP', label: 'КНДР' },
  { value: 'CC', label: 'Кокосовые острова' },
  { value: 'CO', label: 'Колумбия' },
  { value: 'KM', label: 'Коморы' },
  { value: 'CG', label: 'Конго - Браззавиль' },
  { value: 'CD', label: 'Конго - Киншаса' },
  { value: 'CR', label: 'Коста-Рика' },
  { value: 'CI', label: 'Кот-д’Ивуар' },
  { value: 'CU', label: 'Куба' },
  { value: 'KW', label: 'Кувейт' },
  { value: 'CW', label: 'Кюрасао' },
  { value: 'LA', label: 'Лаос' },
  { value: 'LV', label: 'Латвия' },
  { value: 'LS', label: 'Лесото' },
  { value: 'LR', label: 'Либерия' },
  { value: 'LB', label: 'Ливан' },
  { value: 'LY', label: 'Ливия' },
  { value: 'LT', label: 'Литва' },
  { value: 'LI', label: 'Лихтенштейн' },
  { value: 'LU', label: 'Люксембург' },
  { value: 'MU', label: 'Маврикий' },
  { value: 'MR', label: 'Мавритания' },
  { value: 'MG', label: 'Мадагаскар' },
  { value: 'YT', label: 'Майотта' },
  { value: 'MO', label: 'Макао' },
  { value: 'MW', label: 'Малави' },
  { value: 'MY', label: 'Малайзия' },
  { value: 'ML', label: 'Мали' },
  { value: 'MV', label: 'Мальдивы' },
  { value: 'MT', label: 'Мальта' },
  { value: 'MA', label: 'Марокко' },
  { value: 'MQ', label: 'Мартиника' },
  { value: 'MH', label: 'Маршалловы острова' },
  { value: 'MX', label: 'Мексика' },
  { value: 'MZ', label: 'Мозамбик' },
  { value: 'MD', label: 'Молдова' },
  { value: 'MC', label: 'Монако' },
  { value: 'MN', label: 'Монголия' },
  { value: 'MS', label: 'Монтсеррат' },
  { value: 'MM', label: 'Мьянма' },
  { value: 'NA', label: 'Намибия' },
  { value: 'NR', label: 'Науру' },
  { value: 'NP', label: 'Непал' },
  { value: 'NE', label: 'Нигер' },
  { value: 'NG', label: 'Нигерия' },
  { value: 'NL', label: 'Нидерланды' },
  { value: 'NI', label: 'Никарагуа' },
  { value: 'NU', label: 'Ниуэ' },
  { value: 'NZ', label: 'Новая Зеландия' },
  { value: 'NC', label: 'Новая Каледония' },
  { value: 'NO', label: 'Норвегия' },
  { value: 'OM', label: 'Оман' },
  { value: 'BV', label: 'Остров Буве' },
  { value: 'IM', label: 'Остров Мэн' },
  { value: 'NF', label: 'Остров Норфолк' },
  { value: 'CX', label: 'Остров Рождества' },
  { value: 'SH', label: 'Остров Св. Елены' },
  { value: 'KY', label: 'Острова Кайман' },
  { value: 'CK', label: 'Острова Кука' },
  { value: 'PN', label: 'Острова Питкэрн' },
  { value: 'HM', label: 'Острова Херд и Макдональд' },
  { value: 'PK', label: 'Пакистан' },
  { value: 'PW', label: 'Палау' },
  { value: 'PS', label: 'Палестинские территории' },
  { value: 'PA', label: 'Панама' },
  { value: 'PG', label: 'Папуа — Новая Гвинея' },
  { value: 'PY', label: 'Парагвай' },
  { value: 'PE', label: 'Перу' },
  { value: 'PL', label: 'Польша' },
  { value: 'PT', label: 'Португалия' },
  { value: 'PR', label: 'Пуэрто-Рико' },
  { value: 'RE', label: 'Реюньон' },
  { value: 'RW', label: 'Руанда' },
  { value: 'RO', label: 'Румыния' },
  { value: 'SV', label: 'Сальвадор' },
  { value: 'WS', label: 'Самоа' },
  { value: 'SM', label: 'Сан-Марино' },
  { value: 'ST', label: 'Сан-Томе и Принсипи' },
  { value: 'SA', label: 'Саудовская Аравия' },
  { value: 'MK', label: 'Северная Македония' },
  { value: 'MP', label: 'Северные Марианские острова' },
  { value: 'SC', label: 'Сейшельские острова' },
  { value: 'BL', label: 'Сен-Бартелеми' },
  { value: 'MF', label: 'Сен-Мартен' },
  { value: 'PM', label: 'Сен-Пьер и Микелон' },
  { value: 'SN', label: 'Сенегал' },
  { value: 'VC', label: 'Сент-Винсент и Гренадины' },
  { value: 'KN', label: 'Сент-Китс и Невис' },
  { value: 'LC', label: 'Сент-Люсия' },
  { value: 'RS', label: 'Сербия' },
  { value: 'SG', label: 'Сингапур' },
  { value: 'SX', label: 'Синт-Мартен' },
  { value: 'SY', label: 'Сирия' },
  { value: 'SK', label: 'Словакия' },
  { value: 'SI', label: 'Словения' },
  { value: 'SB', label: 'Соломоновы острова' },
  { value: 'SO', label: 'Сомали' },
  { value: 'SD', label: 'Судан' },
  { value: 'SR', label: 'Суринам' },
  { value: 'SL', label: 'Сьерра-Леоне' },
  { value: 'TJ', label: 'Таджикистан' },
  { value: 'TH', label: 'Таиланд' },
  { value: 'TW', label: 'Тайвань' },
  { value: 'TZ', label: 'Танзания' },
  { value: 'TG', label: 'Того' },
  { value: 'TK', label: 'Токелау' },
  { value: 'TO', label: 'Тонга' },
  { value: 'TT', label: 'Тринидад и Тобаго' },
  { value: 'TV', label: 'Тувалу' },
  { value: 'TN', label: 'Тунис' },
  { value: 'TM', label: 'Туркменистан' },
  { value: 'TC', label: 'Тёркс и Кайкос' },
  { value: 'UG', label: 'Уганда' },
  { value: 'UZ', label: 'Узбекистан' },
  { value: 'WF', label: 'Уоллис и Футуна' },
  { value: 'UY', label: 'Уругвай' },
  { value: 'FO', label: 'Фарерские острова' },
  { value: 'FM', label: 'Федеративные Штаты Микронезии' },
  { value: 'FJ', label: 'Фиджи' },
  { value: 'PH', label: 'Филиппины' },
  { value: 'FI', label: 'Финляндия' },
  { value: 'FK', label: 'Фолклендские острова' },
  { value: 'GF', label: 'Французская Гвиана' },
  { value: 'PF', label: 'Французская Полинезия' },
  { value: 'TF', label: 'Французские Южные территории' },
  { value: 'HR', label: 'Хорватия' },
  { value: 'CF', label: 'Центрально-Африканская Республика' },
  { value: 'TD', label: 'Чад' },
  { value: 'ME', label: 'Черногория' },
  { value: 'CZ', label: 'Чехия' },
  { value: 'CL', label: 'Чили' },
  { value: 'CH', label: 'Швейцария' },
  { value: 'SE', label: 'Швеция' },
  { value: 'SJ', label: 'Шпицберген и Ян-Майен' },
  { value: 'LK', label: 'Шри-Ланка' },
  { value: 'EC', label: 'Эквадор' },
  { value: 'GQ', label: 'Экваториальная Гвинея' },
  { value: 'ER', label: 'Эритрея' },
  { value: 'SZ', label: 'Эсватини' },
  { value: 'EE', label: 'Эстония' },
  { value: 'ET', label: 'Эфиопия' },
  { value: 'GS', label: 'Южная Георгия и Южные Сандвичевы острова' },
  { value: 'KR', label: 'Южная Корея' },
  { value: 'ZA', label: 'Южно-Африканская Республика' },
  { value: 'SS', label: 'Южный Судан' },
  { value: 'JM', label: 'Ямайка' },
  { value: 'JP', label: 'Япония' },
]

// 10.4-j-1: пакеты газа. Цены соответствуют CMS-каталогу gas packs
// (economy.*); подпись кнопки — «объём (цена в Stars)».
const GAS_PACKS: { amount: number; labelKey: string }[] = [
  { amount: 10, labelKey: 'profile:gas.packs.pack10' },
  { amount: 100, labelKey: 'profile:gas.packs.pack100' },
  { amount: 1000, labelKey: 'profile:gas.packs.pack1000' },
]

function draftFromPlayer(player: MyProfile): DraftState {
  return {
    country: player.country ?? '',
    gender: player.gender ?? '',
    age: player.age === null ? '' : String(player.age),
  }
}

// Нормализация по PATCH-контракту: пустая строка → null,
// страна — trim().toUpperCase().
// При countryLocked (source='auto') country в payload НЕ попадает вовсе:
// бэк на ручную смену страны отвечает 422 — шлём только gender/age.
function buildPayload(
  draft: DraftState,
  countryLocked: boolean,
): MyProfilePayload {
  const payload: MyProfilePayload = {
    gender: draft.gender === '' ? null : draft.gender,
    age: draft.age === '' ? null : Number(draft.age),
  }
  if (!countryLocked) {
    const country = draft.country.trim().toUpperCase()
    payload.country = country === '' ? null : country
  }
  return payload
}

// A10: клиентский idempotency key для заявки на вывод. Генерируется на
// попытку и НЕ меняется до успешной отправки: повтор после сетевой ошибки
// с тем же ключом вернёт первую заявку без второго списания ROOT
// (образец — TransferScreen.makeRequestId).
function makeWithdrawRequestId(): string {
  if (
    typeof crypto !== 'undefined' &&
    typeof crypto.randomUUID === 'function'
  ) {
    return crypto.randomUUID()
  }
  return `wd-${Date.now()}-${Math.random().toString(36).slice(2)}`
}

export function ProfileScreen({ onScreenChange }: ProfileScreenProps) {
  const { t, i18n } = useTranslation(['profile', 'common'])
  // Язык интерфейса: базовый код (en-US → en), чтобы значение select совпадало с опциями.
  const currentLanguage = (i18n.language || 'ru').split('-')[0]
  const [profile, setProfile] = useState<MyProfile | null>(null)
  const [draft, setDraft] = useState<DraftState>({
    country: '',
    gender: '',
    age: '',
  })
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)
  // 10.4-j-1: газ — баланс (из bootstrap), состояние покупки и уведомления.
  const [gasBalance, setGasBalance] = useState<string | null>(null)
  const [buyingGas, setBuyingGas] = useState(false)
  const [gasError, setGasError] = useState<string | null>(null)
  const [gasNotice, setGasNotice] = useState<string | null>(null)
  // Sprint Referral R-7: карточка рефералки (флаг, награда, share-ссылка).
  const [referralInfo, setReferralInfo] = useState<MyReferralInfo | null>(null)
  const [referralError, setReferralError] = useState<string | null>(null)
  // 11.0-b: TON-кошелёк — текущий адрес, черновик и статусы операций.
  const [tonWallet, setTonWallet] = useState<MyTonWallet | null>(null)
  const [tonWalletDraft, setTonWalletDraft] = useState('')
  const [savingTonWallet, setSavingTonWallet] = useState(false)
  const [tonWalletError, setTonWalletError] = useState<string | null>(null)
  const [tonWalletNotice, setTonWalletNotice] = useState<string | null>(null)
  // 11.7-b: вывод ROOT → TON — форма заявки и список своих заявок.
  const [withdrawAmount, setWithdrawAmount] = useState('')
  const [submittingWithdrawal, setSubmittingWithdrawal] = useState(false)
  const [withdrawError, setWithdrawError] = useState<string | null>(null)
  const [withdrawNotice, setWithdrawNotice] = useState<string | null>(null)
  const [withdrawals, setWithdrawals] = useState<PlayerWithdrawal[]>([])
  const [withdrawalsLoading, setWithdrawalsLoading] = useState(false)
  // A10: idempotency key текущей попытки вывода (см. makeWithdrawRequestId).
  const [withdrawRequestId, setWithdrawRequestId] = useState<string>(() =>
    makeWithdrawRequestId(),
  )
  // P1-4: пополнение ROOT из TON — адрес сейфа, минимум и история поступлений.
  const [depositInfo, setDepositInfo] = useState<MyDepositInfo | null>(null)
  const [depositLoading, setDepositLoading] = useState(true)
  const [depositError, setDepositError] = useState<string | null>(null)
  const [deposits, setDeposits] = useState<MyDeposit[]>([])
  const [refreshingDeposits, setRefreshingDeposits] = useState(false)
  const [copiedDepositAddress, setCopiedDepositAddress] = useState(false)
  const [copiedMemoCode, setCopiedMemoCode] = useState(false)
  const [tonkeeperOpened, setTonkeeperOpened] = useState(false)
  // 11.0-b: сохранённый адрес (удобное сужение типа для JSX).
  const savedAddress = tonWallet?.address ?? null
  // 10.0.5-b-2: страна определена автоматически по координатам ('auto') —
  // select disabled, hint под ним, country не попадает в payload.
  const countryLocked = profile?.country_source === 'auto'

  useEffect(() => {
    let cancelled = false
    setLoading(true)
    setError(null)
    getMyProfile()
      .then((data) => {
        if (cancelled) return
        setProfile(data.player)
        setDraft(draftFromPlayer(data.player))
      })
      .catch((err: Error) => {
        if (!cancelled) setError(err.message)
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [])

  // 10.4-j-1: свежий баланс газа на момент открытия профиля.
  useEffect(() => {
    let cancelled = false
    getEngineBootstrap()
      .then((data) => {
        if (cancelled) return
        setGasBalance(data.gasBalance)
      })
      .catch(() => {
        // Газ — доп. информация: при сбое bootstrap блок остаётся «—»,
        // анкета (основной контент экрана) не ломается.
      })
    return () => {
      cancelled = true
    }
  }, [])

  // 11.0-b: свежий TON-адрес игрока на момент открытия профиля.
  useEffect(() => {
    let cancelled = false
    getMyTonWallet()
      .then((data) => {
        if (cancelled) return
        setTonWallet(data)
      })
      .catch((err: Error) => {
        if (!cancelled) setTonWalletError(err.message)
      })
    return () => {
      cancelled = true
    }
  }, [])

  // 11.7-b: список своих заявок на вывод ROOT → TON при открытии профиля.
  useEffect(() => {
    let cancelled = false
    setWithdrawalsLoading(true)
    listMyWithdrawals(50, 0)
      .then((data) => {
        if (cancelled) return
        setWithdrawals(data.withdrawals)
      })
      .catch((err: Error) => {
        if (!cancelled) setWithdrawError(err.message)
      })
      .finally(() => {
        if (!cancelled) setWithdrawalsLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [])

  // P1-4: куда пополнять ROOT и что уже пришло. Отдельный запрос: сбой
  // депозита не должен ломать анкету, газ и вывод.
  useEffect(() => {
    let cancelled = false
    getMyDeposit()
      .then((data) => {
        if (cancelled) return
        setDepositInfo(data)
        setDeposits(data.deposits)
      })
      .catch((err: Error) => {
        if (!cancelled) setDepositError(err.message)
      })
      .finally(() => {
        if (!cancelled) setDepositLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [])

  // Sprint Referral R-7: карточка рефералки при открытии профиля. Сбой запроса
  // не ломает экран (анкета, газ, выводы) — только блок рефералки.
  useEffect(() => {
    let cancelled = false
    getMyReferralInfo()
      .then((data) => {
        if (cancelled) return
        setReferralInfo(data)
      })
      .catch((err: Error) => {
        if (!cancelled) setReferralError(err.message)
      })
    return () => {
      cancelled = true
    }
  }, [])

  // Черновик изменён, если нормализованные значения отличаются от
  // сохранённого профиля (для age пустая строка и null эквивалентны).
  function isDirty(): boolean {
    if (profile === null) return false
    const next = buildPayload(draft, countryLocked)
    return (
      // При countryLocked select disabled — страна изменением не считается.
      (!countryLocked && (next.country ?? '') !== (profile.country ?? '')) ||
      (next.gender ?? '') !== (profile.gender ?? '') ||
      (next.age ?? null) !== (profile.age ?? null)
    )
  }

  function handleCancel() {
    if (profile === null) return
    setError(null)
    setDraft(draftFromPlayer(profile))
  }

  async function handleSave() {
    if (profile === null || saving) return
    setSaving(true)
    setError(null)
    try {
      const result = await saveMyProfile(buildPayload(draft, countryLocked))
      setProfile(result.player)
      setDraft(draftFromPlayer(result.player))
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setSaving(false)
    }
  }

  // 10.4-j-1: покупка газа через Stars-инвойс. Ссылку создаёт бэк
  // (createGasInvoice); оплата открывается штатным Telegram WebApp
  // (openInvoice). Реальный зачёт газа делает backend по статусу платежа —
  // фронт после 'paid' перечитывает bootstrap, чтобы показать новый баланс.
  async function handleBuyGas(gasAmount: number) {
    if (buyingGas) return
    setBuyingGas(true)
    setGasError(null)
    setGasNotice(null)
    // 10.4-fix-b: на Android WebView openInvoice не доставляет
    // pre_checkout_query (известный баг Telegram) — отправляем инвойс в чат
    // с ботом (sendInvoice) и показываем подсказку. Имя бота фронту WebApp
    // не отдаёт (telegram.d.ts его не типизирует), поэтому openTelegramLink
    // не строим — только подсказка. На остальных платформах — как раньше.
    const webApp = window.Telegram?.WebApp as
      | { platform?: string }
      | undefined
    const platform = webApp?.platform
    if (platform === 'android' || platform === 'android_x') {
      try {
        await sendGasInvoice(gasAmount)
        setGasNotice(t('profile:gas.notice.sentToChat'))
      } catch (err) {
        setGasError((err as Error).message)
      } finally {
        setBuyingGas(false)
      }
      return
    }
    try {
      const invoice = await createGasInvoice(gasAmount)
      // telegram.d.ts не описывает openInvoice (WebApp типизирован частично),
      // поэтому сужаем тип локально; метод опционален.
      const webAppWithInvoice = window.Telegram?.WebApp as
        | {
            openInvoice?: (
              url: string,
              callback: (status: string) => void,
            ) => void
          }
        | undefined
      if (webAppWithInvoice?.openInvoice) {
        webAppWithInvoice.openInvoice(invoice.invoiceLink, (status) => {
          if (status === 'paid') {
            getEngineBootstrap()
              .then((data) => {
                setGasBalance(data.gasBalance)
                setGasNotice(t('profile:gas.notice.credited'))
              })
              .catch((err: Error) => {
                setGasError(err.message)
              })
          } else {
            setGasError(t('profile:gas.notice.paymentFailed'))
          }
        })
      } else {
        // Fallback вне Telegram WebApp: открыть ссылку инвойса в новой
        // вкладке (в WebView openInvoice обычно присутствует).
        window.open(invoice.invoiceLink, '_blank')
        setGasNotice(t('profile:gas.notice.openedInNewTab'))
      }
    } catch (err) {
      setGasError((err as Error).message)
    } finally {
      setBuyingGas(false)
    }
  }

  // 11.0-b: сохранить/заменить TON-адрес (upsert на бэке) или удалить.
  async function handleSaveTonWallet() {
    if (savingTonWallet) return
    const address = tonWalletDraft.trim()
    if (!address) {
      setTonWalletError(t('profile:tonWallet.error.emptyAddress'))
      return
    }
    setSavingTonWallet(true)
    setTonWalletError(null)
    setTonWalletNotice(null)
    try {
      const next = await saveMyTonWallet(address)
      setTonWallet(next)
      setTonWalletDraft('')
      setTonWalletNotice(t('profile:tonWallet.notice.saved'))
    } catch (err) {
      setTonWalletError((err as Error).message)
    } finally {
      setSavingTonWallet(false)
    }
  }

  async function handleDeleteTonWallet() {
    if (savingTonWallet) return
    setSavingTonWallet(true)
    setTonWalletError(null)
    setTonWalletNotice(null)
    try {
      await deleteMyTonWallet()
      setTonWallet(null)
      setTonWalletDraft('')
      setTonWalletNotice(t('profile:tonWallet.notice.deleted'))
    } catch (err) {
      setTonWalletError((err as Error).message)
    } finally {
      setSavingTonWallet(false)
    }
  }

  // 11.7-b: создать заявку на вывод ROOT → TON.
  async function handleSubmitWithdrawal() {
    const address = savedAddress
    if (!address) {
      setWithdrawError(t('profile:withdrawal.error.noAddress'))
      return
    }
    const amount = parseInt(withdrawAmount, 10)
    if (!Number.isFinite(amount) || amount <= 0) {
      setWithdrawError(t('profile:withdrawal.error.invalidAmount'))
      return
    }
    setSubmittingWithdrawal(true)
    setWithdrawError(null)
    setWithdrawNotice(null)
    try {
      await createWithdrawal(amount, address, withdrawRequestId)
      setWithdrawNotice(t('profile:withdrawal.notice.created'))
      setWithdrawAmount('')
      // Успех: следующий вывод — новая попытка с новым ключом. При ошибке
      // ключ сохраняется, чтобы повтор был идемпотентным.
      setWithdrawRequestId(makeWithdrawRequestId())
      // Обновляем список, чтобы новая заявка появилась сразу.
      const refreshed = await listMyWithdrawals(50, 0)
      setWithdrawals(refreshed.withdrawals)
    } catch (err) {
      setWithdrawError((err as Error).message)
    } finally {
      setSubmittingWithdrawal(false)
    }
  }

  // P1-4: скопировать адрес пополнения. В Telegram WebView clipboard может
  // быть недоступен — тогда показываем ошибку, а адрес остаётся на экране,
  // так что его можно выделить вручную.
  async function handleCopyDepositAddress() {
    const address = depositInfo?.address
    if (!address) return
    setDepositError(null)
    try {
      await navigator.clipboard.writeText(address)
      setCopiedDepositAddress(true)
      window.setTimeout(() => setCopiedDepositAddress(false), 2000)
    } catch {
      setDepositError(t('profile:deposit.error.copyFailed'))
    }
  }

  // Скопировать memo-код: его игрок вставляет в комментарий к переводу.
  async function handleCopyMemoCode() {
    const code = depositInfo?.memoCode
    if (!code) return
    setDepositError(null)
    try {
      await navigator.clipboard.writeText(code)
      setCopiedMemoCode(true)
      window.setTimeout(() => setCopiedMemoCode(false), 2000)
    } catch {
      setDepositError(t('profile:deposit.error.copyFailed'))
    }
  }

  // Открыть перевод в Tonkeeper с предвыбранным токеном ROOT.
  // Deeplink без amount: сумму игрок вводит сам, чтобы кнопка не отправила
  // больше, чем он планировал. jetton — адрес минтера: без него Tonkeeper
  // предложит отправить обычные TON, а они не зачисляются.
  function handleOpenTonkeeper() {
    const address = depositInfo?.address
    if (!address) return
    // URLSearchParams сам кодирует значения: код состоит из латиницы и цифр,
    // но подстрахуемся, если формат кода когда-нибудь расширят.
    const params = new URLSearchParams()
    const master = depositInfo?.jettonMaster
    if (master) params.set('jetton', master)
    // Комментарий к переводу: по нему поллер опознаёт плательщика.
    const code = depositInfo?.memoCode
    if (code) params.set('text', code)
    const query = params.toString()
    window.open(
      `https://app.tonkeeper.com/transfer/${address}${query ? `?${query}` : ''}`,
      '_blank',
      'noopener,noreferrer',
    )
    setTonkeeperOpened(true)
  }

  // P1-4: обновить историю поступлений. Поллер зачисляет переводы раз в
  // ~30 секунд, поэтому после отправки ROOT игроку нужна ручная перечитка.
  async function handleRefreshDeposits() {
    setRefreshingDeposits(true)
    setDepositError(null)
    try {
      const data = await listMyDeposits(20, 0)
      setDeposits(data.deposits)
    } catch (err) {
      setDepositError((err as Error).message)
    } finally {
      setRefreshingDeposits(false)
    }
  }

  // Sprint Referral R-7: поделиться реферальной ссылкой. Ссылку собирает
  // бэкенд (GET /me/referral) — имя бота фронт не знает. В Telegram открываем
  // штатный шер-диалог (openTelegramLink), вне WebApp — новую вкладку.
  function handleShareReferral() {
    const url = referralInfo?.shareLink
    if (!url) return
    const text = t('profile:referral.shareText')
    const shareUrl = `https://t.me/share/url?url=${encodeURIComponent(url)}&text=${encodeURIComponent(text)}`
    setReferralError(null)
    try {
      // telegram.d.ts не описывает openTelegramLink — сужаем тип локально,
      // как это сделано для openInvoice в handleBuyGas.
      const telegramWebApp = window.Telegram?.WebApp as
        | { openTelegramLink?: (link: string) => void }
        | undefined
      if (telegramWebApp?.openTelegramLink) {
        telegramWebApp.openTelegramLink(shareUrl)
        return
      }
      window.open(shareUrl, '_blank')
    } catch {
      setReferralError(t('profile:referral.error'))
    }
  }

  return (
    <section className="inventory">
      <p className="eyebrow">{t('profile:header.eyebrow')}</p>
      <h2>{t('profile:header.title')}</h2>

      <label>
        {t('profile:language.title')}
        <select
          className="profile-input"
          value={currentLanguage}
          onChange={(e) => void i18n.changeLanguage(e.target.value)}
        >
          <option value="ru">{t('profile:language.ru')}</option>
          <option value="en">{t('profile:language.en')}</option>
          <option value="zh">{t('profile:language.zh')}</option>
        </select>
      </label>

      <div className="gas-block">
        <h3>{t('profile:gas.title')}</h3>
        <p>
          {t('profile:gas.balanceLabel')} <b>{gasBalance ?? t('profile:gas.emptyValue')}</b>
        </p>
        {gasError && <p className="repair-error">{gasError}</p>}
        {gasNotice && <p className="mission-success-card">{gasNotice}</p>}
        {GAS_PACKS.map((pack) => (
          <button
            key={pack.amount}
            type="button"
            className="primary-button"
            disabled={buyingGas}
            onClick={() => handleBuyGas(pack.amount)}
          >
            {t(pack.labelKey)}
          </button>
        ))}
        {buyingGas && <p>{t('profile:gas.buying')}</p>}
      </div>

      <div className="gas-block">
        <h3>{t('profile:tonWallet.title')}</h3>
        {savedAddress ? (
          <>
            <p>
              {t('profile:tonWallet.addressLabel')} <b>{savedAddress}</b>
            </p>
            <button
              type="button"
              className="primary-button"
              disabled={savingTonWallet}
              onClick={handleDeleteTonWallet}
            >
              {savingTonWallet
                ? t('profile:tonWallet.deleting')
                : t('profile:tonWallet.delete')}
            </button>
          </>
        ) : (
          <>
            <label>
              {t('profile:tonWallet.inputLabel')}
              <input
                className="profile-input"
                type="text"
                value={tonWalletDraft}
                placeholder={t('profile:tonWallet.inputPlaceholder')}
                autoComplete="off"
                onChange={(e) => setTonWalletDraft(e.target.value)}
              />
            </label>
            <button
              type="button"
              className="primary-button"
              disabled={savingTonWallet || tonWalletDraft.trim() === ''}
              onClick={handleSaveTonWallet}
            >
              {savingTonWallet
                ? t('profile:tonWallet.saving')
                : t('profile:tonWallet.save')}
            </button>
          </>
        )}
        {tonWalletError && <p className="repair-error">{tonWalletError}</p>}
        {tonWalletNotice && (
          <p className="mission-success-card">{tonWalletNotice}</p>
        )}
      </div>

      <div className="gas-block">
        <h3>{t('profile:deposit.title')}</h3>
        {depositLoading ? (
          <p>{t('common:loading')}</p>
        ) : depositInfo?.enabled && depositInfo.address ? (
          <>
            <p>{t('profile:deposit.addressLabel')}</p>
            <p>
              <code style={{ wordBreak: 'break-all' }}>
                {depositInfo.address}
              </code>
            </p>
            {/* Код стоит сразу после адреса: это второй обязательный элемент
                перевода, без него платёж не опознается. */}
            {depositInfo.memoCode ? (
              <>
                <p>{t('profile:deposit.memoLabel')}</p>
                <p>
                  <code style={{ wordBreak: 'break-all' }}>
                    {depositInfo.memoCode}
                  </code>
                </p>
              </>
            ) : null}
            <button
              type="button"
              className="primary-button"
              onClick={handleCopyDepositAddress}
            >
              {copiedDepositAddress
                ? t('profile:deposit.copied')
                : t('profile:deposit.copy')}
            </button>
            {depositInfo.memoCode ? (
              <button
                type="button"
                className="primary-button"
                onClick={handleCopyMemoCode}
              >
                {copiedMemoCode
                  ? t('profile:deposit.memoCopied')
                  : t('profile:deposit.memoCopy')}
              </button>
            ) : null}
            {/* Кнопка только при известном минтере: без параметра jetton
                Tonkeeper откроет перевод обычных TON, а они не зачисляются. */}
            {depositInfo.jettonMaster ? (
              <button
                type="button"
                className="primary-button"
                onClick={handleOpenTonkeeper}
              >
                {t('profile:deposit.openInTonkeeper')}
              </button>
            ) : null}
            {tonkeeperOpened ? (
              <p className="admin-muted">
                {t('profile:deposit.tonkeeperCheck')}
              </p>
            ) : null}
            <p className="admin-muted">
              {t('profile:deposit.minHint', {
                amount: depositInfo.minAmountRoot,
              })}
            </p>
            <p className="admin-muted">{t('profile:deposit.networkHint')}</p>
            {depositInfo.memoCode ? (
              <p className="admin-muted">{t('profile:deposit.memoHint')}</p>
            ) : null}
            <p className="admin-muted">
              {savedAddress
                ? t('profile:deposit.fallbackLinked')
                : t('profile:deposit.fallbackUnlinked')}
            </p>
          </>
        ) : (
          <p className="admin-muted">{t('profile:deposit.disabled')}</p>
        )}
        {depositError && <p className="repair-error">{depositError}</p>}

        <h4>{t('profile:depositHistory.title')}</h4>
        <button
          type="button"
          className="primary-button"
          disabled={refreshingDeposits}
          onClick={handleRefreshDeposits}
        >
          {refreshingDeposits
            ? t('profile:depositHistory.refreshing')
            : t('profile:depositHistory.refresh')}
        </button>
        {deposits.length === 0 ? (
          <p>{t('profile:depositHistory.empty')}</p>
        ) : (
          <ul>
            {deposits.map((item) => {
              const statusLabel =
                (
                  {
                    pending: t('profile:depositStatus.pending'),
                    confirmed: t('profile:depositStatus.confirmed'),
                    rejected: t('profile:depositStatus.rejected'),
                  } as Record<string, string>
                )[item.status] ?? t('profile:depositStatus.pending')
              const createdAt = item.createdAt
                ? new Date(item.createdAt).toLocaleString()
                : '—'
              return (
                <li key={item.id}>
                  <p>
                    {t('profile:depositHistory.summary', {
                      amount: formatRootFromNano(item.amountNano),
                    })}
                    <br />
                    {t('profile:applications.statusLabel')}{' '}
                    <b>{statusLabel}</b>
                    {t('profile:applications.separator')}
                    {createdAt}
                  </p>
                </li>
              )
            })}
          </ul>
        )}
      </div>

      <div className="gas-block">
        <h3>{t('profile:withdrawal.title')}</h3>
        {savedAddress === null ? (
          <p className="admin-muted">{t('profile:withdrawal.noAddressHint')}</p>
        ) : (
          <>
            <label>
              {t('profile:withdrawal.amountLabel')}
              <input
                className="profile-input"
                type="text"
                value={withdrawAmount}
                placeholder={t('profile:withdrawal.amountPlaceholder')}
                autoComplete="off"
                onChange={(e) => setWithdrawAmount(e.target.value)}
              />
            </label>
            <p>
              {t('profile:withdrawal.toAddressLabel')} <b>{savedAddress}</b>
            </p>
            <button
              type="button"
              className="primary-button"
              disabled={submittingWithdrawal || withdrawAmount.trim() === ''}
              onClick={handleSubmitWithdrawal}
            >
              {submittingWithdrawal
                ? t('profile:withdrawal.submitting')
                : t('profile:withdrawal.submit')}
            </button>
          </>
        )}
        {withdrawError && <p className="repair-error">{withdrawError}</p>}
        {withdrawNotice && (
          <p className="mission-success-card">{withdrawNotice}</p>
        )}

        <h4>{t('profile:applications.title')}</h4>
        {withdrawalsLoading ? (
          <p>{t('common:loading')}</p>
        ) : withdrawals.length === 0 ? (
          <p>{t('profile:applications.empty')}</p>
        ) : (
          <ul>
            {withdrawals.map((item) => {
              const statusLabel =
                (
                  {
                    pending: t('profile:status.pending'),
                    approved: t('profile:status.approved'),
                    processing: t('profile:status.processing'),
                    confirmed: t('profile:status.confirmed'),
                    rejected: t('profile:status.rejected'),
                    failed: t('profile:status.failed'),
                  } as Record<string, string>
                )[item.status] ?? t('profile:status.fallback')
              const createdAt = item.createdAt
                ? new Date(item.createdAt).toLocaleString()
                : '—'
              return (
                <li key={item.withdrawalId}>
                  <p>
                    {t('profile:applications.summary', {
                      amount: formatRootFromNano(
                        item.amountRootNano ?? item.amountRoot * NANO_PER_ROOT,
                      ),
                      address: item.toAddress.slice(0, 12),
                    })}
                    <br />
                    {t('profile:applications.statusLabel')}{' '}
                    <b>{statusLabel}</b>
                    {t('profile:applications.separator')}
                    {createdAt}
                  </p>
                  {(item.status === 'rejected' || item.status === 'failed') &&
                    item.reason && (
                      <p className="repair-error">
                        {t('profile:applications.reasonPrefix')}
                        {item.reason}
                      </p>
                    )}
                </li>
              )
            })}
          </ul>
        )}
      </div>

      {referralInfo?.enabled && (
        <div className="gas-block">
          <h3>{t('profile:referral.title')}</h3>
          <p>{t('profile:referral.description')}</p>
          {referralInfo.shareLink ? (
            <button
              type="button"
              className="primary-button"
              onClick={handleShareReferral}
            >
              {t('profile:referral.shareButton')}
            </button>
          ) : (
            <p className="admin-muted">{t('profile:referral.disabled')}</p>
          )}
          {referralError && <p className="repair-error">{referralError}</p>}
        </div>
      )}

      {loading && <p>{t('common:loading')}</p>}
      <ErrorWithCode message={error} className="repair-error" />

      {!loading && profile && (
        <div className="profile-form">
          <p>
            {t('profile:form.playerLabel')} <b>{profile.nickname}</b>
          </p>

          <label>
            {t('profile:form.countryLabel')}
            <select
              className="profile-input"
              value={draft.country}
              disabled={countryLocked}
              onChange={(e) => setDraft({ ...draft, country: e.target.value })}
            >
              <option value="">{t('profile:form.countryNotSpecified')}</option>
              {COUNTRY_OPTIONS.map((option) => (
                <option key={option.value} value={option.value}>
                  {t(`profile:country.${option.value}`, { defaultValue: option.label })}
                </option>
              ))}
            </select>
            {countryLocked && (
              <small>
                {t('profile:form.countryLockedHint')}
              </small>
            )}
          </label>

          <label>
            {t('profile:form.genderLabel')}
            <select
              className="profile-input"
              value={draft.gender}
              onChange={(e) => setDraft({ ...draft, gender: e.target.value })}
            >
              <option value="">{t('profile:form.genderNotSpecified')}</option>
              {GENDER_OPTIONS.map((option) => (
                <option key={option.value} value={option.value}>
                  {t(option.labelKey)}
                </option>
              ))}
            </select>
          </label>

          <label>
            {t('profile:form.ageLabel')}
            <input
              className="profile-input"
              type="number"
              min={0}
              max={120}
              value={draft.age}
              onChange={(e) => setDraft({ ...draft, age: e.target.value })}
            />
          </label>

          <button
            type="button"
            className="primary-button"
            disabled={!isDirty() || saving}
            onClick={handleSave}
          >
            {saving ? t('profile:form.saving') : t('profile:form.save')}
          </button>

          <button type="button" onClick={handleCancel}>
            {t('common:cancel')}
          </button>
        </div>
      )}

      <button
        className="back-button"
        onClick={() => onScreenChange('terminal')}
      >
        {t('common:backToContour')}
      </button>
    </section>
  )
}