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

# Защита от рекурсии: deploy.sh вызывает pnpm/npm run build, а тот — npm
# postbuild, который снова зовёт deploy.sh. Флаг говорит postbuild: «сборка
# уже идёт, не начинай деплой заново».
export DEPLOY_IN_PROGRESS=1

# Префикс для привилегированных команд.
#   * под root sudo не нужен вовсе (на этом сервере сервисы работают от root);
#   * DEPLOY_SUDO позволяет подменить префикс (doas и подобные);
#   * в неинтерактивном запуске (из npm postbuild) — `sudo -n`, чтобы сборка
#     не повисла на приглашении ввести пароль.
SUDO="${DEPLOY_SUDO-sudo}"
if [ "$(id -u)" = "0" ]; then
    SUDO=""
fi
if [ -n "$SUDO" ] && [ "${DEPLOY_NONINTERACTIVE:-0}" = "1" ]; then
    SUDO="$SUDO -n"
fi

APP_ROOT="${APP_ROOT:-/opt/root-game}"
FRONTEND_ROOT="${FRONTEND_ROOT:-$APP_ROOT/frontend/site-root}"
VENV="$APP_ROOT/backend/venv"
SERVICE_ROOT="root-game"
SERVICE_POLLER="root-game-deposit-poller"

# Файлы из public/, адреса которых зашиты в метаданные жетона и в манифест
# TON Connect. Их нельзя переносить в /game/: опубликованные URL
# (https://himeraprotocol.pro/root-token.png) должны продолжать работать.
ROOT_ASSETS="favicon.svg root-token.png root-token-180.png root-token.svg root-jetton.json tonconnect-manifest.json tonconnect-icon.png"

step() { printf '\n=== %s ===\n' "$1"; }

# Установка/обновление systemd-юнита из репозитория.
#
# Зачем функция: юниты лежат в deploy/ и должны применяться деплоем, а не
# руками владельца. Раньше deploy.sh ставил только поллер и очистку
# торговли, а root-game.service и бэкап БД — никогда. Из-за этого правки
# юнита (например --forwarded-allow-ips) не доезжали до прода: скрипт
# делал только `systemctl restart` уже установленного файла.
#
# В юнитах захардкожен /opt/root-game; подставляем фактический APP_ROOT,
# если он другой. Оригинал в репозитории не меняем.
#   $1 — имя юнита без .service/.timer (например root-game)
#   $2 — тип: service или timer
# Возвращает 0, если юнит на месте (установлен или уже актуален),
# 1 — если исходника в репозитории нет.
install_unit() {
    UNIT_NAME="$1"
    UNIT_TYPE="$2"
    UNIT_SRC="$APP_ROOT/deploy/$UNIT_NAME.$UNIT_TYPE"
    UNIT_DST="/etc/systemd/system/$UNIT_NAME.$UNIT_TYPE"

    if [ ! -f "$UNIT_SRC" ]; then
        return 1
    fi

    RENDERED_UNIT="$(mktemp)"
    sed "s|/opt/root-game|$APP_ROOT|g" "$UNIT_SRC" > "$RENDERED_UNIT"
    if [ ! -f "$UNIT_DST" ] || ! cmp -s "$RENDERED_UNIT" "$UNIT_DST"; then
        $SUDO cp "$RENDERED_UNIT" "$UNIT_DST"
        $SUDO systemctl daemon-reload
        echo "юнит $UNIT_NAME.$UNIT_TYPE установлен/обновлён"
    else
        echo "юнит $UNIT_NAME.$UNIT_TYPE без изменений"
    fi
    rm -f "$RENDERED_UNIT"
    return 0
}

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
if [ "${DEPLOY_SKIP_BUILD:-0}" = "1" ]; then
    # Вызваны из npm postbuild: сборка уже выполнена, dist/ свежий.
    echo "сборка пропущена (DEPLOY_SKIP_BUILD=1) — используем готовый dist/"
else
    # VITE_API_BASE_URL НЕ задаём: пути в коде уже содержат /api.
    # Проект использует pnpm (pnpm-lock.yaml); package-lock.json в .gitignore.
    if command -v pnpm >/dev/null 2>&1; then
        pnpm run build
    else
        npm run build
    fi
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

# Локализация: страницы site/ правятся вручную, и расхождение HTML со
# словарём не видно глазом — просто русский текст в EN-версии. Проверяем
# до копирования, чтобы битая локализация не доехала до сервера.
node deploy/check-site-i18n.mjs || {
    echo "ОШИБКА: проверка локализации сайта не пройдена — деплой остановлен"
    exit 1
}

# Статика сайта: index.html, token.html, i18n.js, tutorial.js + шрифты.
# i18n.js вынесен из HTML отдельным файлом: CSP страниц сайта —
# script-src 'self' без 'unsafe-inline', встроенный скрипт браузер блокирует.
# Шрифты берём из public/fonts (исходник): сайт использует их по /fonts/,
# игра получает свою копию внутри game/fonts при сборке Vite.
cp -a site/index.html site/token.html site/i18n.js site/tutorial.js "$FRONTEND_ROOT"/
# Превью заявок на главной: подгружает 4 заявки в секцию торговли.
cp -a site/index-trade-preview.js "$FRONTEND_ROOT"/
# Beta-лендинг /beta для набора тестировщиков (Betabound и др.).
cp -a site/privacy.html site/terms.html site/beta.html site/legal.css "$FRONTEND_ROOT"/
# Страница заявки на ROOT: одна на все коды (/trade/<код>), поэтому
# trade.html отдаётся из nginx по префиксу. Скрипт — отдельным файлом:
# CSP сайта запрещает inline JS.
cp -a site/trade.html site/trade.js "$FRONTEND_ROOT"/
# Доска заявок: /trade/ отдаёт board.html, /trade/<код> — trade.html.
cp -a site/board.html site/board.js "$FRONTEND_ROOT"/
# TON Connect: бандл и отдельный манифест для торговли. Бандл берётся
# из node_modules при деплое — в репозитории он не хранится (518 КБ).
cp -a site/tonconnect-trade.json "$FRONTEND_ROOT"/
# Бандл TON Connect: на сервере pnpm не кладёт транзитивные пакеты в корень
# node_modules, поэтому путь не угадываем, а ищем скриптом (он знает про
# .pnpm и вложенную установку).
node deploy/copy-tonconnect-ui.mjs
cp -a site/tonconnect-ui.js "$FRONTEND_ROOT/tonconnect-ui.js"
cp -a site/robots.txt site/sitemap.xml "$FRONTEND_ROOT"/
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

# Проверяем, что nginx отдаёт именно этот каталог. Иначе сборка выложена
# «в никуда»: старый конфиг мог смотреть в frontend/dist, куда раньше
# копировали вручную.
# NGINX_SITE можно задать снаружи: на нестандартной установке конфиг лежит
# в другом месте, и угадывать пути не нужно. Инициализируем пустой строкой:
# при `set -u` обращение к неустановленной переменной роняет скрипт.
NGINX_SITE="${NGINX_SITE:-}"
if [ -z "$NGINX_SITE" ]; then
    for candidate in /etc/nginx/sites-available/root-game \
                     /etc/nginx/conf.d/root-game.conf; do
        if [ -f "$candidate" ]; then
            NGINX_SITE="$candidate"
            break
        fi
    done
fi
if [ -n "$NGINX_SITE" ]; then
    NGINX_ROOT="$(grep -E '^[[:space:]]*root[[:space:]]+' "$NGINX_SITE" \
        | head -1 | awk '{print $2}' | tr -d ';')"
    NGINX_REPO_CONF="$APP_ROOT/deploy/nginx.conf"

    if [ -n "$NGINX_ROOT" ] && [ "$NGINX_ROOT" != "$FRONTEND_ROOT" ]; then
        echo "nginx отдаёт $NGINX_ROOT, а сборка в $FRONTEND_ROOT — нужен новый конфиг"
    fi

    # Сравниваем конфиг ЦЕЛИКОМ, а не только root: добавленные location
    # (страницы, robots, sitemap) иначе не доедут до сервера, и новые URL
    # будут отдавать 404 при внешне успешном деплое.
    if cmp -s "$NGINX_REPO_CONF" "$NGINX_SITE"; then
        echo "nginx: конфиг совпадает с репозиторием"
    else
        echo "nginx: конфиг отличается от репозитория — обновляю"
        NGINX_BACKUP="$NGINX_SITE.bak_$(date +%Y%m%d_%H%M%S)"
        $SUDO cp -a "$NGINX_SITE" "$NGINX_BACKUP"
        $SUDO cp "$NGINX_REPO_CONF" "$NGINX_SITE"
        if $SUDO nginx -t >/dev/null 2>&1; then
            $SUDO systemctl reload nginx \
                || echo "ВНИМАНИЕ: nginx не перезагрузился"
            echo "nginx: конфиг обновлён (бэкап: $NGINX_BACKUP)"
        else
            # Битый конфиг не оставляем: откат и стоп.
            $SUDO cp -a "$NGINX_BACKUP" "$NGINX_SITE"
            echo "ОШИБКА: новый nginx.conf не прошёл 'nginx -t', откатил бэкап"
            echo "  Проверьте $NGINX_REPO_CONF и $NGINX_SITE вручную"
            echo "  Вывод nginx -t:"
            $SUDO nginx -t 2>&1 | tail -5 || true
            exit 1
        fi
    fi
else
    echo "ВНИМАНИЕ: конфиг nginx не найден — проверка каталога пропущена"
fi

step "5/7 Миграции и зависимости бэкенда"
"$VENV/bin/pip" install -q -r backend/requirements.txt
cd "$APP_ROOT/backend" && "$VENV/bin/alembic" upgrade head
cd "$APP_ROOT"

step "6/7 Перезапуск сервисов"

# Проверяем привилегии ДО правок: иначе скрипт падает посреди шага с
# невнятным «interactive authentication is required».
if [ -n "$SUDO" ]; then
    if ! $SUDO true 2>/dev/null; then
        echo "ОШИБКА: нужны права на systemctl и запись в .env, но sudo"
        echo "  недоступен без пароля (запуск неинтерактивный)."
        echo "  Варианты:"
        echo "    1) разрешить без пароля:"
        echo "       echo \"$USER ALL=(ALL) NOPASSWD: /usr/bin/systemctl, /usr/bin/tee\" | sudo tee /etc/sudoers.d/root-game"
        echo "    2) запустить деплой вручную и ввести пароль:"
        echo "       sh deploy/deploy.sh"
        exit 1
    fi
fi

# --- TON: доводим .env до рабочего состояния ---------------------------------
#
# .env не лежит в git, поэтому обновление шаблона его не меняет. Добавляем
# ТОЛЬКО отсутствующие ключи: существующие значения (ключи, мнемоники, свои
# адреса) не трогаем никогда.
ENV_FILE="$APP_ROOT/backend/.env"
if [ -f "$ENV_FILE" ]; then
    env_get() {
        grep -E "^$1=" "$ENV_FILE" 2>/dev/null | tail -1 | cut -d= -f2- \
            | tr -d '"' | tr -d "'" | tr -d '[:space:]'
    }
    env_ensure() {
        if ! grep -qE "^$1=" "$ENV_FILE" 2>/dev/null; then
            printf '%s=%s\n' "$1" "$2" | $SUDO tee -a "$ENV_FILE" >/dev/null
            echo "  добавлено в .env: $1=$2"
        fi
    }

    ENV_APP_ENV="$(env_get APP_ENV)"
    if [ "$ENV_APP_ENV" = "production" ]; then
        env_ensure TON_NETWORK mainnet
        env_ensure TON_API_ENDPOINT https://toncenter.com/api/v2
        env_ensure TON_ROOT_JETTON_MASTER \
            EQDiOqUMzJk3P4PiTfG55_MQ-YbvuK3ZI9BIum0XB3QOw7t5

        ENV_TON_NETWORK="$(env_get TON_NETWORK)"
        if [ "$ENV_TON_NETWORK" = "testnet" ]; then
            echo "ВНИМАНИЕ: APP_ENV=production, но TON_NETWORK=testnet."
            echo "  ROOT выпущен в mainnet — при testnet депозит и выплаты"
            echo "  ищут токены в тестовой сети и не найдут ничего."
            echo "  Исправьте TON_NETWORK в $ENV_FILE на mainnet."
        else
            echo "TON: сеть $ENV_TON_NETWORK"
        fi
    else
        echo "APP_ENV=$ENV_APP_ENV — TON-ключи в .env не правим"
    fi
else
    echo "ВНИМАНИЕ: $ENV_FILE не найден — сервис не запустится"
fi

# Юнит основного сервиса ставим сами — ДО рестарта, иначе перезапускается
# старый файл и правки юнита не применяются. Раньше здесь был только
# restart: любое изменение root-game.service (например
# --forwarded-allow-ips) до прода не доезжало.
if install_unit "$SERVICE_ROOT" service; then
    $SUDO systemctl enable "$SERVICE_ROOT" >/dev/null 2>&1 \
        || echo "ВНИМАНИЕ: не удалось включить автозапуск $SERVICE_ROOT"
else
    echo "ВНИМАНИЕ: $APP_ROOT/deploy/$SERVICE_ROOT.service не найден —"
    echo "  юнит не обновлён, используется установленный ранее"
fi

$SUDO systemctl restart "$SERVICE_ROOT"

# Юнит поллера ставим сами. Раньше здесь было «юнит не установлен —
# пропускаем»: на чистом сервере поллер депозита не запускался никогда, а
# деплой рапортовал успех. Депозит ROOT при этом молча не работал.
if install_unit "$SERVICE_POLLER" service; then
    $SUDO systemctl enable "$SERVICE_POLLER" >/dev/null 2>&1 \
        || echo "ВНИМАНИЕ: не удалось включить автозапуск $SERVICE_POLLER"
    $SUDO systemctl restart "$SERVICE_POLLER" \
        || echo "ВНИМАНИЕ: поллер депозитов не перезапустился"
else
    echo "ВНИМАНИЕ: $APP_ROOT/deploy/$SERVICE_POLLER.service не найден —"
    echo "  депозит ROOT не заработает"
fi

# Таймер очистки торговли ROOT: освобождает просроченные резервы и
# возвращает ROOT по истёкшим заявкам. Не критичен для работы сервиса
# (без него заявки просто висят дольше), поэтому отсутствие файла — не
# ошибка деплоя, а предупреждение.
SERVICE_TRADE="root-game-trade-expiry"
for UNIT_TYPE in service timer; do
    if ! install_unit "$SERVICE_TRADE" "$UNIT_TYPE"; then
        echo "ВНИМАНИЕ: $APP_ROOT/deploy/$SERVICE_TRADE.$UNIT_TYPE не найден —"
        echo "  очистка торговли не встанет"
    fi
done

if [ -f "/etc/systemd/system/$SERVICE_TRADE.timer" ]; then
    $SUDO systemctl enable "$SERVICE_TRADE.timer" >/dev/null 2>&1 \
        || echo "ВНИМАНИЕ: не удалось включить автозапуск $SERVICE_TRADE.timer"
    $SUDO systemctl restart "$SERVICE_TRADE.timer" \
        || echo "ВНИМАНИЕ: таймер очистки торговли не перезапустился"

    # Таймер должен быть active. enabled мало: юнит может быть включён,
    # но не запущен.
    if $SUDO systemctl is-active "$SERVICE_TRADE.timer" >/dev/null 2>&1; then
        echo "таймер $SERVICE_TRADE.timer: active"
    else
        echo "ВНИМАНИЕ: таймер $SERVICE_TRADE.timer не active —"
        echo "  просроченные резервы не будут сниматься, ROOT останется в эскроу."
    fi

    # Последний запуск не должен быть failed. oneshot-юнит завершается
    # сразу, поэтому is-active по нему ничего не значит — смотрим результат.
    TRADE_RESULT="$($SUDO systemctl show -p Result --value "$SERVICE_TRADE.service" 2>/dev/null || echo unknown)"
    if [ "$TRADE_RESULT" = "success" ] || [ "$TRADE_RESULT" = "" ]; then
        echo "очистка торговли: последний запуск $TRADE_RESULT"
    else
        echo "ВНИМАНИЕ: очистка торговли завершилась с '$TRADE_RESULT' —"
        echo "  проверьте: journalctl -u $SERVICE_TRADE.service -n 30"
        echo "  частая причина: юнит читает не тот .env (нужен backend/.env)"
    fi
fi

# Бэкап БД: service + timer. Раньше эти юниты лежали в репозитории, но
# деплой их не ставил — установка оставалась ручной операцией первичной
# настройки. Если на сервере их забыли поставить, база оставалась без
# резервных копий, и об этом никто не узнавал.
# Каталог дампов создаёт сам deploy/backup-db.sh (mkdir -p + chmod 700),
# поэтому отдельной подготовки не требуется.
SERVICE_BACKUP="root-game-backup"
BACKUP_UNITS_OK=1
for UNIT_TYPE in service timer; do
    if ! install_unit "$SERVICE_BACKUP" "$UNIT_TYPE"; then
        BACKUP_UNITS_OK=0
        echo "ВНИМАНИЕ: $APP_ROOT/deploy/$SERVICE_BACKUP.$UNIT_TYPE не найден —"
        echo "  бэкап БД не встанет"
    fi
done

if [ "$BACKUP_UNITS_OK" = "1" ] && [ -f "/etc/systemd/system/$SERVICE_BACKUP.timer" ]; then
    $SUDO systemctl enable "$SERVICE_BACKUP.timer" >/dev/null 2>&1 \
        || echo "ВНИМАНИЕ: не удалось включить автозапуск $SERVICE_BACKUP.timer"
    $SUDO systemctl restart "$SERVICE_BACKUP.timer" \
        || echo "ВНИМАНИЕ: таймер бэкапа БД не перезапустился"

    if $SUDO systemctl is-active "$SERVICE_BACKUP.timer" >/dev/null 2>&1; then
        echo "таймер $SERVICE_BACKUP.timer: active"
    else
        echo "ВНИМАНИЕ: таймер $SERVICE_BACKUP.timer не active —"
        echo "  резервные копии БД создаваться не будут."
    fi
fi

step "7/7 Проверка"
sleep 2
$SUDO systemctl is-active "$SERVICE_ROOT" >/dev/null \
    && echo "сервис $SERVICE_ROOT: active" \
    || { echo "ОШИБКА: $SERVICE_ROOT не active"; $SUDO systemctl status "$SERVICE_ROOT" --no-pager | tail -20; exit 1; }

# Поллер депозита — отдельный процесс (не внутри gunicorn). Без него
# входящие ROOT не зачисляются, поэтому его состояние проверяем явно.
if [ -f "/etc/systemd/system/$SERVICE_POLLER.service" ]; then
    $SUDO systemctl is-active "$SERVICE_POLLER" >/dev/null \
        && echo "сервис $SERVICE_POLLER: active" \
        || {
            echo "ОШИБКА: $SERVICE_POLLER не active — депозит ROOT не работает"
            $SUDO systemctl status "$SERVICE_POLLER" --no-pager | tail -20
            exit 1
        }
else
    echo "ВНИМАНИЕ: $SERVICE_POLLER не установлен — депозит ROOT не работает"
fi

# Состояние TON: сеть, минтер, адрес приёма, рубильники. Секретов не
# печатает. Падает только если приём включён, а принимать некуда — иначе
# деплой молча выкатывает нерабочий приём денег.
cd "$APP_ROOT/backend"
if ! "$VENV/bin/python" -m scripts.check_ton_config; then
    echo "ОШИБКА: TON-конфигурация не готова (см. ПРОБЛЕМЫ выше)"
    exit 1
fi
# Telegram-бот: вебхук, команды, кнопка меню.
#
# Ставим сами, а не руками в @BotFather: адрес вебхука зависит от домена,
# и после переезда он должен обновиться деплоем. Скрипт идемпотентен и
# печатает состояние со стороны Telegram.
#
# Не роняем деплой: без токена бот просто не настроен, а сайт и игра
# работают. Падение здесь означало бы, что нельзя выкатить игру из-за
# отсутствующего бота.
if "$VENV/bin/python" -m scripts.setup_telegram_bot; then
    echo "telegram-бот: настроен"
else
    echo "ВНИМАНИЕ: Telegram-бот не настроен (см. сообщение выше)."
    echo "  Игра и сайт работают; бот не отвечает на /start и не шлёт уведомления."
fi
cd "$APP_ROOT"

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
