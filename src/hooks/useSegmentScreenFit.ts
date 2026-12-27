import { useLayoutEffect } from 'react'
import type { Screen } from '../types/game'

// Экраны, для которых на телефоне ВСЯ информация должна быть видна сразу,
// без прокрутки и горизонтального перетаскивания. Остальные разделы клиента
// не затрагиваются.
const FIT_SCREENS: ReadonlySet<Screen> = new Set([
  'scanner',
  'camera-test',
  'cipher',
  'memory',
  'impulse',
  'commutation',
  'laser',
])

const MOBILE_QUERY = '(max-width: 760px)'
const MIN_ZOOM = 0.35

/**
 * Подгоняет экран активной миссии (сканер/AR-камеру) или мини-игры в видимую
 * область телефона между верхней панелью и нижней навигацией (и кнопкой выхода).
 *
 * Сначала компактные мобильные стили уменьшают поля и кегли, затем этот хук
 * измеряет остаток и при необходимости включает CSS zoom. Без этого страница
 * либо прокручивалась, либо (при широком ряде барабанов cipher) расширяла
 * layout viewport и заставляла игрока двигать интерфейс пальцем.
 *
 * Логика игры, таймеры и разметка экранов здесь не меняются: хук только
 * управляет визуальным масштабом .segment-screen или .camera-test-screen.
 */
export function useSegmentScreenFit(screen: Screen | null): void {
  useLayoutEffect(() => {
    if (!screen || !FIT_SCREENS.has(screen)) return
    if (typeof window === 'undefined') return

    const appShell = document.querySelector<HTMLElement>('.app-shell')
    const isCameraScreen = screen === 'camera-test'
    const element = appShell?.querySelector<HTMLElement>(
      isCameraScreen ? '.camera-test-screen' : '.segment-screen',
    )
    if (!appShell || !element) return

    // Сужаем типы для замыканий: guard выше уже проверил наличие обоих узлов.
    const shell: HTMLElement = appShell
    const target: HTMLElement = element

    // Маркер нужен компактным правилам для очень низких экранов: там
    // допускается освободить место, скрыв нижнюю навигацию/верхнюю панель
    // только на этом экране. Обычные разделы остаются без изменений.
    shell.classList.add('segment-screen-active')
    // Камера тоже подгоняется по высоте, но chrome ей оставляем: у неё нет
    // собственной кнопки возврата, поэтому навигацию прятать нельзя.
    if (!isCameraScreen) shell.classList.add('segment-screen-focus')

    // При входе в игровой экран старая позиция прокрутки предыдущего раздела
    // больше не актуальна: игрок должен увидеть экран с начала, а не его низ.
    if (window.matchMedia(MOBILE_QUERY).matches) window.scrollTo(0, 0)

    let frame = 0
    let disposed = false

    const schedule = () => {
      if (disposed) return
      cancelAnimationFrame(frame)
      frame = requestAnimationFrame(applyFit)
    }

    function applyFit() {
      frame = 0
      if (disposed || !target.isConnected) return

      if (!window.matchMedia(MOBILE_QUERY).matches) {
        target.style.removeProperty('zoom')
        return
      }

      // Измеряем исходную (немаштабированную) высоту. Само измерение и
      // установка zoom выполняются в одной задаче, поэтому кадра с
      // промежуточным значением нет.
      target.style.setProperty('zoom', '1')

      const rect = target.getBoundingClientRect()
      const appStyle = getComputedStyle(shell)
      const appPaddingBottom = Number.parseFloat(appStyle.paddingBottom) || 0

      // Нижняя граница — не просто innerHeight: .app-shell оставляет резерв
      // под фиксированную навигацию, а кнопка выхода сидит над ней отдельно.
      let bottomLimit = window.innerHeight - appPaddingBottom
      const navigation = shell.querySelector<HTMLElement>('.mobile-navigation')
      const navigationRect = navigation?.getBoundingClientRect()
      if (navigationRect && navigationRect.height > 0) {
        bottomLimit = Math.min(bottomLimit, navigationRect.top)
      }
      const exitButton = document.querySelector<HTMLElement>('.exit-button')
      if (exitButton && exitButton.getClientRects().length > 0) {
        bottomLimit = Math.min(bottomLimit, exitButton.getBoundingClientRect().top)
      }

      const gap = 8
      const availableHeight = bottomLimit - gap - rect.top
      if (!Number.isFinite(availableHeight) || availableHeight < 120) {
        target.style.removeProperty('zoom')
        return
      }

      if (rect.height <= availableHeight + 0.5) {
        target.style.removeProperty('zoom')
        return
      }

      let scale = Math.max(MIN_ZOOM, Math.min(1, availableHeight / rect.height))

      // При zoom немного меняется доступная ширина и, значит, переносы
      // текста. Поэтому уточняем коэффициент по фактической высоте.
      for (let attempt = 0; attempt < 6; attempt += 1) {
        target.style.setProperty('zoom', String(scale))
        const height = target.getBoundingClientRect().height
        if (height <= availableHeight + 0.5) break

        const nextScale = Math.max(MIN_ZOOM, scale * (availableHeight / height))
        if (!Number.isFinite(nextScale) || nextScale >= scale - 0.0005) break
        scale = nextScale
      }

      target.style.setProperty('zoom', String(scale))
    }

    schedule()
    const resizeObserver = typeof ResizeObserver === 'undefined'
      ? null
      : new ResizeObserver(schedule)
    resizeObserver?.observe(target)

    const mediaQuery = window.matchMedia(MOBILE_QUERY)
    window.addEventListener('resize', schedule)
    window.addEventListener('orientationchange', schedule)
    window.visualViewport?.addEventListener('resize', schedule)
    if (typeof mediaQuery.addEventListener === 'function') {
      mediaQuery.addEventListener('change', schedule)
    } else {
      mediaQuery.addListener(schedule)
    }
    void document.fonts?.ready.then(schedule)

    return () => {
      disposed = true
      cancelAnimationFrame(frame)
      resizeObserver?.disconnect()
      window.removeEventListener('resize', schedule)
      window.removeEventListener('orientationchange', schedule)
      window.visualViewport?.removeEventListener('resize', schedule)
      if (typeof mediaQuery.removeEventListener === 'function') {
        mediaQuery.removeEventListener('change', schedule)
      } else {
        mediaQuery.removeListener(schedule)
      }
      target.style.removeProperty('zoom')
      shell.classList.remove('segment-screen-active', 'segment-screen-focus')
    }
  }, [screen])
}
