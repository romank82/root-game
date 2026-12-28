"""Тесты Telegram-бота: команды, локализация, уведомления.

Проверяем без сети: Bot API подменяется заглушкой, поэтому тесты не зависят
от токена и не ходят в Telegram.

Что покрыто:

  * нормализация языка (Telegram присылает en-US, zh-hans и т.п.);
    неподдерживаемый язык устройства даёт английский;
  * полнота локалей — во всех трёх языках есть все ключи;
  * /start без параметра, с реферальным параметром и с несуществующим
    рефералом;
  * /help, /settings, /stop, неизвестная команда;
  * /stop отключает уведомления, /start включает обратно;
  * форматирование сумм ROOT из nano (без потери точности);
  * уведомления не отправляются, если чат не привязан или отключён.
"""

from __future__ import annotations

import os
import unittest
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app import telegram_bot
from app.db import Base
from app.models import (
    AdminUser,
    GamePlayer,
    SupportMessage,
    SupportTicket,
    SystemSetting,
    TelegramBotChat,
)
from app.telegram_bot import (
    SUPPORTED_LANGUAGES,
    TEXTS,
    normalize_language,
    text,
)
from app.telegram_notifications import (
    NANO_PER_ROOT,
    format_root,
    notify_trade_completed,
    notify_withdrawal_sent,
)

CHAT_ID = 555000111
TELEGRAM_USER_ID = 777000222


def _message(
    *,
    text_value: str,
    language_code: str = "ru",
    chat_id: int = CHAT_ID,
    user_id: int = TELEGRAM_USER_ID,
    first_name: str = "Тестер",
) -> dict:
    return {
        "message_id": 1,
        "chat": {"id": chat_id, "type": "private"},
        "from": {
            "id": user_id,
            "is_bot": False,
            "first_name": first_name,
            "language_code": language_code,
        },
        "text": text_value,
    }


class LanguageTests(unittest.TestCase):
    def test_normalize_language(self) -> None:
        self.assertEqual(normalize_language("ru"), "ru")
        self.assertEqual(normalize_language("en-US"), "en")
        self.assertEqual(normalize_language("zh-hans"), "zh")
        self.assertEqual(normalize_language("EN"), "en")
        # Неизвестный и пустой -> английский по умолчанию.
        self.assertEqual(normalize_language("de"), "en")
        self.assertEqual(normalize_language(None), "en")
        self.assertEqual(normalize_language(""), "en")

    def test_all_languages_have_all_keys(self) -> None:
        """Каждая локаль содержит тот же набор ключей, что русская.

        Пропущенный ключ дал бы пустое сообщение вместо текста.
        """
        reference = set(TEXTS["ru"])
        for language in SUPPORTED_LANGUAGES:
            with self.subTest(language=language):
                self.assertEqual(set(TEXTS[language]), reference)

    def test_text_falls_back_to_english(self) -> None:
        # Неизвестный язык -> английский текст, не пустая строка.
        self.assertEqual(
            text("de", "open_game"), TEXTS["en"]["open_game"]
        )

    def test_text_escapes_user_values(self) -> None:
        """Имена приходят от пользователя и уходят в HTML-сообщение."""
        body = text("ru", "greeting", name="<script>x</script>")
        self.assertNotIn("<script>", body)
        self.assertIn("&lt;script&gt;", body)


class FormatRootTests(unittest.TestCase):
    def test_whole_amounts(self) -> None:
        self.assertEqual(format_root(100 * NANO_PER_ROOT), "100")
        self.assertEqual(format_root(0), "0")

    def test_fractional_amounts(self) -> None:
        self.assertEqual(format_root(15 * 10_000_000), "1.5")
        self.assertEqual(format_root(1), "0.00000001")
        self.assertEqual(format_root(123_456_789), "1.23456789")

    def test_fallback_to_legacy_field(self) -> None:
        """Исторические записи без nano: берём целое поле."""
        self.assertEqual(format_root(None, 42), "42")
        self.assertEqual(format_root(None, None), "0")


class BotCommandTests(unittest.TestCase):
    """Обработчики команд: что именно уходит в Bot API."""

    def setUp(self) -> None:
        self.engine = create_engine("sqlite://")
        Base.metadata.create_all(self.engine)
        self.Session = sessionmaker(
            bind=self.engine, autoflush=False, expire_on_commit=False
        )
        # Подменяем Bot API: тесты не должны ходить в сеть.
        self.sent: list[dict] = []
        self._send_patch = patch.object(
            telegram_bot, "call_bot_api", self._fake_api
        )
        self._send_patch.start()

    def tearDown(self) -> None:
        self._send_patch.stop()
        self.engine.dispose()

    def _fake_api(self, method: str, payload: dict | None = None, **_kwargs):
        self.sent.append({"method": method, "payload": payload or {}})
        return {"message_id": len(self.sent)}

    def _player(self, player_id: str = "player-bot-1") -> str:
        with self.Session.begin() as session:
            session.add(
                GamePlayer(
                    id=player_id,
                    display_name="Пригласивший",
                    auth_provider="telegram",
                    external_id=str(TELEGRAM_USER_ID),
                    status="active",
                )
            )
        return player_id

    def _last_text(self) -> str:
        for item in reversed(self.sent):
            if item["method"] == "sendMessage":
                return item["payload"]["text"]
        return ""

    def _all_texts(self) -> list[str]:
        """Все тексты sendMessage по порядку.

        /start отправляет два сообщения: приветствие (с клавиатурой внизу)
        и меню (с кнопками под сообщением). Telegram не позволяет совместить
        клавиатуру и inline-кнопки в одном сообщении, поэтому их два.
        """
        return [
            item["payload"]["text"]
            for item in self.sent
            if item["method"] == "sendMessage"
        ]

    def _menu_payload(self) -> dict:
        """Клавиатура меню — сообщение с inline-кнопками."""
        for item in self.sent:
            if item["method"] != "sendMessage":
                continue
            markup = item["payload"].get("reply_markup") or {}
            if "inline_keyboard" in markup:
                return item["payload"]
        raise AssertionError("сообщение с меню не найдено")

    # ------------------------------------------------------------------
    # /start
    # ------------------------------------------------------------------
    def test_start_sends_greeting_and_menu(self) -> None:
        with self.Session.begin() as session:
            handled = telegram_bot.handle_text_message(
                session, _message(text_value="/start")
            )

        self.assertTrue(handled)
        # Два сообщения: приветствие и меню.
        self.assertEqual(len(self.sent), 2)
        greeting = self.sent[0]["payload"]
        self.assertEqual(greeting["chat_id"], CHAT_ID)
        self.assertIn("ROOT Game", greeting["text"])
        # В приветствии — постоянная клавиатура внизу чата.
        self.assertIn("keyboard", greeting["reply_markup"])

    def test_menu_has_game_and_site_buttons(self) -> None:
        """В меню игра открывается Mini App, сайт — в браузере."""
        with self.Session.begin() as session:
            telegram_bot.handle_text_message(
                session, _message(text_value="/start")
            )

        rows = self._menu_payload()["reply_markup"]["inline_keyboard"]
        first_row = rows[0]

        # Игра: web_app, а не url. С url Telegram открывает страницу в
        # обычном веб-вьюере, игра грузится без initData и не работает.
        game = first_row[0]
        self.assertEqual(game["web_app"]["url"], telegram_bot.GAME_URL)
        self.assertNotIn("url", game)

        # Сайт: обычный url — торговля живёт на сайте и открывается
        # браузером, а не как Mini App.
        site = first_row[1]
        self.assertEqual(site["url"], telegram_bot.SITE_URL)
        self.assertNotIn("web_app", site)

    def test_persistent_keyboard_has_game_and_menu(self) -> None:
        """Внизу чата: «Игра» и «Меню» — чтобы не вводить команды."""
        with self.Session.begin() as session:
            telegram_bot.handle_text_message(
                session, _message(text_value="/start")
            )

        markup = self.sent[0]["payload"]["reply_markup"]
        self.assertTrue(markup.get("is_persistent"))
        self.assertTrue(markup.get("resize_keyboard"))
        labels = [button["text"] for row in markup["keyboard"] for button in row]
        self.assertEqual(
            labels,
            [telegram_bot.MENU_BUTTON_GAME, telegram_bot.MENU_BUTTON_MENU],
        )

    def test_keyboard_has_invite_and_rules(self) -> None:
        """В меню — приглашение друга и правила."""
        with self.Session.begin() as session:
            telegram_bot.handle_text_message(
                session, _message(text_value="/start")
            )

        rows = self._menu_payload()["reply_markup"]["inline_keyboard"]
        callbacks = [
            button.get("callback_data")
            for row in rows
            for button in row
            if button.get("callback_data")
        ]
        self.assertIn("invite", callbacks)
        urls = [
            button.get("url")
            for row in rows
            for button in row
            if button.get("url")
        ]
        self.assertIn(telegram_bot.RULES_URL, urls)

    def test_start_remembers_chat_with_language(self) -> None:
        with self.Session.begin() as session:
            telegram_bot.handle_text_message(
                session, _message(text_value="/start", language_code="en-US")
            )

        with self.Session.begin() as session:
            chat = session.get(TelegramBotChat, CHAT_ID)
            self.assertIsNotNone(chat)
            self.assertEqual(chat.language, "en")
            self.assertTrue(chat.notifications_enabled)

    def test_start_with_unknown_device_language_uses_english(self) -> None:
        """Устройство с неподдерживаемым языком получает английский."""
        with self.Session.begin() as session:
            telegram_bot.handle_text_message(
                session,
                _message(
                    text_value="/start",
                    language_code="de-DE",
                    first_name="Tester",
                ),
            )

        body = "\n".join(self._all_texts())
        self.assertIn("Hi, Tester!", body)
        self.assertIn("What to open?", body)
        self.assertNotIn("Привет", body)

        with self.Session.begin() as session:
            chat = session.get(TelegramBotChat, CHAT_ID)
            self.assertIsNotNone(chat)
            self.assertEqual(chat.language, "en")

    def test_start_with_referral_shows_referrer_name(self) -> None:
        player_id = self._player()
        with self.Session.begin() as session:
            telegram_bot.handle_text_message(
                session, _message(text_value=f"/start ref_{player_id}")
            )

        body = "\n".join(self._all_texts())
        self.assertIn("Пригласивший", body)

    def test_start_with_unknown_referral_uses_generic_text(self) -> None:
        """Несуществующий реферал не ломает /start."""
        with self.Session.begin() as session:
            telegram_bot.handle_text_message(
                session, _message(text_value="/start ref_player-does-not-exist")
            )

        body = "\n".join(self._all_texts())
        self.assertIn("по приглашению", body)
        # Идентификатор реферера в сообщение не попадает.
        self.assertNotIn("player-does-not-exist", body)

    def test_start_links_chat_to_existing_player(self) -> None:
        player_id = self._player()
        with self.Session.begin() as session:
            telegram_bot.handle_text_message(
                session, _message(text_value="/start")
            )

        with self.Session.begin() as session:
            chat = session.get(TelegramBotChat, CHAT_ID)
            self.assertEqual(chat.player_id, player_id)

    def test_start_after_stop_reenables_notifications(self) -> None:
        with self.Session.begin() as session:
            telegram_bot.handle_text_message(
                session, _message(text_value="/stop")
            )
        with self.Session.begin() as session:
            self.assertFalse(
                session.get(TelegramBotChat, CHAT_ID).notifications_enabled
            )

        with self.Session.begin() as session:
            telegram_bot.handle_text_message(
                session, _message(text_value="/start")
            )
        with self.Session.begin() as session:
            self.assertTrue(
                session.get(TelegramBotChat, CHAT_ID).notifications_enabled
            )

    # ------------------------------------------------------------------
    # Прочие команды
    # ------------------------------------------------------------------
    def test_help_explains_buttons(self) -> None:
        """Справка объясняет кнопки: вводить команды не требуется."""
        with self.Session.begin() as session:
            telegram_bot.handle_text_message(session, _message(text_value="/help"))

        body = self._last_text()
        self.assertIn("кнопками", body)
        # Подсказка про клавиатуру внизу чата.
        self.assertIn(telegram_bot.MENU_BUTTON_MENU, body)

    def test_settings_reports_state(self) -> None:
        with self.Session.begin() as session:
            telegram_bot.handle_text_message(
                session, _message(text_value="/settings")
            )
        # Чата ещё нет -> уведомления считаются включёнными по умолчанию.
        self.assertIn("включены", self._last_text())

    def test_stop_disables_and_explains(self) -> None:
        with self.Session.begin() as session:
            telegram_bot.handle_text_message(
                session, _message(text_value="/stop")
            )

        self.assertIn("отключены", self._last_text())
        with self.Session.begin() as session:
            self.assertFalse(
                session.get(TelegramBotChat, CHAT_ID).notifications_enabled
            )

    def test_unknown_command_answers(self) -> None:
        with self.Session.begin() as session:
            handled = telegram_bot.handle_text_message(
                session, _message(text_value="/balance")
            )

        self.assertTrue(handled)
        self.assertIn("Не знаю", self._last_text())

    def test_plain_text_is_not_handled(self) -> None:
        """Обычный текст не команда: ответа нет, вебхук не падает."""
        with self.Session.begin() as session:
            handled = telegram_bot.handle_text_message(
                session, _message(text_value="привет")
            )

        self.assertFalse(handled)
        self.assertEqual(self.sent, [])

    def test_command_with_bot_suffix(self) -> None:
        """Telegram присылает '/start@BotName' в групповых чатах."""
        with self.Session.begin() as session:
            handled = telegram_bot.handle_text_message(
                session,
                _message(text_value="/start@HimeraProtocolBot"),
            )

        self.assertTrue(handled)
        self.assertIn("ROOT Game", "\n".join(self._all_texts()))


class CallbackTests(unittest.TestCase):
    """Нажатия на кнопки: приглашение друга и выбор языка."""

    def setUp(self) -> None:
        self.engine = create_engine("sqlite://")
        Base.metadata.create_all(self.engine)
        self.Session = sessionmaker(
            bind=self.engine, autoflush=False, expire_on_commit=False
        )
        self.sent: list[dict] = []
        self._send_patch = patch.object(
            telegram_bot, "call_bot_api", self._fake_api
        )
        self._send_patch.start()

    def tearDown(self) -> None:
        self._send_patch.stop()
        self.engine.dispose()

    def _fake_api(self, method: str, payload: dict | None = None, **_kwargs):
        self.sent.append({"method": method, "payload": payload or {}})
        return True

    def _callback(self, data: str, language_code: str = "ru") -> dict:
        return {
            "id": "cb-1",
            "from": {
                "id": TELEGRAM_USER_ID,
                "is_bot": False,
                "language_code": language_code,
            },
            "message": {
                "message_id": 10,
                "chat": {"id": CHAT_ID, "type": "private"},
            },
            "data": data,
        }

    def _sent_methods(self) -> list[str]:
        return [item["method"] for item in self.sent]

    def _answer_text(self) -> str:
        for item in self.sent:
            if item["method"] == "answerCallbackQuery":
                return item["payload"].get("text", "")
        return ""

    def test_callback_is_answered(self) -> None:
        """Без ответа кнопка «крутится» — Telegram считает нажатие сбоем."""
        with self.Session.begin() as session:
            telegram_bot.handle_callback_query(session, self._callback("invite"))

        self.assertIn("answerCallbackQuery", self._sent_methods())

    def test_invite_without_player_explains(self) -> None:
        """Чат не привязан к игроку -> ссылки нет, но ответ понятный.

        Рефералка включена: иначе обработчик остановится раньше и сообщит
        «программа отключена» — это отдельный тест.
        """
        with self.Session.begin() as session:
            session.add(
                SystemSetting(
                    key="referral.enabled",
                    value_json=True,
                    value_type="boolean",
                    category="referral",
                    title="Рефералка",
                    description="тест",
                    is_sensitive=False,
                    status="active",
                )
            )

        with self.Session.begin() as session:
            telegram_bot.handle_callback_query(session, self._callback("invite"))

        bodies = [
            item["payload"]["text"]
            for item in self.sent
            if item["method"] == "sendMessage"
        ]
        self.assertTrue(any("откройте игру" in body.lower() for body in bodies))

    def test_invite_builds_referral_link(self) -> None:
        """Привязанный игрок получает персональную ссылку."""
        with self.Session.begin() as session:
            session.add(
                GamePlayer(
                    id="player-inv-1",
                    display_name="Игрок",
                    auth_provider="telegram",
                    external_id=str(TELEGRAM_USER_ID),
                    status="active",
                )
            )
            session.add(
                TelegramBotChat(
                    chat_id=CHAT_ID,
                    player_id="player-inv-1",
                    notifications_enabled=True,
                    language="ru",
                )
            )
            # Рефералка включена, имя бота в CMS.
            session.add(
                SystemSetting(
                    key="referral.enabled",
                    value_json=True,
                    value_type="boolean",
                    category="referral",
                    title="Рефералка",
                    description="тест",
                    is_sensitive=False,
                    status="active",
                )
            )
            session.add(
                SystemSetting(
                    key="telegram.bot_username",
                    value_json="TestBot",
                    value_type="string",
                    category="telegram",
                    title="Имя бота",
                    description="тест",
                    is_sensitive=False,
                    status="active",
                )
            )

        with self.Session.begin() as session:
            telegram_bot.handle_callback_query(session, self._callback("invite"))

        bodies = [
            item["payload"]["text"]
            for item in self.sent
            if item["method"] == "sendMessage"
        ]
        self.assertTrue(
            any("t.me/TestBot?start=ref_player-inv-1" in body for body in bodies)
        )

    def test_invite_disabled_referral_program(self) -> None:
        """Рефералка выключена: не выдаём мёртвую ссылку."""
        with self.Session.begin() as session:
            session.add(
                SystemSetting(
                    key="referral.enabled",
                    value_json=False,
                    value_type="boolean",
                    category="referral",
                    title="Рефералка",
                    description="тест",
                    is_sensitive=False,
                    status="active",
                )
            )

        with self.Session.begin() as session:
            telegram_bot.handle_callback_query(session, self._callback("invite"))

        bodies = [
            item["payload"]["text"]
            for item in self.sent
            if item["method"] == "sendMessage"
        ]
        self.assertTrue(any("отключена" in body for body in bodies))

    def test_language_switch_saves_and_confirms(self) -> None:
        with self.Session.begin() as session:
            telegram_bot.handle_callback_query(session, self._callback("lang:en"))

        with self.Session.begin() as session:
            chat = session.get(TelegramBotChat, CHAT_ID)
            self.assertEqual(chat.language, "en")
        self.assertEqual(self._answer_text(), "Language saved.")

    def test_language_switch_to_chinese(self) -> None:
        with self.Session.begin() as session:
            telegram_bot.handle_callback_query(session, self._callback("lang:zh"))

        with self.Session.begin() as session:
            self.assertEqual(
                session.get(TelegramBotChat, CHAT_ID).language, "zh"
            )

    def test_unknown_callback_answered_without_crash(self) -> None:
        with self.Session.begin() as session:
            handled = telegram_bot.handle_callback_query(
                session, self._callback("unknown-button")
            )

        self.assertFalse(handled)
        self.assertIn("answerCallbackQuery", self._sent_methods())

    def test_saved_language_drives_tutorial_menu_after_switch(self) -> None:
        """После ручного переключения /start не возвращает чужой язык.

        Telegram по-прежнему присылает свой language_code="ru", но меню и
        кнопка обучения должны остаться английскими и открывать EN-ролик.
        """
        ids = {
            "ru": "ruAbCdEfGh1",
            "en": "enIjKlMnOp2",
            "zh": "zhQrStUvWx3",
        }
        env = {
            "TUTORIAL_VIDEO_ID_RU": ids["ru"],
            "TUTORIAL_VIDEO_ID_EN": ids["en"],
            "TUTORIAL_VIDEO_ID_ZH": ids["zh"],
        }
        with patch.dict(os.environ, env, clear=False):
            with self.Session.begin() as session:
                telegram_bot.handle_callback_query(
                    session, self._callback("lang:en")
                )

            self.sent.clear()
            with self.Session.begin() as session:
                telegram_bot.handle_text_message(
                    session, _message(text_value="/start", language_code="ru")
                )

            menu = self.sent[-1]["payload"]
            self.assertEqual(menu["text"], "What to open?")
            buttons = [
                button
                for row in menu["reply_markup"]["inline_keyboard"]
                for button in row
            ]
            tutorial = [
                button
                for button in buttons
                if button.get("text") == "🎬 Tutorial"
            ]
            self.assertEqual(len(tutorial), 1)
            self.assertEqual(
                tutorial[0]["url"],
                f"https://www.youtube.com/watch?v={ids['en']}",
            )
            self.assertNotIn(ids["ru"], tutorial[0]["url"])
            self.assertNotIn(ids["zh"], tutorial[0]["url"])

        with self.Session.begin() as session:
            self.assertEqual(
                session.get(TelegramBotChat, CHAT_ID).language, "en"
            )

    def test_tutorial_button_absent_until_video_ids_are_configured(self) -> None:
        env = {
            "TUTORIAL_VIDEO_ID_RU": "",
            "TUTORIAL_VIDEO_ID_EN": "",
            "TUTORIAL_VIDEO_ID_ZH": "",
        }
        with patch.dict(os.environ, env, clear=False):
            menu = telegram_bot._main_menu("ru")
        texts = [
            button.get("text")
            for row in menu["inline_keyboard"]
            for button in row
        ]
        self.assertNotIn("🎬 Обучение", texts)


class SupportBotTests(unittest.TestCase):
    """Обращение в поддержку через бота."""

    def setUp(self) -> None:
        self.engine = create_engine("sqlite://")
        Base.metadata.create_all(self.engine)
        self.Session = sessionmaker(
            bind=self.engine, autoflush=False, expire_on_commit=False
        )
        self.sent: list[dict] = []
        self._send_patch = patch.object(
            telegram_bot, "call_bot_api", self._fake_api
        )
        self._send_patch.start()

        with self.Session.begin() as session:
            session.add(
                GamePlayer(
                    id="player-sup-1",
                    display_name="Игрок",
                    auth_provider="telegram",
                    external_id=str(TELEGRAM_USER_ID),
                    status="active",
                )
            )

    def tearDown(self) -> None:
        self._send_patch.stop()
        self.engine.dispose()

    def _fake_api(self, method: str, payload: dict | None = None, **_kwargs):
        self.sent.append({"method": method, "payload": payload or {}})
        return True

    def _last_text(self) -> str:
        for item in reversed(self.sent):
            if item["method"] == "sendMessage":
                return item["payload"]["text"]
        return ""

    def _all_texts(self) -> list[str]:
        """Все тексты sendMessage по порядку.

        /start отправляет два сообщения: приветствие (с клавиатурой внизу)
        и меню (с кнопками под сообщением). Telegram не позволяет совместить
        клавиатуру и inline-кнопки в одном сообщении, поэтому их два.
        """
        return [
            item["payload"]["text"]
            for item in self.sent
            if item["method"] == "sendMessage"
        ]

    def _menu_payload(self) -> dict:
        """Клавиатура меню — сообщение с inline-кнопками."""
        for item in self.sent:
            if item["method"] != "sendMessage":
                continue
            markup = item["payload"].get("reply_markup") or {}
            if "inline_keyboard" in markup:
                return item["payload"]
        raise AssertionError("сообщение с меню не найдено")

    def _callback(self, data: str) -> dict:
        return {
            "id": "cb-sup",
            "from": {
                "id": TELEGRAM_USER_ID,
                "is_bot": False,
                "language_code": "ru",
            },
            "message": {
                "message_id": 5,
                "chat": {"id": CHAT_ID, "type": "private"},
            },
            "data": data,
        }

    def test_support_shows_category_buttons(self) -> None:
        """/support показывает кнопки тем обращения."""
        with self.Session.begin() as session:
            telegram_bot.handle_text_message(
                session, _message(text_value="/support")
            )

        payload = self.sent[-1]["payload"]
        callbacks = [
            button["callback_data"]
            for row in payload["reply_markup"]["inline_keyboard"]
            for button in row
        ]
        self.assertEqual(len(callbacks), len(telegram_bot.SUPPORT_CATEGORY_LABEL_KEYS))
        self.assertIn("support:payment", callbacks)
        self.assertIn("support:other", callbacks)

    def test_support_sets_awaiting_state(self) -> None:
        with self.Session.begin() as session:
            telegram_bot.handle_text_message(
                session, _message(text_value="/support")
            )
        with self.Session.begin() as session:
            self.assertEqual(
                session.get(TelegramBotChat, CHAT_ID).support_state,
                telegram_bot.SUPPORT_STATE_CATEGORY,
            )

    def test_category_choice_asks_for_message(self) -> None:
        with self.Session.begin() as session:
            telegram_bot.handle_text_message(
                session, _message(text_value="/support")
            )
        with self.Session.begin() as session:
            telegram_bot.handle_callback_query(
                session, self._callback("support:withdrawal")
            )

        with self.Session.begin() as session:
            state = session.get(TelegramBotChat, CHAT_ID).support_state
        self.assertTrue(state.startswith(telegram_bot.SUPPORT_STATE_MESSAGE_PREFIX))
        self.assertIn("withdrawal", state)
        # Бот просит написать вопрос.
        self.assertIn("Напишите", self._last_text())

    def test_text_after_category_creates_ticket(self) -> None:
        """Текст в режиме обращения попадает в тикет, а не теряется."""
        with self.Session.begin() as session:
            telegram_bot.handle_text_message(
                session, _message(text_value="/support")
            )
        with self.Session.begin() as session:
            telegram_bot.handle_callback_query(
                session, self._callback("support:payment")
            )
        with self.Session.begin() as session:
            handled = telegram_bot.handle_text_message(
                session, _message(text_value="Не пришло пополнение")
            )

        self.assertTrue(handled)
        self.assertIn("принято", self._last_text().lower())

        with self.Session.begin() as session:
            tickets = session.query(SupportTicket).all()
            self.assertEqual(len(tickets), 1)
            self.assertEqual(tickets[0].category, "payment")
            self.assertIsNone(
                session.get(TelegramBotChat, CHAT_ID).support_state
            )
            messages = session.query(SupportMessage).all()
            self.assertEqual(len(messages), 1)
            self.assertIn("пополнение", messages[0].body)

    def test_plain_text_outside_support_is_ignored(self) -> None:
        """Без режима обращения текст не создаёт тикет."""
        with self.Session.begin() as session:
            handled = telegram_bot.handle_text_message(
                session, _message(text_value="просто текст")
            )

        self.assertFalse(handled)
        with self.Session.begin() as session:
            self.assertEqual(session.query(SupportTicket).count(), 0)

    def test_support_without_linked_player_explains(self) -> None:
        """Чат без привязки к игроку: обращение не создаётся."""
        with self.Session.begin() as session:
            session.add(
                GamePlayer(
                    id="player-other",
                    display_name="Другой",
                    auth_provider="telegram",
                    external_id="999999",
                    status="active",
                )
            )

        with self.Session.begin() as session:
            telegram_bot.handle_text_message(
                session, _message(text_value="/support", user_id=111222333)
            )

        self.assertIn("откройте игру", self._last_text().lower())
        with self.Session.begin() as session:
            self.assertEqual(session.query(SupportTicket).count(), 0)


class MenuButtonTests(unittest.TestCase):
    """Кнопки вместо команд: постоянная клавиатура и меню."""

    def setUp(self) -> None:
        self.engine = create_engine("sqlite://")
        Base.metadata.create_all(self.engine)
        self.Session = sessionmaker(
            bind=self.engine, autoflush=False, expire_on_commit=False
        )
        self.sent: list[dict] = []
        self._patch = patch.object(telegram_bot, "call_bot_api", self._fake_api)
        self._patch.start()

        with self.Session.begin() as session:
            session.add(
                GamePlayer(
                    id="player-menu-1",
                    display_name="Игрок",
                    auth_provider="telegram",
                    external_id=str(TELEGRAM_USER_ID),
                    status="active",
                )
            )

    def tearDown(self) -> None:
        self._patch.stop()
        self.engine.dispose()

    def _fake_api(self, method: str, payload: dict | None = None, **_kwargs):
        self.sent.append({"method": method, "payload": payload or {}})
        return True

    def _callback(self, data: str) -> dict:
        return {
            "id": "cb-menu",
            "from": {
                "id": TELEGRAM_USER_ID,
                "is_bot": False,
                "language_code": "ru",
            },
            "message": {
                "message_id": 7,
                "chat": {"id": CHAT_ID, "type": "private"},
            },
            "data": data,
        }

    def _menu_payload(self) -> dict:
        for item in self.sent:
            if item["method"] != "sendMessage":
                continue
            markup = item["payload"].get("reply_markup") or {}
            if "inline_keyboard" in markup:
                return item["payload"]
        raise AssertionError("меню не отправлено")

    def _texts(self) -> list[str]:
        return [
            item["payload"]["text"]
            for item in self.sent
            if item["method"] == "sendMessage"
        ]

    # ------------------------------------------------------------------
    # Меню
    # ------------------------------------------------------------------
    def test_menu_contains_all_actions(self) -> None:
        """В меню есть всё, что раньше требовало ввода команд."""
        with self.Session.begin() as session:
            telegram_bot.handle_text_message(
                session, _message(text_value="/menu")
            )

        rows = self._menu_payload()["reply_markup"]["inline_keyboard"]
        callbacks = {
            button["callback_data"]
            for row in rows
            for button in row
            if button.get("callback_data")
        }
        self.assertEqual(
            callbacks,
            {"invite", "support_menu", "language_menu", "settings_toggle"},
        )

    def test_menu_has_site_button_in_browser(self) -> None:
        """Сайт открывается в браузере — это нужно для торговли."""
        with self.Session.begin() as session:
            telegram_bot.handle_text_message(
                session, _message(text_value="/menu")
            )

        rows = self._menu_payload()["reply_markup"]["inline_keyboard"]
        urls = [
            button.get("url")
            for row in rows
            for button in row
            if button.get("url")
        ]
        self.assertIn(telegram_bot.SITE_URL, urls)
        self.assertIn(telegram_bot.RULES_URL, urls)

    def test_menu_button_reply_opens_menu(self) -> None:
        """Текстовая кнопка «☰ Меню» открывает меню."""
        with self.Session.begin() as session:
            handled = telegram_bot.handle_text_message(
                session,
                _message(text_value=telegram_bot.MENU_BUTTON_MENU),
            )

        self.assertTrue(handled)
        self._menu_payload()  # не бросит, если меню отправлено

    def test_game_button_reply_offers_game(self) -> None:
        """Текстовая кнопка «🎮 Игра» показывает кнопку запуска игры."""
        with self.Session.begin() as session:
            handled = telegram_bot.handle_text_message(
                session,
                _message(text_value=telegram_bot.MENU_BUTTON_GAME),
            )

        self.assertTrue(handled)
        payload = self._menu_payload()
        first = payload["reply_markup"]["inline_keyboard"][0][0]
        self.assertEqual(first["web_app"]["url"], telegram_bot.GAME_URL)

    def test_menu_button_not_treated_as_support_message(self) -> None:
        """Кнопка меню не должна улетать в тикет поддержки."""
        with self.Session.begin() as session:
            telegram_bot.handle_text_message(
                session, _message(text_value="/support")
            )
        # Игрок в режиме обращения, но нажимает «Меню».
        with self.Session.begin() as session:
            telegram_bot.handle_text_message(
                session,
                _message(text_value=telegram_bot.MENU_BUTTON_MENU),
            )

        with self.Session.begin() as session:
            self.assertEqual(session.query(SupportTicket).count(), 0)

    # ------------------------------------------------------------------
    # Кнопки меню
    # ------------------------------------------------------------------
    def test_callback_menu_opens_menu(self) -> None:
        with self.Session.begin() as session:
            telegram_bot.handle_callback_query(session, self._callback("menu"))

        self._menu_payload()
        self.assertIn(
            "answerCallbackQuery",
            [item["method"] for item in self.sent],
        )

    def test_callback_support_menu_shows_categories(self) -> None:
        with self.Session.begin() as session:
            telegram_bot.handle_callback_query(
                session, self._callback("support_menu")
            )

        rows = self._menu_payload()["reply_markup"]["inline_keyboard"]
        callbacks = [
            button["callback_data"] for row in rows for button in row
        ]
        self.assertIn("support:payment", callbacks)

    def test_callback_language_menu_shows_languages(self) -> None:
        with self.Session.begin() as session:
            telegram_bot.handle_callback_query(
                session, self._callback("language_menu")
            )

        rows = self._menu_payload()["reply_markup"]["inline_keyboard"]
        callbacks = [
            button["callback_data"] for row in rows for button in row
        ]
        self.assertEqual(set(callbacks), {"lang:ru", "lang:en", "lang:zh"})

    def test_callback_settings_toggle_flips_state(self) -> None:
        """Кнопка уведомлений переключает состояние, а не только показывает."""
        with self.Session.begin() as session:
            telegram_bot.handle_callback_query(
                session, self._callback("settings_toggle")
            )
        with self.Session.begin() as session:
            chat = session.get(TelegramBotChat, CHAT_ID)
            self.assertFalse(chat.notifications_enabled)

        with self.Session.begin() as session:
            telegram_bot.handle_callback_query(
                session, self._callback("settings_toggle")
            )
        with self.Session.begin() as session:
            chat = session.get(TelegramBotChat, CHAT_ID)
            self.assertTrue(chat.notifications_enabled)

    def test_settings_toggle_confirms_with_toast(self) -> None:
        with self.Session.begin() as session:
            telegram_bot.handle_callback_query(
                session, self._callback("settings_toggle")
            )

        answers = [
            item["payload"].get("text", "")
            for item in self.sent
            if item["method"] == "answerCallbackQuery"
        ]
        self.assertTrue(any("отключены" in body for body in answers))


class AdminLinkBotTests(unittest.TestCase):
    """Привязка чата админа через deep-link /start admin_<код>."""

    def setUp(self) -> None:
        self.engine = create_engine("sqlite://")
        Base.metadata.create_all(self.engine)
        self.Session = sessionmaker(
            bind=self.engine, autoflush=False, expire_on_commit=False
        )
        self.sent: list[dict] = []
        self._patch = patch.object(telegram_bot, "call_bot_api", self._fake_api)
        self._patch.start()

        with self.Session.begin() as session:
            session.add(
                AdminUser(
                    id="admin-link-1",
                    username="owner",
                    password_hash="x" * 32,
                    role="admin",
                    is_super_admin=True,
                    is_active=True,
                )
            )

    def tearDown(self) -> None:
        self._patch.stop()
        self.engine.dispose()

    def _fake_api(self, method: str, payload: dict | None = None, **_kwargs):
        self.sent.append({"method": method, "payload": payload or {}})
        return True

    def _texts(self) -> list[str]:
        return [
            item["payload"]["text"]
            for item in self.sent
            if item["method"] == "sendMessage"
        ]

    def _start(self, argument: str) -> None:
        with self.Session.begin() as session:
            telegram_bot.handle_text_message(
                session, _message(text_value=f"/start {argument}")
            )

    def test_valid_code_links_admin_chat(self) -> None:
        from app.support_service import create_admin_link_code

        with self.Session.begin() as session:
            code, _ = create_admin_link_code(session, "admin-link-1")

        self._start(f"admin_{code}")

        with self.Session.begin() as session:
            self.assertEqual(
                session.get(AdminUser, "admin-link-1").telegram_chat_id,
                CHAT_ID,
            )
        self.assertTrue(any("Готово" in body for body in self._texts()))

    def test_unknown_code_explains(self) -> None:
        self._start("admin_nonsense-code")

        with self.Session.begin() as session:
            self.assertIsNone(
                session.get(AdminUser, "admin-link-1").telegram_chat_id
            )
        self.assertTrue(any("устарела" in body for body in self._texts()))

    def test_admin_link_does_not_create_player_chat_binding(self) -> None:
        """Привязка админа не должна выдавать себя за привязку игрока."""
        from app.support_service import create_admin_link_code

        with self.Session.begin() as session:
            code, _ = create_admin_link_code(session, "admin-link-1")

        self._start(f"admin_{code}")

        with self.Session.begin() as session:
            chat = session.get(TelegramBotChat, CHAT_ID)
            # Чат игрока либо не создан, либо без player_id: админ — не игрок.
            self.assertTrue(chat is None or chat.player_id is None)


class NotificationTests(unittest.TestCase):
    """Уведомления: отправляются только по согласию и только привязанному чату."""

    def setUp(self) -> None:
        self.engine = create_engine("sqlite://")
        Base.metadata.create_all(self.engine)
        self.Session = sessionmaker(
            bind=self.engine, autoflush=False, expire_on_commit=False
        )
        # Модуль уведомлений открывает свою сессию через SessionLocal.
        from app import telegram_notifications

        self.module = telegram_notifications
        self._session_patch = patch.object(
            telegram_notifications, "SessionLocal", self.Session
        )
        self._session_patch.start()

        self.sent: list[dict] = []
        self._send_patch = patch.object(
            telegram_notifications, "send_message", self._fake_send
        )
        self._send_patch.start()

    def tearDown(self) -> None:
        self._send_patch.stop()
        self._session_patch.stop()
        self.engine.dispose()

    def _fake_send(self, chat_id, body, **_kwargs):
        self.sent.append({"chat_id": chat_id, "body": body})

    def _chat(
        self,
        player_id: str,
        *,
        enabled: bool = True,
        language: str = "ru",
    ) -> None:
        with self.Session.begin() as session:
            session.add(
                TelegramBotChat(
                    chat_id=CHAT_ID,
                    player_id=player_id,
                    notifications_enabled=enabled,
                    language=language,
                )
            )

    def test_withdrawal_sent_notifies(self) -> None:
        self._chat("player-1")
        sent = notify_withdrawal_sent(
            "player-1", amount_nano=15 * 10_000_000
        )

        self.assertTrue(sent)
        self.assertEqual(len(self.sent), 1)
        self.assertIn("1.5", self.sent[0]["body"])

    def test_no_chat_means_no_notification(self) -> None:
        sent = notify_withdrawal_sent("player-unknown", amount_nano=NANO_PER_ROOT)
        self.assertFalse(sent)
        self.assertEqual(self.sent, [])

    def test_disabled_notifications_are_skipped(self) -> None:
        """После /stop уведомления не приходят, даже если чат привязан."""
        self._chat("player-2", enabled=False)
        sent = notify_withdrawal_sent("player-2", amount_nano=NANO_PER_ROOT)
        self.assertFalse(sent)
        self.assertEqual(self.sent, [])

    def test_notification_uses_chat_language(self) -> None:
        self._chat("player-3", language="en")
        notify_trade_completed(
            "player-3",
            amount_nano=50 * NANO_PER_ROOT,
            price_nano=2 * NANO_PER_ROOT,
        )

        body = self.sent[0]["body"]
        self.assertIn("Trade completed", body)

    def test_trade_notification_contains_both_amounts(self) -> None:
        self._chat("player-4")
        notify_trade_completed(
            "player-4",
            amount_nano=50 * NANO_PER_ROOT,
            price_nano=2 * NANO_PER_ROOT,
        )

        body = self.sent[0]["body"]
        self.assertIn("50", body)
        self.assertIn("2", body)

    def test_send_error_does_not_raise(self) -> None:
        """Падение Bot API не должно ломать бизнес-операцию."""
        self._chat("player-5")

        def boom(*_args, **_kwargs):
            raise RuntimeError("сеть недоступна")

        with patch.object(self.module, "send_message", boom):
            # Не исключение — просто False/None, вызывающий код продолжает.
            notify_withdrawal_sent("player-5", amount_nano=NANO_PER_ROOT)


if __name__ == "__main__":
    unittest.main()
