# Мини-игра Commutation (коммутация: плитки-провода)

## Идея

Поле плиток; каждая плитка хранит набор связей (север/восток/юг/запад).
Тап поворачивает плитку на 90°. Задача — поворотами собрать путь от `IN`
(левая верхняя клетка) к `OUT` (правая нижняя). Игра на пространственное
мышление, не на память и не на код.

Механика полностью серверная, как cipher/memory/impulse: сервер генерирует
схему и хранит её в `player_missions.progress["commutation_session"]`, клиент
присылает только повороты, проверку связности выполняет сервер.

## Серверная часть

- `minigame_handlers.CommutationHandler`:
  - `generate_session` — строит случайное остовное дерево сетки (гарантированно
    связную схему), перемешивает повороты и проверяет, что стартовая
    конфигурация **не** связна;
  - `validate_submission` — применяет присланные повороты к базовым связям и
    обходит граф от `IN`; ответ принимается, только если `OUT` достижим.
- Зарегистрирован в `MINIGAME_HANDLERS` под `game_type="commutation"`.
- `mission_engine.MINIGAME_SESSION_PROGRESS_KEYS["commutation"] =
  "commutation_session"`.
- Валидатор `commutation_match` в `_validate_submission` берёт сессию из
  `progress.commutation_session`; `validation_config` не используется.
- Bootstrap отдаёт `commutationSession`
  (`_serialize_commutation_session_for_bootstrap`): `gridSize`, `base`,
  `startRotation`, `timeLimitSeconds`.
  `startRotation` — перемешанные повороты; решение (повороты, дающие связь)
  клиенту не отдаётся.
- Лимит времени попытки приходит из сессии (`time_limit_seconds` →
  `commutationSession.timeLimitSeconds`) и учитывается общим механизмом
  `attempt_deadline_at`/`start-attempt`.

## Профиль мини-игры

`MinigameProfile.game_type = "commutation"`, `settings` (snake_case, как у
memory/impulse):

| Поле | Тип | Границы | Дефолт |
|---|---|---|---|
| `grid_size` | int | 4, 5 или 6 | 5 |
| `time_limit_seconds` | int \| null | 1..3600 | null |

Валидация — `admin_minigame_profiles._validate_settings` (whitelist, лишние
поля → 422).

## Схема сессии

```json
{
  "grid_size": 5,
  "base": [1, 3, 2, "..."],
  "start_rotation": [0, 2, 1, "..."],
  "time_limit_seconds": 90
}
```

- `base[i]` — битовая маска рёбер клетки: N=1, E=2, S=4, W=8.
- `start_rotation[i]` — стартовый поворот клетки (0..3), заведомо не решающий.
- Решение: `rotation[i] = 0` для всех клеток (исходное дерево). Проверка
  принимает **любую** конфигурацию, где `OUT` достижим, а не только нулевую.

## Ответ игрока

`sequence` — массив поворотов всех клеток (0..3), обычно строки:
`["0", "0", "1", ...]`, длина `grid_size * grid_size`. Сервер нормализует
строковые цифры, отвергает bool/мусор/длину не ту и значения вне 0..3.

## Контент миссии

`mission_type = "commutation"`, `mission_category = "solo"`.
`content.ui` — только тексты: `label`, `instruction`, `successTitle`,
`successText`, `wrongAnswerText`, `rewardPreview` (объект `{ text }`).
Игровые параметры в `content.ui` запрещены контрактом.

## Публикация и связь с профилем

- Профиль обязателен (как cipher/memory/impulse):
  `admin_missions._validate_for_publish`.
- Профиль должен иметь `game_type="commutation"`; при привязке через
  create/PATCH — быть `published`.
- `validation_config` обязан содержать `validator="commutation_match"`.

## Клиент

- `src/components/screens/CommutationScreen.tsx` — выбор активной миссии,
  таймер попытки (`start-attempt`/`attemptDeadlineAt`), отправка поворотов,
  финальные состояния.
- `src/components/CommutationGame.tsx` — повороты плиток, подсветка
  достижимых клеток и пути, локальный обратный отсчёт. При истечении времени
  отправляет пустой массив (гарантированный промах).
- Роутинг: `App.tsx` (`screen === 'commutation'`), тап по AR-кубу в
  `CameraTestScreen`, слой миссии — с радара.
- i18n: `commutation.json` в ru/en/zh.
- Админка: тип игры `commutation` и поля профиля в `AdminApp.tsx`; тип миссии
  `commutation` и валидатор `commutation_match` в `MissionsSection.tsx`.

## Тесты

- `tests/test_commutation_handler.py` — генерация (размеры, дерево, взаимность
  рёбер, несвязный старт, клэмпы), проверка поворотов (связность, длина,
  границы, мусор/bool).
- `tests/test_commutation_contracts.py` — whitelist профиля и текстовый
  content.ui.
- `tests/test_commutation_wiring.py` — ключ сессии, сериализация bootstrap,
  ветка валидатора.
- `tests/test_mission_engine_integration.py` — accept создаёт сессию; неверные
  повороты отклоняются и пересоздают сессию; верные завершают миссию.
