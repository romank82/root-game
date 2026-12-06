#!/usr/bin/env node
/**
 * npm-хук postbuild: на сервере доделывает деплой после сборки.
 *
 * Зачем. Обновление на сервере делают тремя командами: git pull →
 * npm run build → cp dist. Отдельный deploy.sh при этом не запускается, а
 * значит не применяются миграции, не ставится юнит поллера депозитов и не
 * перезапускаются сервисы. Внешне всё «успешно», но новая версия не работает.
 *
 * postbuild — единственный хук, который npm вызывает сам после `build`,
 * поэтому деплой цепляем сюда.
 *
 * Где срабатывает. Только когда APP_ENV=production в backend/.env, то есть на
 * сервере. Локальная разработка (APP_ENV=development) не затрагивается:
 * хук молча выходит.
 *
 * Защита от рекурсии. deploy.sh сам вызывает сборку, а сборка — этот хук.
 * Флаг DEPLOY_IN_PROGRESS (его ставит deploy.sh) означает «мы уже внутри
 * деплоя, второй круг не нужен».
 *
 * Переопределение: DEPLOY_ON_BUILD=1 запускает деплой принудительно,
 * DEPLOY_ON_BUILD=0 — отключает.
 */
import { spawnSync } from 'node:child_process'
import { existsSync, readFileSync } from 'node:fs'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const here = dirname(fileURLToPath(import.meta.url))
const repoRoot = resolve(here, '..')

/** Значение переменной из .env-файла (последнее вхождение побеждает). */
function readEnvValue(file, key) {
  if (!existsSync(file)) return undefined
  const lines = readFileSync(file, 'utf8').split(/\r?\n/)
  let value
  for (const line of lines) {
    const match = line.match(/^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$/)
    if (!match || match[1] !== key) continue
    value = match[2].trim().replace(/^["']|["']$/g, '')
  }
  return value
}

function skip(message) {
  console.log(`[postbuild] ${message}`)
  process.exit(0)
}

// 1. Уже внутри deploy.sh — не начинаем деплой заново.
if (process.env.DEPLOY_IN_PROGRESS === '1') {
  skip('внутри deploy.sh — деплой не дублируем')
}

// 2. Явное управление.
const override = process.env.DEPLOY_ON_BUILD
if (override === '0') skip('DEPLOY_ON_BUILD=0 — деплой отключён')
if (override !== '1') {
  // 3. Автоопределение сервера: только production.
  const appEnv = readEnvValue(join(repoRoot, 'backend', '.env'), 'APP_ENV')
  if (appEnv !== 'production') {
    skip(`APP_ENV=${appEnv ?? '(не задан)'} — локальная сборка, деплой не нужен`)
  }
}

const script = join(repoRoot, 'deploy', 'deploy.sh')
if (!existsSync(script)) {
  skip('deploy/deploy.sh не найден — нечего запускать')
}

console.log('[postbuild] сервер production: доделываю деплой (deploy/deploy.sh)')

// DEPLOY_SKIP_BUILD: dist/ уже собран этим же `npm run build`.
// DEPLOY_NONINTERACTIVE: sudo -n, иначе сборка повиснет на пароле.
const result = spawnSync('sh', [script], {
  cwd: repoRoot,
  stdio: 'inherit',
  env: {
    ...process.env,
    DEPLOY_SKIP_BUILD: '1',
    DEPLOY_NONINTERACTIVE: '1',
  },
})

if (result.error) {
  console.error(`[postbuild] не удалось запустить deploy.sh: ${result.error.message}`)
  process.exit(1)
}
if (result.status !== 0) {
  console.error(
    `[postbuild] deploy.sh завершился с кодом ${result.status}: сборка есть, но деплой не применён`,
  )
  process.exit(result.status ?? 1)
}

console.log('[postbuild] деплой применён')
