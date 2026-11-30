import { toNano } from '@ton/core'
import {
  TonConnectUIProvider,
  useTonConnectUI,
  useTonWallet,
} from '@tonconnect/ui-react'
import { useCallback, useMemo, useState } from 'react'
import type { PayoutBatch } from '../../api/adminApi'
import { formatRootFromNano } from '../../utils/formatRoot'
import { buildTransferPayload } from '../../utils/jettonTransfer'

// Манифест — визитка приложения для Tonkeeper, лежит в public/ и отдаётся
// с корня сайта. Без него кошелёк откажется подписывать.
//
// В dev домен другой (localhost), а Tonkeeper обязан скачать манифест,
// поэтому в разработке берём прод-адрес.
// Абсолютный URL обязателен: кошелёк загружает манифест из своего вебвью, и
// относительный путь он резолвит в СВОЙ домен — отсюда «Failed to load
// Manifest: 404». Домен берём текущий (prod — himeraprotocol.pro).
const MANIFEST_URL = `${window.location.origin}/tonconnect-manifest.json`

// Сколько прикладывать к переводу, если тарифы сети получить не удалось.
// В норме сумма приходит с бэкенда (batch.transferFee) и считается по
// актуальным конфигам блокчейна. Аварийное значение держим равным
// backend ton_fees.FALLBACK_ATTACHED_VALUE: два контракта (старый testnet и
// новый mainnet) требуют разного — старый около 0.041 TON, новый 0.0021 TON,
// поэтому запас берём по старшему требованию.
const FALLBACK_TRANSFER_TON = '0.06'

// Больше кошелёк не соберёт в одну транзакцию.
const MAX_TRANSFERS_PER_REQUEST = 255

/** Провайдер TON Connect: useTonConnectUI работает только внутри него. */
export function PayoutTonConnectProvider({
  children,
}: {
  children: React.ReactNode
}) {
  return (
    <TonConnectUIProvider manifestUrl={MANIFEST_URL}>
      {children}
    </TonConnectUIProvider>
  )
}

/** Кнопка подключения/отключения кошелька + короткий адрес. */
export function WalletConnectButton() {
  const [tonConnectUI] = useTonConnectUI()
  const wallet = useTonWallet()
  const address = wallet?.account?.address

  if (wallet && address) {
    return (
      <div style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
        <span
          style={{
            fontFamily: '"IBM Plex Mono", monospace',
            fontSize: '11px',
            color: '#8affc1',
          }}
          title={address}
        >
          {address.slice(0, 6)}…{address.slice(-4)}
        </span>
        <button
          className="admin-secondary"
          onClick={() => void tonConnectUI.disconnect()}
        >
          Отключить
        </button>
      </div>
    )
  }

  return (
    <button
      className="admin-secondary"
      onClick={() => void tonConnectUI.openModal()}
    >
      Подключить кошелёк
    </button>
  )
}

/**
 * Кнопка «Оплатить батч»: просит кошелёк подписать пачку jetton-переводов.
 *
 * Важно: переводим не на адрес игрока, а на его jetton-wallet — только он
 * умеет принимать ROOT. Адрес приходит с бэкенда в item.jettonWallet.
 *
 * ВАЖНО: transfer уходит на СОБСТВЕННЫЙ jetton-кошелёк (senderJettonWallet),
 * а получатель указан внутри payload. Отправка на jetton-кошелёк получателя
 * приводит к bounce: у нового игрока такого кошелька ещё нет.
 */
export function PayBatchButton({
  batch,
  disabled,
  onSigned,
  onError,
}: {
  batch: PayoutBatch
  disabled?: boolean
  onSigned: (boc: string) => void
  onError: (message: string) => void
}) {
  const [tonConnectUI] = useTonConnectUI()
  const wallet = useTonWallet()
  const [signing, setSigning] = useState(false)

  const items = useMemo(() => batch.items ?? [], [batch.items])
  const senderJettonWallet = batch.senderJettonWallet
  const totalNano = useMemo(
    () => items.reduce((sum, item) => sum + item.amountRootNano, 0),
    [items],
  )

  // Сумма TON на один перевод: с бэкенда (по тарифам сети) либо запас.
  // Недобор здесь = контракт отклонит перевод (not_enough_gas), поэтому
  // fallback намеренно больше расчётного минимума.
  const perTransferTon = useMemo(() => {
    const fromServer = batch.transferFee?.amountTon
    return fromServer && fromServer !== '0' ? fromServer : FALLBACK_TRANSFER_TON
  }, [batch.transferFee?.amountTon])

  const feeIsEstimated = !batch.transferFee?.amountTon

  const handlePay = useCallback(async () => {
    if (!wallet) {
      onError('Сначала подключите кошелёк.')
      return
    }
    if (items.length === 0) {
      onError('В батче нет заявок.')
      return
    }
    if (items.length > MAX_TRANSFERS_PER_REQUEST) {
      onError(
        `Слишком много переводов (${items.length}), максимум ${MAX_TRANSFERS_PER_REQUEST}.`,
      )
      return
    }
    const missingQuery = items.filter((item) => !item.queryId)
    if (missingQuery.length > 0) {
      onError(
        `У ${missingQuery.length} заявок нет query_id — батч сформирован некорректно.`,
      )
      return
    }
    const missingWallet = items.filter((item) => !item.jettonWallet)
    if (missingWallet.length > 0) {
      onError(
        `Бэкенд не вернул jetton-wallet для ${missingWallet.length} заявок — оплата невозможна.`,
      )
      return
    }

    // Адрес ОТПРАВКИ — jetton-кошелёк владельца (свой), получатель внутри
    // payload. По TEP-74 transfer уходит на свой jetton-кошелёк; если
    // отправить его на jetton-кошелёк получателя, тот чаще всего не
    // существует, сообщение отбивается (bounce) и деньги не доходят.
    const senderWallet = senderJettonWallet
    if (!senderWallet) {
      onError(
        'Бэкенд не вернул jetton-wallet кошелька выплат — оплата невозможна.',
      )
      return
    }

    setSigning(true)
    try {
      // destination в payload — адрес ВЛАДЕЛЬЦА (игрока), не jetton-кошелёк.
      const messages = items.map((item) => ({
        address: senderWallet,
        amount: toNano(perTransferTon).toString(),
        payload: buildTransferPayload(
          item.amountRootNano,
          item.toAddress,
          item.queryId as string,
          // Сдача (остаток приложенных TON) возвращается на кошелёк выплат.
          // Адрес отправителя берём свой же jetton-кошелёк — но нужен адрес
          // ВЛАДЕЛЬЦА кошелька выплат, он приходит с бэкенда отдельным полем.
          batch.payoutWallet ?? null,
        ),
      }))

      const result = await tonConnectUI.sendTransaction({
        validUntil: Math.floor(Date.now() / 1000) + 300, // 5 минут
        messages,
      })

      if (!result?.boc) {
        onError('Кошелёк не вернул подписанное сообщение.')
        return
      }
      onSigned(result.boc)
    } catch (error) {
      // Пользователь мог закрыть окно — это не сбой системы, но причину
      // показать надо.
      onError(
        error instanceof Error
          ? error.message
          : 'Подпись отменена или кошелёк вернул ошибку.',
      )
    } finally {
      setSigning(false)
    }
  }, [wallet, items, tonConnectUI, onSigned, onError, perTransferTon])

  const label = signing
    ? 'Ожидание подписи…'
    : `Оплатить батч (${items.length}) · ${formatRootFromNano(totalNano)} ROOT`

  // Комиссия сети — деньги владельца, не игрока. Показываем до подписи,
  // чтобы сумма в окне кошелька не была сюрпризом.
  const totalTonFee = batch.transferFee?.totalTon
  const feeNote = feeIsEstimated
    ? `Тарифы сети недоступны — прикладываем запас ${perTransferTon} TON на перевод.`
    : `${perTransferTon} TON × ${items.length} = ${totalTonFee} TON комиссии сети`

  return (
    <span style={{ display: 'inline-flex', flexDirection: 'column', gap: 4 }}>
      <button
        className="admin-primary"
        onClick={() => void handlePay()}
        disabled={disabled || signing || !wallet || items.length === 0}
        title={!wallet ? 'Подключите кошелёк, чтобы оплатить батч' : undefined}
      >
        {label}
      </button>
      <span
        className="admin-muted"
        style={{
          fontSize: 11,
          // Предупреждение о запасе — цветом внимания, обычная смета — серым.
          color: feeIsEstimated ? '#ffd479' : undefined,
        }}
      >
        {feeNote}
      </span>
    </span>
  )
}
