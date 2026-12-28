"""Telegram-бот ROOT Game: точка входа в игру и уведомления.

Зачем модуль. До него вебхук `/webhook/telegram` принимал только платежи за
газ, а все прочие обновления молча отбрасывал:

    # Прочие типы update (text, callback_query, ...).
    return {"ok": True}

Поэтому на `/start` бот не отвечал — в чате было пусто. Это ломало не
только впечатление, но и реферальную программу: ссылка приглашения имеет
вид `https://t.me/<bot>?start=ref_<player_id>`, то есть посылает боту
команду `/start ref_<player_id>`. Бот её игнорировал, приглашённый видел
пустой чат, и реферал не привязывался.

Что делает модуль:

  * отвечает на `/start` (в том числе с реферальным параметром), `/help`,
    `/settings`, `/stop`;
  * регистрирует команды и кнопку меню — их ставит
    `scripts/setup_telegram_bot.py`, вызываемый из деплоя;
  * отправляет уведомления о выплатах и сделках (модуль
    `telegram_notifications`).

Почему свой HTTP-клиент, а не aiogram/python-telegram-bot: в проекте уже
есть вызовы Bot API в `stars_service._bot_api` на httpx, новых зависимостей
нет, а нужен минимум методов (sendMessage, setMyCommands,
setChatMenuButton, setWebhook).

Секреты. Токен и username приходят из настроек (`TELEGRAM_BOT_TOKEN`,
`telegram.bot_username` в CMS с фолбэком на env). В логи и в аудит токен не
попадает никогда: ошибки Bot API логируются без URL, содержащего токен.
"""

from __future__ import annotations

import html
import logging
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.models import GamePlayer, TelegramBotChat, SystemSetting
from app.tutorial_videos import tutorial_video_url

logger = logging.getLogger(__name__)

# Адрес игры — тот же, что в кнопке меню Mini App (docs/site-structure.md).
# Вынесен константой: это адрес инфраструктуры, а не игровое правило.
GAME_URL = "https://himeraprotocol.pro/game"

# Сайт в браузере. Нужен для торговли: доска заявок живёт на сайте
# (/trade/) и открывается обычным браузером, а не как Mini App — там своя
# CSP и TonConnect-манифест.
SITE_URL = "https://himeraprotocol.pro/"

# Правила и политика: страницы сайта уже существуют (site/terms.html,
# site/privacy.html), бот просто даёт на них ссылку.
RULES_URL = "https://himeraprotocol.pro/terms"
PRIVACY_URL = "https://himeraprotocol.pro/privacy"

# Поддерживаемые языки бота. Совпадают с языками контента игры.
SUPPORTED_LANGUAGES = ("ru", "en", "zh")
# Неподдерживаемый или отсутствующий язык устройства -> английский.
DEFAULT_LANGUAGE = "en"

# Тексты. Это UX-строки, а не игровые правила, поэтому живут в коде:
# CMS-first в AGENTS.md касается миссий, наград, лимитов и экономики.
# Если понадобится править тексты без деплоя — переносим в CMS отдельно.
TEXTS: dict[str, dict[str, str]] = {
    "ru": {
        "friend": "друг",
        "invite_button": "Пригласить друга",
        "rules_button": "Правила",
        "invite_title": (
            "Ваша ссылка для приглашения:\n\n"
            "<code>{link}</code>\n\n"
            "Отправьте её другу. Когда он наберёт {threshold} заработанных "
            "ROOT, вы получите {reward} ROOT."
        ),
        "invite_disabled": (
            "Реферальная программа сейчас отключена.\n"
            "Следите за новостями в игре."
        ),
        "invite_share": "Поделиться",
        "invite_share_text": "Присоединяйся к ROOT Game!",
        "invite_no_player": (
            "Сначала откройте игру — после этого появится ваша ссылка."
        ),
        "support_choose_category": (
            "Выберите тему обращения:\n\n"
            "Так ответ найдёт нужный админ."
        ),
        "support_write_message": (
            "Тема: {category}\n\n"
            "Напишите вопрос одним сообщением — я передам его в поддержку."
        ),
        "support_created": (
            "Обращение №{number} принято.\n\n"
            "Ответ придёт сюда, в чат. Обычно это занимает до 24 часов."
        ),
        "support_continued": (
            "Сообщение добавлено в обращение №{number}. Ждите ответа здесь."
        ),
        "support_hint": (
            "Чтобы написать в поддержку, используйте /support."
        ),
        "support_error": (
            "Не удалось передать сообщение: {reason}"
        ),
        "support_closed_hint": (
            "Прошлое обращение закрыто. Начните новое: /support"
        ),
        "support_no_player": (
            "Сначала откройте игру — после этого можно писать в поддержку."
        ),
        "support_reply": (
            "Ответ поддержки по обращению №{number}:\n\n{body}"
        ),
        "support_category_payment": "Оплата",
        "support_category_withdrawal": "Вывод",
        "support_category_mission": "Миссии",
        "support_category_trade": "Торговля",
        "support_category_other": "Другое",
        "language_title": "Выберите язык / Choose language / 选择语言",
        "language_saved": "Язык сохранён.",
        "greeting": (
            "Привет, {name}!\n\n"
            "Это ROOT Game — игра с дополненной реальностью, где миссии "
            "привязаны к реальным местам.\n\n"
            "Нажмите кнопку ниже, чтобы начать."
        ),
        "greeting_referral": (
            "Привет, {name}!\n\n"
            "Вас пригласил игрок {referrer}. Откройте игру по кнопке ниже — "
            "приглашение засчитается автоматически.\n\n"
            "ROOT начисляется, когда вы наберёте достаточно заработанных ROOT."
        ),
        "greeting_referral_unknown": (
            "Привет, {name}!\n\n"
            "Вы открыли игру по приглашению. Нажмите кнопку ниже, чтобы "
            "начать — приглашение засчитается автоматически."
        ),
        "open_game": "Открыть игру",
        "admin_linked": (
            "Готово. Уведомления о новых обращениях в поддержку будут "
            "приходить в этот чат."
        ),
        "admin_link_invalid": (
            "Ссылка устарела или уже использована.\n"
            "Создайте новую в админке: раздел «Поддержка»."
        ),
        "admin_new_ticket": (
            "Новое обращение в поддержку №{number}\n\n"
            "Игрок: {player}\n"
            "Тема: {category}\n\n"
            "{body}\n\n"
            "Ответить: раздел «Поддержка» в админке."
        ),

        "menu_title": "Что открыть?",
        "menu_game": "🎮 Игра",
        "menu_site": "🌐 Сайт",
        "menu_invite": "👥 Пригласить друга",
        "menu_support": "🆘 Поддержка",
        "menu_language": "🌍 Язык",
        "menu_settings": "🔔 Уведомления",
        "menu_tutorial": "🎬 Обучение",
        "menu_rules": "📜 Правила",
        "notifications_now_on": "Уведомления включены.",
        "notifications_now_off": "Уведомления отключены.",

        "help": (
            "Всё делается кнопками — вводить команды не нужно.\n\n"
            "Внизу чата: 🎮 Игра и ☰ Меню.\n"
            "В меню: игра, сайт, обучение, приглашение друга, поддержка, язык, "
            "уведомления и правила.\n\n"
            "Сайт открывается в браузере — там доска торговли."
        ),
        "settings_on": (
            "Уведомления включены.\n\n"
            "Я сообщу о выплате ROOT и о завершении сделки.\n"
            "Отключить: /stop"
        ),
        "settings_off": (
            "Уведомления отключены.\n\n"
            "Включить: /start или кнопка ниже."
        ),
        "stopped": (
            "Уведомления отключены. Игра по-прежнему доступна по кнопке ниже.\n"
            "Включить обратно: /start"
        ),
        "started_again": "Уведомления снова включены.",
        "unknown_command": (
            "Не знаю такой команды.\n\n"
            "Откройте меню кнопкой ☰ Меню внизу чата или командой /menu."
        ),
        "notification_deposit_credited": (
            "Пополнение зачислено\n\n"
            "+{amount} ROOT\n"
            "Баланс: {balance} ROOT\n\n"
            "Спасибо! ROOT уже в игре."
        ),
        "notification_withdrawal_sent": (
            "Выплата отправлена\n\n"
            "{amount} ROOT\n"
            "Статус: в сети\n\n"
            "Проверить: раздел «Вывод» в игре."
        ),
        "notification_withdrawal_failed": (
            "Выплата не прошла\n\n"
            "{amount} ROOT\n"
            "ROOT возвращены на баланс.\n\n"
            "Подробности: раздел «Вывод» в игре."
        ),
        "notification_trade_completed": (
            "Сделка завершена\n\n"
            "Вы продали {amount} ROOT за {price} TON.\n\n"
            "TON уже на кошельке."
        ),
    },
    "en": {
        "friend": "friend",
        "invite_button": "Invite a friend",
        "rules_button": "Rules",
        "invite_title": (
            "Your invite link:\n\n"
            "<code>{link}</code>\n\n"
            "Send it to a friend. Once they earn {threshold} ROOT, "
            "you get {reward} ROOT."
        ),
        "invite_disabled": (
            "The referral program is currently disabled.\n"
            "Watch for news in the game."
        ),
        "invite_share": "Share",
        "invite_share_text": "Join ROOT Game!",
        "invite_no_player": (
            "Open the game first — your link will appear after that."
        ),
        "support_choose_category": (
            "Choose a topic:\n\n"
            "This helps route your question to the right admin."
        ),
        "support_write_message": (
            "Topic: {category}\n\n"
            "Write your question in one message — I will pass it to support."
        ),
        "support_created": (
            "Request #{number} accepted.\n\n"
            "You will get the answer here in this chat. Usually within 24 hours."
        ),
        "support_continued": (
            "Message added to request #{number}. Wait for the answer here."
        ),
        "support_hint": "To contact support, use /support.",
        "support_error": "Could not send the message: {reason}",
        "support_closed_hint": (
            "The previous request is closed. Start a new one: /support"
        ),
        "support_no_player": "Open the game first — then you can contact support.",
        "support_reply": (
            "Support reply on request #{number}:\n\n{body}"
        ),
        "support_category_payment": "Payment",
        "support_category_withdrawal": "Withdrawal",
        "support_category_mission": "Missions",
        "support_category_trade": "Trade",
        "support_category_other": "Other",
        "language_title": "Choose language / Выберите язык / 选择语言",
        "language_saved": "Language saved.",
        "greeting": (
            "Hi, {name}!\n\n"
            "This is ROOT Game — an augmented reality game where missions "
            "are tied to real places.\n\n"
            "Tap the button below to start."
        ),
        "greeting_referral": (
            "Hi, {name}!\n\n"
            "You were invited by player {referrer}. Open the game with the "
            "button below — the invitation will be applied automatically.\n\n"
            "ROOT is credited once you earn enough ROOT."
        ),
        "greeting_referral_unknown": (
            "Hi, {name}!\n\n"
            "You opened the game via an invitation. Tap the button below to "
            "start — the invitation will be applied automatically."
        ),
        "open_game": "Open game",
        "admin_linked": (
            "Done. Notifications about new support requests will arrive "
            "in this chat."
        ),
        "admin_link_invalid": (
            "This link has expired or was already used.\n"
            "Create a new one in the admin panel: Support section."
        ),
        "admin_new_ticket": (
            "New support request #{number}\n\n"
            "Player: {player}\n"
            "Topic: {category}\n\n"
            "{body}\n\n"
            "Reply: Support section in the admin panel."
        ),

        "menu_title": "What to open?",
        "menu_game": "🎮 Play",
        "menu_site": "🌐 Website",
        "menu_invite": "👥 Invite a friend",
        "menu_support": "🆘 Support",
        "menu_language": "🌍 Language",
        "menu_settings": "🔔 Notifications",
        "menu_tutorial": "🎬 Tutorial",
        "menu_rules": "📜 Rules",
        "notifications_now_on": "Notifications enabled.",
        "notifications_now_off": "Notifications disabled.",

        "help": (
            "Everything is done with buttons — no need to type commands.\n\n"
            "At the bottom of the chat: 🎮 Play and ☰ Menu.\n"
            "In the menu: game, website, tutorial, invite a friend, support, language, "
            "notifications and rules.\n\n"
            "The website opens in a browser — that is where the trade board is."
        ),
        "settings_on": (
            "Notifications are on.\n\n"
            "I will let you know about ROOT payouts and completed trades.\n"
            "Turn off: /stop"
        ),
        "settings_off": (
            "Notifications are off.\n\n"
            "Turn on: /start or the button below."
        ),
        "stopped": (
            "Notifications are off. The game is still available via the "
            "button below.\nTurn back on: /start"
        ),
        "started_again": "Notifications are on again.",
        "unknown_command": (
            "Unknown command.\n\n"
            "Open the menu with the ☰ Menu button below or with /menu."
        ),
        "notification_deposit_credited": (
            "Deposit credited\n\n"
            "+{amount} ROOT\n"
            "Balance: {balance} ROOT\n\n"
            "Thank you! ROOT is now in the game."
        ),
        "notification_withdrawal_sent": (
            "Payout sent\n\n"
            "{amount} ROOT\n"
            "Status: on-chain\n\n"
            "Check: the Withdraw section in the game."
        ),
        "notification_withdrawal_failed": (
            "Payout failed\n\n"
            "{amount} ROOT\n"
            "ROOT returned to your balance.\n\n"
            "Details: the Withdraw section in the game."
        ),
        "notification_trade_completed": (
            "Trade completed\n\n"
            "You sold {amount} ROOT for {price} TON.\n\n"
            "TON is already on your wallet."
        ),
    },
    "zh": {
        "friend": "朋友",
        "invite_button": "邀请朋友",
        "rules_button": "规则",
        "invite_title": (
            "你的邀请链接：\n\n"
            "<code>{link}</code>\n\n"
            "发给朋友。当他赚取 {threshold} ROOT 后，你将获得 {reward} ROOT。"
        ),
        "invite_disabled": (
            "推荐计划目前已关闭。\n"
            "请关注游戏内的消息。"
        ),
        "invite_share": "分享",
        "invite_share_text": "加入 ROOT Game！",
        "invite_no_player": "请先打开游戏，之后会出现你的链接。",
        "support_choose_category": (
            "请选择主题：\n\n"
            "这样问题会交给对应的管理员。"
        ),
        "support_write_message": (
            "主题：{category}\n\n"
            "请用一条消息写下你的问题，我会转给客服。"
        ),
        "support_created": (
            "已受理工单 #{number}。\n\n"
            "回复会发到这个聊天。通常 24 小时内。"
        ),
        "support_continued": (
            "消息已添加到工单 #{number}。请在此等待回复。"
        ),
        "support_hint": "如需联系客服，请使用 /support。",
        "support_error": "消息发送失败：{reason}",
        "support_closed_hint": "上一个工单已关闭。请新建：/support",
        "support_no_player": "请先打开游戏，之后才能联系客服。",
        "support_reply": "工单 #{number} 的客服回复：\n\n{body}",
        "support_category_payment": "支付",
        "support_category_withdrawal": "提现",
        "support_category_mission": "任务",
        "support_category_trade": "交易",
        "support_category_other": "其他",
        "language_title": "选择语言 / Choose language / Выберите язык",
        "language_saved": "语言已保存。",
        "greeting": (
            "你好，{name}！\n\n"
            "这里是 ROOT Game——一款增强现实游戏，任务与真实地点绑定。\n\n"
            "点击下方按钮开始。"
        ),
        "greeting_referral": (
            "你好，{name}！\n\n"
            "玩家 {referrer} 邀请了你。点击下方按钮打开游戏，邀请会自动生效。\n\n"
            "当你赚取足够的 ROOT 后，ROOT 会发放给你。"
        ),
        "greeting_referral_unknown": (
            "你好，{name}！\n\n"
            "你通过邀请打开了游戏。点击下方按钮开始，邀请会自动生效。"
        ),
        "open_game": "打开游戏",
        "admin_linked": "完成。新的客服工单通知将发送到此聊天。",
        "admin_link_invalid": (
            "链接已过期或已使用。\n"
            "请在管理后台的「客服」部分创建新链接。"
        ),
        "admin_new_ticket": (
            "新的客服工单 #{number}\n\n"
            "玩家：{player}\n"
            "主题：{category}\n\n"
            "{body}\n\n"
            "回复：管理后台的「客服」部分。"
        ),

        "menu_title": "要打开什么？",
        "menu_game": "🎮 游戏",
        "menu_site": "🌐 网站",
        "menu_invite": "👥 邀请朋友",
        "menu_support": "🆘 客服",
        "menu_language": "🌍 语言",
        "menu_settings": "🔔 通知",
        "menu_tutorial": "🎬 教程",
        "menu_rules": "📜 规则",
        "notifications_now_on": "通知已开启。",
        "notifications_now_off": "通知已关闭。",

        "help": (
            "一切都用按钮完成，无需输入命令。\n\n"
            "聊天底部：🎮 游戏 和 ☰ 菜单。\n"
            "菜单中：游戏、网站、教程、邀请朋友、客服、语言、通知和规则。\n\n"
            "网站在浏览器中打开——交易板在那里。"
        ),
        "settings_on": (
            "通知已开启。\n\n"
            "我会告知你 ROOT 提现和交易完成的情况。\n"
            "关闭：/stop"
        ),
        "settings_off": (
            "通知已关闭。\n\n"
            "开启：/start 或下方按钮。"
        ),
        "stopped": (
            "通知已关闭。游戏仍可通过下方按钮打开。\n"
            "重新开启：/start"
        ),
        "started_again": "通知已重新开启。",
        "unknown_command": (
            "未知命令。\n\n"
            "请使用聊天底部的 ☰ 菜单 按钮或 /menu 打开菜单。"
        ),
        "notification_deposit_credited": (
            "充值已到账\n\n"
            "+{amount} ROOT\n"
            "余额：{balance} ROOT\n\n"
            "谢谢！ROOT 已进入游戏。"
        ),
        "notification_withdrawal_sent": (
            "提现已发送\n\n"
            "{amount} ROOT\n"
            "状态：已上链\n\n"
            "查看：游戏中的「提现」部分。"
        ),
        "notification_withdrawal_failed": (
            "提现失败\n\n"
            "{amount} ROOT\n"
            "ROOT 已退回余额。\n\n"
            "详情：游戏中的「提现」部分。"
        ),
        "notification_trade_completed": (
            "交易完成\n\n"
            "你卖出了 {amount} ROOT，获得 {price} TON。\n\n"
            "TON 已到你的钱包。"
        ),
    },
}


def normalize_language(value: str | None) -> str:
    """Код языка Telegram -> поддерживаемый. Неизвестный -> en.

    Telegram присылает `language_code` вида "ru", "en-US", "zh-hans".
    Берём часть до дефиса: региональные варианты не различаем.
    """
    if not value:
        return DEFAULT_LANGUAGE
    base = value.strip().lower().split("-")[0]
    return base if base in SUPPORTED_LANGUAGES else DEFAULT_LANGUAGE


def text(language: str | None, key: str, **kwargs: Any) -> str:
    """Строка интерфейса на языке игрока с фолбэком на английский."""
    lang = normalize_language(language)
    template = TEXTS.get(lang, {}).get(key) or TEXTS[DEFAULT_LANGUAGE].get(key, "")
    if not kwargs:
        return template
    # Экранируем подставляемые значения: имена игроков приходят от
    # пользователя, а сообщения отправляются с parse_mode=HTML.
    safe = {name: html.escape(str(value)) for name, value in kwargs.items()}
    return template.format(**safe)


class TelegramBotError(Exception):
    """Ошибка Bot API. Сообщение безопасно для логов (без токена)."""


def _bot_token() -> str:
    return (settings.telegram_bot_token or "").strip()


def bot_is_configured() -> bool:
    """Настроен ли бот: без токена любые вызовы бессмысленны."""
    return bool(_bot_token())


def call_bot_api(
    method: str,
    payload: dict[str, Any] | None = None,
    *,
    timeout: float = 10.0,
) -> Any:
    """Вызов Telegram Bot API. Возвращает `result`.

    Отдельно от `stars_service._bot_api`: тот бросает MissionEngineError и
    рассчитан на HTTP-путь игрока. Здесь ошибки не должны ломать вебхук —
    Telegram ретраит не-2xx бесконечно, поэтому вызывающий код ловит
    TelegramBotError и продолжает.

    Токен не попадает в текст исключения: в сообщении только метод и
    описание ошибки от Telegram.
    """
    token = _bot_token()
    if not token:
        raise TelegramBotError("TELEGRAM_BOT_TOKEN не задан")

    url = f"https://api.telegram.org/bot{token}/{method}"
    try:
        response = httpx.post(url, json=payload or {}, timeout=timeout)
    except httpx.HTTPError as exc:
        # str(exc) для httpx содержит URL с токеном — не пробрасываем.
        raise TelegramBotError(
            f"Bot API недоступен ({method}): {type(exc).__name__}"
        ) from None

    try:
        data = response.json()
    except ValueError:
        raise TelegramBotError(
            f"Bot API вернул не JSON ({method}, HTTP {response.status_code})"
        ) from None

    if not data.get("ok"):
        description = data.get("description", "unknown error")
        error_code = data.get("error_code")
        raise TelegramBotError(
            f"Bot API error ({method}, {error_code}): {description}"
        )
    return data.get("result")


# ---------------------------------------------------------------------------
# Отправка сообщений
# ---------------------------------------------------------------------------


# Подписи постоянной клавиатуры: по ним же распознаём нажатия.
# ReplyKeyboardMarkup возвращает текст кнопки обычным сообщением, поэтому
# сравнение идёт по строке — это особенность Bot API, а не наш выбор.
MENU_BUTTON_GAME = "🎮 Игра"
MENU_BUTTON_MENU = "☰ Меню"


def persistent_keyboard() -> dict[str, Any]:
    """Клавиатура внизу чата: игра и меню.

    is_persistent + resize_keyboard: клавиатура не разворачивается на весь
    экран и остаётся под полем ввода. Игра в один тап, меню — рядом.
    """
    return {
        "keyboard": [
            [{"text": MENU_BUTTON_GAME}, {"text": MENU_BUTTON_MENU}],
        ],
        "resize_keyboard": True,
        "is_persistent": True,
    }


def _main_menu(language: str | None) -> dict[str, Any]:
    """Меню действий кнопками — чтобы не вводить команды вручную.

    Внутри одной клавиатуры лежит всё, что раньше требовало ввода команд:
    игра, сайт для торговли, обучение, приглашение друга, поддержка, язык,
    уведомления и правила.
    """
    rows: list[list[dict[str, Any]]] = [
        [
            {
                "text": text(language, "menu_game"),
                "web_app": {"url": GAME_URL},
            },
            {
                "text": text(language, "menu_site"),
                "url": SITE_URL,
            },
        ],
        [
            {
                "text": text(language, "menu_invite"),
                "callback_data": "invite",
            },
            {
                "text": text(language, "menu_support"),
                "callback_data": "support_menu",
            },
        ],
        [
            {
                "text": text(language, "menu_language"),
                "callback_data": "language_menu",
            },
            {
                "text": text(language, "menu_settings"),
                "callback_data": "settings_toggle",
            },
        ],
        [
            {
                "text": text(language, "menu_rules"),
                "url": RULES_URL,
            },
        ],
    ]
    tutorial_url = tutorial_video_url(language)
    if tutorial_url:
        rows.insert(-1, [
            {
                "text": text(language, "menu_tutorial"),
                "url": tutorial_url,
            },
        ])
    return {"inline_keyboard": rows}


def send_menu(chat_id: int, language: str | None) -> None:
    """Показать главное меню кнопками."""
    payload = {
        "chat_id": chat_id,
        "text": text(language, "menu_title"),
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
        "reply_markup": _main_menu(language),
    }
    try:
        call_bot_api("sendMessage", payload)
    except TelegramBotError as exc:
        logger.info("Меню не отправлено: %s", exc)


def send_message(
    chat_id: int,
    body: str,
    *,
    language: str | None = None,
    with_menu: bool = False,
) -> None:
    """Отправить сообщение. Ошибки не пробрасываются — только лог.

    Уведомления и ответы бота не должны ломать бизнес-операцию: выплата
    считается успешной независимо от того, дошло ли сообщение.
    """
    payload: dict[str, Any] = {
        "chat_id": chat_id,
        "text": body,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    if with_menu:
        payload["reply_markup"] = _main_menu(language)
    else:
        payload["reply_markup"] = persistent_keyboard()

    try:
        call_bot_api("sendMessage", payload)
    except TelegramBotError as exc:
        # 403 — пользователь заблокировал бота; это не ошибка приложения.
        logger.info("Telegram sendMessage не доставлен: %s", exc)
        # Клавиатура могла не понравиться клиенту (старая версия Telegram не
        # знает is_persistent). Повторяем без разметки: текст важнее кнопок.
        if "reply_markup" in payload:
            retry = dict(payload)
            retry.pop("reply_markup")
            try:
                call_bot_api("sendMessage", retry)
            except TelegramBotError as retry_exc:
                logger.info(
                    "Telegram sendMessage не доставлен и без клавиатуры: %s",
                    retry_exc,
                )


# ---------------------------------------------------------------------------
# Работа с чатом
# ---------------------------------------------------------------------------


def remember_chat(
    session: Session,
    *,
    chat_id: int,
    player_id: str | None,
    language: str | None,
    enable_notifications: bool | None = None,
) -> TelegramBotChat:
    """Создать или обновить запись чата.

    player_id=None означает «чат известен, но игрок ещё не входил в игру»:
    привязка появится при следующем /start, когда игрок уже существует.
    """
    from app.mission_engine import _utcnow  # локально: избегаем цикла импортов

    row = session.get(TelegramBotChat, chat_id)
    if row is None:
        row = TelegramBotChat(
            chat_id=chat_id,
            player_id=player_id,
            language=normalize_language(language),
            notifications_enabled=(
                True if enable_notifications is None else enable_notifications
            ),
            last_seen_at=_utcnow(),
        )
        session.add(row)
        # flush обязателен: при autoflush=False следующий session.get в этой
        # же транзакции не увидит добавленную строку и попытается вставить
        # дубль по primary key. Обработчики меню вызывают remember_chat
        # дважды (свой код + вложенный), поэтому без flush был IntegrityError.
        session.flush()
        return row

    if player_id is not None:
        row.player_id = player_id
    if language:
        row.language = normalize_language(language)
    if enable_notifications is not None:
        row.notifications_enabled = enable_notifications
    row.last_seen_at = _utcnow()
    return row


def _prefer_saved_chat_language(
    session: Session, chat_id: int, sender: dict[str, Any]
) -> None:
    """Сохранённый в боте язык важнее language_code из Telegram.

    remember_chat() пишет выбранный кнопкой язык в telegram_bot_chats.language.
    Однако обработчики команд и callback'ов исторически читали только
    sender.language_code, из-за чего ручной выбор терялся на следующем шаге.
    Меняем словарь update до чтения языка — все существующие ветки получают
    одно и то же сохранённое значение.
    """
    row = session.get(TelegramBotChat, chat_id)
    if row is not None and row.language:
        sender["language_code"] = normalize_language(row.language)


def _read_setting_value(session: Session, key: str, fallback: Any) -> Any:
    """Активное значение настройки либо fallback.

    Читаем сами, а не через helpers других сервисов: те возвращают
    значения в своих единицах и тянут лишние импорты. Здесь нужны два
    ключа рефералки, и этого достаточно.
    """
    row = session.get(SystemSetting, key)
    if row is not None and row.status == "active":
        return row.value_json
    return fallback


def _bot_username(session: Session) -> str:
    """Username бота без @: CMS перекрывает env (CMS-first)."""
    from app.referral_service import TELEGRAM_BOT_USERNAME_KEY

    cms_value = _read_setting_value(session, TELEGRAM_BOT_USERNAME_KEY, "")
    username = (
        cms_value if isinstance(cms_value, str) and cms_value.strip() else ""
    ) or (settings.telegram_bot_username or "")
    username = username.strip()
    if username.startswith("@"):
        username = username[1:].strip()
    return username


def _referral_link(session: Session, player_id: str) -> str | None:
    """Персональная ссылка приглашения: t.me/<bot>?start=ref_<id>."""
    username = _bot_username(session)
    if not username:
        return None
    return f"https://t.me/{username}?start=ref_{player_id}"


def _find_player_by_telegram_id(
    session: Session, telegram_user_id: str
) -> GamePlayer | None:
    """Игрок по Telegram user.id (хранится в external_id)."""
    return session.scalar(
        select(GamePlayer).where(
            GamePlayer.auth_provider == "telegram",
            GamePlayer.external_id == str(telegram_user_id),
        )
    )


# ---------------------------------------------------------------------------
# Обработчики команд
# ---------------------------------------------------------------------------


def _split_command(raw_text: str) -> tuple[str, str]:
    """'/start ref_123' -> ('/start', 'ref_123').

    Telegram присылает команду вместе с аргументами. Команда может содержать
    суффикс бота: '/start@HimeraProtocolBot'.
    """
    parts = (raw_text or "").strip().split(maxsplit=1)
    if not parts:
        return "", ""
    command = parts[0].split("@", 1)[0].lower()
    argument = parts[1].strip() if len(parts) > 1 else ""
    return command, argument


def _display_name(message: dict[str, Any], language: str | None) -> str:
    """Имя для приветствия: имя из Telegram либо нейтральное обращение.

    Пустое имя не должно давать «Привет, !» — поэтому есть запасное
    обращение на каждом языке.
    """
    sender = message.get("from") or {}
    for field in ("first_name", "username"):
        value = sender.get(field)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return text(language, "friend")


def handle_start(
    session: Session,
    message: dict[str, Any],
    argument: str,
) -> None:
    """Обработка /start, в том числе реферального /start ref_<id>."""
    chat = message.get("chat") or {}
    chat_id = chat.get("id")
    if not isinstance(chat_id, int):
        return

    sender = message.get("from") or {}
    sender_id = sender.get("id")
    language = sender.get("language_code")

    if argument.startswith('adreport_'):
        # A report invitation only grants access in the recipient's private chat.
        if chat.get('type') != 'private' or sender_id != chat_id:
            return
        from app.ad_report_delivery import INVITE_PREFIX, confirm_recipient

        try:
            with session.begin_nested():
                confirmed = confirm_recipient(session, argument[len(INVITE_PREFIX):], chat_id)
                if confirmed:
                    remember_chat(session, chat_id=chat_id, player_id=None,
                                  language=language, enable_notifications=True)
        except Exception:
            # Do not let DB exceptions expose invitation or recipient details
            # in broad webhook logs; leave the invitation retryable.
            confirmed = False
        messages = {
            'ru': ('Отчёты рекламодателя подключены.', 'Ссылка недействительна или истекла.'),
            'en': ('Advertiser reports are enabled.', 'This invitation is invalid or expired.'),
            'zh': ('广告报告已启用。', '邀请无效或已过期。'),
        }
        send_message(chat_id, messages[normalize_language(language)][0 if confirmed else 1], language=language)
        return

    player = (
        _find_player_by_telegram_id(session, str(sender_id))
        if sender_id is not None
        else None
    )

    # /start без параметра включает уведомления обратно (после /stop).
    remember_chat(
        session,
        chat_id=chat_id,
        player_id=player.id if player is not None else None,
        language=language,
        enable_notifications=True,
    )

    name = _display_name(message, language)

    if argument.startswith("admin_"):
        # Привязка чата админа для уведомлений о новых обращениях.
        # Пришли по deep-link из панели: ничего вводить не нужно.
        from app.support_service import link_admin_chat

        code = argument[len("admin_"):]
        admin = link_admin_chat(session, code=code, chat_id=chat_id)
        key = "admin_linked" if admin is not None else "admin_link_invalid"
        send_message(chat_id, text(language, key), language=language)
        return

    if argument.startswith("ref_"):
        # Реферальный код. Привязку делает assign_referrer при входе в игру:
        # сюда приходит только команда, а подписанный start_param передаст
        # Telegram при открытии Mini App. Здесь — человеческое объяснение.
        referrer_name = _referrer_display_name(
            session, argument[len("ref_"):]
        )
        if referrer_name:
            body = text(
                language, "greeting_referral", name=name, referrer=referrer_name
            )
        else:
            body = text(language, "greeting_referral_unknown", name=name)
    else:
        body = text(language, "greeting", name=name)

    send_message(chat_id, body, language=language)
    # Меню отдельным сообщением: в одном сообщении Telegram разрешает либо
    # клавиатуру внизу чата, либо кнопки под сообщением, но не обе сразу.
    send_menu(chat_id, language)


def _referrer_display_name(session: Session, referrer_id: str) -> str | None:
    """Имя пригласившего для приветствия. None — если его нет.

    Не раскрываем лишнего: только display_name, который игрок и так видит
    в игре. Полный id в сообщение не попадает.
    """
    if not referrer_id:
        return None
    referrer = session.get(GamePlayer, referrer_id)
    if referrer is None:
        return None
    name = (referrer.display_name or "").strip()
    return name or None


def handle_help(session: Session, message: dict[str, Any]) -> None:
    chat_id = (message.get("chat") or {}).get("id")
    if not isinstance(chat_id, int):
        return
    language = (message.get("from") or {}).get("language_code")
    send_message(
        chat_id, text(language, "help"), language=language, with_menu=True
    )


def handle_settings(session: Session, message: dict[str, Any]) -> None:
    """Показать состояние уведомлений."""
    chat = message.get("chat") or {}
    chat_id = chat.get("id")
    if not isinstance(chat_id, int):
        return
    language = (message.get("from") or {}).get("language_code")

    row = session.get(TelegramBotChat, chat_id)
    enabled = True if row is None else row.notifications_enabled
    key = "settings_on" if enabled else "settings_off"
    send_message(chat_id, text(language, key), language=language)


def handle_stop(session: Session, message: dict[str, Any]) -> None:
    """Отключить уведомления. Игра остаётся доступной."""
    chat = message.get("chat") or {}
    chat_id = chat.get("id")
    if not isinstance(chat_id, int):
        return
    sender = message.get("from") or {}
    language = sender.get("language_code")
    sender_id = sender.get("id")

    player = (
        _find_player_by_telegram_id(session, str(sender_id))
        if sender_id is not None
        else None
    )
    remember_chat(
        session,
        chat_id=chat_id,
        player_id=player.id if player is not None else None,
        language=language,
        enable_notifications=False,
    )
    send_message(chat_id, text(language, "stopped"), language=language)


def handle_invite(session: Session, chat_id: int, language: str | None) -> None:
    """Показать персональную реферальную ссылку.

    Ссылку собираем из CMS-настройки telegram.bot_username с фолбэком на
    env: фронт имя бота не хардкодит, и бот тоже не должен.
    """
    from app.referral_service import (
        DEFAULT_EARNED_THRESHOLD,
        DEFAULT_REFERRAL_REWARD_ROOT,
        EARNED_THRESHOLD_KEY,
        REFERRAL_ENABLED_KEY,
        REFERRAL_REWARD_ROOT_KEY,
    )

    enabled = _read_setting_value(session, REFERRAL_ENABLED_KEY, False)
    if not enabled:
        send_message(chat_id, text(language, "invite_disabled"), language=language)
        return

    chat = session.get(TelegramBotChat, chat_id)
    player_id = chat.player_id if chat is not None else None
    if not player_id:
        send_message(
            chat_id,
            text(language, "invite_no_player"),
            language=language,
            with_menu=True,
        )
        return

    link = _referral_link(session, player_id)
    if link is None:
        # Бот не знает своего username (не задан ни в CMS, ни в env).
        logger.warning("Приглашение: telegram.bot_username не задан")
        send_message(
            chat_id,
            text(language, "invite_no_player"),
            language=language,
            with_menu=True,
        )
        return

    reward = _read_setting_value(
        session, REFERRAL_REWARD_ROOT_KEY, DEFAULT_REFERRAL_REWARD_ROOT
    )
    threshold = _read_setting_value(
        session, EARNED_THRESHOLD_KEY, DEFAULT_EARNED_THRESHOLD
    )

    body = text(
        language,
        "invite_title",
        link=link,
        reward=reward,
        threshold=threshold,
    )
    # Кнопка «Поделиться» открывает системный диалог пересылки Telegram.
    share_url = (
        "https://t.me/share/url?url="
        f"{link}&text={text(language, 'invite_share_text')}"
    )
    payload = {
        "chat_id": chat_id,
        "text": body,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
        "reply_markup": {
            "inline_keyboard": [
                [{"text": text(language, "invite_share"), "url": share_url}],
                [
                    {
                        "text": text(language, "open_game"),
                        "web_app": {"url": GAME_URL},
                    }
                ],
            ]
        },
    }
    try:
        call_bot_api("sendMessage", payload)
    except TelegramBotError as exc:
        logger.info("Приглашение не отправлено: %s", exc)


def toggle_notifications(
    session: Session,
    *,
    chat_id: int,
    language: str | None,
    player_id: str | None,
) -> bool:
    """Переключить уведомления кнопкой. Возвращает новое состояние."""
    chat = remember_chat(
        session,
        chat_id=chat_id,
        player_id=player_id,
        language=language,
    )
    chat.notifications_enabled = not chat.notifications_enabled
    enabled = chat.notifications_enabled
    key = "notifications_now_on" if enabled else "notifications_now_off"
    send_message(chat_id, text(language, key), language=language)
    return enabled


def handle_language_menu(chat_id: int, language: str | None) -> None:
    """Показать выбор языка кнопками."""
    payload = {
        "chat_id": chat_id,
        "text": text(language, "language_title"),
        "reply_markup": {
            "inline_keyboard": [
                [
                    {"text": "Русский", "callback_data": "lang:ru"},
                    {"text": "English", "callback_data": "lang:en"},
                    {"text": "中文", "callback_data": "lang:zh"},
                ]
            ]
        },
    }
    try:
        call_bot_api("sendMessage", payload)
    except TelegramBotError as exc:
        logger.info("Выбор языка не отправлен: %s", exc)


# ---------------------------------------------------------------------------
# Поддержка
# ---------------------------------------------------------------------------

SUPPORT_STATE_CATEGORY = "awaiting_category"
SUPPORT_STATE_MESSAGE_PREFIX = "awaiting_message:"

SUPPORT_CATEGORY_LABEL_KEYS = {
    "payment": "support_category_payment",
    "withdrawal": "support_category_withdrawal",
    "mission": "support_category_mission",
    "trade": "support_category_trade",
    "other": "support_category_other",
}


def _ticket_number(ticket_id: str) -> str:
    """Короткий номер обращения для сообщений.

    Полный id — служебная строка, игроку она ничего не говорит. Берём
    последние 6 символов хеша: коротко и не путается между обращениями.
    """
    return ticket_id.rsplit("-", 1)[-1][-6:].upper()


def handle_support_menu(
    session: Session, chat_id: int, language: str | None, player_id: str | None
) -> None:
    """Показать кнопки категорий обращения."""
    if not player_id:
        send_message(
            chat_id,
            text(language, "support_no_player"),
            language=language,
            with_menu=True,
        )
        return

    rows = []
    keys = list(SUPPORT_CATEGORY_LABEL_KEYS.items())
    # По две кнопки в ряд: читается лучше, чем одна колонка из пяти.
    for index in range(0, len(keys), 2):
        row = [
            {
                "text": text(language, label_key),
                "callback_data": f"support:{code}",
            }
            for code, label_key in keys[index:index + 2]
        ]
        rows.append(row)

    payload = {
        "chat_id": chat_id,
        "text": text(language, "support_choose_category"),
        "reply_markup": {"inline_keyboard": rows},
    }
    remember_chat(
        session,
        chat_id=chat_id,
        player_id=player_id,
        language=language,
    ).support_state = SUPPORT_STATE_CATEGORY
    try:
        call_bot_api("sendMessage", payload)
    except TelegramBotError as exc:
        logger.info("Меню поддержки не отправлено: %s", exc)


def handle_support_category(
    session: Session,
    *,
    chat_id: int,
    category: str,
    language: str | None,
) -> None:
    """Игрок выбрал категорию: ждём текст обращения."""
    remember_chat(
        session,
        chat_id=chat_id,
        player_id=None,
        language=language,
    ).support_state = f"{SUPPORT_STATE_MESSAGE_PREFIX}{category}"

    label_key = SUPPORT_CATEGORY_LABEL_KEYS.get(category, "support_category_other")
    send_message(
        chat_id,
        text(
            language,
            "support_write_message",
            category=text(language, label_key),
        ),
        language=language,
    )


def handle_support_message(
    session: Session,
    message: dict[str, Any],
    *,
    category: str,
) -> None:
    """Сохранить обращение игрока и подтвердить."""
    from app.support_service import SupportError, open_ticket

    chat = message.get("chat") or {}
    chat_id = chat.get("id")
    if not isinstance(chat_id, int):
        return
    sender = message.get("from") or {}
    language = sender.get("language_code")
    sender_id = sender.get("id")

    player = (
        _find_player_by_telegram_id(session, str(sender_id))
        if sender_id is not None
        else None
    )
    if player is None:
        send_message(
            chat_id,
            text(language, "support_no_player"),
            language=language,
            with_menu=True,
        )
        return

    try:
        ticket = open_ticket(
            session,
            player_id=player.id,
            category=category,
            body=message.get("text") or "",
        )
    except SupportError as error:
        send_message(
            chat_id,
            text(language, "support_error", reason=error.message),
            language=language,
        )
        return

    row = session.get(TelegramBotChat, chat_id)
    if row is not None:
        row.support_state = None
        row.support_ticket_id = ticket.id

    number = _ticket_number(ticket.id)
    # Одно сообщение игрока = одно сообщение в тикете. Если тикет создан
    # сейчас, это первое сообщение; если дописано в открытое — continued.
    created = ticket.unread_for_admin == 1
    key = "support_created" if created else "support_continued"
    send_message(
        chat_id, text(language, key, number=number), language=language
    )

    if created:
        # Уведомление админам отправляет вызывающий код ПОСЛЕ коммита:
        # сетевой вызов не должен держать транзакцию открытой.
        from app.support_service import SUPPORT_CATEGORIES

        session.info.setdefault("support_notifications", []).append(
            {
                "number": number,
                "category_title": SUPPORT_CATEGORIES.get(
                    ticket.category, "Другое"
                ),
                "player_name": (player.display_name or "").strip()
                or player.id,
                "body": (message.get("text") or "").strip()[:300],
            }
        )


def handle_unknown(session: Session, message: dict[str, Any]) -> None:
    chat_id = (message.get("chat") or {}).get("id")
    if not isinstance(chat_id, int):
        return
    language = (message.get("from") or {}).get("language_code")
    send_message(chat_id, text(language, "unknown_command"), language=language)


# ---------------------------------------------------------------------------
# Нажатия на кнопки (callback_query)
# ---------------------------------------------------------------------------


def answer_callback_query(callback_id: str, body: str = "") -> None:
    """Обязательный ответ на нажатие кнопки.

    Если не ответить, у пользователя кнопка «крутится» и Telegram считает
    нажатие недоставленным.
    """
    payload: dict[str, Any] = {"callback_query_id": callback_id}
    if body:
        payload["text"] = body
    try:
        call_bot_api("answerCallbackQuery", payload)
    except TelegramBotError as exc:
        logger.info("answerCallbackQuery не доставлен: %s", exc)


def handle_callback_query(session: Session, callback_query: dict[str, Any]) -> bool:
    """Разобрать нажатие кнопки. True — обработано.

    Поддерживаемые кнопки:

      * ``invite`` — показать персональную реферальную ссылку;
      * ``lang:<код>`` — сменить язык интерфейса бота.
    """
    callback_id = callback_query.get("id")
    data = callback_query.get("data")
    message = callback_query.get("message") or {}
    chat_id = (message.get("chat") or {}).get("id")

    if not isinstance(callback_id, str):
        return False
    if not isinstance(data, str):
        # Кнопки без data (например, ссылки) не приходят в callback_query.
        return False

    sender = callback_query.get("from") or {}
    if isinstance(chat_id, int) and isinstance(sender, dict):
        _prefer_saved_chat_language(session, chat_id, sender)
    language = sender.get("language_code")
    sender_id = sender.get("id")

    player = (
        _find_player_by_telegram_id(session, str(sender_id))
        if sender_id is not None
        else None
    )

    if data == "invite":
        answer_callback_query(callback_id)
        if isinstance(chat_id, int):
            # Привязываем чат к игроку на случай, если /start не сработал
            # (например, чат открыт по кнопке меню).
            remember_chat(
                session,
                chat_id=chat_id,
                player_id=player.id if player is not None else None,
                language=language,
            )
            handle_invite(session, chat_id, language)
        return True

    if data == "menu":
        answer_callback_query(callback_id)
        if isinstance(chat_id, int):
            remember_chat(
                session,
                chat_id=chat_id,
                player_id=player.id if player is not None else None,
                language=language,
            )
            send_menu(chat_id, language)
        return True

    if data == "support_menu":
        answer_callback_query(callback_id)
        if isinstance(chat_id, int):
            # remember_chat делает сам handle_support_menu — второй вызов
            # здесь был бы лишним (и до flush давал дубль по primary key).
            handle_support_menu(
                session, chat_id, language, player.id if player else None
            )
        return True

    if data == "language_menu":
        answer_callback_query(callback_id)
        if isinstance(chat_id, int):
            handle_language_menu(chat_id, language)
        return True

    if data == "settings_toggle":
        if isinstance(chat_id, int):
            enabled = toggle_notifications(
                session,
                chat_id=chat_id,
                language=language,
                player_id=player.id if player is not None else None,
            )
            answer_callback_query(
                callback_id,
                text(
                    language,
                    "notifications_now_on"
                    if enabled
                    else "notifications_now_off",
                ),
            )
        else:
            answer_callback_query(callback_id)
        return True

    if data.startswith("support:"):
        category = data[len("support:"):]
        answer_callback_query(callback_id)
        if isinstance(chat_id, int):
            remember_chat(
                session,
                chat_id=chat_id,
                player_id=player.id if player is not None else None,
                language=language,
            )
            handle_support_category(
                session,
                chat_id=chat_id,
                category=category,
                language=language,
            )
        return True

    if data.startswith("lang:"):
        code = data[len("lang:"):]
        normalized = normalize_language(code)
        answer_callback_query(callback_id, text(normalized, "language_saved"))
        if isinstance(chat_id, int):
            remember_chat(
                session,
                chat_id=chat_id,
                player_id=player.id if player is not None else None,
                language=normalized,
            )
            # Язык берём из сохранённого значения, а не из Telegram:
            # иначе ответ снова окажется на автоматически определённом языке.
            send_message(
                chat_id,
                text(normalized, "language_saved"),
                language=normalized,
                with_menu=True,
            )
        return True

    answer_callback_query(callback_id)
    return False


def handle_text_message(session: Session, message: dict[str, Any]) -> bool:
    """Разобрать текстовое сообщение. True — обработано как команда.

    Возвращает False, если сообщение не команда и не требует ответа:
    вызывающий код (вебхук) не должен считать это ошибкой.
    """
    chat_id = (message.get("chat") or {}).get("id")
    sender = message.get("from")
    if isinstance(chat_id, int) and isinstance(sender, dict):
        _prefer_saved_chat_language(session, chat_id, sender)
    raw_text = message.get("text")
    if not isinstance(raw_text, str) or not raw_text.startswith("/"):
        # Кнопки постоянной клавиатуры приходят текстом — обрабатываем до
        # всего остального, иначе «☰ Меню» улетело бы в поддержку.
        if isinstance(raw_text, str) and raw_text in (
            MENU_BUTTON_GAME,
            MENU_BUTTON_MENU,
        ):
            chat_id = (message.get("chat") or {}).get("id")
            if not isinstance(chat_id, int):
                return True
            sender = message.get("from") or {}
            language = sender.get("language_code")
            sender_id = sender.get("id")
            player = (
                _find_player_by_telegram_id(session, str(sender_id))
                if sender_id is not None
                else None
            )
            remember_chat(
                session,
                chat_id=chat_id,
                player_id=player.id if player is not None else None,
                language=language,
            )
            if raw_text == MENU_BUTTON_MENU:
                send_menu(chat_id, language)
            else:
                # «Игра»: кнопка с web_app, постоянную клавиатуру оставляем.
                send_message(
                    chat_id,
                    text(language, "menu_title"),
                    language=language,
                    with_menu=True,
                )
            return True

        # Текст без команды: если игрок в режиме обращения — это его вопрос.
        chat_id = (message.get("chat") or {}).get("id")
        if isinstance(chat_id, int) and raw_text:
            chat = session.get(TelegramBotChat, chat_id)
            state = chat.support_state if chat is not None else None
            if state and state.startswith(SUPPORT_STATE_MESSAGE_PREFIX):
                category = state[len(SUPPORT_STATE_MESSAGE_PREFIX):]
                handle_support_message(
                    session, message, category=category or "other"
                )
                return True
        return False

    command, argument = _split_command(raw_text)
    if command == "/start":
        handle_start(session, message, argument)
        return True
    if command == "/menu":
        chat_id = (message.get("chat") or {}).get("id")
        if isinstance(chat_id, int):
            language = (message.get("from") or {}).get("language_code")
            send_menu(chat_id, language)
        return True
    if command == "/help":
        handle_help(session, message)
        return True
    if command == "/settings":
        handle_settings(session, message)
        return True
    if command == "/stop":
        handle_stop(session, message)
        return True
    if command == "/invite":
        chat_id = (message.get("chat") or {}).get("id")
        if isinstance(chat_id, int):
            language = (message.get("from") or {}).get("language_code")
            handle_invite(session, chat_id, language)
        return True
    if command == "/support":
        chat_id = (message.get("chat") or {}).get("id")
        if isinstance(chat_id, int):
            sender = message.get("from") or {}
            language = sender.get("language_code")
            sender_id = sender.get("id")
            player = (
                _find_player_by_telegram_id(session, str(sender_id))
                if sender_id is not None
                else None
            )
            handle_support_menu(
                session, chat_id, language, player.id if player else None
            )
        return True
    if command == "/language":
        chat_id = (message.get("chat") or {}).get("id")
        if isinstance(chat_id, int):
            language = (message.get("from") or {}).get("language_code")
            handle_language_menu(chat_id, language)
        return True

    handle_unknown(session, message)
    return True


# ---------------------------------------------------------------------------
# Регистрация бота (команды, меню, вебхук)
# ---------------------------------------------------------------------------

# Команды в меню Telegram. Описание — по языкам через локаль бота: Telegram
# хранит один набор на бота, поэтому берём русский как основной.
BOT_COMMANDS: list[dict[str, str]] = [
    {"command": "start", "description": "Открыть игру / Open game"},
    {"command": "menu", "description": "Меню / Menu"},
    {"command": "invite", "description": "Пригласить друга / Invite"},
    {"command": "help", "description": "Справка / Help"},
    {"command": "settings", "description": "Уведомления / Notifications"},
    {"command": "language", "description": "Язык / Language"},
    {"command": "support", "description": "Поддержка / Support"},
    {"command": "stop", "description": "Отключить уведомления / Stop"},
]


def register_commands() -> None:
    """Установить список команд в меню бота."""
    call_bot_api("setMyCommands", {"commands": BOT_COMMANDS})


def register_menu_button() -> None:
    """Кнопка меню слева от поля ввода открывает игру."""
    call_bot_api(
        "setChatMenuButton",
        {
            "menu_button": {
                "type": "web_app",
                "text": "Играть",
                "web_app": {"url": GAME_URL},
            }
        },
    )


def register_webhook(public_base_url: str, secret_token: str) -> None:
    """Указать Telegram адрес вебхука.

    secret_token Telegram будет присылать в заголовке
    X-Telegram-Bot-Api-Secret-Token — его проверяет /webhook/telegram.
    """
    payload: dict[str, Any] = {
        "url": f"{public_base_url.rstrip('/')}/webhook/telegram",
        "allowed_updates": ["message", "callback_query", "pre_checkout_query"],
        # Не сбрасывать очередь при повторной установке: сообщения,
        # пришедшие между вызовами, не должны потеряться.
        "drop_pending_updates": False,
    }
    if secret_token:
        payload["secret_token"] = secret_token
    call_bot_api("setWebhook", payload)
