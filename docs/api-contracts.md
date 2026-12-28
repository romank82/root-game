# API-контракты

## Public/game API
- `POST /api/v1/auth/telegram`
- `POST /api/v1/auth/logout`
- `GET /api/v1/content/tutorial-videos` — публичная карта обучающих YouTube-роликов по языкам (read-only)
- `GET /api/v1/engine/bootstrap`
- `GET /api/v1/engine/me/referral` — карточка рефералки игрока (Sprint Referral R-5), read-only
- `POST /api/v1/engine/missions/{mission_id}/submit`
- `POST /api/v1/engine/missions/{mission_id}/start-attempt` — старт серверного таймера текущей попытки мини-игры (cipher/memory/impulse/commutation/laser; для random — выбранной игры); идемпотентно; ответ: `missionId`, `attemptDeadlineAt` (ISO или null), `missionStatus`, `bootstrap`
- `GET /api/v1/engine/missions/{mission_id}/qr-payload` — подписанный QR-payload для миссии в `in_progress`
- `GET /api/v1/engine/fallback-offers`
- `POST /api/v1/engine/fallback-offers/{offer_id}/purchases`
- `GET /api/v1/engine/shop/items` — актуально (Sprint 8.16: каталог shop.catalog; альтернатива основному UI, зарегистрирован в main.py:568)
- `POST /api/v1/engine/shop/items/{item_id}/purchases` — актуально (Sprint 8.16, зарегистрирован в main.py:586)
- `POST /api/v1/engine/teams` — создать команду (201)
- `GET /api/v1/engine/teams/me` — моя команда
- `GET /api/v1/engine/teams/{team_id}` — карточка команды
- `PATCH /api/v1/engine/teams/{team_id}` — обновить профиль (лидер)
- `POST /api/v1/engine/teams/{team_id}/join` — вступить
- `POST /api/v1/engine/teams/{team_id}/leave` — выйти (204)
- `POST /api/v1/engine/teams/{team_id}/members/{player_id}/kick` — исключить (204)
- `POST /api/v1/engine/teams/{team_id}/transfer-leadership` — передать лидерство
- `POST /api/v1/engine/teams/{team_id}/disband` — расформировать (204)
- `POST /api/v1/engine/teams/{team_id}/invitations` — пригласить игрока (201)
- `GET /api/v1/engine/teams/invitations/me` — мои приглашения
- `POST /api/v1/engine/teams/invitations/{invitation_id}/accept` — принять приглашение
- `POST /api/v1/engine/teams/invitations/{invitation_id}/reject` — отклонить приглашение (204)
- `DELETE /api/v1/engine/teams/{team_id}/invitations/{invitation_id}` — отозвать приглашение (204)
- `POST /api/v1/engine/teams/{team_id}/join-requests` — подать заявку (201)
- `GET /api/v1/engine/teams/join-requests/me` — мои заявки
- `DELETE /api/v1/engine/teams/join-requests/{request_id}` — отозвать заявку (204)
- `GET /api/v1/engine/teams/{team_id}/join-requests` — заявки команды (лидер)
- `POST /api/v1/engine/teams/{team_id}/join-requests/{request_id}/approve` — одобрить заявку
- `POST /api/v1/engine/teams/{team_id}/join-requests/{request_id}/reject` — отклонить заявку (204)

`GET /api/v1/engine/bootstrap` returns only public player content. Schema and redaction policy for `Segment.content` and `Mission.content` are defined in `docs/segment-content-contract.md`; validation configuration, answers, and server-side award rules are excluded. Каждая миссия содержит `minigameType` (эффективная игра; у random — выбранная при взятии, иначе совпадает с `missionType`; `null` у типов без мини-игры), а сессии мини-игр отдаются только для выбранной игры; сам набор профилей random-миссии клиенту не отдаётся.

`GET /api/v1/content/tutorial-videos` не требует авторизации и возвращает
карту `ru/en/zh`:

```json
{
  "ru": {"videoId": "…", "url": "https://www.youtube.com/watch?v=…", "embedUrl": "https://www.youtube-nocookie.com/embed/…?rel=0"},
  "en": {"videoId": "…", "url": "…", "embedUrl": "…"},
  "zh": {"videoId": "…", "url": "…", "embedUrl": "…"}
}
```

Если ролик для языка ещё не опубликован, все три поля равны `null` — сайт
скрывает секцию обучения, а бот не показывает кнопку. Источник ID —
`backend/app/tutorial_videos.py` (env-переопределение `TUTORIAL_VIDEO_ID_RU`,
`TUTORIAL_VIDEO_ID_EN`, `TUTORIAL_VIDEO_ID_ZH`); это не секреты.

`GET /api/v1/engine/missions/{mission_id}/qr-payload` (8.6.c) выдаёт
вызывающему игроку подписанный QR-payload для собственной миссии в статусе
`in_progress`. Ответ: `missionId`, `payload` (base64url канонического JSON:
`v`, `playerId`, `missionId`, `nonce`, `iat`, `exp`), `hmac` (HMAC-SHA256
base64url от payload через domain-separated ключ `GAME_SESSION_SECRET`),
`expiresAt` (ISO-8601 UTC) и `ttlSeconds` (300 с). Маршрут read-only и
идемпотентен по эффекту: он не создаёт `PlayerMission`, не меняет статусы и
не пишет ledger/audit; повторный вызов выдаёт свежий payload с новым nonce
(предыдущий остаётся валидным до своего `exp`).
Ошибки: 404 — миссии нет или она не `published`; 403 — миссия `locked`;
409 — `available` (не взята), `completed`, `cancelled`; 503 — сервер не
настроен (`GAME_SESSION_SECRET` пуст). Секреты, `validation_config`,
координаты spawn и другие server-only данные в ответ не входят.
Ограничение «responses never expose QR material» из
`docs/mission-run-contract.md` относится к run/attempt-маршрутам target solo
API, где QR — protected challenge snapshot; здесь QR является разрешённой
видимой презентацией задачи для её владельца (`playerId` входит в подпись,
поэтому скриншот чужого QR не пройдёт проверку в 8.8).
Проверка подписи, принадлежности, свежести и запуск мини-игры —
отдельный маршрут 8.8.

`GET /api/v1/engine/fallback-offers` (4.3b) возвращает только персональные
fallback-предложения вызывающего игрока после первого провала
(`docs/fallback-shop-contract.md`). Каждый ключ-награда миссии — отдельный
оффер (entitlement per (player, mission, item)); оффер содержит: mission
id/slug/title, `entitlementId` (уникальный адрес предложения в API), offer id,
`priceRoot` (цена ключа в ROOT atomic units, из system_settings), quota/remaining
лимиты, presentation status и предмет-ключ
(id/slug/code/title/symbol/category/rarity).
`shop.fallback.enabled=false` → пустой список; item не published / KeyRules
удалён → `status: "disabled"` (derived, без записи в БД). Response никогда не
содержит pool/mode/expiry, policy JSON или server-only метаданные (в т.ч.
`run_entry_count` — номер захода, server-only, в ответ не экспонируется).

Примечание (Sprint 8.17, шаги 8/8b): для многоразовой миссии
(`reentry_cooldown_seconds > 0`) каждый новый заход переармирует
fallback-entitlement: при провале
1-й попытки в новом заходе `status` → `available` (выводится из остатка
`consumed_count < quota_limit`), `run_entry_count` → номер текущего захода.
Оффер снова доступен к покупке; `reference_id` покупки учитывает
`run_entry_count` (ниже).

**Накопление (Sprint 8.17, шаг 8b):** при каждом новом заходе многоразовой
миссии (провал 1-й попытки в новом заходе) `quota_limit` увеличивается на
`reward.amount` (количество в item-награде миссии), `consumed_count`
НЕ сбрасывается. `remainingQuota = quota_limit - consumed_count`
(накопленное минус купленное).

### XOR между заходами (Sprint 8.17.13-fix, 2026-11-09)

Инвариант «ключ либо награда, либо магазин» соблюдается и МЕЖДУ заходами:
если игрок получил ключ наградой (успех после провала в новом заходе),
невыкупленный остаток fallback-депозита закрывается (`quota_limit =
consumed_count`, `status = "exhausted"`). Игрок не может получить второй
ключ из магазина за тот же провал. Уже выкупленное не затрагивается,
`disabled` (админский флаг) не затрагивается. Реализация:
`fallback_shop.close_unspent_after_award`, вызов в
`mission_engine._submit_mission_once` после `_award_mission_rewards`.

`POST /api/v1/engine/fallback-offers/{offer_id}/purchases` (4.4) покупает
fallback-ключ за ROOT в одной атомарной транзакции: debit ROOT
(`WalletTransaction`, `transaction_type="debit"`, amount всегда положительный)
→ выдача ключа (`PlayerItem` upsert + `InventoryEvent("credited")`) →
`consumed_count++`, при достижении quota — `status="exhausted"`. Путевой
параметр исторически назван `offer_id`, но адресует именно `entitlement.id`
(у одного игрока несколько entitlement'ов могут иметь одинаковый `offer_id`,
уникальный адрес — `entitlementId` из GET-ответа). Body отсутствует;
аутентификация — текущая player identity; rate limit 10/minute.
Pre-checks (каждый — HTTP 409 с русским detail): магазин отключён, ключ
недоступен, цена не настроена, предложение недоступно, квота исчерпана,
недостаточно ROOT. Чужой/несуществующий entitlement.id → 404.
Client `Idempotency-Key` не требуется: естественная идемпотентность через
`reference_id = f"{entitlement.id}:{run_entry_count}:{n}"` (Sprint 8.17,
шаг 8: run_entry_count — номер захода, к которому привязан entitlement)
на unique-индексах `WalletTransaction` и `InventoryEvent`; повторный POST
после успешной покупки возвращает прежний committed-результат
(`purchased: true`).
Response: `{"purchased": true, "entitlementId", "consumedCount",
"remainingQuota", "status", "priceRoot", "rootBalance", "item": {id, slug,
code, title, symbol, category, rarity}}`.

`GET /api/v1/engine/shop/items` и
`POST /api/v1/engine/shop/items/{item_id}/purchases` — @deprecated: каталог
`shop.catalog` (Sprint 8.16) реализован как альтернатива и не используется
основным UI; основной flow продажи ключей — fallback-offers (4.3b/4.4) выше.

## Teams API (этап 6.4)

Постоянные команды — сущность `Team` (НЕ `TeamSession` из этапа 3/7).
Player-facing endpoints; admin-модерация команд — этап 6.7. Все мутации —
`@limiter.limit("10/minute")` + player identity; тело и ответы — публичные
данные (без приглашений/заявок — шаг 6.5, без чата — шаг 6.6).

- `POST /api/v1/engine/teams` (201) — создать команду. Body:
  `{"name" (1..128), "description"?, "emblemUrl"?, "joinPolicy"?
  (open|by_request|invite_only, default "by_request"), "maxMembers"? >=1}`.
  Создаёт `Team(status="active")` + `TeamMember(role="leader")` + history
  `joined`. Если игрок уже в активной команде → 409.
- `GET /api/v1/engine/teams/me` — активная команда игрока либо 404
  «Вы не состоите в команде».
- `GET /api/v1/engine/teams/{team_id}` — карточка (только `status="active"`;
  расформированные → 404). Смотрит любой игрок.
- `PATCH /api/v1/engine/teams/{team_id}` (200) — только лидер; изменяет
  только переданные поля. Ответ — сериализованная команда.
- `POST /api/v1/engine/teams/{team_id}/join` (200) — вступить. Guard'ы (409):
  уже в активной команде; `joinPolicy != "open"` (заявки/приглашения — 6.5);
  `maxMembers` достигнут. Повторное вступление после выхода реактивирует
  прежнюю запись `TeamMember` (а не создаёт дубль).
- `POST /api/v1/engine/teams/{team_id}/leave` (204) — выйти. Guard 5.3 (409):
  игрок в активной командной миссии (`team_sessions.status` in
  collecting/ready_to_start/active). Лидер не может выйти (409) — только
  передать лидерство или расформировать.
- `POST /api/v1/engine/teams/{team_id}/members/{player_id}/kick` (204) —
  исключить (только лидер; не себя, не не-участника). History `kicked`
  с `actor_player_id=лидер`.
- `POST /api/v1/engine/teams/{team_id}/transfer-leadership` (200) — передать
  лидерство активному участнику. Атомарно: `team.leader_id`, roles старого
  и нового членства, history `leadership_transferred` (`newLeaderId`).
  Ответ — сериализованная команда.
- `POST /api/v1/engine/teams/{team_id}/disband` (204) — расформировать
  (только лидер). Guard 5.3 для всех участников (409 при активной миссии
  хотя бы у одного). `Team.status="disbanded"`, все active-члены →
  `left`, history `disbanded` для каждого.

Общий ответ карточки команды (create/get/update/join):
`{"id", "name", "description", "emblemUrl", "status", "joinPolicy",
"maxMembers", "memberCount", "leader": {"id", "displayName"},
"members": [{"id", "role", "joinedAt"}]}` — только active-состав, без
приватных данных участников. Idempotency-Key не требуется: уникальные
индексы `uq_team_members_team_player` / `uq_team_members_active_player` +
статус-машина дают естественную идемпотентность вступления.
Физического удаления нет: lifecycle active → disbanded, история состава
(`team_membership_history`) immutable.

## Teams API (этап 6.5)

Приглашения и заявки на вступление. Player-facing, все — `@limiter.limit("10/minute")`
+ player identity. Статус-машины соответствуют `CheckConstraint` моделей (6.2);
«одна pending на пару» страхуется partial-unique индексами
`uq_team_invitations_pending` / `uq_team_join_requests_pending`. Ленивый expire:
просроченное приглашение (`expires_at < now`) помечается `expired` при первом
обращении к accept/reject/cancel/list и не показывается игроку.

Способы вступления по `joinPolicy`:
- `open` → `POST /teams/{id}/join` (6.4);
- `by_request` → `POST /teams/{id}/join-requests` (лидер решает approve/reject);
- `invite_only` → только по приглашению лидера (`POST /teams/{id}/invitations`).

Приглашения (инициирует лидер):

- `POST /api/v1/engine/teams/{team_id}/invitations` (201) — пригласить игрока.
  Body: `{"invitedPlayerId"(1..64), "message"? (<=2000), "ttlHours"? (>=1)}`.
  TTL по умолчанию — system setting `invite.ttl_hours` (дефолт 72 часа).
  Guard'ы (409): не лидер — 403; приглашение самого себя; цель уже в активной
  команде; уже есть pending-приглашение этой паре; команда заполнена
  (`maxMembers` достигнут). Ответ — сериализованное приглашение (см. ниже).
- `GET /api/v1/engine/teams/invitations/me` (200) — список pending-приглашений
  игрока (просроченные исключаются после ленивого expire), новые первыми.
- `POST /api/v1/engine/teams/invitations/{invitation_id}/accept` (200) — принять:
  реактивация/INSERT `TeamMember` (как в 6.4, без дублей), history `joined`
  (`metadata.via="invitation"`), статус → `accepted`, `respondedAt`.
  Guard'ы (409): игрок уже в активной команде; команда заполнена;
  приглашение уже обработано/просрочено; чужое/несуществующее — 404.
- `POST /api/v1/engine/teams/invitations/{invitation_id}/reject` (204) — статус →
  `rejected`, `respondedAt`.
- `DELETE /api/v1/engine/teams/{team_id}/invitations/{invitation_id}` (204) —
  отозвать приглашение (только лидер этой команды): статус → `cancelled`.

Заявки (инициирует игрок):

- `POST /api/v1/engine/teams/{team_id}/join-requests` (201) — подать заявку.
  Body: `{"message"? (<=2000)}`. Guard'ы (409): игрок уже в активной команде;
  `joinPolicy == "open"` («вступайте напрямую через POST /teams/{id}/join»);
  `joinPolicy == "invite_only"` («только по приглашению»);
  уже есть pending-заявка этой паре. Ответ — сериализованная заявка.
- `GET /api/v1/engine/teams/join-requests/me` (200) — список pending-заявок игрока.
- `DELETE /api/v1/engine/teams/join-requests/{request_id}` (204) — отозвать свою
  заявку (только автор): статус → `cancelled`.
- `GET /api/v1/engine/teams/{team_id}/join-requests` (200) — заявки команды
  (только лидер; не-лидер-участник — 403, не-участник — 404). Query `?status=`
  (default `pending`, можно `accepted`/`rejected`/`cancelled`).
- `POST /api/v1/engine/teams/{team_id}/join-requests/{request_id}/approve`
  (200) — одобрить (только лидер): реактивация/INSERT `TeamMember`, history
  `joined` (`metadata.via="join_request"`), статус → `accepted`,
  `respondedByPlayerId`=лидер. Guard'ы (409): заявитель уже в активной команде;
  команда заполнена; заявка уже обработана.
- `POST /api/v1/engine/teams/{team_id}/join-requests/{request_id}/reject`
  (204) — отклонить (только лидер): статус → `rejected`,
  `respondedByPlayerId`, `respondedAt`.

Ответ приглашения: `{"id", "teamId", "invitedPlayerId", "invitedByPlayerId",
"status", "message", "expiresAt", "respondedAt"}`.
Ответ заявки: `{"id", "teamId", "playerId", "status", "message",
"respondedByPlayerId", "respondedAt"}`.
Ответ accept/approve — карточка команды (та же схема, что в 6.4).
2020+ статусов нет: никакого физического удаления, неизменяемые записи
(`TeamMembershipHistory`, `respondedAt`/статусы — только переход вперёд).

## Чат командной сессии (этап 6.6-a / 6.6-b)

Чат существует ТОЛЬКО внутри `TeamSession` (временной runtime-сборки под
командную миссию): постоянной сущности «команда» в игре нет. Таблица
`team_session_messages` (миграция `07b86e10e2c6`): `id`, `team_session_id`
(FK RESTRICT), `player_id` (FK RESTRICT), `text` (<= 1000), `status`
(`visible`|`hidden` — задел под модерацию 6.7.b), `created_at`/`updated_at`.
Физического удаления нет: скрытие — `status='hidden'`, такие сообщения в
выдачу не попадают.

Доступ — только активные участники сессии (`TeamSessionMember.status` in
`joined`/`ready`) и только пока сессия в `collecting`/`ready_to_start`/`active`.
Несуществующая сессия — 404 «Командная сессия не найдена.»; не участник — 404
«Вы не участник этой сессии.» (существование сессии не раскрывается);
завершённая сессия (`succeeded`/`failed`/`expired`/`cancelled_before_start`) —
409 «Сессия завершена. Чат недоступен.».

- `GET /api/v1/engine/team-missions/sessions/{session_id}/messages` (200) —
  список. Query: `limit` (default 50, max 200), `before` (ISO-8601; курсор —
  `createdAt` самого старого загруженного сообщения). Выдача — новые сверху:
  `{"messages": [{"id", "playerId", "displayName", "text", "createdAt"}],
  "hasMore": bool, "limit": int}`. `displayName` — `GamePlayer.display_name`
  автора (nullable: клиент показывает `playerId`, если имени нет);
  `createdAt` — aware ISO-8601. Скрытые (`hidden`) сообщения не отдаются.
- `POST /api/v1/engine/team-missions/sessions/{session_id}/messages` (200) —
  отправить сообщение. Body: `{"text" (1..1000, пробелы по краям срезаются)}`.
  Ответ — созданное сообщение `{"id", "playerId", "displayName", "text",
  "createdAt"}`. Пустой/пробельный текст — 422 «Сообщение не может быть
  пустым.»; длиннее 1000 символов — 422 «Сообщение слишком длинное (макс.
  1000).». Rate limit — `@limiter.limit("10/minute")`, только участники сессии.

Пагинация: при `hasMore=true` следующий запрос — `before=<createdAt последнего
элемента списка>`. `offset` не используется: `id` — uuid-подобный
(`team-msg-<hex>`), не монотонный. Текст — plain text (клиент рендерит как
текст, не HTML); содержимое чата не пишется в `admin_audit_log`/`AppError`
(требование `docs/geo-team-mission-contract.md`).

## Planned geo/team API (not implemented)

The following target routes require authenticated player identity and an
idempotency key for every mutation:

- `POST /api/v1/engine/missions/{mission_id}/team-sessions/join`
- `POST /api/v1/engine/team-sessions/{session_id}/ready`
- `POST /api/v1/engine/team-sessions/{session_id}/leave`
- `GET /api/v1/engine/team-sessions/{session_id}`
- `POST /api/v1/engine/mission-runs/{run_id}/attempts`
- `POST /api/v1/engine/mission-attempts/{attempt_id}/submit`

Responses expose only caller-permitted state and never raw location proofs,
protected QR data, challenge validation material, other players private data,
or settlement internals. Exact behavior is defined in
`docs/geo-team-mission-contract.md`.

## POST /api/v1/engine/missions/{mission_id}/location-proof

Solo location proof (Sprint 8.5). Сервер проверяет присутствие
(`GeoZone`, `is_inside_zone`), accuracy (`GeoZone.max_location_accuracy_meters`,
если задан) и создаёт `LocationProof` (без сырых координат; `zone_id = zone.slug`).
Гейт на завершение миссии — `geo.solo_proof_mode=enforce` (default off).

**Request:**
```json
{
  "latitude": 55.7558,
  "longitude": 37.6173,
  "accuracy_meters": 10.0
}
```
latitude [-90, 90]; longitude [-180, 180]; accuracy_meters (0;100000].

Response (200; verified=false — точка вне зоны или accuracy хуже лимита,
это НЕ ошибка):

```json
{
  "missionId": "mission-...",
  "zoneId": "zone-slug",
  "verified": true,
  "expiresAt": "2026-11-12T12:00:00+00:00"
}
```
Ошибки: 403 (страна/неактивен), 404 (игрок/миссия/прогресс),
409 (team / не in_progress / зона недоступна), 422 (payload / нет geo_zone_id).

## POST /api/v1/players/transfer

P2P-перевод ROOT между игроками. Идемпотентность по `(from_player_id, request_id)`.
Финансовая операция: row-lock кошельков (PG), списание газа, дневной лимит.

**Request** (ровно одно из `amount` / `amount_nano`):
```json
{
  "to_player_id": "player-...",
  "amount": 10,              // целые ROOT (legacy, additive)
  "amount_nano": 1050000000, // наноROOT (1 ROOT = 10^8), приоритетнее amount
  "request_id": "req-..."
}
```

amount: int > 0 (целые ROOT, обратная совместимость);

amount_nano: int > 0 (наноROOT; дробный ввод 0.5 = 50000000);

ровно одно из двух обязательно (model_validator);

request_id: 1..64, идемпотентность.

Response (additive; *Nano — точные значения):

```json
{
  "transferId": "player-transfer-...",
  "fromPlayerId": "player-...",
  "toPlayerId": "player-...",
  "amount": 10,              // floor(amount_nano / 10^8), для 0.5 = 0
  "amountNano": 1050000000,
  "status": "completed",
  "fromBalance": 990,        // floor(available_balance_nano / 10^8)
  "toBalance": 610,
  "fromBalanceNano": 99050000000,
  "toBalanceNano": 61000000000
}
```
Ошибки: 422 (сумма/min/max), 403 (earned-порог, blocked, transfer_restricted),
404 (получатель), 409 (недостаточно ROOT), 429 (daily), 402 (недостаточно газа).

Лимиты (CMS, целые ROOT): economy.transfer_min_amount (default 1; для дробей
< 1 ROOT — 0), economy.transfer_max_amount (10000), economy.daily_transfer_limit
(50000, UTC-сутки, считается по amount_nano), economy.transfer_minimum_earned_root
(50, только mission_reward), economy.gas_fee_percent (1).

## Admin API
- `POST /api/v1/admin/auth/login`
- `GET /api/v1/admin/auth/me` — текущий admin без credentials/session token.
- `POST /api/v1/admin/auth/logout`
- `/api/v1/admin/missions` — list/get/create/update/publish/unpublish/translations.
  - `GET /api/v1/admin/missions` — list; query: `chapter_id` (string, optional, 8.23) — фильтр по главе.
  - Сериализация миссии содержит `translationStatus` (`none` / `partial` /
    `complete`) — Trans-2b-2; сама карта переводов в list/get не отдаётся
    (только через `/translations`), чтобы списки не разрастались текстом.
  - `GET /api/v1/admin/missions/{mission_id}/translations` — карта переводов
    контента; право `missions.read`. Ответ: `missionId`, `translations`
    (`{language: {title, description, contentUi}}`), `translationStatus`,
    `supportedLanguages` (из CMS `content.supported_languages`),
    `requiredContentUiKeys` — какие `content.ui`-ключи миссии нужно повторить
    в переводе, чтобы статус стал `complete`.
  - `PUT /api/v1/admin/missions/{mission_id}/translations` — полная замена
    карты переводов; право `missions.manage`. Тело:
    `{"translations": {"en": {"title": "...", "description": "...",
    "contentUi": {"label": "..."}}}}`. Правила:
    - язык обязан быть в `content.supported_languages` (иначе 422);
      `ru` обязателен в CMS-списке как базовый язык-оригинал и не переводится;
    - разрешены только поля `title` (≤255), `description` (≤20000) и
      `contentUi` с ключами контракта `content_contract`:
      `label`, `question`, `inputPlaceholder`, `successTitle`, `successText`,
      `instruction`, `wrongAnswerText`, `lineNumber`, `placeholder`,
      `joinTitle`, `joinText`, `waitingText`, `readyText`, `activeText`,
      `failureText`, `blocks` (массив непустых строк, ≤100 блоков по ≤2000
      символов); технические ключи (`drumCount`, `alphabet`, `combination`,
      `timeLimitSeconds`, `maxBlocks`, `rewardPreview`) не переводятся —
      неизвестный ключ или поле дают 422;
    - пустые строки означают «перевода нет» и не сохраняются;
    - `translationStatus` пересчитывается сервером: `complete` — каждый язык
      из CMS-списка, кроме `ru`, имеет `title`, `description` и все
      `requiredContentUiKeys` (если `content.ui` миссии непустой);
      `partial` — заполнен хотя бы один не-базовый язык; `none` — пусто;
    - каждое сохранение пишет immutable `admin_audit_log`
      (`mission.translations_updated`), в метаданных только языки, статус и
      required-ключи — без текста перевода.
  - `PATCH /api/v1/admin/missions/{mission_id}` проверяет связь с профилем
    мини-игры (`_validate_mission_profile_link`) только когда меняются
    `mission_type` или `minigame_profile_id`: правка прочих полей старой
    миссии не блокируется.
  - `mission_type=random` — случайная мини-игра (только `solo`/`story`, не
    `team`): миссия хранит `random_minigame_profile_ids` (2..5 id
    опубликованных профилей, по одному на игру); `minigame_profile_id` у неё
    `null`, `validation_config.validator = "random_match"`. Набор проверяется
    при create/PATCH и публикации; сервер выбирает игру равновероятно при
    взятии и фиксирует её на заход (см. `docs/minigame-random.md`).
  - Категория участия (`mission_category`) определяется форматом:
    `mission_type=team` → `team`, остальные → `solo`. Несовпадение — 422;
    `race`/`co-op` зарезервированы, но рантаймом не реализованы.
  - Публикация legacy-типов `text_answer` и `code_repair` запрещена (422):
    у игрока для них нет экрана. Уже опубликованные legacy-миссии остаются
    как есть; снять их с публикации можно, опубликовать заново — нельзя.
  - `POST /api/v1/admin/missions/{mission_id}/publish` требует
    `translationStatus == 'complete'` (иначе 422 «Перевод не завершён…»).
    Правка `content`/`validation_config` уже опубликованной миссии через
    `PATCH` проверяется `_validate_for_publish` без требования переводов
    (не блокируем сопровождение ранее опубликованного контента).
- `/api/v1/admin/segments` — list/get/create/update/publish/unpublish/archive;
  physical `DELETE` is unavailable.
  - `GET /api/v1/admin/segments` — list; query: `chapter_id` (string, optional, 8.23) — фильтр по главе.
  - `GET /api/v1/admin/segments` and `GET /{segment_id}` require direct
    `segments.read`;
  - create/update/publish/unpublish/archive require direct `segments.manage`;
  - create/update accept ordered links as `linkedMissions`, each with
    `missionId` and `sortOrder`;
  - every linked Mission must exist and have the same `chapterId` as Segment;
  - SegmentMission links use lifecycle `active -> archived`; API never
    physically deletes a link;
  - update archives omitted active links, updates `sortOrder` only for active
    links, and creates a new immutable link record when a previously archived
    `(segmentId, missionId)` pair is added again;
  - at most one active link may exist for a `(segmentId, missionId)` pair;
  - publishing requires at least one active linked Mission, and every active
    linked Mission must be `published`;
  - `archived` Segment is final and cannot be published, unpublished, or edited.
  - Chapter ID / Story node ID — после 8.24 выбираются из dropdown (созданных через
    admin/chapters, admin/story-nodes). Сейчас — текстовый input.
- `/api/v1/admin/reward-pools` — list/get/create/update; entries передаются и заменяются целиком в payload (`entries`); статус меняется через PATCH (draft/published); physical DELETE недоступен.
- `/api/v1/admin/geo-zones` — list/get/create/update; типы: radius/polygon/poi/event, cross-field-валидация геометрии в Python-контракте; статус меняется через PATCH (draft/published/archived); physical DELETE недоступен.
- `/api/v1/admin/ar-objects` — list/get/create/update; AR-объекты привязаны к геозонам через `geoZoneId` (FK ondelete=RESTRICT); cross-field-валидация окна доступности `startsAt`/`endsAt`; статус меняется через PATCH (draft/published/archived); physical DELETE недоступен.
- `/api/v1/admin/admins` — list/create/grant/revoke/deactivate/reactivate.
- `/api/v1/admin/approvals` — список собственных заявок (creation unavailable);
  super-admin видит все заявки.
- `POST /api/v1/admin/approvals/{id}/approve` — только другой super-admin.
- `POST /api/v1/admin/approvals/{id}/reject` — только другой super-admin.
- `POST /api/v1/admin/approvals/{id}/cancel` — только инициатор и только для
  заявки в состоянии `pending`.

Approval states: `pending`, `approved`, `rejected`, `expired`, `cancelled`,
`executed`, `execution_failed`. Final states cannot be reused for execution.
- `/api/v1/admin/system-settings` — catalog/list/get/update non-sensitive
  settings; sensitive changes use a dedicated approval workflow.
- `/api/v1/admin/players` — list (search/status/authProvider filters, limit/offset).
- `/api/v1/admin/players/{id}` — player card (wallet, inventory, missions, restrictions, recent transactions, stats: totalMissionsCompleted, totalRootEarned (floor ROOT), totalRootSpent, totalRootEarnedNano, totalRootSpentNano).
- `POST /api/v1/admin/players/{id}/wallet-adjustment` — ручное начисление/списание ROOT
  (`direction=credit|debit`, `amount>0`, `reason`, `request_id`). При direct-grant и сумме
  ниже `economy.manual_adjustment_approval_threshold` — прямое исполнение (200), иначе 201 (approval-заявка).
- `POST /api/v1/admin/players/wallet-adjustment-requests/{approval_id}/execute` — исполнение
  approved заявки, только super-admin, только `player.wallet_credit|player.wallet_debit`.
- При direct-grant: сумма ниже порога → 200 (прямое исполнение); сумма ≥ порога
  или approval-grant → 201 (approval-заявка). Super-admin всегда исполняет напрямую
  (по конвенции проекта он не создаёт заявки).
- `POST /api/v1/admin/players/{id}/inventory-item-adjustment` — ручная выдача/отзыв предмета
  (`direction=grant|revoke`, `item_id`, `quantity>0`, `reason`, `request_id`). При direct-grant и
  количестве ниже `gameplay.manual_item_adjustment_approval_threshold` — прямое исполнение (200),
  иначе 201 (approval-заявка). Ответ: ключ `inventoryEvent` (+ `playerItem`, `idempotent`).
- `POST /api/v1/admin/players/inventory-item-adjustment-requests/{approval_id}/execute` — исполнение
  approved заявки, только super-admin, только `player.inventory_grant|player.inventory_revoke`.
- `POST /api/v1/admin/players/{id}/missions/{mission_id}/mission-cancel` — снять/отменить миссию
  (`reason`, `request_id`, `expires_at?`, `invalidate_fallback_entitlement=false`). При
  `players.manage` direct-grant — прямое исполнение (200); при `requires_super_admin_approval`
  — 201 (approval-заявка `player.mission_cancel`). Устанавливает терминальный статус `cancelled`
  из `available`/`in_progress`; `completed`/`cancelled` — 409. Повтор с тем же `request_id` —
  200 `idempotent` (признак — запись в immutable admin_audit_log). Ресурсы при отмене не
  возвращаются (компенсация — 5.4/5.5). Fallback-entitlement отключается (available -> disabled)
  только при `invalidate_fallback_entitlement=true`; exhausted/disabled не трогаются.
- `POST /api/v1/admin/players/mission-cancel-requests/{approval_id}/execute` — исполнение approved
  заявки, только super-admin, только `player.mission_cancel`.
- `POST /api/v1/admin/players/{id}/missions/{mission_id}/mission-force-complete` — принудительно
  завершить миссию (`reason`, `request_id`, `expires_at?`, `award_rewards=true`). Прямое исполнение
  при direct-grant (super-admin или суммарные ROOT-награды < `economy.mission_force_complete_approval_threshold`),
  иначе 201 (approval-заявка `player.mission_force_complete`). Статус `completed` из
  `available`/`in_progress`/`locked`; `completed`/`cancelled` — 409. Повтор с тем же `request_id` — 200
  `idempotent` (replay из immutable admin_audit_log). Entry-ресурсы не возвращаются.
- `POST /api/v1/admin/players/mission-force-complete-requests/{approval_id}/execute` — исполнение
  approved заявки, только super-admin, только `player.mission_force_complete`.
- `POST /api/v1/admin/players/{id}/missions/{mission_id}/attempts-adjustment` — абсолютная ручная
  корректировка `attempt_count` (`new_attempt_count` в `[0, 1000]`, НЕ дельта). Прямое исполнение при
  direct-grant (super-admin в direct-режиме исполняет сразу, порога-магнитуды нет); approval-grant —
  201 (заявка `player.mission_attempts_adjust`). Статусы `completed`/`cancelled` — 409
  (`mission_already_terminated`); повтор с тем же `request_id` — 200 `idempotent` (replay из immutable
  admin_audit_log). `new == old` — 200 `changed: false`, аудит пишется. `status`/`started_at`/`progress`
  не трогаются. Fallback-семантика: установка `new_attempt_count=0` без активного entitlement — следующий
  неверный submit может создать новое fallback-предложение (guard `attempt_count_before == 0`);
  при существующем entitlement эффекта нет (unique `(player_id, mission_id)`).
- `POST /api/v1/admin/players/attempts-adjustment-requests/{approval_id}/execute` — исполнение approved
  заявки, только super-admin, только `player.mission_attempts_adjust`.
- `POST /api/v1/admin/players/{id}/restrictions` — создание ограничения
  (`restriction_type` из каталога: chat/transfer/team/mission/payment/withdrawal_restricted,
  suspended, blocked; `reason`, `request_id`, `starts_at?`, `expires_at?`, `evidence?`). Permission —
  от типа: `blocked`/`suspended` → `players.block`, остальные → `players.restrict`. При direct-grant —
  200 (прямое исполнение, `GamePlayer.status` синхронизируется всегда); при
  `requires_super_admin_approval` — 201 (заявка `player.restriction_create`; `expiresAt` становится
  и дедлайном одобрения). Активное ограничение того же типа — 409; повтор с тем же `request_id` —
  200 `idempotent` (replay из immutable admin_audit_log).
- `POST /api/v1/admin/players/restriction-requests/{approval_id}/execute` — исполнение approved
  заявки, только super-admin, только `player.restriction_create`.
- `POST /api/v1/admin/players/{id}/restrictions/{restriction_id}/revoke` — снятие ограничения
  (active → revoked; `reason`, `request_id`, `expires_at?` — дедлайн одобрения). Снятие уже
  снятого/истёкшего: тот же `request_id` — 200 `idempotent`, иной — 409. Статус игрока
  пересчитывается всегда (возврат в `active`/понижение `blocked` → `suspended`).
- `POST /api/v1/admin/players/restriction-revoke-requests/{approval_id}/execute` — исполнение approved
  заявки, только super-admin, только `player.restriction_revoke`.
- Истёкшие по `expires_at` ограничения лениво переводятся в `expired` при любом обращении
  (recompute в admin-операциях и auth-гейтах), без фоновых джобов.
- Grant требует `Item.status == "published"` (иначе 409); revoke статус не проверяет, но требует
  существующий `PlayerItem` и достаточное количество (иначе 409). Ledger:
  `InventoryEvent(event_type=credited|consumed, reference_type=admin_item_grant|admin_item_revoke,
  reference_id=request_id)`; новая строка помечается `obtained_from_type="admin_manual"`,
  `obtained_from_id=request_id`. Player-ограничения (`sale_forbidden`, `transfer_forbidden`,
  `trade_forbidden`, `stack_limit`, `is_consumable`) админ-операции не блокируют.

### Профили мини-игр (admin)

Требуют авторизации админ-панели и прав minigame_profiles.read / minigame_profiles.manage.

- GET /api/v1/admin/minigame-profiles — список профилей (фильтры: game_type, status).
- GET /api/v1/admin/minigame-profiles/{id} — профиль по id.
- POST /api/v1/admin/minigame-profiles — создать (name, game_type, settings).
- PATCH /api/v1/admin/minigame-profiles/{id} — обновить.
- POST /api/v1/admin/minigame-profiles/{id}/publish — опубликовать (draft → published, пустые settings → 422).
- POST /api/v1/admin/minigame-profiles/{id}/archive — архивировать (published → archived).
  Если профиль привязан к миссии (`missions.minigame_profile_id`), архивация
  возвращает 409: иначе привязанная миссия молча теряет настройки.

Валидация settings по game_type: whitelist в admin_minigame_profiles.py (_validate_settings). Для cipher: drumCount (2..12), falseChoicesPerDrum (0..36), timeLimitSeconds (1..3600|null). alphabet/combination в профиле отсутствуют. Для memory: grid_size (чётный 4..8), time_limit_seconds (1..3600|null). Для impulse: sequence_length (3..12), node_count (4/6/9), flash_duration_ms (180..900), gap_ms (60..600), time_limit_seconds (1..3600|null). Для commutation: grid_size (4/5/6), time_limit_seconds (1..3600|null). Для laser: grid_size (5/6/7), time_limit_seconds (1..3600|null).

Связь миссии и профиля (`admin_missions._validate_mission_profile_link`):

- для `mission_type` `cipher`/`memory`/`impulse`/`commutation`/`laser` профиль обязан существовать и
  иметь `game_type`, совпадающий с форматом миссии; при привязке через
  create/PATCH он также обязан быть `published`; иначе 422;
- публикация требует наличия профиля у `cipher`/`memory`/`impulse`/`commutation`/`laser` (422 без профиля) и
  не перепроверяет статус уже привязанного профиля: legacy-миссии с
  draft/archived-профилем продолжают работать по `content.ui`
  (`_resolve_minigame_settings`), их сопровождение не блокируется;
- у legacy-типов (`text_answer`, `code_repair`) и `team` профиль по типу не
  сверяется — у них другой источник настроек;
- у `random`-миссии набор `random_minigame_profile_ids` обязан содержать
  минимум два **опубликованных** профиля разных игр (`cipher`/`memory`/
  `impulse`/`commutation`/`laser`), без повторов; одиночный
  `minigame_profile_id` запрещён, а набор у обычных миссий должен быть пустым
  (422). Требование опубликованности перепроверяется при публикации random-
  миссии;
- `PATCH` профиля не даёт сменить `game_type` и архивация запрещена, если
  профиль используется миссией — как одиночной ссылкой
  `missions.minigame_profile_id`, так и в `random_minigame_profile_ids` (409).
  Остальные поля опубликованного профиля по-прежнему можно менять.

---

### Сезоны, главы, story-ноды (admin)

Требуют авторизации админ-панели. Права: seasons.read/manage, chapters.read/manage, story_nodes.read/manage.

**Сезоны:**
- GET /api/v1/admin/seasons — список (фильтры: status).
- GET /api/v1/admin/seasons/{id} — по id.
- POST /api/v1/admin/seasons — создать (slug, title, description, sort_order).
- PATCH /api/v1/admin/seasons/{id} — обновить.
- POST /api/v1/admin/seasons/{id}/publish — draft → published.
- POST /api/v1/admin/seasons/{id}/archive — published → archived.

**Главы:**
- GET /api/v1/admin/chapters — список (фильтры: season_id, status).
  - `season_id` (string, optional) — фильтр по сезону (обещан ранее; реализован в 8.23).
  - `status` (string, optional) — draft | published | archived.
- GET /api/v1/admin/chapters/{id} — по id.
- POST /api/v1/admin/chapters — создать (season_id, slug, title, description, sort_order). season_id опционален: если не передан и сезон 1 — дефолт на него; если 0 — 422; если >1 — обязателен.
- PATCH /api/v1/admin/chapters/{id} — обновить.
- POST /api/v1/admin/chapters/{id}/publish — draft → published (только если season published).
- POST /api/v1/admin/chapters/{id}/archive — published → archived.

**Story-ноды:**
- GET /api/v1/admin/story-nodes — список (фильтры: chapter_id, status).
- GET /api/v1/admin/story-nodes/{id} — по id.
- POST /api/v1/admin/story-nodes — создать (chapter_id, slug, title, body, presentation_type, content, sort_order).
- PATCH /api/v1/admin/story-nodes/{id} — обновить.
- POST /api/v1/admin/story-nodes/{id}/publish — draft → published (только если chapter published).
- POST /api/v1/admin/story-nodes/{id}/archive — published → archived.

Статусная модель: draft → published → archived. Строгая иерархия: chapter published только при season published; story_node published только при chapter published.

---

## Admin Key Rules API (раздел «Ключи»)

Управление каталогом ключей и их правилами. Каждый ключ = Item
(category=KEY) + KeyRules (правила использования).

### Endpoints
- `GET /api/v1/admin/key-rules` — список правил ключей
  (включает метаданные Item: itemTitle, itemCode, itemSymbol, itemStatus).
- `GET /api/v1/admin/key-rules/{key_rule_id}` — карточка правила.
- `POST /api/v1/admin/key-rules` — создать правило для существующего
  Item(category=KEY).
- `PATCH /api/v1/admin/key-rules/{key_rule_id}` — обновить правила
  (item_id не меняется).
- `GET /api/v1/admin/key-rules/items?status=published|draft|archived|all`
  — список ключей (Item category=KEY) для dropdown в редакторе миссии.
- `POST /api/v1/admin/key-rules/items` — создать новый ключ одним
  запросом: создаёт Item(category=KEY, status=published) + KeyRules.

### Permissions
- `key_rules.read` — все GET.
- `key_rules.manage` — POST/PATCH.

### Payload (create key item)
```json
{
  "title": "КЛЮЧ B-02",
  "code": "KEY_B02",
  "symbol": "🔑",
  "is_consumable": true,
  "stack_limit": 1,
  "transfer_forbidden": true,
  "sale_forbidden": true,
  "trade_forbidden": true
}
```

---

## Admin Teams API (этап 6.7.a)

Модерация команд: просмотр, состав, история, принудительное
расформирование и исключение. Все эндпоинты под префиксом
`/api/v1/admin/teams`. Чат-модерация (6.7.b) — не реализована.

### Permissions
- `teams.read` — все GET-эндпоинты.
- `teams.manage` — мутации (force-disband, force-kick).
  execution_mode выбирается супер-админом: `direct` или
  `requires_super_admin_approval`.

### Read
- `GET /api/v1/admin/teams` — список.
  Query: `status=active|disbanded|all` (default `active`),
  `join_policy`, `leader_id`, `q` (поиск по name),
  `limit` (default 50, max 200), `offset`.
  Ошибка 422 при невалидном `status`.
- `GET /api/v1/admin/teams/{team_id}` — карточка (disbanded тоже).
- `GET /api/v1/admin/teams/{team_id}/members` — состав.
  Query: `status=active|left|all` (default `active`).
- `GET /api/v1/admin/teams/{team_id}/history` — immutable-история состава.
  Query: `limit`, `offset`.
- `GET /api/v1/admin/teams/{team_id}/invitations` — приглашения.
  Query: `status` (default `pending`).
- `GET /api/v1/admin/teams/{team_id}/join-requests` — заявки.
  Query: `status` (default `pending`).

### Mutations (permission `teams.manage`)
- `POST /api/v1/admin/teams/{team_id}/force-disband`
  Body: `{reason}`. Прямое исполнение: 200 + `{teamId, disbanded, team}`.
  Approval-режим: 202 + `{approvalRequestId, approval, idempotent}`.
  Guard 5.3: 409, если любой участник в активной командной миссии.
- `POST /api/v1/admin/teams/{team_id}/members/{player_id}/force-kick`
  Body: `{reason}`. Прямое исполнение: 200 + `{teamId, playerId, kicked}`.
  Approval-режим: 202 + `{approvalRequestId, approval, idempotent}`.
  Guard: 409 для лидера; guard 5.3 для участника в активной миссии.

**Validation-правило.** И в direct, и в approval-режиме цель
проверяется ДО создания заявки: 404 на несуществующую команду,
409 на не-disbanded команду, 404 на отсутствующее членство.

### Dedicated executors (только супер-админ)
- `POST /api/v1/admin/teams/force-disband-requests/{approval_id}/execute`
- `POST /api/v1/admin/teams/force-kick-requests/{approval_id}/execute`

Только `approved` заявки своего action_type (иначе 409 / 422).
При ошибке исполнения заявка переходит в `execution_failed` (409).

**Idempotent replay.** Если заявка уже `executed` — ответ
`{"approval": ..., "idempotent": true}` БЕЗ top-level полей
результата. Это осознанный паттерн проекта (согласован с
`admin_player_mission` 5.x).



## System settings
Settings API never returns or stores secrets.

- `GET /api/v1/admin/system-settings` and `GET /{key}` require direct
  `system_settings.read`;
- `PUT /api/v1/admin/system-settings/{key}` requires direct
  `system_settings.manage`, validates the full effective catalog and rejects
  archived or sensitive keys;
- `POST /api/v1/admin/system-settings/{key}/approval-requests` requires an
  ordinary admin with `system_settings.manage` in
  `requires_super_admin_approval` mode. It accepts only active sensitive keys,
  a catalog-validated value, immutable `requestId`, reason and timezone-aware
  future `expiresAt`;
- `POST /api/v1/admin/system-settings/approval-requests/{id}/execute` requires
  super-admin and accepts only an approved `system_setting.change` request.
  The executor revalidates and locks the full active catalog atomically;
- there is no generic approval execute endpoint. A domain validation or catalog
  conflict transitions the request to final `execution_failed`; retry requires
  a new immutable request and approval.
- New approval requests can only be created through domain-specific endpoints
  (e.g., System Settings workflow); generic approval creation is unavailable.

## Approval workflow
New approval requests can only be created through domain-specific endpoints
(e.g., System Settings workflow). Generic `POST /api/v1/admin/approvals` is
unavailable and returns HTTP 410 Gone with an instruction to use domain-specific
endpoints.

Existing approval requests (`pending`, `approved`, `rejected`, `expired`,
`cancelled`, `executed`, `execution_failed`) can be reviewed via
`approve`, `reject`, `cancel` endpoints with appropriate permission checks.

Secrets, hashes, raw tokens и validation answers не возвращаются API.

<!-- stage-3-2-runtime-contract-reconciliation -->

## Target solo mission-run API (not implemented)

Every state-changing target route requires authenticated player identity and
a bounded client-generated idempotency key. The exact transport field and
response schemas must be finalized before implementation.

- `POST /api/v1/engine/missions/{mission_id}/runs` — direct atomic solo start.
- `GET /api/v1/engine/mission-runs/{run_id}` — owner-permitted run projection.
- `POST /api/v1/engine/mission-runs/{run_id}/attempts` — issue next attempt.
- `POST /api/v1/engine/mission-attempts/{attempt_id}/submit` — resolve attempt.

Responses expose only caller-permitted state. They never expose accepted
answers, correct sequences, protected challenge snapshots, raw location
proofs, QR material, reservation internals, other players data, audit
metadata, secrets, hashes, tokens, cookies, or Telegram initData.

Target behavior is defined in `docs/mission-run-contract.md`,
`docs/inventory-ledger-contract.md`, and `docs/fallback-shop-contract.md`.

## Solo runtime API v1

Этот раздел определяет transport contract первой версии одиночных runtime-миссий.
Детали CMS policy определены в `docs/solo-mission-runtime-policy-contract.md`.

### Аутентификация и доступ
Все маршруты требуют текущую аутентифицированную player identity через
существующую server-side Telegram session.
Игрок получает доступ только к собственным run и attempt.

### Idempotency-Key
Каждый state-changing route требует HTTP header:
`Idempotency-Key: <client-generated-key>`.
Ключ имеет длину от 16 до 128 ASCII символов и может содержать только
латинские буквы, цифры, дефис и underscore.
Повтор того же committed request возвращает прежний safe public result.
Использование того же ключа с другим request fingerprint возвращает HTTP 409
с безопасным code `idempotency_key_reused_with_different_request`.
Ошибка до commit не создаёт game effect и допускает retry с тем же key.

### Маршруты
- `POST /api/v1/engine/missions/{mission_id}/runs`
  - body: `{}`;
  - атомарно запускает paid solo run;
  - проверяет Mission и runtime policy publication, feature policy,
    prerequisites, repeatability, active-run limits, ROOT и items.
- `GET /api/v1/engine/mission-runs/{run_id}`
  - owner-only safe run projection; Idempotency-Key не требуется.
- `POST /api/v1/engine/mission-runs/{run_id}/attempts`
  - body: `{}`; выдаёт следующую server-side attempt.
- `POST /api/v1/engine/mission-attempts/{attempt_id}/submit`
  - cipher body: `{"selection":["A","C","F","B"]}`;
  - сервер проверяет ownership, state, deadline и protected snapshot.

### Public response boundary
Response может содержать ID, status, timestamps, разрешённое visible challenge
presentation, deadline, номер attempt, safe run state и фактически committed
награды ROOT/items.
Response никогда не содержит accepted answers, correct sequence, protected snapshot,
validation config, policy JSON, raw ledger/inventory metadata, QR/location data,
other players data, audit metadata, tokens, cookies, secrets или Telegram initData.
Fallback purchases (4.4) входят в API v1: `POST /api/v1/engine/fallback-offers/{offer_id}/purchases`
реализован в 4.4; `GET /api/v1/engine/fallback-offers` — отдельный маршрут (4.3b).
Legacy `POST /api/v1/engine/missions/{mission_id}/submit` остаётся отдельным
маршрутом до отдельной reviewed migration/deprecation задачи.

## Вывод ROOT в TON — заявки на вывод (11.7)

### Игрок: /api/v1/me/withdrawals
- `GET /api/v1/me/withdrawals?limit=&offset=` — список своих заявок.
  Ответ: `{withdrawals, total, limit, offset}`. Поля записей:
  `withdrawalId`, `amountRoot`, `toAddress`, `status`, `tonTxHash`,
  `reason`, `createdAt`, `updatedAt`.
- `POST /api/v1/me/withdrawals` — создание заявки на вывод.
  Body (snake_case): `{amount_root, to_address}`.
  Ответ: `{withdrawalId, amountRoot, toAddress, status}`.
  Валидация: `amount_root` — целый ROOT (> 0, не ниже минимума из
  CMS `ton.min_amount_root`); `to_address` — валидный TON-адрес.

### Админ: /api/v1/admin/withdrawals
- `GET /api/v1/admin/withdrawals` — список заявок для админа.
  Поля записей: `id`, `playerId`, `amountRoot`, `toAddress`, `status`,
  `tonTxHash`, `reason`, `batchId`, `adminId`, `createdAt`, `updatedAt`.
- `POST /api/v1/admin/withdrawals/batch` — батч-выплата: выбранные
  pending/approved-заявки получают общий `batchId` и переводятся в
  обработку (отправка в TON).
- `POST /api/v1/admin/withdrawals/{id}/reject` — отклонение заявки
  с причиной. Body: `{reason}`. Статус → `rejected`.

Статусы заявки: `pending` → `approved`/`rejected` → `processing` →
`confirmed`/`failed`.

### NanoROOT (Sprint 11.8 этапы 1–2 + Sprint 8.x-fractional-transfer)

С Sprint 11.8 все ROOT-поля дублируются: `*_root` (Integer) и `*_nano` (BigInteger,
1 ROOT = 10^8 наноROOT). Sprint 8.x-fractional-transfer (2026-11-11) закрыл:
API принимает `amount_nano` и отдаёт `*Nano`-поля; фронт вводит дроби (0.5, 10.5);
daily/audit/earned/stats считаются по `amount_nano`. Legacy `amount`/`available_balance`
— floor(`*_nano` / 10^8), для дробей < 1 ROOT могут быть 0 (миграция `f06ca2ff1b61`).

## Админ-экономика — журнал Stars-платежей (Sprint 12.2)

### GET /api/v1/admin/economy/stars-payments
Журнал Stars-платежей (покупка газа за Telegram Stars, 10.4). Read-only:
только `SELECT`, мутаций нет — записи `stars_payments` создаёт
`stars_service` (createInvoiceLink + webhook `successful_payment`).
Право: `economy.read`.

Query-параметры:
- `status` — `pending` | `completed` | `refunded` (иначе 422);
- `player_id` — точное совпадение;
- `player_search` — `id` (точное) ИЛИ подстрока в `display_name` /
  `telegram_username` / `telegram_first_name` / `nickname_lower` (ILIKE:
  регистронезависимо в PostgreSQL, на SQLite `lower()` нормализует только
  ASCII) — набор полей как у `GET /api/v1/admin/players`. Ведущий `@`
  срезается (Sprint 12.2-enhance: `@roman` находит `roman`);
- `search` — подстрока в `reference_id` / `telegram_payment_charge_id` /
  `payload` (ILIKE: регистронезависимо в PostgreSQL и SQLite);
- `from`, `to` — ISO 8601, диапазон по `created_at` (иначе 422);
- `limit` (1..200, default 50), `offset` (default 0) — пагинация
  с клампингом, как у `/api/v1/admin/economy/transactions`.

Ответ: `{items: [...], total: number, limit: number, offset: number}`.
Поля записи: `id`, `playerId`, `playerDisplayName` (display_name игрока из
JOIN с `GamePlayer`; `null`, если у игрока не заполнен), `gasAmount`
(строка — Numeric(18,4)), `amountStars`, `status`,
`telegramPaymentChargeId` (null до `successful_payment`), `referenceId`,
`payload`, `createdAt`.
Порядок: `created_at desc, id desc` (свежие платежи первыми).
`total` — общее число записей под фильтром, а не размер страницы.
Фронт: вкладка «Журнал Stars» (`StarsPaymentsSection`).

## Реферальная программа (Sprint Referral R-5 / R-8)

### `GET /api/v1/engine/me/referral`
Read-only карточка рефералки текущего игрока (identity — подписанная
HttpOnly cookie, как у остальных игровых роутов). Ничего не мутирует.

Ответ:
```json
{
  "enabled": false,
  "rewardRoot": 25,
  "shareLink": "https://t.me/<bot_username>?start=ref_<playerId>",
  "referredBy": null
}
```
- `enabled` — CMS `referral.enabled` (boolean; при отсутствии строки —
  default каталога `false`);
- `rewardRoot` — CMS `referral.reward_root` (integer; default 25);
- `shareLink` — `https://t.me/<bot_username>?start=ref_<playerId>`, либо `null`,
  если имя бота не задано. Имя бота берётся из CMS
  (`telegram.bot_username`, категория telegram, тип string) с fallback на env
  `TELEGRAM_BOT_USERNAME`; ведущий `@` нормализуется (обрезается). Ссылку
  собирает backend — фронт имя бота не знает и не хардкодит;
- `referredBy` — `player_id` пригласившего (или `null`, если игрок пришёл без
  реферальной ссылки).

Флаг `enabled` управляет только начислением награды и видимостью блока в UI;
привязка реферера при регистрации от него не зависит.

### `POST /api/v1/auth/telegram` — `start_param`
`Telegram.WebApp.initData` может содержать поле `start_param`
(например `ref_<player_id>`). Поле входит в `data_check_string`, то есть
покрыто подписью Telegram, и читается из `verify_init_data`
(`VerifiedTelegramUser.start_param`) — **из тела запроса start_param не
принимается**. Реферер привязывается только при создании нового профиля:
существующий игрок никогда не переатрибутируется по чужой ссылке (иначе
браузер мог бы приписать себя любому реферальному коду). Формат значения
(`ref_...`), существование пригласившего, запрет self-referral и
идемпотентность проверяет `app/referral_service.assign_referrer`; ошибки
привязки не ломают вход игрока.
