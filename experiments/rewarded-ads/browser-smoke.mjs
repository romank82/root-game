// Runs against a local Chromium DevTools endpoint and a localhost fixture only.
import assert from 'node:assert/strict'
import { setTimeout as delay } from 'node:timers/promises'

const port = Number(process.argv[2] ?? 9227)
const page = new URL(process.argv[3] ?? 'http://127.0.0.1:4175/')
assert.equal(page.hostname, '127.0.0.1')
assert.equal(page.protocol, 'http:')
const targets = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json()
const target = targets.find(item => item.type === 'page' && item.url.startsWith(page.origin))
assert.ok(target, 'Open the fixture URL in the local test browser')
const socket = new WebSocket(target.webSocketDebuggerUrl)
const pending = new Map()
let serial = 0
socket.addEventListener('message', event => {
  const message = JSON.parse(event.data)
  const promise = pending.get(message.id)
  if (promise) {
    pending.delete(message.id)
    if (message.error) promise.reject(new Error(message.error.message))
    else promise.resolve(message.result)
  }
})
await new Promise((resolve, reject) => {
  socket.addEventListener('open', resolve, { once: true })
  socket.addEventListener('error', reject, { once: true })
})
const command = (method, params = {}) => new Promise((resolve, reject) => {
  const id = ++serial
  pending.set(id, { resolve, reject })
  socket.send(JSON.stringify({ id, method, params }))
})
async function evaluate(expression) {
  const result = await command('Runtime.evaluate', { expression, returnByValue: true })
  if (result.exceptionDetails) throw new Error(result.exceptionDetails.text)
  return result.result.value
}
async function wait(expression, label) {
  for (let i = 0; i < 150; i++) {
    if (await evaluate(expression)) return
    await delay(120)
  }
  throw new Error(`Timed out: ${label} / ${await evaluate('document.body.innerText')}`)
}
const button = label => `Array.from(document.querySelectorAll('button')).find(item => !item.disabled && item.getClientRects().length > 0 && item.textContent.trim() === ${JSON.stringify(label)})`
async function click(label) {
  await wait(`Boolean(${button(label)})`, `button ${label}`)
  await evaluate(`(${button(label)}).click()`)
}
const has = text => `document.body.innerText.includes(${JSON.stringify(text)})`
const status = text => `document.querySelector('#fixture-status')?.textContent === ${JSON.stringify(text)}`
const fullscreen = 'Boolean(document.querySelector(".rewarded-ad--fullscreen")?.getClientRects().length)'
const closeButton = 'Boolean(document.querySelector(".rewarded-ad__close")?.getClientRects().length)'
try {
  await command('Emulation.setDeviceMetricsOverride', { width: 375, height: 812, deviceScaleFactor: 1, mobile: true })

  // Image: fullscreen playback, then only the top-right X after the timer.
  await click('Начать')
  await wait(fullscreen, 'fullscreen image ad')
  await wait('Boolean(document.querySelector(".rewarded-ad__player img")?.naturalWidth)', 'advertisement image loaded')
  assert.equal(await evaluate(`Boolean((${button('Завершить')}))`), false)
  await wait(closeButton, 'close button after image timer')
  await click('×')
  await wait(status('fixture-completed:0'), 'image completion acknowledgement')

  // Video: autoplay to the real end, then its X.
  await click('Проверить видео')
  await click('Начать')
  await wait(fullscreen, 'fullscreen video ad')
  await wait('(document.querySelector(".rewarded-ad__player video")?.readyState ?? 0) >= 2', 'video metadata loaded')
  await wait(closeButton, 'close button after video end')
  await click('×')
  await wait(status('fixture-completed:0'), 'video completion acknowledgement')

  // Contextual queue: two required ads. The first X must load the second ad,
  // not admit the action early.
  await click('Проверить контекстную очередь')
  await click('Начать')
  await wait(fullscreen, 'fullscreen first contextual ad')
  await wait(closeButton, 'close button after first contextual ad')
  await click('×')
  await wait(has('Обязательная реклама 2'), 'second required contextual offer')
  assert.equal(await evaluate(status('fixture-finished')), false, 'Contextual queue finished before the second mandatory ad')
  await click('Начать')
  await wait(fullscreen, 'fullscreen second contextual ad')
  await wait(closeButton, 'close button after second contextual ad')
  await click('×')
  await wait(status('fixture-finished'), 'contextual queue finished after both required ads')

  // Voluntary skip from the offer screen.
  await click('Сбросить стенд')
  await click('Пропустить')
  await wait(has('Сейчас доступных предложений нет.'), 'queue exhausted after skip')
  await click('Выйти')

  // Leaving from the offer screen (before playback) still cancels.
  await click('Сбросить стенд')
  await click('Выйти')
  await wait(status('fixture-cancelled'), 'exit before playback')

  // A click campaign still requires the advertiser link, then its X.
  await click('Проверить ссылку')
  await click('Начать')
  await wait(fullscreen, 'fullscreen click campaign')
  await click('Открыть сайт рекламодателя')
  await wait(`document.documentElement.dataset.fixtureOpenedLink === 'https://example.invalid/advertiser-fixture'`, 'Telegram openLink called')
  await wait(closeButton, 'close button after click campaign')
  await click('×')
  await wait(status('fixture-completed:0'), 'click campaign completion acknowledgement')

  // Missing media must not look like a successful view.
  await click('Проверить недоступный файл')
  await click('Начать')
  await wait(has('Рекламный материал недоступен.'), 'missing media error')
  await click('Повторить')
  await wait(has('Сейчас доступных предложений нет.'), 'queue exhausted after missing media retry')
  await click('Выйти')

  // Interruption path used by entry/mission: no offer window and no Start click.
  // Playback must become fullscreen by itself, then finish once.
  await click('Проверить автозапуск')
  await wait(fullscreen, 'auto-started contextual ad without an offer click')
  assert.equal(await evaluate(`Boolean((${button('Начать')}))`), false, 'Auto-start contextual ad must not show a Start button')
  await wait(closeButton, 'close button after auto-started contextual ad timer')
  await click('×')
  await wait(status('fixture-finished'), 'auto-start contextual completion callback')

  console.log('Browser smoke passed: fullscreen image/video/click playback, X after completion, two-ad contextual queue, skip, offer exit, missing-media recovery, and automatic contextual start (375 px).')
} finally {
  socket.close()
}