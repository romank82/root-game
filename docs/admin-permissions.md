# Административные полномочия

## Текущая модель

**Super-admin имеет ВСЕ permissions напрямую — без исключений и без выдачи.**
Ни один грант ему не нужен и ни один грант его не ограничивает: ни
отсутствие права в каталоге, ни деактивация права, ни выданный режим
`requires_super_admin_approval`. Супер-админ не разрешает себе права
поштучно — это и есть смысл роли.

Правило живёт в `get_permission_execution_mode` (`app/admin_access.py`):
ветка `is_super_admin` возвращает `direct` до любых проверок каталога и
грантов. Инвариант закреплён тестом
`tests/test_admin_access_superadmin.py` — в том числе случаем «права нет в
каталоге вообще».

Практическое следствие: новая миграция, добавляющая право, ничего не
требует от владельца. Раздел админки открывается сразу.

Обычный admin получает индивидуальный grant с `direct` или
`requires_super_admin_approval`.

Текущий каталог (32 права):

| Категория | Права |
|---|---|
| `administration` | `admins.read`, `admins.manage`, `admin_permissions.manage`, `admin_approvals.read`, `admin_approvals.review`, `audit.read` |
| `players` | `players.read`, `players.manage`, `players.restrict`, `players.block`, `support.manage` |
| `content` | `missions.read`, `missions.manage`, `seasons.read`, `seasons.manage`, `ar_objects.read`, `ar_objects.manage` |
| `teams` | `teams.read`, `teams.manage` |
| `economy` | `economy.read`, `key_rules.read`, `key_rules.manage`, `reward_pools.read`, `reward_pools.manage` |
| `geo` | `geo_zones.read`, `geo_zones.manage`, `geo_audit.read`, `geo_audit.manage` |
| `minigame` | `minigame_profiles.read`, `minigame_profiles.manage` |
| `system_settings` | `system_settings.read`, `system_settings.manage` |

`support.manage` — обращения игроков в поддержку: список тикетов из
Telegram-бота, переписка, ответ игроку, закрытие и переоткрытие. Отдельно
от `players.manage`: обращения не деньги, но и не всякому админу нужны.

`geo_audit.read` — просмотр флагов античита и истории review.
`geo_audit.manage` — снятие или подтверждение флагов античита (anticheat.review).

`players.manage` — игрок-ориентированные ручные операции, требующие админ-вмешательства:
кошелёк (5.4, `player.wallet_credit/debit`), инвентарь (5.5,
`player.inventory_grant/revoke`), миссии (5.6, `player.mission_cancel/...`).
Разрешённые action_type для каждого поддомена — в каталоге action_type соответствующих модулей.

`players.restrict` (5.7) — создание и снятие гранулярных ограничений:
`chat_restricted`, `transfer_restricted`, `team_restricted`,
`mission_restricted`, `payment_restricted`, `withdrawal_restricted`
(action_type `player.restriction_create` / `player.restriction_revoke`).
Эти типы не запирают вход и не меняют `GamePlayer.status`.

`players.block` (5.7) — те же операции для запирающих типов ограничений:
`blocked` и `suspended`. Они переводят `GamePlayer.status` в не-active
(вход запрещён), поэтому требуют отдельного, более чувствительного гранта.
При create/revoke статус синхронизируется всегда; истёкшие ограничения
лениво снимаются (lazy expiry) и не блокируют вход навсегда.

Mission runtime policies (`mission_runtime_policies`) управляются тем же
правом `missions.manage` — это конфигурация правил входа конкретной миссии,
не отдельный домен.

## Защиты
Нельзя деактивировать себя или последнего active super-admin.
Деактивация отзывает все server-side sessions target admin.
Изменения прав и админ-аккаунтов аудитируются.

## Целевое расширение
Добавляются permissions для content, players, teams, wallets, transfers,
withdrawals, geo, shop, economy, countries, system settings и errors.
Инициатор не может выдать себе право или одобрить собственную заявку.
