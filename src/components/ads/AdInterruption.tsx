import { useLayoutEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { useTranslation } from 'react-i18next'
import { RewardedAdQueue, type AdAbortReason } from './AdQueue'

export type Interruption = { placement: 'entry' | 'mission'; id: string }

// Existing screens remain mounted; only explicit completion of the queue can resume the action.
export function AdInterruption({ value, onFinish, onAbort, onReward }: {
  value: Interruption
  onFinish: () => void
  onAbort: (reason?: AdAbortReason) => void
  onReward: () => void
}) {
  const { i18n } = useTranslation()
  const titles: Record<string, string> = { ru: 'Реклама', en: 'Advertisement', zh: '广告' }
  const lang = (i18n.resolvedLanguage ?? i18n.language ?? 'ru').split('-')[0]
  const dialog = useRef<HTMLDivElement>(null)
  const [presenting, setPresenting] = useState(false)
  useLayoutEffect(() => {
    const shell = document.querySelector<HTMLElement>('main.app-shell')
    const previousFocus = document.activeElement
    const previousInert = shell?.inert
    if (shell) shell.inert = true
    return () => {
      if (shell) shell.inert = previousInert ?? false
      if (previousFocus instanceof HTMLElement && previousFocus.isConnected) previousFocus.focus()
    }
  }, [])
  useLayoutEffect(() => {
    if (presenting) dialog.current?.focus()
  }, [presenting])
  return createPortal(<div className="scrim" style={{ zIndex: 1000, display: presenting ? undefined : 'none' }} aria-hidden={!presenting}>
    <div ref={dialog} tabIndex={-1} role="dialog" aria-modal="true" aria-label={titles[lang] ?? titles.ru} style={{ width: 'min(540px, 100%)', maxHeight: '90dvh', overflow: 'auto', margin: 'auto' }}>
      <RewardedAdQueue placement={value.placement} eventId={value.id} onFinish={onFinish} onAbort={onAbort} onReward={onReward} autoStart onPresent={() => setPresenting(true)} />
    </div>
  </div>, document.body)
}
