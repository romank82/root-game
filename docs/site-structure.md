# Структура сайта и размещение игры

Зафиксировано 3 декабря 2026. Решение владельца проекта: игра переезжает
на `/game`, в корне домена появляется сайт проекта, раздел про токен —
на `/token`.

## 1. Карта URL

| Путь | Что отдаётся | Кто собирает |
|---|---|---|
| `/` | лендинг проекта `CHIMERA` | статика `frontend/site-root/index.html` |
| `/token` | раздел про ROOT | статика `frontend/site-root/token.html` |
| `/game` | игра (Telegram Mini App) | сборка Vite `frontend/site-root/game/` |
| `/game/admin` | админка | та же сборка |
| `/admin` | редирект 302 на `/game/admin` | nginx |
| `/root-token.png`, `/root-token-180.png`, `/root-token.svg`, `/favicon.svg` | картинки жетона и иконка | статика `frontend/site-root/` (из `public/`) |
| `/root-jetton.json`, `/tonconnect-manifest.json` | метаданные жетона и манифест TON Connect | статика `frontend/site-root/` (из `public/`) |
| `/api/*` | бэкенд | gunicorn 127.0.0.1:8001 |
| `/webhook/*` | Telegram webhook | gunicorn 127.0.0.1:8001 |
| `/health` | healthcheck | gunicorn 127.0.0.1:8001 |

## 2. Почему корневые файлы отдаёт общий корень

Метаданные жетона `root-jetton.json` содержат абсолютные URL
`https://himeraprotocol.pro/root-token.png`. Эти адреса **уже опубликованы
и не могут быть изменены** без перевыпуска метаданных на минтере.

Поэтому картинки и JSON дублируются в корень `frontend/site-root` явным
списком из `deploy.sh`, а игра лежит в `frontend/site-root/game/` со своей
базой путей. Совмещение двух приложений на одном домене делается через
`location`-блоки nginx.

Следствие: **файлы из `public/` остаются доступны по корню**, даже если
сейчас их использует только игра. Это осознанно.

## 3. Дерево файлов на сервере

Единый корень nginx — `frontend/site-root`. URL совпадает с путём на диске,
поэтому в nginx нет ни `alias`, ни переписывания путей (у `alias` в связке
с `try_files` есть известные баги):

```
/opt/root-game/frontend/site-root/
├── index.html            → /
├── token.html            → /token  (через location = /token)
├── game/                 → /game/  (полная сборка Vite, base = /game/)
│   ├── index.html
│   ├── assets/
│   ├── fonts/
│   ├── models/
│   └── favicon.svg
├── favicon.svg           → /favicon.svg        (для сайта)
├── root-token.png        → /root-token.png     (метаданные жетона)
├── root-token-180.png
├── root-token.svg
├── root-jetton.json
└── tonconnect-manifest.json
```

Картинки и JSON жетона дублируются из `game/` в корень осознанно: адреса
в метаданных (`https://himeraprotocol.pro/root-token.png`) уже опубликованы
и измениться не могут. Дублируется только явный список из `deploy.sh`,
а не весь `public/`.

## 4. Изменения в сборке фронтенда

| Файл | Изменение |
|---|---|
| `vite.config.ts` | `base: '/game/'` |
| `src/main.tsx` | `<BrowserRouter basename="/game">` |
| `src/App.css` | `url('/fonts/...')` → `url('../fonts/...')` (6 штук) |
| `src/components/Game3DScene.tsx` | `FONT_URL` → `import.meta.env.BASE_URL + 'models/root-font.json'` |
| `index.html` | `href="/favicon.svg"` остаётся в корне (нужен и сайту, и игре) |

`API_BASE_URL` не меняется: пути в коде начинаются с `/api`, это
корневой прокси nginx, а не относительный путь.

**Админка.** Она живёт на `/game/admin`. Манифест TON Connect берётся как
`${window.location.origin}/tonconnect-manifest.json` — это домен, а не
путь, поэтому манифест остаётся в корне и подпись выплат не ломается.

## 5. Изменения в nginx

| Location | Назначение |
|---|---|
| `= /` | лендинг из `frontend/site-root/index.html`, `text/html`, `no-store` |
| `= /token` | раздел токена из `token.html` |
| `= /token.html` | `internal` — страница доступна только через `/token` |
| `/game/` | SPA-маршруты игры, fallback на `game/index.html` |
| `= /game/index.html` | `no-store`, CSP игры с `frame-ancestors` для Telegram |
| `= /admin`, `= /admin/` | `302` на `/game/admin` |
| `~* \.(js\|css\|png\|...)$` | статика из общего корня, `30d`, `immutable` |
| `= /tonconnect-manifest.json` | CORS `*`, `no-cache` |

Две политики CSP вынесены в `map $host`:

- `$csp_html` — страницы сайта, `script-src 'self'` без `telegram.org`;
- `$csp_game` — игра и админка, `script-src` включает `telegram.org`.

`alias` сознательно не используется: в связке с `try_files` у него
известные баги. Вместо него URL совпадает с путём на диске.

## 6. Изменения в deploy.sh

1. Сборка игры (как сейчас) → `dist/`.
2. Выкладка в `frontend/site-root/`:
   - `game/` — полная сборка Vite;
   - `index.html`, `token.html` — сайт;
   - `fonts/` — шрифты сайта из `public/fonts`;
   - корневые файлы жетона — явный список `ROOT_ASSETS`.
3. Проверка после выкладки: `/` отдаёт лендинг, `/game/` отдаёт бандл игры,
   `/token` отдаёт страницу токена, корневые адреса жетона отвечают.

## 7. Ссылка Telegram Mini App

Кнопка меню бота и вебхук настраиваются **автоматически**: шаг 7
`deploy/deploy.sh` вызывает `scripts/setup_telegram_bot.py`, который ставит
вебхук, регистрирует команды и кнопку меню через Bot API. Руками в
`@BotFather` ничего делать не нужно.

Адрес игры задан в `app/telegram_bot.py` (`GAME_URL`), адрес вебхука
собирается из `SITE_URL` (фолбэк — `https://himeraprotocol.pro`):

```
игра     : https://himeraprotocol.pro/game
вебхук   : https://himeraprotocol.pro/webhook/telegram
```

Проверить состояние на стороне Telegram:

```bash
cd /opt/root-game/backend && venv/bin/python -m scripts.setup_telegram_bot
```

Скрипт идемпотентен: повторный запуск перезаписывает те же значения.

### Что умеет бот

| Команда | Действие |
|---|---|
| `/start` | приветствие + кнопка «Открыть игру»; включает уведомления |
| `/start ref_<id>` | то же + имя пригласившего (реферальная ссылка) |
| `/invite` | персональная ссылка приглашения + кнопка «Поделиться» |
| `/help` | список команд |
| `/settings` | состояние уведомлений |
| `/language` | выбор языка кнопками (ru / en / zh) |
| `/stop` | отключить уведомления (игра остаётся доступной) |

Языки: русский, английский, китайский — по `language_code` из Telegram;
`/language` переопределяет автоматический выбор.

Под сообщением три кнопки: **игра**, **пригласить друга**, **правила**
(ссылка на `/terms`).

> Кнопка игры — тип `web_app`, а не `url`. С `url` Telegram открывает
> страницу в обычном веб-вьюере: игра загружается без `initData` и не
> авторизуется, поэтому выглядит как «кнопка не работает».

### Уведомления

Бот пишет игроку о двух событиях:

* **пополнение зачислено** — сумма и новый баланс (отправляется после
  коммита в поллере депозитов);
* выплата ROOT отправлена в сеть;
* выплата не прошла, ROOT возвращены на баланс;
* сделка завершена — продавец получил TON.

Уведомления отправляются только привязанному чату с включённым согласием
(`telegram_bot_chats`). Отправка идёт **после коммита** бизнес-операции:
сетевой вызов не держит блокировки, а ошибка доставки не влияет на выплату.

## 8. Откат

```sh
# сервер
cd /opt/root-game
git revert --no-edit <commit>
sh deploy/deploy.sh
```

Дополнительно сохраняется бэкап предыдущей сборки:
`frontend/dist.bak_<timestamp>` (создаётся самим deploy.sh).

## 9. Что НЕ меняется

- Контракт жетона и его метаданные.
- Webhook, API, health.
- Схема БД, миграции, ledger.
- Приватные ключи: на сервере их нет и не будет.