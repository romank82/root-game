# Deploy ROOT Game (production)

Пошаговая инструкция переноса на VPS (Ubuntu 22.04/24.04).

## 0. Обновление уже работающего сервера

Достаточно двух команд:

```bash
cd /opt/root-game
git pull && npm run build
```

`npm run build` собирает фронтенд и сразу после сборки запускает
`deploy/postbuild.mjs`, который вызывает `deploy/deploy.sh`. Тот делает всё
остальное: бэкап текущей сборки, выкладку в каталог, который отдаёт nginx,
`pip install`, `alembic upgrade head`, установку и перезапуск
`root-game-deposit-poller`, перезапуск `root-game`, самопроверку TON-конфига,
`health` и сверку бандла, который реально отдаёт nginx.

Хук срабатывает **только при `APP_ENV=production`** в `backend/.env`, поэтому
локальная разработка не затронута. Управление:
`DEPLOY_ON_BUILD=0` — отключить, `DEPLOY_ON_BUILD=1` — включить принудительно.

Полный путь тоже работает (сборка внутри скрипта):

```bash
cd /opt/root-game
SITE_URL=https://himeraprotocol.pro sh deploy/deploy.sh
```

Если `SITE_URL` не задан, проверка выдачи nginx пропускается.

**`cp -r dist/* frontend/dist/` больше не нужен.** nginx отдаёт
`frontend/site-root`, и deploy.sh выкладывает сборку туда сам. Если на сервере
остался старый `nginx.conf`, смотрящий в `frontend/dist`, deploy.sh это
заметит, сделает бэкап, поставит конфиг из репозитория, проверит `nginx -t`
и перезагрузит nginx (при ошибке — откатит бэкап и остановится).

## 0.1. Включить приём ROOT (депозит)

Депозит выключен, пока не задан адрес приёма. Это защита: иначе игроки
увидели бы адрес, на который ROOT не зачислят.

Задать кошелёк приёма и включить депозит:

```bash
cd /opt/root-game/backend
venv/bin/python -m scripts.set_deposit_wallet UQ…
```

Скрипт сам проверит, что адрес разбирается, относится к mainnet и не
совпадает с `ton.payout_wallet` (кошелёк выплат — отдельная сущность,
смешивать нельзя), запишет его в bounceable-форме `EQ…` и выставит
`ton.deposit_enabled=true`.

Перезапуск не нужен: поллер читает адрес каждый цикл. Проверить состояние:

```bash
venv/bin/python -m scripts.check_ton_config
```

Отключить приём, не стирая адрес:

```bash
venv/bin/python -m scripts.set_deposit_wallet --disable
```

## 1. Подготовка сервера

```bash
# Ubuntu 22.04+
# ВНИМАНИЕ: на действующем сервере (himeraprotocol.pro) пользователя deployer
# НЕТ — /opt/root-game принадлежит root, и все сервисы работают от root.
# Создавать deployer на живой машине можно только вместе с chown каталога,
# venv, frontend/dist и .env и выдачей прав в PostgreSQL, иначе прод упадёт.
# Ниже — вариант для чистой машины.
sudo adduser deployer
sudo usermod -aG sudo deployer

# Пакеты
sudo apt update
sudo apt install -y python3.12 python3.12-venv python3-pip \
  nginx postgresql postgresql-contrib \
  certbot python3-certbot-nginx git curl

# Node.js 20.x (нужен для сборки фронтенда)
curl -fsSL https://deb.nodesource.com/setup_20.x | sudo -E bash -
sudo apt install -y nodejs

# Firewall
sudo ufw allow OpenSSH
sudo ufw allow 'Nginx Full'
sudo ufw enable
```

## 2. PostgreSQL

```bash
sudo -u postgres createuser rootgame -P   # задать пароль
sudo -u postgres createdb rootgame -O rootgame
```

## 3. Код

```bash
sudo mkdir -p /opt/root-game && sudo chown deployer:deployer /opt/root-game
git clone <repo> /opt/root-game
cd /opt/root-game/backend
python3.12 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```

## 4. .env

```bash
cp /opt/root-game/deploy/.env.production.example /opt/root-game/backend/.env
# Заполнить:
#   TELEGRAM_WEBHOOK_SECRET  — длинная случайная строка
#   GAME_SESSION_SECRET      — длинная случайная строка
#   DATABASE_URL             — пароль от PostgreSQL
#   TELEGRAM_BOT_TOKEN       — токен бота из @BotFather
#   TELEGRAM_BOT_USERNAME    — username бота
#   TON_*                    — при необходимости
#   SENTRY_DSN               — при использовании Sentry/GlitchTip
chmod 600 /opt/root-game/backend/.env
```

## 5. Миграции

```bash
cd /opt/root-game/backend && source venv/bin/activate
alembic upgrade head
```

## 6. Frontend

```bash
cd /opt/root-game
# Проект на pnpm: package-lock.json в .gitignore, lock-файл — pnpm-lock.yaml.
# `npm ci` здесь не сработает: нет package-lock.json.
pnpm install --frozen-lockfile
pnpm run build
```

> ⚠️ `VITE_API_BASE_URL` задавать НЕЛЬЗЯ: все пути в коде уже содержат `/api`
> (`/api/v1/...`). Если задать `VITE_API_BASE_URL=/api` — получится двойной
> `/api` (`/api/api/v1/...`) и 404.

> ⚠️ `npm run build` кладёт сборку в `/opt/root-game/dist`, а nginx отдаёт
> `/opt/root-game/frontend/dist`. Копировать вручную не нужно — это делает
> `deploy/deploy.sh` (шаг 4). При ручной выкладке:
> `mkdir -p frontend/dist && cp -a dist/. frontend/dist/`

## 7. systemd

**На уже работающем сервере этот раздел выполнять не нужно.**
`deploy/deploy.sh` (шаг 6) сам устанавливает и обновляет все юниты из
`deploy/`: сравнивает с установленными, при отличии копирует, делает
`daemon-reload`, включает автозапуск и перезапускает. Достаточно
`git pull && npm run build`.

Раздел ниже — только для **первичной** настройки чистой машины.

```bash
# Основной сервис (FastAPI за gunicorn).
sudo cp /opt/root-game/deploy/root-game.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now root-game
sudo systemctl status root-game

# Поллер депозитов ROOT-jetton — отдельный процесс, не внутри gunicorn
sudo cp /opt/root-game/deploy/root-game-deposit-poller.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now root-game-deposit-poller

# Очистка просроченных резервов торговли (таймер)
sudo cp /opt/root-game/deploy/root-game-trade-expiry.service /etc/systemd/system/
sudo cp /opt/root-game/deploy/root-game-trade-expiry.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now root-game-trade-expiry.timer

# Ежедневный бэкап БД (таймер 03:30 UTC, хранение 14 дней).
# Каталог дампов создаёт сам backup-db.sh (mkdir -p + chmod 700),
# но можно создать заранее:
sudo install -d -m 700 /var/backups/root-game
sudo cp /opt/root-game/deploy/root-game-backup.service /etc/systemd/system/
sudo cp /opt/root-game/deploy/root-game-backup.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now root-game-backup.timer
sudo systemctl start root-game-backup.service    # проверить первый прогон
sudo journalctl -u root-game-backup -n 20
```

Все юниты работают **от root**: на сервере нет пользователя `deployer`,
`/opt/root-game` принадлежит root. Ни один юнит не задаёт `User=` —
поэтому их можно ставить автоматически.

## 8. nginx + HTTPS

```bash
sudo cp /opt/root-game/deploy/nginx.conf /etc/nginx/sites-available/root-game
# заменить your-domain.com на реальный домен
sudo sed -i 's/your-domain\.com/himeraprotocol.pro/g' \
  /etc/nginx/sites-available/root-game
sudo ln -sf /etc/nginx/sites-available/root-game /etc/nginx/sites-enabled/
sudo rm -f /etc/nginx/sites-enabled/default
sudo nginx -t
sudo systemctl reload nginx

# Домен: A-запись → IP сервера. Подождать распространение DNS.
sudo certbot --nginx -d himeraprotocol.pro -d www.himeraprotocol.pro
```

> ⚠️ На nginx 1.24 (Ubuntu 24.04) HTTP/2 включается параметром
> `listen 443 ssl http2`, а не директивой `http2 on` — она появилась в
> 1.25.1 и на 1.24 даёт `unknown directive "http2"`.

## 9. Telegram webhook

```bash
curl "https://api.telegram.org/bot<TOKEN>/setWebhook" \
  -d "url=https://himeraprotocol.pro/webhook/telegram" \
  -d "secret_token=<TELEGRAM_WEBHOOK_SECRET>"
```

## 10. Проверка

```bash
curl https://himeraprotocol.pro/health   # → OK
# Открыть Mini App в Telegram
sudo journalctl -u root-game -f          # логи
```

Проверить, что отдаётся актуальный бандл:

```bash
curl -s https://himeraprotocol.pro/ | grep -o 'assets/index-[A-Za-z0-9_-]*\.js'
ls -la /opt/root-game/frontend/dist/assets/
# имена должны совпадать
```

## Обновление

```bash
cd /opt/root-game && git pull && npm run build
```

Подробности и полный путь — в разделе 0.

## Бэкап

Автоматически: `root-game-backup.timer` запускает `deploy/backup-db.sh`
каждый день в 03:30 UTC. Дампы — `pg_dump --format=custom` в
`/var/backups/root-game`, хранение 14 дней (`KEEP_DAYS`), права 600.

Проверить вручную:

```bash
sudo systemctl start root-game-backup.service
sudo journalctl -u root-game-backup -n 30
ls -la /var/backups/root-game/
```

Восстановление (на тестовую БД, не на рабочую!):

```bash
sudo -u postgres createdb -T template0 restore_check
sudo -u postgres pg_restore -d restore_check --no-owner \
  /var/backups/root-game/rootgame_YYYYMMDD_HHMMSS.dump
sudo -u postgres psql -d restore_check -c "select count(*) from system_settings"
sudo -u postgres dropdb restore_check
```

> Скрипт отказывается работать с не-PostgreSQL `DATABASE_URL` и проверяет
> дамп через `pg_restore --list`: обрезанный файл не будет принят за
> нормальный. Копии лежат на том же диске, что и БД, поэтому их нужно
> периодически выгружать на другой сервер или в объектное хранилище.
