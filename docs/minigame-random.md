# Случайная мини-игра миссии (mission_type = "random")

## Идея

Админ создаёт миссию, в которой игроку заранее не известна мини-игра: вместо
одного профиля миссия хранит **набор опубликованных профилей** (по одному на
игру). При взятии миссии сервер равновероятно выбирает одну игру/профиль и
фиксирует выбор на весь заход. Провал и повторная попытка идут в **той же**
игре; новая сессия генерируется по тому же профилю. Выбор меняется только при
новом взятии миссии после завершения/провала/отмены.

Это не отдельный экран: после выбора клиент открывает экран выбранной игры
(`cipher` / `memory` / `impulse` / `commutation` / `laser`).

## Серверная часть

- `Mission.mission_type = "random"`, `mission_category = "solo"`.
- `Mission.random_minigame_profile_ids` — JSON-список id профилей (2..5, по
  одному на игру). Одиночный `Mission.minigame_profile_id` у random-миссии
  должен быть `NULL`.
- `mission_engine.accept_mission` при новом заходе:
  - выбирает один опубликованный профиль из набора равновероятно
    (`random.choice` по кандидатам);
  - сохраняет выбор в
    `player_missions.progress["random_minigame"] = {"game_type": ...,
    "profile_id": ...}`;
  - генерирует сессию выбранной игры в её обычном ключе
    (`cipher_session`, `memory_session`, `impulse_session`,
    `commutation_session`, `laser_session`) по `profile.settings`.
- Повторный accept (идемпотентный, миссия уже `in_progress` со spawn) не
  перевыбирает игру. Провал (`_submit_mission_once`), авто-истечение попытки и
  `_synchronize_player_missions` пересоздают сессию **выбранной** игры.
- `mission_engine._effective_minigame_type` — эффективный тип игры: для random
  берётся из `progress.random_minigame`, для обычной миссии совпадает с
  `mission_type` (для legacy/team — `null`).
- Валидатор `random_match` в `_validate_submission` диспетчеризует проверку по
  выбранной игре: берёт её handler и её ключ сессии. Отдельного handler
  `random` нет.
- Bootstrap отдаёт `minigameType` (эффективная игра) и сессию выбранной игры;
  сессии остальных игр — `null`. До первого accept `minigameType = null`.
- Таймер попытки (`attempt_deadline_at` / start-attempt) берёт лимит из сессии
  выбранной игры; общий механизм попыток не меняется.
- Если набор профилей пуст/не содержит опубликованных, accept возвращает 409.

## Профили

Допустимые игры: `cipher`, `memory`, `impulse`, `commutation`, `laser`.
Профиль random-миссии выбирается только из опубликованных; смена `game_type`
или архивация профиля, входящего в набор random-миссии, запрещена (409), как
и для одиночной привязки.

## Контент миссии

`content.ui` — только общие тексты: `label`, `instruction`, `successTitle`,
`successText`, `wrongAnswerText`, `rewardPreview`. Настройки игры и id
профилей в контенте запрещены контрактом; они живут в наборе профилей и
серверной сессии.

## Валидация и публикация

- `validation_config.validator = "random_match"`.
- В наборе минимум 2 профиля, все опубликованы, типы игр без повторов;
  `minigame_profile_id` пустой.
- `admin_missions._validate_random_minigame_pool` проверяет набор при
  create/PATCH (когда меняются `mission_type`, `minigame_profile_id` или
  `random_minigame_profile_ids`) и при публикации.
- `_validate_for_publish`: для random профиль-набор обязателен, для остальных
  типов действуют прежние правила.

## Админка

- `MissionsSection.tsx`: тип формата `random — случайная мини-игра`, вместо
  одиночного профиля — мультивыбор профилей (один на игру, минимум 2;
  выбирать можно только опубликованные, черновики/архив показаны для
  справки и недоступны), валидатор `random_match`; при переключении формата
  пул сбрасывается.
- `adminApi.ts`: `randomMinigameProfileIds` в миссии и
  `random_minigame_profile_ids` в payload.

## Клиент

- `engineApi.ts`: `EngineMission.minigameType`.
- Экраны пяти игр фильтруют миссии и парсят контент по
  `(mission.minigameType ?? mission.missionType)`.
- `CameraTestScreen` открывает экран выбранной игры по `minigameType` / fallback
  на `missionType`; `App.tsx` не меняет существующие роуты.

## Тесты

- `tests/test_random_minigame.py` — выбор/эффективный тип, таймер, валидатор
  `random_match` для cipher/impulse, bootstrap, набор профилей, content
  contract.
- `tests/test_mission_engine_integration.py` — accept фиксирует выбор и сессию,
  bootstrap, идемпотентный accept, ретрай в той же игре, успех выбранной игры.
- `tests/test_admin_missions.py` — create/update random-миссии, запрет дублей
  и одиночного профиля.
- `tests/test_admin_minigame_profiles.py` — запрет архивации/смены типа
  профиля, входящего в random-набор.
- Миграция: `b3e7d1a9c4f2_add_random_minigame_profiles_to_missions.py`.
