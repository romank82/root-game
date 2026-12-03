import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// Local development proxy for same-origin game and admin API calls.
export default defineConfig({
  plugins: [react()],
  // Сайт проекта живёт в корне домена, игра — на /game. База путей сборки
  // должна совпадать с basename роутера и с location /game/ в nginx,
  // иначе ассеты ищутся в /assets/ и Mini App открывается пустым.
  base: '/game/',
  server: {
    allowedHosts: ['.trycloudflare.com'],
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true,
      },
    },
  },
})
