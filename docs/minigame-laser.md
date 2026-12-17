# Мини-игра Laser (лазер: источник, зеркала, приёмник)

## Идея

Луч стартует слева в строке источника и идёт вправо. На клетках стоят зеркала
`/` и `\`; тап переворачивает зеркало. Задача — довести луч до приёмника
(правая нижняя клетка цели в строке `target_row`). Игра на пространственное
мышление: траектория, отражения.

Механика полностью серверная: сервер генерирует решаемую схему и хранит её в
`player_missions.progress["laser_session"]`, клиент присылает только
ориентации зеркал, трассировку и проверку выполняет сервер.

## Серверная часть

- `minigame_handlers.LaserHandler`:
  - `generate_session` — строит монотонную по колонкам трассу (не пересекает
    сама себя), ставит в клетках поворотов зеркала нужной ориентации,
    добавляет зеркала-обманки вне трассы (не в источнике/приёмнике),
    перемешивает ориентации так, чтобы стартовая схема **не** была решена.
    Возврат: `grid_size`, `source_row`, `target_row`, `mirrors` (row/col/type),
    `initial`, `solution`, `time_limit_seconds`.
  - `validate_submission` — нормализует присланные ориентации (0/1) и трассирует
    луч (`_laser_simulate`): старт в `(source_row, 0)` на восток, отражения от
    зеркал, стоп на выходе за поле/цикле. Ответ принят, если луч попал в
    приёмник `(target_row, grid_size - 1)`.
- Реестр: `MINIGAME_HANDLERS["laser"]`.
- `mission_engine.MINIGAME_SESSION_PROGRESS_KEYS["laser"] = "laser_session"`.
- Валидатор `laser_match` в `_validate_submission`: берёт сессию из
  `progress.laser_session`, `validation_config` не используется.
- Bootstrap отдаёт `laserSession`
  (`_serialize_laser_session_for_bootstrap`): `gridSize`, `sourceRow`,
  `targetRow`, `mirrors` (только `row`/`col`), `initial`, `timeLimitSeconds`.
  **`solution` и `type` зеркал клиенту не отдаются.**
- Лимит времени попытки приходит из сессии (`time_limit_seconds` →
  `laserSession.timeLimitSeconds`) и учитывается общим механизмом
  `attempt_deadline_at`/`start-attempt`.

## Профиль мини-игры

`MinigameProfile.game_type = "laser"`, `settings`:

| Поле | Тип | Границы | Дефолт |
|---|---|---|---|
| `grid_size` | int | 5, 6 или 7 | 6 |
| `time_limit_seconds` | int \| null | 1..3600 | null |

Валидация — `admin_minigame_profiles._validate_settings` (whitelist).

## Схема сессии

```json
{
  "grid_size": 6,
  "source_row": 2,
  "target_row": 4,
  "mirrors": [{"row": 2, "col": 3, "type": 0}],
  "initial": [1],
  "solution": [0],
  "time_limit_seconds": 90
}
```

- `type`: 0 = `/`, 1 = `\` (нужен только серверу; в bootstrap не попадает).
- `initial` — стартовые ориентации (заведомо не решают схему).
- `solution` — ориентации зеркал, при которых луч попадает в приёмник.
  Сервер принимает **любую** конфигурацию с попаданием, а не только `solution`.

## Ответ игрока

`sequence` — массив ориентаций зеркал в порядке `mirrors` (0/1), обычно строки:
`["0", "1", ...]`, длина = числу зеркал. Сервер нормализует строковые цифры,
отвергает bool/мусор/длину не ту.

## Контент миссии

`mission_type = "laser"`, `mission_category = "solo"`.
`content.ui` — только тексты: `label`, `instruction`, `successTitle`,
`successText`, `wrongAnswerText`, `rewardPreview` (объект `{ text }`).
Игровые параметры в `content.ui` запрещены контрактом.

## Публикация и связь с профилем

- Профиль обязателен: `admin_missions._validate_for_publish`.
- `game_type="laser"`; при привязке через create/PATCH — `published`.
- `validation_config.validator = "laser_match"`.

## Фолбэк генерации

Если стохастический генератор не смог построить схему за 120 попыток, берётся
`_simple_laser_puzzle`: гарантированная схема из двух зеркал (поворот вниз и
поворот вправо), всегда решаемая.

## Клиент

- `src/components/screens/LaserScreen.tsx` — выбор активной миссии, таймер
  попытки (`start-attempt`/`attemptDeadlineAt`), отправка ориентаций,
  финальные состояния.
- `src/components/LaserGame.tsx` — переворот зеркал тапом, локальная
  трассировка луча для подсветки и кнопки, отсчёт времени. При истечении
  времени отправляет пустой массив (гарантированный промах).
- Роутинг: `App.tsx` (`screen === 'laser'`), тап по AR-кубу в
  `CameraTestScreen`, слой миссии — с радара.
- i18n: `laser.json` в ru/en/zh.
- Админка: тип игры `laser` и поля профиля в `AdminApp.tsx`; тип миссии
  `laser` и валидатор `laser_match` в `MissionsSection.tsx`.

## Тесты

- `tests/test_laser_handler.py` — генерация (размеры, старт не решён, решение
  попадает в приёмник, зеркала внутри поля, нет зеркал в источнике/приёмнике,
  обманки уникальны), клэмпы, проверка ответа, простой фолбэк.
- `tests/test_laser_contracts.py` — whitelist профиля и текстовый content.ui.
- `tests/test_laser_wiring.py` — ключ сессии, сериализация bootstrap (без
  `solution`), ветка валидатора.
- `tests/test_mission_engine_integration.py` — accept создаёт сессию; старт
  отклоняется и пересоздаёт сессию; решение новой завершает миссию.
