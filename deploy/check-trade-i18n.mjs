#!/usr/bin/env node
/**
 * Проверка локалей торговли: все ключи, которые использует экран продавца,
 * есть в ru, en и zh.
 *
 * Зачем: i18next при отсутствии ключа отдаёт саму строку
 * «transfer:trade.xxx», и это видно в интерфейсе как мусор. Код пишется на
 * русском, а en и zh добавляются отдельно — забыть легко.
 *
 * Что проверяет:
 *   1. Каждый t('transfer:...') из исходников есть во всех трёх языках.
 *   2. Динамические ключи вида t(`transfer:trade.status.${x}`) — по списку
 *      известных значений (иначе проверка их не увидит).
 *   3. Ключи в локалях, которые нигде не используются — предупреждение
 *      (не ошибка: могут пригодиться позже).
 *
 * Запуск: node deploy/check-trade-i18n.mjs
 */
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { dirname, join, resolve } from 'node:path'

const HERE = dirname(fileURLToPath(import.meta.url))
const ROOT = resolve(HERE, '..')
const LOCALES = join(ROOT, 'src', 'locales')
const LANGUAGES = ['ru', 'en', 'zh']

const SOURCES = [
  join(ROOT, 'src', 'components', 'screens', 'TradeSellerPanel.tsx'),
  join(ROOT, 'src', 'components', 'screens', 'TransferScreen.tsx'),
]

/** Статические ключи: t('transfer:header.title'). */
const STATIC_KEY = /t\(\s*['"]([a-zA-Z0-9_]+):([a-zA-Z0-9_.]+)['"]/g

/**
 * Динамические ключи: t(`transfer:trade.status.${offer.status}`).
 * Для них перечисляем возможные значения — иначе проверка их пропустит.
 */
const DYNAMIC_KEYS = {
  'transfer:trade.status.': ['open', 'reserved', 'completed', 'cancelled', 'expired'],
}
const DYNAMIC_KEY = /t\(\s*`([a-zA-Z0-9_]+:[a-zA-Z0-9_.]*)\$\{/g

function lookup(data, dotted) {
  let node = data
  for (const part of dotted.split('.')) {
    if (node === null || typeof node !== 'object' || !(part in node)) {
      return undefined
    }
    node = node[part]
  }
  return node
}

function collectUsedKeys() {
  const used = new Set()

  for (const file of SOURCES) {
    let text
    try {
      text = readFileSync(file, 'utf8')
    } catch {
      console.error(`ОШИБКА: не прочитать ${file}`)
      process.exit(1)
    }

    for (const [, namespace, key] of text.matchAll(STATIC_KEY)) {
      if (namespace === 'transfer') used.add(key)
    }

    for (const [, prefix] of text.matchAll(DYNAMIC_KEY)) {
      const [namespace, rest] = prefix.split(':')
      if (namespace !== 'transfer') continue
      const variants = DYNAMIC_KEYS[prefix]
      if (!variants) {
        console.error(
          `ОШИБКА: динамический ключ без списка значений: ${prefix}`,
        )
        console.error(
          '  Добавьте его в DYNAMIC_KEYS этого скрипта, иначе проверка пропустит опечатки.',
        )
        process.exit(1)
      }
      for (const variant of variants) {
        used.add(`${rest}${variant}`)
      }
    }
  }

  return used
}

function flatten(node, prefix = '') {
  const keys = []
  for (const [key, value] of Object.entries(node)) {
    const path = prefix ? `${prefix}.${key}` : key
    if (value !== null && typeof value === 'object') {
      keys.push(...flatten(value, path))
    } else {
      keys.push(path)
    }
  }
  return keys
}

function main() {
  const used = collectUsedKeys()
  console.log(`используется ключей transfer: ${used.size}`)

  let problems = 0
  const localeData = {}

  for (const lang of LANGUAGES) {
    const path = join(LOCALES, lang, 'transfer.json')
    const data = JSON.parse(readFileSync(path, 'utf8'))
    localeData[lang] = data

    const missing = [...used].filter((key) => lookup(data, key) === undefined)
    if (missing.length > 0) {
      problems += missing.length
      console.log(`  ${lang}: ОТСУТСТВУЮТ ${missing.length}`)
      for (const key of missing.sort()) console.log(`    - ${key}`)
    } else {
      console.log(`  ${lang}: все ключи на месте`)
    }
  }

  // Обратная проверка: ключи торговли, которых нет в коде.
  const tradeKeys = flatten(localeData.ru.trade ?? {}).map((k) => `trade.${k}`)
  const unused = tradeKeys.filter((key) => !used.has(key))
  if (unused.length > 0) {
    console.log(`  не используются в коде: ${unused.sort().join(', ')}`)
  }

  if (problems > 0) {
    console.error(`\nОШИБКА: пропущено переводов: ${problems}`)
    process.exit(1)
  }

  console.log('\nЛокали торговли согласованы.')
}

main()
