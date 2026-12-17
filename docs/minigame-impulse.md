# Мини-игра Impulse (последовательность импульсов)

## Идея

Игрок смотрит, как по очереди вспыхивают узлы поля, затем повторяет
последовательность нажатиями. Ошибка или истечение таймера попытки — промах.
Задача на внимание и память, а не на разгадку.

Механика полностью серверная, как у cipher/memory: последовательность
генерирует backend при `accept` (и пересоздаёт после промаха), клиент её
показывает, а `submit` сверяется с сохранённой серверной сессией
(`player_missions.progress["impulse_session"]`). Клиент не решает, засчитан ли
ответ.

## Серверная часть

- `minigame_handlers.ImpulseHandler` (`app/minigame_handlers.py`) —
  `generate_session` + `validate_submission`; зарегистрирован в
  `MINIGAME_HANDLERS` под `game_type="impulse"`.
- `mission_engine.MINIGAME_SESSION_PROGRESS_KEYS["impulse"] = "impulse_session"`.
  Ключ по `game_type`, как у cipher/memory.
- Валидатор `impulse_match` в `_validate_submission`: берёт сессию из
  `progress.impulse_session` и сверяет порядок индексов узлов. В
  `validation_config` настраиваемых полей нет.
- Bootstrap отдаёт `impulseSession` (`_serialize_impulse_session_for_bootstrap`):
  `sequence`, `nodeCount`, `flashDurationMs`, `gapMs`, `timeLimitSeconds`.
  `sequence` отдаётся намеренно (как `correctCode` у cipher) — игрок должен
  увидеть вспышки; проверка всё равно серверная.
- Лимит времени попытки приходит из сессии (`time_limit_seconds` →
  `impulseSession.timeLimitSeconds`) и учитывается общим механизмом
  `attempt_deadline_at`/`start-attempt` (см. `docs/mission-run-contract.md`).

## Профиль мини-игры

`MinigameProfile.game_type = "impulse"`, `settings` (snake_case, как у memory):

| Поле | Тип | Границы | Дефолт |
|---|---|---|---|
| `sequence_length` | int | 3..12 | 5 |
| `node_count` | int | 4, 6 или 9 | 9 |
| `flash_duration_ms` | int | 180..900 | 420 |
| `gap_ms` | int | 60..600 | 180 |
| `time_limit_seconds` | int \| null | 1..3600 | null |

Валидация — `admin_minigame_profiles._validate_settings` (whitelist, лишние
поля → 422). Хендлер дополнительно клэмпит значения и подставляет дефолты,
поэтому уже выданные сессии не ломаются при смене настроек.

`sequence_length` и `node_count` описывают генерацию; если `node_count`
уменьшили в профиле, а в старой сессии остались индексы ≥ нового значения —
`_serialize_impulse_session_for_bootstrap` отдаст сессию как есть, а
валидатор отклонит индексы вне поля. Новая сессия создаётся при следующей
попытке.

## Контент миссии

`mission_type = "impulse"`, `mission_category = "solo"`.
`content.ui` — только тексты: `label`, `instruction`, `successTitle`,
`successText`, `wrongAnswerText`, `rewardPreview` (объект `{ text }`).
Игровые параметры в `content.ui` запрещены контрактом
(`content_contract.validate_mission_content`).

## Публикация и связь с профилем

- Профиль обязателен (как cipher/memory): `admin_missions._validate_for_publish`.
- Профиль должен иметь `game_type="impulse"`; при привязке через create/PATCH —
  быть `published`.
- `validation_config` обязан содержать `validator="impulse_match"`.

## Уникальность последовательности

Генератор избегает двух одинаковых узлов подряд (иначе две вспышки сливаются в
одну). Правило не влияет на проверку: сервер сверяет точный порядок.

## Клиент

- `src/components/screens/ImpulseScreen.tsx` — выбор активной миссии
  (`useActiveMission`), таймер попытки (`start-attempt`/`attemptDeadlineAt`),
  отправка ответа, финальные состояния.
- `src/components/ImpulseGame.tsx` — показ вспышек, приём нажатий, локальный
  обратный отсчёт. При истечении времени отправляет пустую последовательность
  (гарантированный промах) и вызывает `onTimeout`.
- Роутинг: `App.tsx` (`screen === 'impulse'`), тап по AR-кубу в
  `CameraTestScreen`, слой миссии берётся из выбранного на радаре.
- i18n: `impulse.json` в ru/en/zh.
- Админка: тип игры `impulse` и поля профиля в `AdminApp.tsx`; тип миссии
  `impulse` и валидатор `impulse_match` в `MissionsSection.tsx`.

## Тесты

- `tests/test_impulse_handler.py` — генерация (длина, границы, без повторов
  подряд, клэмпы, дефолты), проверка ответа (порядок, длина, границы,
  мусор/bool).
- `tests/test_impulse_profile_settings.py` — whitelist и границы настроек.
- `tests/test_impulse_content_contract.py` — только тексты в content.ui.
- `tests/test_impulse_engine_wiring.py` — ключ сессии, сериализация bootstrap,
  ветка валидатора.
