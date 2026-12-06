# ROOT mainnet — процедура запуска

Документ фиксирует последовательность выпуска ROOT в **mainnet**. Контракт
и скрипты — те же, что прошли репетицию в testnet
(`docs/testnet-rehearsal-report.md`), хэши кода сверены.

Дата: 03.12.2026. Статус: ожидает подтверждения владельца.

## 1. Что уже доказано в testnet

| Проверка | Результат |
|---|---|
| Код минтера | `b561d548645c984f46958f0bc325b0d3a0d2d89803f7333061f5160c75e25965` |
| Код кошелька (без library) | `9a1da7521fa257bb89429c442fc2c3a905f5fe9304dfd4e4a28b4a5148819866` |
| `decimals` | **8** (подтверждено индексатором) |
| Эмиссия | 1 000 000 000 ROOT одной операцией |
| Выплата на пустой адрес | доходит, сверка по `query_id` + сумме работает |
| `drop_admin` | выполнен, `admin = addr_none`, восстановление невозможно |
| Library cell | **не используется** (700 TON не тратятся) |

Хэши пересобраны локально 03.12.2026 и **совпали** с репетицией — то есть
в репозитории лежит ровно тот контракт, который проверен.

## 2. Предусловия (проверить до старта)

| Условие | Сейчас | Что нужно |
|---|---|---|
| TON на кошельке выплат в mainnet | **0** (адрес даже не инициализирован) | пополнить на **3–5 TON** |
| Метаданные доступны по HTTPS | да, `/root-jetton.json` отвечает 200 | готово |
| Логотип по HTTPS | да, `/root-token.png` отвечает 200 | готово |
| Ключ TonCenter для mainnet | нет | получить в @toncenter (Free = 1 ключ на сеть, для testnet уже использован) |
| Seed-фраза офлайн | у владельца | подтвердить наличие двух копий |

**Про количество TON.** Репетиция показала: деплой `0.5 TON`, газа ушло
`0.00017 TON`; `mint` требует `0.1 TON` и покрывает создание кошелька
получателя; `drop_admin` — `0.05 TON`. Итого технически хватает **~0.75 TON**.
Берём 3–5 TON с запасом на непредвиденное и на первые выплаты игрокам.

## 3. Последовательность (8 шагов)

Все команды — на машине владельца, где лежит seed-фраза. **Сервер к этому
не причастен:** приватного ключа там нет и не будет.

### Шаг 0. Подготовка окружения контракта

```bash
cd /home/Roman/projects/jetton-contract
node -v && npx blueprint --version
```

### Шаг 1. Сборка и сверка хэшей

```bash
npx blueprint build
```

Хэши **обязаны** совпасть с §1. Если не совпали — контракт отличается от
проверенного, стоп.

### Шаг 2. Деплой минтера в mainnet

```bash
npx blueprint run deployJettonMinterNoLibrary --mainnet --tonconnect
```

Скрипт спросит:
- адрес администратора → кошелёк выплат `0QAqDpRYGNJLa4AqlgoLdTZK9FwCdS0xX0cwSur8LuTRz2I4`;
- metadata URI → `https://himeraprotocol.pro/root-jetton.json`.

Выведет адрес минтера и хэш кошелька. **Записать адрес минтера** — он нужен
на шагах 4 и 7, и его нельзя потерять.

### Шаг 3. Проверка минтера до эмиссии

```bash
cd /home/Roman/projects/jetton-contract
npx ts-node --transpile-only \
  --compiler-options '{"module":"commonjs","skipLibCheck":true}' \
  scripts/checkMinter.ts <АДРЕС_МИНТЕРА> --mainnet
```

Скрипт только читает сеть. Убедиться: `total_supply = 0`,
`admin = кошелёк выплат`, `статус контракта = active`.

### Шаг 4. Выпуск эмиссии

```bash
npx blueprint run mintRoot --mainnet --tonconnect \
  <АДРЕС_МИНТЕРА> \
  0QAqDpRYGNJLa4AqlgoLdTZK9FwCdS0xX0cwSur8LuTRz2I4 \
  1000000000
```

Одна операция: 1 000 000 000 ROOT на кошелёк выплат.

### Шаг 5. Проверка метаданных в блокчейне (критично)

```bash
curl -s "https://tonapi.io/v2/jettons/<АДРЕС_МИНТЕРА>" | python3 -m json.tool | head -40
```

Проверить по ответу индексатора, а не по своему файлу:
- `decimals` = **8**, не 9;
- `total_supply` = `100000000000000000` нано;
- `symbol` / `name` = `ROOT`;
- `image` ведёт на `https://himeraprotocol.pro/root-token.png`.

**Если `decimals` не 8 — стоп, не отзывать админство.** Причина: игроки
увидели бы в 10 раз меньше, чем у них есть.

### Шаг 6. `drop_admin` — необратимо, строго последним

Перед подписью проверить, что `next_admin` пуст:

```bash
npx ts-node --transpile-only \
  --compiler-options '{"module":"commonjs","skipLibCheck":true}' \
  scripts/checkMinter.ts <АДРЕС_МИНТЕРА> --mainnet
```

Строка `admin` должна показать кошелёк выплат, а не `none`. Если там уже
`none`, значит админство отозвано раньше — дальнейшие шаги бессмысленны.

Затем:

```bash
npx blueprint run dropAdmin --mainnet --tonconnect <АДРЕС_МИНТЕРА>
```

После этой транзакции допечатать ROOT, изменить метаданные или заменить код
не сможет **никто**, включая владельца.

### Шаг 7. Проверка после отзыва

```bash
curl -s "https://tonapi.io/v2/jettons/<АДРЕС_МИНТЕРА>" | python3 -c "
import json,sys; d=json.load(sys.stdin)
print('admin:', d.get('admin'))
print('supply:', d.get('total_supply'))
print('decimals:', d.get('metadata',{}).get('decimals'))"
```

`admin` должен быть пустым (`none`/`null`). Флаг `mintable` может оставаться
`true` — это дефект контракта, ориентироваться **только** на `admin`.

### Шаг 8. Переключение игры на mainnet

На сервере, в `backend/.env`:

```dotenv
TON_NETWORK=mainnet
TON_API_ENDPOINT=https://toncenter.com/api/v2
TON_INDEXER_ENDPOINT=https://tonapi.io/v2
TON_ROOT_JETTON_MASTER=<АДРЕС_МИНТЕРА>
TON_API_KEY=<mainnet-ключ TonCenter>
```

Затем **обязательно перезапустить оба сервиса** — `_SENDER_JETTON_CACHE`
кэширует адрес jetton-кошелька отправителя на процесс и без рестарта
батчи уйдут на старый минтер:

```bash
sudo systemctl restart root-game root-game-deposit-poller
```

CMS-адреса (`ton.payout_wallet`, `ton.deposit_wallet`,
`ton.payout_wallet_public_key`) обновляются на mainnet-значения.

## 4. Откат

Технического отката нет: `drop_admin` необратим, минтер нельзя изменить.
Единственный «откат» — новый минтер и новые адреса во всех конфигах.
Поэтому шаги 5 и 6 выполняются в этом порядке и с проверками.

До шага 6 откат возможен: минтер можно не использовать, а развернуть новый
(стоимость деплоя — около 0.5 TON).

## 5. Что нужно от владельца

1. **Подтвердить** процедуру (шаги 2–8).
2. **Пополнить** кошелёк выплат в mainnet на 3–5 TON.
3. **Получить** ключ TonCenter для mainnet.
4. Подтвердить, что seed-фраза есть в двух офлайн-местах.

Деплой выполняет владелец вручную через Tonkeeper — сервер и агент к ключам
не допускаются.

## 6. Проверено по сети (06.12.2026)

Проверка через tonapi показала, что адрес кошелька выплат, указанный выше
(`0QAqDpRY…`), относится к **testnet** — в mainnet такого аккаунта нет
(`status=nonexist`, баланс 0). Все выпущенные ROOT находятся на другом
кошельке.

| Сеть | Адрес | Состояние |
|---|---|---|
| mainnet | `EQB-xwO-7u0OhJ7tJeEBed7FSB3Zk7GEA9o03YCXYL0cKIKV` (raw `0:7ec703…`) | активен, 22.88 TON, 999 999 600 ROOT |
| testnet | `kQAqDpRYGNJLa4AqlgoLdTZK9FwCdS0xX0cwSur8LuTRzz_9` (raw `0:2a0e9458…`) | активен, 0.99 TON |

Почему адреса разные: у **Wallet V5R1** адрес зависит от `wallet_id`, а он
включает network global id. Один и тот же ключ даёт разные адреса в mainnet и
testnet — в отличие от V4R2, где адрес от сети не зависит.

Подтверждение, что mainnet-кошелёк — именно кошелёк проекта (история
`0:7ec703…`):

| Когда | Событие |
|---|---|
| 2026-11-25 04:43 | получено 23.6 TON (пополнение) |
| 2026-12-04 04:22 | развёрнут контракт `wallet_v5r1` |
| 2026-12-04 04:45 | **JettonMint 1 000 000 000 ROOT** (то есть кошелёк был админом минтера) |
| 2026-12-04 | 4 перевода по 100 ROOT (тестовые) |

Минтер ROOT (mainnet, проверено): `EQDiOqUMzJk3P4PiTfG55_MQ-YbvuK3ZI9BIum0XB3QOw7t5`
— `name/symbol = ROOT`, `decimals = 8`, `total_supply = 1e18`, `admin` отозван.

**Что из этого следует для конфигурации.** `ton.payout_wallet` и
`ton.deposit_wallet` в CMS должны содержать mainnet-адрес
(`0:7ec703…` / `EQB-xwO…`), а не `0QAqDpRY…`. Если в CMS остался адрес из
раздела 3, игроки отправят ROOT на аккаунт, ключа от которого в mainnet нет.
Деплой теперь проверяет это сам: `backend/scripts/check_ton_config.py`
спрашивает состояние адреса в сети и предупреждает, если он не существует.
