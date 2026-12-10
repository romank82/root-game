#!/usr/bin/env node
/**
 * Скопировать standalone-бандл TON Connect UI в site/tonconnect-ui.js.
 *
 * Зачем скрипт, а не `cp node_modules/@tonconnect/ui/dist/...` в deploy.sh:
 * на сервере зависимости ставит pnpm, и он НЕ кладёт транзитивные пакеты в
 * корень node_modules. `@tonconnect/ui` — зависимость `@tonconnect/ui-react`,
 * поэтому прямого пути нет, и деплой падал на `cp: cannot stat`.
 *
 * Локально (npm/hoisted) файл лежит прямо в node_modules, на сервере — в
 * .pnpm/@tonconnect+ui@5.0.4/node_modules/@tonconnect/ui. Ищем оба варианта
 * плюс промежуточный случай вложенной установки.
 *
 * Бандл в репозитории не хранится (518 КБ) — он всегда берётся из
 * установленных зависимостей, поэтому обновляется вместе с пакетом.
 *
 * Запуск: node deploy/copy-tonconnect-ui.mjs
 */
import { copyFileSync, existsSync, readdirSync, statSync } from 'node:fs'
import { createRequire } from 'node:module'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const HERE = dirname(fileURLToPath(import.meta.url))
const ROOT = resolve(HERE, '..')
const NODE_MODULES = join(ROOT, 'node_modules')
const TARGET = join(ROOT, 'site', 'tonconnect-ui.js')
const BUNDLE = 'dist/tonconnect-ui.min.js'

/** Версия из имени каталога .pnpm: @tonconnect+ui@5.0.4 → [5,0,4]. */
function versionParts(name) {
  const match = name.match(/@(\d+)\.(\d+)\.(\d+)/)
  if (!match) return [0, 0, 0]
  return [Number(match[1]), Number(match[2]), Number(match[3])]
}

function compareVersions(a, b) {
  for (let i = 0; i < 3; i += 1) {
    if (a[i] !== b[i]) return a[i] - b[i]
  }
  return 0
}

/**
 * Все места, где может лежать бандл. Порядок — от самого вероятного:
 * сначала hoisted-установка, потом pnpm-хранилище (по убыванию версии),
 * потом вложенная установка внутри ui-react.
 */
function candidates() {
  const found = []

  found.push(join(NODE_MODULES, '@tonconnect/ui', BUNDLE))
  found.push(
    join(NODE_MODULES, '@tonconnect/ui-react/node_modules/@tonconnect/ui', BUNDLE),
  )

  // pnpm: node_modules/.pnpm/@tonconnect+ui@X.Y.Z/node_modules/@tonconnect/ui
  const pnpmStore = join(NODE_MODULES, '.pnpm')
  if (existsSync(pnpmStore)) {
    const entries = readdirSync(pnpmStore).filter((name) =>
      name.startsWith('@tonconnect+ui@'),
    )
    entries.sort((a, b) => compareVersions(versionParts(b), versionParts(a)))
    for (const entry of entries) {
      found.push(
        join(pnpmStore, entry, 'node_modules/@tonconnect/ui', BUNDLE),
      )
    }
  }

  return found
}

/** Последняя попытка: спросить у Node, где лежит пакет. */
function resolveViaNode() {
  try {
    const require = createRequire(join(ROOT, 'package.json'))
    const packageJson = require.resolve('@tonconnect/ui/package.json')
    return join(dirname(packageJson), BUNDLE)
  } catch {
    return null
  }
}

function main() {
  const tried = candidates()
  const viaNode = resolveViaNode()
  if (viaNode) tried.push(viaNode)

  const source = tried.find((path) => existsSync(path))
  if (!source) {
    console.error(
      'ОШИБКА: не найден бандл TON Connect UI (dist/tonconnect-ui.min.js).',
    )
    console.error('Искали в:')
    for (const path of tried) console.error(`  - ${path}`)
    console.error(
      '\nПроверьте, что зависимости установлены (pnpm install / npm install).',
    )
    process.exit(1)
  }

  copyFileSync(source, TARGET)
  const size = statSync(TARGET).size
  const kilobytes = Math.round(size / 1024)
  console.log(`[tonconnect] ${source}`)
  console.log(`[tonconnect] → site/tonconnect-ui.js (${kilobytes} КБ)`)
}

main()
