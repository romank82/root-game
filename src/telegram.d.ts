export {}

declare global {
  interface Window {
    Telegram?: {
      WebApp?: {
        initData: string
        ready: () => void
        expand: () => void
        close?: () => void
        openLink?: (url: string) => void
      }
    }
  }
}
