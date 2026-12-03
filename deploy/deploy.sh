#!/bin/sh
# deploy.sh — сборка и выкладка ROOT Game на VPS.
#
# Запуск на сервере из каталога репозитория (/opt/root-game):
#   sh deploy/deploy.sh
#
# Скрипт идемпотентен: повторный запуск безопасен.
# Требует прав на запись в APP_ROOT и прав на перезапуск сервисов
# (запускать под deployer, sudo только для systemctl/nginx).
set -eu

APP_ROOT="${APP_ROOT:-/opt/root-game}"
FRONTEND_ROOT="${FRONTEND_ROOT:-$APP_ROOT/frontend/site-root}"
VENV="$APP_ROOT/backend/venv"
SERVICE_ROOT="root-game"
SERVICE_POLLER="root-game-deposit-poller"

# Файлы из public/, адреса которых зашиты в метаданные жетона и в манифест
# TON Connect. Их нельзя переносить в /game/: опубликованные URL
# (https://himeraprotocol.pro/root-token.png) должны продолжать работать.
ROOT_ASSETS="favicon.svg root-token.png root-token-180.png root-token.svg root-jetton.json tonconnect-manifest.json"

step() { printf '\n=== %s ===\n' "$1"; }

step "1/7 Проверка окружения"
cd "$APP_ROOT"
test -d .git || { echo "ОШИБКА: $APP_ROOT не git-репозиторий"; exit 1; }
test -d node_modules || { echo "ОШИБКА: нет node_modules, выполните pnpm install --frozen-lockfile"; exit 1; }
test -x "$VENV/bin/python" || { echo "ОШИБКА: нет venv в $VENV"; exit 1; }
echo "репозиторий : $APP_ROOT"
echo "фронт dist  : $FRONTEND_ROOT"
echo "venv        : $VENV"

step "2/7 Резервная копия собранного фронта"
if [ -d "$FRONTEND_ROOT" ]; then
    BACKUP="$FRONTEND_ROOT.bak_$(date +%Y%m%d_%H%M%S)"
    cp -a "$FRONTEND_ROOT" "$BACKUP"
    echo "бэкап: $BACKUP"
else
    echo "предыдущей сборки нет — пропускаем"
fi

step "3/7 Сборка фронтенда"
# VITE_API_BASE_URL НЕ задаём: пути в коде уже содержат /api.
# Проект использует pnpm (pnpm-lock.yaml); package-lock.json в .gitignore.
if command -v pnpm >/dev/null 2>&1; then
    pnpm run build
else
    npm run build
fi
test -f dist/index.html || { echo "ОШИБКА: dist/index.html не создан"; exit 1; }
BUILT_ASSET="$(grep -o 'assets/index-[A-Za-z0-9_-]*\.js' dist/index.html | head -1)"
echo "собран бандл: $BUILT_ASSET"

step "4/7 Выкладка фронтенда в $FRONTEND_ROOT"
# Структура корня nginx:
#   index.html, token.html   — сайт проекта
#   game/                    — сборка Vite (base='/game/')
#   картинки и JSON жетона   — в корне, адреса уже опубликованы
# Копируем сборку в game/, затем кладём статику сайта и корневые файлы.
mkdir -p "$FRONTEND_ROOT/game"

# Чистим прошлую сборку игры целиком: assets/ с хешами копится, а старые
# index.html могли бы остаться, если новая сборка их не перезапишет.
find "$FRONTEND_ROOT/game" -mindepth 1 -maxdepth 1 -exec rm -rf {} +
cp -a dist/. "$FRONTEND_ROOT/game"/

# Статика сайта: index.html, token.html, i18n.js + шрифты.
# i18n.js вынесен из HTML отдельным файлом: CSP страниц сайта —
# script-src 'self' без 'unsafe-inline', встроенный скрипт браузер блокирует.
# Шрифты берём из public/fonts (исходник): сайт использует их по /fonts/,
# игра получает свою копию внутри game/fonts при сборке Vite.
cp -a site/index.html site/token.html site/i18n.js "$FRONTEND_ROOT"/
mkdir -p "$FRONTEND_ROOT/fonts"
cp -a public/fonts/*.woff2 "$FRONTEND_ROOT/fonts"/

# Корневые файлы: только явный список, чтобы не тащить в корень весь public/
# (models/, icons.svg и прочее нужны только игре).
for f in $ROOT_ASSETS; do
    if [ -f "dist/$f" ]; then
        cp -a "dist/$f" "$FRONTEND_ROOT/$f"
    else
        echo "ОШИБКА: dist/$f не найден — адрес в метаданных жетона сломается"
        exit 1
    fi
done
echo "корневые файлы: $ROOT_ASSETS"

REFERENCED_ASSETS="$(grep -oE 'assets/[A-Za-z0-9_.-]+\.(js|css)' "$FRONTEND_ROOT/game/index.html" | sed 's|assets/||' | sort -u)"
if [ -z "$REFERENCED_ASSETS" ]; then
    echo "ОШИБКА: в game/index.html не найдено ни одного ассета"
    exit 1
fi
echo "ассеты новой сборки:"
echo "$REFERENCED_ASSETS" | sed 's/^/  - /'

# Проверяем, что каждый ассет из index.html реально существует на диске.
MISSING=0
for name in $REFERENCED_ASSETS; do
    if [ ! -f "$FRONTEND_ROOT/game/assets/$name" ]; then
        echo "ОШИБКА: game/index.html ссылается на assets/$name, но файла нет"
        MISSING=1
    fi
done
if [ "$MISSING" -ne 0 ]; then
    exit 1
fi
DEPLOYED_ASSET="$(grep -o 'assets/index-[A-Za-z0-9_-]*\.js' "$FRONTEND_ROOT/game/index.html" | head -1)"
if [ "$DEPLOYED_ASSET" != "$BUILT_ASSET" ]; then
    echo "ОШИБКА: game/index.html указывает на $DEPLOYED_ASSET, ожидался $BUILT_ASSET"
    exit 1
fi
echo "выложено: game/$DEPLOYED_ASSET (+ CSS)"

step "5/7 Миграции и зависимости бэкенда"
"$VENV/bin/pip" install -q -r backend/requirements.txt
cd "$APP_ROOT/backend" && "$VENV/bin/alembic" upgrade head
cd "$APP_ROOT"

step "6/7 Перезапуск сервисов"
sudo systemctl restart "$SERVICE_ROOT"
if systemctl list-unit-files | grep -q "^$SERVICE_POLLER"; then
    sudo systemctl restart "$SERVICE_POLLER" || echo "ВНИМАНИЕ: поллер депозитов не перезапустился"
else
    echo "юнит $SERVICE_POLLER не установлен — пропускаем"
fi

step "7/7 Проверка"
sleep 2
sudo systemctl is-active "$SERVICE_ROOT" >/dev/null \
    && echo "сервис $SERVICE_ROOT: active" \
    || { echo "ОШИБКА: $SERVICE_ROOT не active"; sudo systemctl status "$SERVICE_ROOT" --no-pager | tail -20; exit 1; }

HEALTH_URL="${HEALTH_URL:-http://127.0.0.1:8001/health}"
if curl -fsS --max-time 10 "$HEALTH_URL" >/dev/null; then
    echo "health: OK ($HEALTH_URL)"
else
    echo "ОШИБКА: health не отвечает ($HEALTH_URL)"
    exit 1
fi

# Проверяем, что nginx отдаёт новый бандл игры и страницы сайта.
SITE_URL="${SITE_URL:-}"
if [ -n "$SITE_URL" ]; then
    SERVED="$(curl -fsS --max-time 10 "$SITE_URL/game/" | grep -o 'assets/index-[A-Za-z0-9_-]*\.js' | head -1)"
    if [ "$SERVED" = "$BUILT_ASSET" ]; then
        echo "nginx /game/ отдаёт: $SERVED (совпадает)"
    else
        echo "ОШИБКА: nginx /game/ отдаёт '$SERVED', ожидался '$BUILT_ASSET'"
        echo "проверьте root в /etc/nginx/sites-available/root-game"
        exit 1
    fi

    if curl -fsS --max-time 10 "$SITE_URL/" | grep -q 'CHIMERA'; then
        echo "nginx / отдаёт лендинг: OK"
    else
        echo "ОШИБКА: / не отдаёт лендинг"
        exit 1
    fi

    if curl -fsS --max-time 10 "$SITE_URL/token" | grep -q 'ROOT'; then
        echo "nginx /token отдаёт страницу токена: OK"
    else
        echo "ОШИБКА: /token не отдаёт страницу токена"
        exit 1
    fi

    # Адреса из метаданных жетона обязаны отвечать: они уже опубликованы.
    for f in root-token.png root-jetton.json tonconnect-manifest.json; do
        if curl -fsS --max-time 10 -o /dev/null "$SITE_URL/$f"; then
            echo "nginx /$f: OK"
        else
            echo "ОШИБКА: /$f не отдаётся"
            exit 1
        fi
    done
else
    echo "SITE_URL не задан — проверка выдачи nginx пропущена"
    echo "для полной проверки: SITE_URL=https://himeraprotocol.pro sh deploy/deploy.sh"
fi

printf '\n=== ГОТОВО: %s ===\n' "$BUILT_ASSET"
