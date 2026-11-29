"""Серверные раунды ставок ROOT в разделе «Риск» (docs/risk-wager-contract.md).

Здесь живёт ВСЯ игровая механика ставок: генерация исходов, множители,
жизненный цикл раунда и проводки WalletTransaction.

Три правила, которые нельзя нарушать:

1. Исход считает ТОЛЬКО сервер. Клиент присылает выбор (ставка/цель/режим),
   карту/кости/сектор/путь шарика выводит сервер из server_seed через HMAC.
   Любое поле в запросе, похожее на исход, игнорируется.
2. ROOT двигают только immutable-проводки. Ставка списывается один раз при
   создании раунда (reference_type='risk_wager_stake'), выигрыш зачисляется
   при cash out (reference_type='risk_wager_payout'). Bust дополнительной
   проводки не создаёт: потеря уже зафиксирована списанием ставки.
3. Денежная арифметика — целая, в наноROOT. Множители — целые в масштабе
   1e6. Float запрещён.

Идемпотентность: (player_id, request_id) на старте, (round_id, step_index)
на шаге, unique-индекс (wallet_id, reference_type, reference_id) в ledger.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any, Callable
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.admin_player_wallet import ACTIVE_SETTING_STATUS
from app.mission_engine import NANO_PER_ROOT, ROOT_CURRENCY
from app.models import (
    RiskWagerRound,
    RiskWagerStep,
    SystemSetting,
    Wallet,
    WalletTransaction,
)
from app.system_settings_catalog import get_definition


# --- Константы ------------------------------------------------------------

# Масштаб множителей: 1_000_000 == ×1.00.
MULTIPLIER_SCALE = 1_000_000
# Масштаб накопительных множителей в тысячных: 50_000 == ×50.
MILLI_SCALE = 1_000

STATE_ACTIVE = "active"
STATE_SETTLED = "settled"
STATE_BUSTED = "busted"

GAME_HILO = "hilo"
GAME_DICE = "dice"
GAME_WHEEL = "wheel"
GAME_PLINKO = "plinko"

STAKE_REFERENCE_TYPE = "risk_wager_stake"
PAYOUT_REFERENCE_TYPE = "risk_wager_payout"  # SERVICE_PATCH_2

ENABLED_KEY = "risk.wager_enabled"
HOUSE_EDGE_BPS_KEY = "risk.wager_house_edge_bps"
MIN_STAKE_KEY = "risk.wager_min_stake_root"
MAX_STAKE_KEY = "risk.wager_max_stake_root"
MULTIPLIER_CAP_KEY = "risk.wager_multiplier_cap_milli"
MAX_STEPS_KEY = "risk.wager_max_steps"
ROUND_TTL_KEY = "risk.wager_round_ttl_seconds"
MAX_STEP_MULTIPLIER_KEY = "risk.wager_max_hilo_multiplier_milli"

DEFAULTS = {
    ENABLED_KEY: False,
    HOUSE_EDGE_BPS_KEY: 400,
    MIN_STAKE_KEY: 5,
    MAX_STAKE_KEY: 100,
    MULTIPLIER_CAP_KEY: 50_000,
    MAX_STEPS_KEY: 50,
    ROUND_TTL_KEY: 600,
    MAX_STEP_MULTIPLIER_KEY: 50_000,
}

HILO_RANKS = (
    "A", "2", "3", "4", "5", "6", "7", "8", "9", "10", "J", "Q", "K",
)
HILO_TOTAL = 13

DICE_TARGETS = tuple(range(3, 12))
DICE_TOTAL = 36
# Ставка, которая платит меньше этого множителя, игроку не предлагается:
# на 92% это ×1.047 — риск всей ставкой ради +0.47 ROOT. Такая кнопка
# читается как ловушка и закрывает честные направления (см. контракт).
DICE_MIN_MULTIPLIER_SCALED = 1_150_000

# Колесо: 25 секторов, дом ровно 4% (24/25).
WHEEL_SECTORS = (
    [0] * 15 + [1500] * 6 + [2500] * 2 + [5000] * 2
)
WHEEL_SECTOR_COUNT = len(WHEEL_SECTORS)
# Порядок секторов на колесе (CSS вращает по этому порядку, исход — индекс
# из server_seed). Фиксированный порядок, чередующий крупные сектора.
WHEEL_LAYOUT = (
    0, 1500, 0, 0, 2500, 0, 1500, 0, 0, 5000, 0, 1500, 0,
    0, 1500, 0, 2500, 0, 0, 1500, 0, 5000, 0, 1500, 0,
)

# Плинко: 8 рядов, 9 слотов, биномиальное распределение C(8,k)/2^8.
PLINKO_ROWS = 8
PLINKO_PAYTABLES = {
    "low": (3670, 1960, 1220, 860, 610, 860, 1220, 1960, 3670),
    "medium": (9590, 3490, 1390, 610, 350, 610, 1390, 3490, 9590),
    "high": (18560, 5570, 1360, 310, 120, 310, 1360, 5570, 18560),
}


class RiskWagerError(Exception):
    """Ошибка домена ставок с HTTP-статусом."""

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def _new_id(prefix: str) -> str:
    return f"{prefix}-{uuid4().hex}"


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(value: datetime) -> datetime:
    """SQLite отдаёт naive datetime: считаем такие значения UTC."""
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


# --- Чтение CMS-настроек --------------------------------------------------


def _read_setting(session: Session, key: str):
    """Активная SystemSetting -> default каталога -> константа.

    Тот же паттерн, что в risk_service._read_setting.
    """
    setting = session.scalar(
        select(SystemSetting).where(
            SystemSetting.key == key,
            SystemSetting.status == ACTIVE_SETTING_STATUS,
        )
    )
    if (
        setting is not None
        and getattr(setting, "status", None) == ACTIVE_SETTING_STATUS
    ):
        return setting.value_json
    definition = get_definition(key)
    if definition is not None:
        return definition.default_value
    return DEFAULTS.get(key)


def _read_int(session: Session, key: str, *, minimum: int = 0) -> int:
    raw = _read_setting(session, key)
    if isinstance(raw, bool) or not isinstance(raw, int):
        raw = DEFAULTS.get(key, minimum)
    if raw < minimum:
        raw = max(minimum, DEFAULTS.get(key, minimum))
    return int(raw)


def _read_bool(session: Session, key: str) -> bool:
    raw = _read_setting(session, key)
    if not isinstance(raw, bool):
        return bool(DEFAULTS.get(key, False))
    return raw


def read_wager_settings(session: Session) -> dict[str, int | bool]:
    """Снимок настроек ставок. Вызывается и для раунда, и для конфига."""
    return {
        "enabled": _read_bool(session, ENABLED_KEY),
        "houseEdgeBps": _read_int(session, HOUSE_EDGE_BPS_KEY),
        "minStakeRoot": _read_int(session, MIN_STAKE_KEY, minimum=1),
        "maxStakeRoot": _read_int(session, MAX_STAKE_KEY, minimum=1),
        "multiplierCapMilli": _read_int(
            session, MULTIPLIER_CAP_KEY, minimum=MILLI_SCALE
        ),
        "maxSteps": _read_int(session, MAX_STEPS_KEY, minimum=1),
        "roundTtlSeconds": _read_int(session, ROUND_TTL_KEY, minimum=1),
        "maxStepMultiplierMilli": _read_int(
            session, MAX_STEP_MULTIPLIER_KEY, minimum=MILLI_SCALE
        ),
    }


def build_round_snapshot(session: Session) -> dict[str, Any]:
    """Правила, действующие для НОВОГО раунда.

    Правка CMS не переписывает живой раунд: всё, что влияет на выплату,
    снимается в config_snapshot_json при создании (precedent —
    referral.reward_root).
    """
    settings = read_wager_settings(session)
    return {
        "houseEdgeBps": settings["houseEdgeBps"],
        "multiplierCapMilli": settings["multiplierCapMilli"],
        "maxSteps": settings["maxSteps"],
        "roundTtlSeconds": settings["roundTtlSeconds"],
        "maxStepMultiplierMilli": settings["maxStepMultiplierMilli"],
    }


# --- Генерация исходов ----------------------------------------------------


def derive_draw(
    server_seed: str,
    round_id: str,
    nonce: int,
    tag: str,
    range_size: int,
) -> int:
    """Детерминированный бросок из server_seed.

    tag: 'start' для начального состояния или 'step:<i>:<k>' для k-го броска
    внутри шага i. Диапазон: 13 (hilo), 6 (кость), 25 (колесо), 2 (плинко).
    """
    message = f"{round_id}:{nonce}:{tag}".encode("utf-8")
    digest = hmac.new(
        server_seed.encode("utf-8"), message, hashlib.sha256
    ).digest()
    return int.from_bytes(digest[:8], "big") % range_size


def draw_tag_start() -> str:
    return "start"


def draw_tag_step(step_index: int, draw_index: int) -> str:
    return f"step:{step_index}:{draw_index}"


# --- Множители ------------------------------------------------------------


def ratio_scaled(n_win: int, n_total: int, house_edge_bps: int) -> int | None:
    """Множитель шага в масштабе 1e6: (1 - дом) * размер_выборки / выигрышей.

    Округление ВНИЗ: реальный возврат никогда не превышает заявленные 0.96
    (расхождение — не более 1e-6 множителя на шаг). None — исходов нет,
    ставка недоступна.
    """
    if n_win <= 0 or n_total <= 0:
        return None
    numerator = (10_000 - house_edge_bps) * n_total * MULTIPLIER_SCALE
    denominator = 10_000 * n_win
    value = numerator // denominator
    if value <= 0:
        return None
    return value


def _apply_multiplier(
    multiplier_scaled: int,
    ratio: int,
    snapshot: dict[str, Any],
) -> tuple[int, bool]:
    """Накопление множителя с потолками. Возвращает (новый, сработал ли потолок).

    Множитель может стать меньше 1.00: у плинко центральный слот платит меньше
    ставки, и это нормальная часть игры («Забрал меньше ставки»). Потолок —
    сверху; снизу только ноль (отрицательная выплата невозможна).
    """
    step_ceiling = int(snapshot["maxStepMultiplierMilli"]) * MILLI_SCALE
    applied = min(ratio, step_ceiling)
    capped = applied != ratio
    value = multiplier_scaled * applied // MULTIPLIER_SCALE
    hard_cap = int(snapshot["multiplierCapMilli"]) * MILLI_SCALE
    if value > hard_cap:
        value = hard_cap
        capped = True
    if value < 0:
        value = 0
    return value, capped


def payout_nano(stake_root_nano: int, multiplier_scaled: int) -> int:
    """Выплата в наноROOT. Округление half-up ровно один раз — в конце."""
    numerator = stake_root_nano * multiplier_scaled + MULTIPLIER_SCALE // 2
    return numerator // MULTIPLIER_SCALE


def format_multiplier(multiplier_scaled: int) -> str:
    return f"{multiplier_scaled / MULTIPLIER_SCALE:.6f}"


# --- Обработчики игр ------------------------------------------------------


class GameHandler:
    """Игра: начальное состояние, список ставок и применение одного шага."""

    game_type = ""
    # Игры с единственным действием (колесо/плинко) не имеют выбора направления.
    step_kinds: tuple[str, ...] = ()

    def start_state(
        self,
        round_id: str,
        server_seed: str,
        nonce: int,
        params: dict[str, Any],
    ) -> dict[str, Any]:
        raise NotImplementedError

    def validate_params(self, params: dict[str, Any]) -> dict[str, Any]:
        return {}

    def bet_inputs(
        self, state: dict[str, Any], snapshot: dict[str, Any]
    ) -> list[dict[str, Any]]:
        raise NotImplementedError

    def apply_step(
        self,
        round_id: str,
        server_seed: str,
        nonce: int,
        step_index: int,
        state: dict[str, Any],
        input_json: dict[str, Any],
        snapshot: dict[str, Any],
    ) -> dict[str, Any]:
        raise NotImplementedError

    # Общие помощники для потомков.
    #
    # step_kinds — допустимые ЗНАЧЕНИЯ хода ('lo'/'hi'/'same').
    # step_fields — допустимые ИМЕНА полей запроса; именно они сверяются с
    # input_json, иначе любой корректный шаг отклонялся бы как «лишние поля».
    step_fields: tuple[str, ...] = ("bet",)

    def _require_kind(self, input_json: dict[str, Any]) -> str:
        if not isinstance(input_json, dict):
            raise RiskWagerError(422, "Некорректный выбор хода.")
        unknown = set(input_json) - set(self.step_fields)
        if unknown:
            # Клиент не может прислать исход: любое поле вне белого списка
            # (cardIndex, won, sum…) отклоняется, а не игнорируется молча.
            raise RiskWagerError(
                422, "Некорректный выбор хода: лишние поля."
            )
        kind = input_json.get(self.step_fields[0]) if self.step_fields else None
        if kind is None:
            raise RiskWagerError(422, "Не указан выбор хода.")
        if kind not in self.step_kinds:
            raise RiskWagerError(422, "Некорректный выбор хода.")
        return str(kind)


class HiLoHandler(GameHandler):
    """Больше / Меньше: лестница по 13 рангам, ничья = проигрыш."""

    game_type = GAME_HILO
    step_kinds = ("lo", "same", "hi")

    def validate_params(self, params: dict[str, Any]) -> dict[str, Any]:
        if params:
            unknown = set(params) - set()
            if unknown:
                raise RiskWagerError(422, "Игра не принимает параметров.")
        return {}

    def start_state(self, round_id, server_seed, nonce, params):
        index = derive_draw(
            server_seed, round_id, nonce, draw_tag_start(), HILO_TOTAL
        )
        return {"cardIndex": index}

    def _n_win(self, card_index: int, kind: str) -> int:
        rank = card_index + 1
        if kind == "lo":
            return rank - 1
        if kind == "hi":
            return HILO_TOTAL - rank
        return 1

    def bet_inputs(self, state, snapshot):
        card_index = int(state["cardIndex"])
        house = int(snapshot["houseEdgeBps"])
        inputs: list[dict[str, Any]] = []
        for kind in self.step_kinds:
            n_win = self._n_win(card_index, kind)
            ratio = ratio_scaled(n_win, HILO_TOTAL, house)
            inputs.append(
                {
                    "input": {"bet": kind},
                    "nWin": n_win,
                    "nTotal": HILO_TOTAL,
                    "ratio": (
                        format_multiplier(ratio) if ratio is not None else None
                    ),
                    "available": ratio is not None,
                }
            )
        return inputs

    def apply_step(
        self, round_id, server_seed, nonce, step_index, state, input_json,
        snapshot,
    ):
        kind = self._require_kind(input_json)
        card_index = int(state["cardIndex"])
        n_win = self._n_win(card_index, kind)
        ratio = ratio_scaled(
            n_win, HILO_TOTAL, int(snapshot["houseEdgeBps"])
        )
        if ratio is None:
            raise RiskWagerError(422, "Эта ставка недоступна.")
        drawn = derive_draw(
            server_seed,
            round_id,
            nonce,
            draw_tag_step(step_index, 0),
            HILO_TOTAL,
        )
        drawn_rank = drawn + 1
        rank = card_index + 1
        if kind == "lo":
            won = drawn_rank < rank
        elif kind == "hi":
            won = drawn_rank > rank
        else:
            won = drawn_rank == rank
        return {
            "ratio": ratio,
            "won": won,
            # Ничья или неверное направление = проигрыш ставки, раунд закрыт.
            "bust": not won,
            "outcome": {
                "cardIndex": drawn,
                "card": HILO_RANKS[drawn],
                "bet": kind,
                "won": won,
            },
            "next_state": {"cardIndex": drawn},
        }


class DiceHandler(GameHandler):
    """Кости: сумма двух кубиков против выбранной цели, равенство = проигрыш."""

    game_type = GAME_DICE
    step_kinds = ("lo", "hi")

    def validate_params(self, params: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(params, dict):
            raise RiskWagerError(422, "Некорректные параметры игры.")
        unknown = set(params) - {"target"}
        if unknown:
            raise RiskWagerError(422, "Некорректные параметры игры.")
        target = params.get("target")
        if isinstance(target, bool) or not isinstance(target, int):
            raise RiskWagerError(422, "Цель должна быть целым числом.")
        if target not in DICE_TARGETS:
            raise RiskWagerError(
                422,
                "Цель должна быть от 3 до 11: у 2 и 12 нет парной честной "
                "ставки, такая цель недоступна.",
            )
        return {"target": target}

    def start_state(self, round_id, server_seed, nonce, params):
        return {"target": int(params["target"])}

    @staticmethod
    def _combos(total: int) -> int:
        return total - 1 if total <= 7 else 13 - total

    def _n_win(self, target: int, kind: str) -> int:
        if kind == "lo":
            return sum(self._combos(s) for s in range(2, target))
        return sum(self._combos(s) for s in range(target + 1, 13))

    def bet_inputs(self, state, snapshot):
        target = int(state["target"])
        house = int(snapshot["houseEdgeBps"])
        inputs: list[dict[str, Any]] = []
        for kind in self.step_kinds:
            n_win = self._n_win(target, kind)
            ratio = ratio_scaled(n_win, DICE_TOTAL, house)
            available = (
                ratio is not None and ratio >= DICE_MIN_MULTIPLIER_SCALED
            )
            inputs.append(
                {
                    "input": {"bet": kind},
                    "nWin": n_win,
                    "nTotal": DICE_TOTAL,
                    "ratio": format_multiplier(ratio) if available else None,
                    "available": available,
                }
            )
        return inputs

    def apply_step(
        self, round_id, server_seed, nonce, step_index, state, input_json,
        snapshot,
    ):
        kind = self._require_kind(input_json)
        target = int(state["target"])
        n_win = self._n_win(target, kind)
        ratio = ratio_scaled(
            n_win, DICE_TOTAL, int(snapshot["houseEdgeBps"])
        )
        if ratio is None or ratio < DICE_MIN_MULTIPLIER_SCALED:
            raise RiskWagerError(422, "Эта ставка недоступна.")
        first = derive_draw(
            server_seed, round_id, nonce,
            draw_tag_step(step_index, 0), 6,
        ) + 1
        second = derive_draw(
            server_seed, round_id, nonce,
            draw_tag_step(step_index, 1), 6,
        ) + 1
        total = first + second
        won = total < target if kind == "lo" else total > target
        return {
            "ratio": ratio,
            "won": won,
            # Сумма равна цели или направление не угадано = проигрыш ставки.
            "bust": not won,
            "outcome": {
                "dice": [first, second],
                "sum": total,
                "target": target,
                "bet": kind,
                "won": won,
            },
            # Цель в раунде не меняется: меняется только последняя сумма.
            "next_state": {"target": target, "lastSum": total},
        }


class WheelHandler(GameHandler):
    """Колесо: 25 секторов, красный сектор сжигает ставку (раунд — bust)."""

    game_type = GAME_WHEEL
    step_kinds = ()

    def validate_params(self, params: dict[str, Any]) -> dict[str, Any]:
        if params:
            raise RiskWagerError(422, "Игра не принимает параметров.")
        return {}

    def start_state(self, round_id, server_seed, nonce, params):
        return {"layout": list(WHEEL_LAYOUT)}

    def bet_inputs(self, state, snapshot):
        # У колеса одно действие и нет выбора направления: вероятности
        # показаны панелью правил из layout, а не кнопкой.
        return [
            {
                "input": {},
                "nWin": sum(1 for m in WHEEL_LAYOUT if m > 0),
                "nTotal": WHEEL_SECTOR_COUNT,
                "ratio": None,
                "available": True,
            }
        ]

    def apply_step(
        self, round_id, server_seed, nonce, step_index, state, input_json,
        snapshot,
    ):
        if input_json:
            unknown = set(input_json)
            if unknown:
                raise RiskWagerError(422, "Некорректный выбор хода.")
        index = derive_draw(
            server_seed, round_id, nonce,
            draw_tag_step(step_index, 0), WHEEL_SECTOR_COUNT,
        )
        multiplier = WHEEL_LAYOUT[index]
        return {
            "ratio": multiplier * MILLI_SCALE,
            "won": multiplier > 0,
            "bust": multiplier == 0,
            "outcome": {
                "sector": index,
                "multiplierMilli": multiplier,
            },
            "next_state": dict(state),
        }


class PlinkoHandler(GameHandler):
    """Плинко: 8 рядов, 9 слотов; центральный слот платит меньше ставки."""

    game_type = GAME_PLINKO
    step_kinds = ()

    def validate_params(self, params: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(params, dict):
            raise RiskWagerError(422, "Некорректные параметры игры.")
        unknown = set(params) - {"mode"}
        if unknown:
            raise RiskWagerError(422, "Некорректные параметры игры.")
        mode = params.get("mode", "medium")
        if mode not in PLINKO_PAYTABLES:
            raise RiskWagerError(
                422,
                "Уровень риска должен быть low, medium или high.",
            )
        return {"mode": mode}

    def start_state(self, round_id, server_seed, nonce, params):
        return {
            "mode": str(params["mode"]),
            "paytables": {
                key: list(table) for key, table in PLINKO_PAYTABLES.items()
            },
        }

    def bet_inputs(self, state, snapshot):
        slot = (PLINKO_ROWS + 1) // 2
        return [
            {
                "input": {},
                "nWin": 1,
                "nTotal": 2 ** PLINKO_ROWS,
                "ratio": None,
                "available": True,
                "note": f"slot{slot}",
            }
        ]

    def apply_step(
        self, round_id, server_seed, nonce, step_index, state, input_json,
        snapshot,
    ):
        if input_json:
            unknown = set(input_json)
            if unknown:
                raise RiskWagerError(422, "Некорректный выбор хода.")
        mode = str(state.get("mode", "medium"))
        table = PLINKO_PAYTABLES.get(mode, PLINKO_PAYTABLES["medium"])
        rights = 0
        path: list[int] = []
        for row in range(PLINKO_ROWS):
            step = derive_draw(
                server_seed, round_id, nonce,
                draw_tag_step(step_index, row), 2,
            )
            path.append(step)
            rights += step
        multiplier = table[rights]
        return {
            "ratio": multiplier * MILLI_SCALE,
            "won": multiplier >= MILLI_SCALE,
            # Плинко НИКОГДА не закрывает раунд: низкий множитель просто
            # уменьшает ставку, решение продолжать — за игроком.
            "bust": False,
            "outcome": {
                "slot": rights,
                "path": path,
                "multiplierMilli": multiplier,
            },
            "next_state": dict(state),
        }


GAME_HANDLERS: dict[str, GameHandler] = {
    GAME_HILO: HiLoHandler(),
    GAME_DICE: DiceHandler(),
    GAME_WHEEL: WheelHandler(),
    GAME_PLINKO: PlinkoHandler(),
}


def get_handler(game_type: str) -> GameHandler | None:
    return GAME_HANDLERS.get(game_type)


def available_games() -> list[str]:
    return [GAME_HILO, GAME_DICE, GAME_WHEEL, GAME_PLINKO]


# --- Кошелёк --------------------------------------------------------------


def _get_wallet(
    session: Session, player_id: str, *, for_update: bool = False
) -> Wallet | None:
    statement = select(Wallet).where(
        Wallet.player_id == player_id,
        Wallet.currency == ROOT_CURRENCY,
    )
    if for_update:
        statement = statement.with_for_update()
    return session.scalar(statement)


def _nano_of(wallet: Wallet) -> int:
    """НаноROOT баланс: точное поле, либо вывод из legacy-целого."""
    nano = wallet.available_balance_nano
    if nano is None:
        nano = wallet.available_balance * NANO_PER_ROOT
    return nano


def _set_wallet_nano(wallet: Wallet, nano: int) -> None:
    wallet.available_balance_nano = nano
    # Legacy-поле — производное floor(nano / 1e8), для дробей < 1 ROOT = 0.
    wallet.available_balance = nano // NANO_PER_ROOT


# --- Сериализация ---------------------------------------------------------


def _serialize_round(
    round_row: RiskWagerRound,
    wallet_nano: int | None,
    handler: GameHandler | None = None,
) -> dict[str, Any]:
    settings = round_row.config_snapshot_json or {}
    multiplier = int(round_row.multiplier_scaled)
    state = round_row.state_json or {}
    snapshot: dict[str, Any] = {
        "roundId": round_row.id,
        "gameType": round_row.game_type,
        "state": round_row.state,
        "stakeRootNano": str(round_row.stake_root_nano),
        "multiplier": format_multiplier(multiplier),
        "stepCount": int(round_row.step_count),
        "payoutRootNano": (
            str(round_row.payout_root_nano)
            if round_row.payout_root_nano is not None
            else None
        ),
        "payoutIfCashOutNano": (
            str(payout_nano(int(round_row.stake_root_nano), multiplier))
            if round_row.state == STATE_ACTIVE
            else None
        ),
        "createdAt": _as_utc(round_row.created_at).isoformat(),
        "settledAt": (
            _as_utc(round_row.settled_at).isoformat()
            if round_row.settled_at is not None
            else None
        ),
        "maxSteps": int(settings.get("maxSteps", DEFAULTS[MAX_STEPS_KEY])),
        "multiplierCapMilli": int(
            settings.get("multiplierCapMilli", DEFAULTS[MULTIPLIER_CAP_KEY])
        ),
        "expiresAt": (
            _as_utc(round_row.created_at)
            + timedelta(seconds=int(settings.get("roundTtlSeconds", 600)))
        ).isoformat(),
    }
    if handler is not None and round_row.state == STATE_ACTIVE:
        snapshot["betInputs"] = handler.bet_inputs(state, settings)
    snapshot["gameState"] = _public_game_state(round_row.game_type, state)
    if round_row.state == STATE_ACTIVE:
        # Seed раскрывается только после закрытия раунда: пока он активен,
        # игрок видит лишь хэш. Так честность проверяется, но не подделывается.
        snapshot["serverSeedHash"] = hashlib.sha256(
            round_row.server_seed.encode("utf-8")
        ).hexdigest()
    else:
        snapshot["serverSeed"] = round_row.server_seed
    if wallet_nano is not None:
        snapshot["rootBalanceNano"] = str(wallet_nano)
    return snapshot


def _public_game_state(
    game_type: str, state: dict[str, Any]
) -> dict[str, Any]:
    """Публичное состояние игры для клиента.

    Хранимое state_json — машинное (cardIndex 0..12 у hilo): по нему считается
    пересчёт броском. Клиенту нужен ещё и человекочитаемый ранг, иначе экран
    показывает «—» вместо выпавшей карты. Добавляем представление ТОЛЬКО на
    отдаче, не трогая хранимые данные.
    """
    public = dict(state)
    if game_type == GAME_HILO:
        index = state.get("cardIndex")
        if isinstance(index, int) and 0 <= index < HILO_TOTAL:
            public["card"] = HILO_RANKS[index]
    return public


def _serialize_step(step: RiskWagerStep) -> dict[str, Any]:
    return {
        "stepIndex": int(step.step_index),
        "input": step.input_json or {},
        "outcome": step.outcome_json or {},
        "multiplierBefore": format_multiplier(
            int(step.multiplier_before_scaled)
        ),
        "multiplierAfter": format_multiplier(int(step.multiplier_after_scaled)),
        "capped": bool(step.capped),
    }


def _load_steps(session: Session, round_id: str) -> list[RiskWagerStep]:
    return list(
        session.scalars(
            select(RiskWagerStep)
            .where(RiskWagerStep.round_id == round_id)
            .order_by(RiskWagerStep.step_index)
        )
    )


# --- Жизненный цикл раунда ------------------------------------------------


def _get_round(
    session: Session, player_id: str, round_id: str, *, for_update: bool = False
) -> RiskWagerRound:
    statement = select(RiskWagerRound).where(
        RiskWagerRound.id == round_id,
        RiskWagerRound.player_id == player_id,
    )
    if for_update:
        statement = statement.with_for_update()
    round_row = session.scalar(statement)
    if round_row is None:
        raise RiskWagerError(404, "Раунд не найден.")
    return round_row


def _get_active_round(
    session: Session, player_id: str, *, for_update: bool = False
) -> RiskWagerRound | None:
    statement = select(RiskWagerRound).where(
        RiskWagerRound.player_id == player_id,
        RiskWagerRound.state == STATE_ACTIVE,
    )
    if for_update:
        statement = statement.with_for_update()
    return session.scalar(statement)


def _is_expired(round_row: RiskWagerRound, now: datetime) -> bool:
    settings = round_row.config_snapshot_json or {}
    ttl = int(settings.get("roundTtlSeconds", DEFAULTS[ROUND_TTL_KEY]))
    created = _as_utc(round_row.created_at)
    return now >= created + timedelta(seconds=ttl)


def _settle_round(
    session: Session,
    round_row: RiskWagerRound,
    *,
    busted: bool,
) -> None:
    """Закрыть раунд. Bust — без выплаты; иначе immutable credit.

    Ровно один credit на раунд закрывается unique-индексом
    (wallet_id, reference_type, reference_id).
    """
    now = _utcnow()
    if busted:
        round_row.state = STATE_BUSTED
        round_row.payout_root_nano = None
        round_row.settled_at = now
        return

    wallet = _get_wallet(session, round_row.player_id, for_update=True)
    if wallet is None:
        raise RiskWagerError(500, "ROOT-кошелёк игрока не найден.")

    amount = payout_nano(
        int(round_row.stake_root_nano), int(round_row.multiplier_scaled)
    )
    if amount <= 0:
        # Раунд без выигрыша (множитель 1.00 и ставка меньше 1 наноROOT
        # невозможны по проверкам, но не полагаемся на это).
        round_row.state = STATE_SETTLED
        round_row.payout_root_nano = 0
        round_row.settled_at = now
        return

    balance_nano = _nano_of(wallet) + amount
    _set_wallet_nano(wallet, balance_nano)
    session.add(
        WalletTransaction(
            id=_new_id("wallet-transaction"),
            wallet_id=wallet.id,
            amount=amount // NANO_PER_ROOT,
            amount_nano=amount,
            balance_after=wallet.available_balance,
            balance_after_nano=balance_nano,
            transaction_type="credit",
            reason=f"Risk wager payout: {round_row.game_type}",
            reference_type=PAYOUT_REFERENCE_TYPE,
            reference_id=round_row.id,
            metadata_json={
                "gameType": round_row.game_type,
                "stakeRootNano": str(round_row.stake_root_nano),
                "multiplier": format_multiplier(
                    int(round_row.multiplier_scaled)
                ),
            },
        )
    )
    round_row.state = STATE_SETTLED
    round_row.payout_root_nano = amount
    round_row.settled_at = now


def resolve_expiry(session: Session, player_id: str) -> RiskWagerRound | None:
    """Ленивое закрытие истёкшего раунда. Возвращает активный раунд или None.

    Отдельного фонового джоба нет: TTL проверяется при любом запросе к
    раунду. Истечение = cash out по достигнутому множителю (игроку не
    отнимается уже выигранное).

    Раунд без единого шага истекает как busted, а не как выплата: иначе
    открыть раунд и ничего не делать было бы бесплатной отменой ставки —
    та же дыра, что закрыта в cash_out.
    """
    now = _utcnow()
    round_row = _get_active_round(session, player_id, for_update=True)
    if round_row is None:
        return None
    if not _is_expired(round_row, now):
        return round_row
    _settle_round(
        session,
        round_row,
        busted=int(round_row.step_count) == 0,
    )
    return None


def get_wager_config(session: Session, player_id: str) -> dict[str, Any]:
    settings = read_wager_settings(session)
    wallet = _get_wallet(session, player_id)
    wallet_nano = _nano_of(wallet) if wallet is not None else 0
    return {
        "enabled": bool(settings["enabled"]),
        "games": available_games(),
        "minStakeRoot": settings["minStakeRoot"],
        "maxStakeRoot": settings["maxStakeRoot"],
        "houseEdgeBps": settings["houseEdgeBps"],
        "multiplierCapMilli": settings["multiplierCapMilli"],
        "maxSteps": settings["maxSteps"],
        "roundTtlSeconds": settings["roundTtlSeconds"],
        "diceTargets": list(DICE_TARGETS),
        "diceMinMultiplier": format_multiplier(DICE_MIN_MULTIPLIER_SCALED),
        "wheelLayout": list(WHEEL_LAYOUT),
        "plinkoRows": PLINKO_ROWS,
        "plinkoPaytables": {
            key: list(table) for key, table in PLINKO_PAYTABLES.items()
        },
        "rootBalanceNano": str(wallet_nano),
    }


def get_active_round_view(session: Session, player_id: str) -> dict | None:
    """Активный раунд игрока (или None). С истечением закрывается лениво."""
    round_row = resolve_expiry(session, player_id)
    if round_row is None:
        return None
    wallet = _get_wallet(session, player_id)
    wallet_nano = _nano_of(wallet) if wallet is not None else 0
    handler = get_handler(round_row.game_type)
    view = _serialize_round(round_row, wallet_nano, handler)
    view["steps"] = [_serialize_step(step) for step in _load_steps(
        session, round_row.id
    )]
    return view


def start_round(
    session: Session,
    player_id: str,
    *,
    game_type: str,
    stake_root: int,
    request_id: str,
    params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Начать раунд: атомарно списать ставку и создать раунд.

    Идемпотентность — (player_id, request_id): повторный POST возвращает уже
    созданный раунд и НЕ списывает ROOT второй раз.
    """
    settings = read_wager_settings(session)
    if not settings["enabled"]:
        raise RiskWagerError(403, "Ставки в разделе «Риск» выключены.")

    handler = get_handler(game_type)
    if handler is None:
        raise RiskWagerError(
            422, "Неизвестная игра. Доступны: " + ", ".join(available_games())
        )

    if not isinstance(request_id, str) or not request_id.strip():
        raise RiskWagerError(422, "Не указан requestId.")
    request_id = request_id.strip()
    if len(request_id) > 64:
        raise RiskWagerError(422, "requestId слишком длинный.")

    if isinstance(stake_root, bool) or not isinstance(stake_root, int):
        raise RiskWagerError(422, "Ставка должна быть целым числом ROOT.")
    if stake_root < int(settings["minStakeRoot"]):
        raise RiskWagerError(
            422, f"Минимальная ставка — {settings['minStakeRoot']} ROOT."
        )
    if stake_root > int(settings["maxStakeRoot"]):
        raise RiskWagerError(
            422, f"Максимальная ставка — {settings['maxStakeRoot']} ROOT."
        )

    clean_params = handler.validate_params(params or {})

    # Повтор с тем же requestId: возвращаем прежний раунд, ROOT не двигаем.
    existing = session.scalar(
        select(RiskWagerRound).where(
            RiskWagerRound.player_id == player_id,
            RiskWagerRound.request_id == request_id,
        )
    )
    if existing is not None:
        wallet = _get_wallet(session, player_id)
        wallet_nano = _nano_of(wallet) if wallet is not None else 0
        view = _serialize_round(
            existing, wallet_nano, get_handler(existing.game_type)
        )
        view["steps"] = [
            _serialize_step(step)
            for step in _load_steps(session, existing.id)
        ]
        return view

    # Истёкший раунд освобождает слот: закрываем его до проверки «один активный».
    resolve_expiry(session, player_id)
    active = _get_active_round(session, player_id, for_update=True)
    if active is not None:
        raise RiskWagerError(
            409, "У игрока уже есть активный раунд. Закройте его."
        )

    stake_nano = stake_root * NANO_PER_ROOT
    wallet = _get_wallet(session, player_id, for_update=True)
    if wallet is None:
        raise RiskWagerError(404, "ROOT-кошелёк игрока не найден.")
    balance_nano = _nano_of(wallet)
    if balance_nano < stake_nano:
        raise RiskWagerError(402, "Недостаточно ROOT для ставки.")

    snapshot = build_round_snapshot(session)
    round_id = _new_id("risk-round")
    server_seed = secrets.token_hex(32)
    nonce = secrets.randbelow(2 ** 31)
    state = handler.start_state(round_id, server_seed, nonce, clean_params)

    balance_nano -= stake_nano
    _set_wallet_nano(wallet, balance_nano)
    session.add(
        WalletTransaction(
            id=_new_id("wallet-transaction"),
            wallet_id=wallet.id,
            amount=stake_root,
            amount_nano=stake_nano,
            balance_after=wallet.available_balance,
            balance_after_nano=balance_nano,
            transaction_type="debit",
            reason=f"Risk wager stake: {game_type}",
            reference_type=STAKE_REFERENCE_TYPE,
            reference_id=round_id,
            metadata_json={
                "gameType": game_type,
                "requestId": request_id,
                "params": clean_params,
            },
        )
    )
    now = _utcnow()
    session.add(
        RiskWagerRound(
            id=round_id,
            player_id=player_id,
            game_type=game_type,
            created_at=now,
            updated_at=now,
            state=STATE_ACTIVE,
            stake_root_nano=stake_nano,
            multiplier_scaled=MULTIPLIER_SCALE,
            payout_root_nano=None,
            server_seed=server_seed,
            nonce=nonce,
            step_count=0,
            state_json=state,
            config_snapshot_json=snapshot,
            request_id=request_id,
            settled_at=None,
        )
    )
    session.flush()

    view = _serialize_round(
        _get_round(session, player_id, round_id), balance_nano, handler
    )
    view["steps"] = []
    return view


def apply_step(
    session: Session,
    player_id: str,
    round_id: str,
    *,
    step_index: int,
    input_json: dict[str, Any] | None,
) -> dict[str, Any]:
    """Один шаг раунда. Идемпотентно по (round_id, step_index).

    Повторный запрос с уже сыгранным индексом возвращает сохранённый шаг и
    НЕ делает новый бросок.
    """
    settings = read_wager_settings(session)
    if not settings["enabled"]:
        raise RiskWagerError(403, "Ставки в разделе «Риск» выключены.")

    if isinstance(step_index, bool) or not isinstance(step_index, int):
        raise RiskWagerError(422, "Некорректный номер шага.")
    if step_index < 0:
        raise RiskWagerError(422, "Некорректный номер шага.")

    resolve_expiry(session, player_id)
    round_row = _get_round(session, player_id, round_id, for_update=True)
    handler = get_handler(round_row.game_type)
    if handler is None:
        raise RiskWagerError(500, "Игра раунда не зарегистрирована.")

    existing = session.scalar(
        select(RiskWagerStep).where(
            RiskWagerStep.round_id == round_id,
            RiskWagerStep.step_index == step_index,
        )
    )
    if existing is not None:
        wallet = _get_wallet(session, player_id)
        wallet_nano = _nano_of(wallet) if wallet is not None else 0
        view = _serialize_round(round_row, wallet_nano, handler)
        view["step"] = _serialize_step(existing)
        view["steps"] = [
            _serialize_step(step)
            for step in _load_steps(session, round_id)
        ]
        return view

    if round_row.state != STATE_ACTIVE:
        raise RiskWagerError(409, "Раунд уже закрыт.")
    if step_index != int(round_row.step_count):
        raise RiskWagerError(
            409,
            f"Ожидался шаг {round_row.step_count}, получен {step_index}.",
        )

    snapshot = round_row.config_snapshot_json or {}
    max_steps = int(snapshot.get("maxSteps", DEFAULTS[MAX_STEPS_KEY]))
    if step_index >= max_steps:
        raise RiskWagerError(
            409,
            "Достигнут лимит шагов: шаги заблокированы, заберите выигрыш.",
        )

    state = round_row.state_json or {}
    result = handler.apply_step(
        round_id,
        round_row.server_seed,
        int(round_row.nonce),
        step_index,
        state,
        input_json or {},
        snapshot,
    )

    before = int(round_row.multiplier_scaled)
    # Раунд закрывает ТОЛЬКО явный bust. Шаг с множителем меньше 1.00
    # (центральный слот плинко) уменьшает ставку, но раунд не заканчивает:
    # игрок сам решает, продолжать или забрать.
    busted = bool(result.get("bust"))
    won = bool(result.get("won")) and not busted
    if busted:
        after, capped = before, False
    else:
        after, capped = _apply_multiplier(
            before, int(result["ratio"]), snapshot
        )

    outcome = dict(result["outcome"])
    outcome["won"] = won
    if busted:
        outcome["bust"] = True

    step_now = _utcnow()
    session.add(
        RiskWagerStep(
            id=_new_id("risk-step"),
            round_id=round_id,
            step_index=step_index,
            created_at=step_now,
            updated_at=step_now,
            input_json=dict(input_json or {}),
            outcome_json=outcome,
            multiplier_before_scaled=before,
            multiplier_after_scaled=after,
            capped=capped,
        )
    )
    round_row.multiplier_scaled = after
    round_row.step_count = step_index + 1
    # JSON-колонка не видит мутацию на месте: присваиваем новый словарь.
    next_state = dict(state)
    next_state.update(result.get("next_state") or {})
    round_row.state_json = next_state

    if busted:
        # Проигрыш (hilo/dice) и красный сектор колеса закрывают раунд.
        # Дополнительной проводки нет: потеря уже зафиксирована списанием.
        # Плинко сюда не попадает никогда: низкий множитель лишь уменьшает
        # ставку, решение продолжать — за игроком.
        _settle_round(session, round_row, busted=True)

    session.flush()

    wallet = _get_wallet(session, player_id)
    wallet_nano = _nano_of(wallet) if wallet is not None else 0
    view = _serialize_round(round_row, wallet_nano, handler)
    view["step"] = {
        "stepIndex": step_index,
        "input": dict(input_json or {}),
        "outcome": outcome,
        "multiplierBefore": format_multiplier(before),
        "multiplierAfter": format_multiplier(after),
        "capped": capped,
    }
    view["steps"] = [
        _serialize_step(step) for step in _load_steps(session, round_id)
    ]
    return view


def cash_out(
    session: Session, player_id: str, round_id: str
) -> dict[str, Any]:
    """Забрать выигрыш. Идемпотентно: повтор возвращает тот же раунд."""
    settings = read_wager_settings(session)
    if not settings["enabled"]:
        raise RiskWagerError(403, "Ставки в разделе «Риск» выключены.")

    resolve_expiry(session, player_id)
    round_row = _get_round(session, player_id, round_id, for_update=True)
    handler = get_handler(round_row.game_type)

    # CASHOUT_NEEDS_STEP: забрать можно только сыгранное. Пустой раунд
    # (ноль шагов) закрывается как busted — иначе изменённый клиент вызывал бы
    # cashout сразу после старта и возвращал ставку, не сделав ни одного броска.
    # Кнопка во фронте для этого и заблокирована, но сервер обязан держать
    # правило сам.
    if round_row.state == STATE_ACTIVE:
        if int(round_row.step_count) == 0:
            _settle_round(session, round_row, busted=True)
        else:
            _settle_round(session, round_row, busted=False)
        session.flush()

    wallet = _get_wallet(session, player_id)
    wallet_nano = _nano_of(wallet) if wallet is not None else 0
    view = _serialize_round(round_row, wallet_nano, handler)
    view["steps"] = [
        _serialize_step(step) for step in _load_steps(session, round_id)
    ]
    return view


def verify_round_draws(session: Session, round_id: str) -> bool:
    """Пересчитать все броски раунда из сохранённого seed.

    Используется тестами и при подозрении на расхождение: если пересчёт не
    совпадает с сохранёнными исходами, раунду нельзя доверять.
    """
    round_row = session.scalar(
        select(RiskWagerRound).where(RiskWagerRound.id == round_id)
    )
    if round_row is None:
        return False
    handler = get_handler(round_row.game_type)
    if handler is None:
        return False

    state = _recompute_start_state(round_row, handler)
    for step in _load_steps(session, round_id):
        result = handler.apply_step(
            round_row.id,
            round_row.server_seed,
            int(round_row.nonce),
            int(step.step_index),
            state,
            step.input_json or {},
            round_row.config_snapshot_json or {},
        )
        stored = step.outcome_json or {}
        recomputed = dict(result["outcome"])
        for key in ("won", "bust"):
            if key in stored:
                recomputed[key] = stored[key]
        if recomputed != stored:
            return False
        next_state = dict(state)
        next_state.update(result.get("next_state") or {})
        state = next_state
    return True


def _recompute_start_state(
    round_row: RiskWagerRound, handler: GameHandler
) -> dict[str, Any]:
    """Начальное состояние раунда, пересчитанное из seed.

    Для hilo начальная карта выведена из seed, поэтому её тоже нужно
    восстановить; у остальных игр состояние пришло из params раунда.
    """
    if round_row.game_type == GAME_HILO:
        return handler.start_state(
            round_row.id,
            round_row.server_seed,
            int(round_row.nonce),
            {},
        )
    return dict(round_row.state_json or {})
