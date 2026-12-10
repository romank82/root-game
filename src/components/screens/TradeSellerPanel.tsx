/**
 * Экран продавца: выставить ROOT на продажу за TON.
 *
 * Почему отдельный компонент, а не вкладка внутри TransferScreen: у продажи
 * своя логика (эскроу, лимиты, ссылка, отмена) и свои ошибки. Встраивается
 * в TransferScreen как переключатель режимов «Перевести / Продать».
 *
 * Ключевое: ROOT уходит в эскроу В МОМЕНТ создания заявки, а не при продаже.
 * Поэтому после успешного создания вызывается onBalanceChange — иначе игрок
 * видел бы старый баланс и не понимал, куда делись токены.
 */
import { useCallback, useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import {
  cancelOffer,
  createOffer,
  getTradeConfig,
  listMyOffers,
  offerLink,
  type TradeOffer,
} from '../../api/tradeApi'
import { ErrorWithCode } from '../ErrorWithCode'
import { formatRootFromNano, rootToNano } from '../../utils/formatRoot'

interface TradeSellerPanelProps {
  /** Доступно в наноROOT — для проверки «хватает ли». */
  rootBalanceNano?: number | null
  /** Обновить баланс после создания/отмены заявки (эскроу двигает его). */
  onBalanceChange?: () => void
}

const NANO_PER_TON = 1_000_000_000

export function TradeSellerPanel({
  rootBalanceNano,
  onBalanceChange,
}: TradeSellerPanelProps) {
  const { t } = useTranslation(['transfer', 'common'])

  const [enabled, setEnabled] = useState<boolean | null>(null)
  const [offers, setOffers] = useState<TradeOffer[]>([])
  const [amount, setAmount] = useState('')
  const [price, setPrice] = useState('')
  const [creating, setCreating] = useState(false)
  const [cancelling, setCancelling] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [copied, setCopied] = useState<string | null>(null)
  const [gasPercent, setGasPercent] = useState<number>(0)

  /**
   * Сколько газа уйдёт за эту заявку — считаем на клиенте, чтобы продавец
   * видел цифру до нажатия кнопки. Сервер пришлёт точное значение в ответе,
   * но узнавать о нехватке газа из ошибки 402 — плохой опыт.
   *
   * Формула повторяет compute_gas_fee на бэкенде: процент от числа ROOT.
   */
  const gasPreview = (() => {
    if (gasPercent <= 0) return null
    const parsed = parseFloat(amount.replace(',', '.'))
    if (!Number.isFinite(parsed) || parsed <= 0) return null
    const fee = (parsed * gasPercent) / 100
    return fee.toFixed(4).replace(/\.?0+$/, '')
  })()

  const refresh = useCallback(async () => {
    try {
      const list = await listMyOffers()
      setOffers(list)
    } catch {
      // Список не критичен: форма работает и без него.
    }
  }, [])

  useEffect(() => {
    let cancelled = false
    getTradeConfig()
      .then((config) => {
        if (!cancelled) {
          setEnabled(config.enabled)
          setGasPercent(config.gasFeePercent ?? 0)
        }
      })
      .catch(() => {
        if (!cancelled) setEnabled(false)
      })
    void refresh()
    return () => {
      cancelled = true
    }
  }, [refresh])

  async function handleCreate() {
    if (creating) return
    setError(null)
    setNotice(null)

    const amountValue = parseFloat(amount.replace(',', '.'))
    const priceValue = parseFloat(price.replace(',', '.'))

    if (!Number.isFinite(amountValue) || amountValue <= 0) {
      setError(t('transfer:trade.errors.amountPositive'))
      return
    }
    if (!Number.isFinite(priceValue) || priceValue <= 0) {
      setError(t('transfer:trade.errors.pricePositive'))
      return
    }

    const amountNano = rootToNano(amountValue)
    const priceNano = Math.round(priceValue * NANO_PER_TON)
    if (amountNano <= 0 || priceNano <= 0) {
      setError(t('transfer:trade.errors.amountPositive'))
      return
    }
    if (rootBalanceNano != null && amountNano > rootBalanceNano) {
      setError(t('transfer:trade.errors.insufficient'))
      return
    }

    setCreating(true)
    try {
      const offer = await createOffer(amountNano, priceNano)
      setAmount('')
      setPrice('')
      setNotice(t('transfer:trade.notices.created', { code: offer.code }))
      await refresh()
      onBalanceChange?.()
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setCreating(false)
    }
  }

  async function handleCancel(code: string) {
    if (cancelling) return
    setError(null)
    setNotice(null)
    setCancelling(code)
    try {
      await cancelOffer(code)
      setNotice(t('transfer:trade.notices.cancelled'))
      await refresh()
      onBalanceChange?.()
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setCancelling(null)
    }
  }

  function handleCopy(code: string) {
    const link = offerLink(code)
    const done = () => {
      setCopied(code)
      setTimeout(() => setCopied(null), 1600)
    }
    if (navigator.clipboard?.writeText) {
      navigator.clipboard.writeText(link).then(done).catch(done)
    } else {
      done()
    }
  }

  if (enabled === false) {
    return (
      <div className="trade-panel">
        <p className="trade-disabled">{t('transfer:trade.disabled')}</p>
      </div>
    )
  }

  return (
    <div className="trade-panel">
      <p className="trade-hint">{t('transfer:trade.hint')}</p>

      {gasPreview && (
        <p className="trade-gas" id="trade-gas-preview">
          {t('transfer:trade.gas.preview', {
            amount: gasPreview,
            percent: gasPercent,
          })}
        </p>
      )}

      <label>
        {t('transfer:trade.amountLabel')}
        <input
          type="number"
          min={1}
          value={amount}
          onChange={(e) => {
            setAmount(e.target.value)
            setError(null)
          }}
        />
      </label>

      <label>
        {t('transfer:trade.priceLabel')}
        <input
          type="number"
          min={0}
          step="0.01"
          value={price}
          onChange={(e) => {
            setPrice(e.target.value)
            setError(null)
          }}
        />
      </label>

      <button
        type="button"
        className="primary-button"
        disabled={creating || enabled === null}
        onClick={handleCreate}
      >
        {creating
          ? t('transfer:trade.buttons.creating')
          : t('transfer:trade.buttons.create')}
      </button>

      <ErrorWithCode message={error} className="repair-error" />
      {notice && <p className="mission-success-card">{notice}</p>}

      {offers.length > 0 && (
        <>
          <p className="trade-list-title">{t('transfer:trade.listTitle')}</p>
          {offers.map((offer) => (
            <article className="message-card trade-offer" key={offer.code}>
              <p>
                <b>
                  {formatRootFromNano(offer.amountNano)}{' '}
                  {t('transfer:trade.rootUnit')}
                </b>{' '}
                · {offer.priceTon} TON
              </p>
              <p className="trade-offer-status">
                {t(`transfer:trade.status.${offer.status}`)}
              </p>

              {(offer.status === 'open' || offer.status === 'reserved') && (
                <>
                  <button
                    type="button"
                    onClick={() => handleCopy(offer.code)}
                  >
                    {copied === offer.code
                      ? t('transfer:trade.buttons.copied')
                      : t('transfer:trade.buttons.copyLink')}
                  </button>
                  <button
                    type="button"
                    disabled={cancelling === offer.code}
                    onClick={() => handleCancel(offer.code)}
                  >
                    {cancelling === offer.code
                      ? t('transfer:trade.buttons.cancelling')
                      : t('transfer:trade.buttons.cancel')}
                  </button>
                </>
              )}
            </article>
          ))}
        </>
      )}
    </div>
  )
}
