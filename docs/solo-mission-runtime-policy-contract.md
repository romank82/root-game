# Контракт политики одиночной runtime-миссии

## Назначение
Документ определяет первую версию server-side одиночных runtime-миссий.
Он применяется вместе с mission-run, inventory-ledger, ROOT-ledger,
system-settings и API contracts.

## Границы первой версии
Включено: прямой атомарный start solo run, выдача cipher attempt,
server-side submit/resolve, settlement успеха/неуспеха/таймаута,
награды ROOT и предметами.
Не включено: team sessions, AR/QR, reservations,
fallback offers/purchases, entitlement creation, TON, Stars, transfers,
withdrawals и story_node reward через runtime settlement.
Legacy POST /api/v1/engine/missions/{mission_id}/submit остаётся отдельным
совместимым API и не использует новый executor для ledger-операций.

### Geo / location proof (вторая версия, Sprint 8.5)

Статус реализации: ✅ реализовано (8.5-1…8.5-5, 2026-11-12).

**Статус:** включено с Sprint 8.5, но **только по CMS-политике** (по умолчанию
ВЫКЛЮЧЕНО: старые миссии и старые клиенты работают как раньше).

**Что разрешено:**
- Отдельный роут `POST /api/v1/engine/missions/{id}/location-proof` (принимает
  `latitude`, `longitude`, `accuracy_meters`; возвращает `{missionId, zoneId,
  verified, expiresAt}`).
- Сервер создаёт `LocationProof` (проекция: `provider`, `status`, `zone_id`,
  `issued_at`, `expires_at`) — **без** сырых координат.
- Проверка: `is_inside_zone` (по `GeoZone`), `accuracy <= GeoZone.max_location_accuracy_meters`
  (если поле задано), срок годности — `geo.solo.proof_freshness_seconds` (CMS,
  default 60).
- Гейт: если для миссии включена CMS-политика `geo.solo_proof_mode = enforce`
  (или аналог) — без свежего verified proof награда не выдаётся; если `off` —
  миссия работает как раньше.

**Что запрещено (как и раньше):**
- Сырые координаты (`latitude`/`longitude`) в `PlayerMission.progress`, snapshot,
  `PlayerEvent.payload_json`, `admin_audit_log`, логах.
- Влияние geo-проверки на `submit_mission` / `process_qr_scan` **напрямую**
  (только через отдельный роут + CMS-политику).
- Блокировка старого клиента (без proof) при `geo.solo_proof_mode = off`.

**Snapshot:** по-прежнему **не содержит** raw coordinates (см. раздел Snapshot).

## Lifecycle MissionRuntimePolicy
Policy разрешена только для Mission с mission_type=solo.
Lifecycle: draft -> published -> archived.
Для одной Mission разрешена только одна published policy.
Published policy неизменна: изменение требует новой policy с увеличенным version,
её публикации и archive предыдущей policy.
Archive запрещает новые starts, но не меняет historical run, attempt,
settlement, wallet transaction или inventory event.
При старте сохраняются runtime_policy_id, runtime_policy_version и полный
immutable effective_config_snapshot.

## Скалярные правила policy
entry_root_atomic: целое число >= 0.
max_attempts: целое число от 1 до 10.
repeatability_policy: только one_time, after_terminal, after_failure_only.
fallback_policy_json: в первой версии только null.
feature_flags_json: только валидированная не-секретная feature policy.

## Повторное прохождение

Форма миссии «Повторное взятие» (`Mission.reentry_cooldown_seconds`) — главный
признак одноразовости:

* `0` — миссия одноразовая. После успеха (`completed`) или провала
  (`expired`) она окончательно закрывается и в `available` не возвращается,
  независимо от `repeatability_policy`. Runtime policy не может открыть её
  заново.
* `> 0` — миссия повторяемая с перерывом. Новый заход становится доступен
  после `reentry_cooldown_seconds` независимо от `repeatability_policy`.

`repeatability_policy` остаётся в схеме policy и валидируется (one_time,
after_terminal, after_failure_only), но текущий solo-исполнитель его не
читает: повторяемость определяется только полем миссии. Это убирает конфликт
двух источников истины (панель «Правила входа» не показывает
repeatability_policy, а форма миссии — показывает).

Отказ игрока в окне отказа (`abandoned`) не является успехом или провалом:
миссия сразу возвращается в `available` без перерыва, в том числе
одноразовая.

Active run всегда блокирует новый start той же Mission.
Executor также проверяет missions.max_active_solo из System Settings.

## Entry items
required_items_json имеет schemaVersion=1 и массив items.
Каждый item содержит уникальный itemId и quantity от 1 до 2147483647.
Массив содержит от 0 до 100 требований; требования имеют AND-семантику.
При публикации и при start Item должен быть published.
Списание происходит в одной транзакции со start и создаёт immutable
InventoryEvent с reference точного MissionRun.

## Cipher
challenge_policy_json имеет schemaVersion=1 и challengeType=cipher.
drumCount: от 1 до 12; alphabet: от 2 до 64 уникальных display strings;
falseChoicesPerDrum: от 0 до 16.
Сервер генерирует правильную комбинацию при issue attempt и сохраняет её
только в protected_challenge_snapshot.
Игрок получает только видимые варианты, длину комбинации и deadline.

## Награды
reward_policy_json имеет schemaVersion=1, attemptMultipliers и rewards.
Upsert через `PUT /api/v1/admin/missions/{mission_id}/runtime-policy`
(панель «Правила входа») меняет только цену входа и ключи: если
`max_attempts` не передан, `reward_policy_json` и `challenge_policy_json`
сохраняются из текущей draft/published политики. Пересборка reward из
`missions.default_attempt_reward_multipliers` происходит только при явной
смене `max_attempts` или при создании новой политики. Сохранённая reward
policy проходит повторную контрактную валидацию; если она повреждена или не
соответствует текущему `max_attempts`, применяется безопасный дефолт, а не
ошибка сохранения.
Количество multipliers равно max_attempts; первый равен 1.0,
значения находятся в диапазоне 0..1 и не возрастают.
Допустимы только root с положительным amountAtomic и item с published itemId
и положительным quantity. story_node reward запрещён в первой версии.
Успешный settlement применяет multiplier по sequence_number.
ROOT рассчитывается детерминированной целочисленной арифметикой.
ROOT credit и item credit ссылаются на точный MissionSettlement.id.
Повторный submit/settlement не создаёт вторую награду.

## Целостность и snapshot
Все ROOT значения — integer atomic units; float для финансов запрещён.
WalletTransaction и InventoryEvent append-only; balance и quantity не могут
стать отрицательными.
Snapshot включает policy ID/version, entry requirements, attempt/deadline,
repeatability, challenge, reward policy и разрешившее start feature decision.
Snapshot не содержит initData, tokens, cookies, client answers, audit metadata,
raw coordinates или другие private данные.
Geo-проекция (`LocationProof`) в snapshot не попадает — только `status`/`zone_id`
в ответе роута, не в snapshot.
Изменения CMS или System Settings после старта не меняют уже созданный run.

## Runtime lifecycle
no run -> active -> succeeded | failed | timeout | abandoned.
Solo flow не использует reserved или accepted.
Новая attempt не выдаётся при существующей unresolved issued attempt.
Terminal attempt и terminal run повторно не изменяются.
Success создаёт один settlement с reward; terminal failure/timeout/abandonment
создаёт один settlement без success reward.
