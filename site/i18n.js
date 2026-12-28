/*
 * CHIMERA — переключатель языков для статических страниц сайта.
 *
 * Отдельный файл, а не <script> внутри HTML: CSP страниц сайта —
 * script-src 'self' без 'unsafe-inline', поэтому встроенный скрипт
 * браузер блокирует и страница остаётся на одном языке.
 *
 * Использование: <script src="/i18n.js" defer></script>
 * Разметка: data-i18n="key" (textContent), data-i18n-html="key" (innerHTML).
 * Кнопки:   <button data-lang="ru|en|zh">
 */
(function () {
  'use strict';

  var DICT = {
    ru: {
      "nav.legend": "Легенда",
      "nav.mechanics": "Механики",
      "nav.tutorial": "Обучение",
      "nav.token": "Токен",
      "nav.play": "Открыть игру",
      "nav.about": "О проекте",

      "hero.stamp": "Затянуто · PROTOCOL 01",
      "hero.title": "Архив, собранный<br>из <span>несовместимых</span><br>фрагментов",
      "hero.lead": "CHIMERA — город из обломков чужих записей. Вы — наблюдатель, получивший входящий пакет от отправителя, который не пожелал быть названным. Задача одна: восстановить то, что ещё поддаётся восстановлению.",
      "hero.cta": "Войти в узел",
      "hero.secondary": "Что это такое",

      "stats.mechanics": "приёмов в игре",
      "stats.stages": "этапов разработки",
      "stats.attempts": "попытки на миссию",
      "stats.asset": "актив — ROOT",

      "tutorial.eyebrow": "Обучение",
      "tutorial.title": "Как играть за две минуты",
      "tutorial.lead": "Короткий ролик на русском: от запуска игры до первой миссии.",
      "tutorial.cta": "Открыть на YouTube",

      "legend.eyebrow": "Легенда",
      "legend.title": "Город, затянутый в узел",
      "legend.p1": "В городе есть места, где записи стянуты в одно. Чужие имена, номера домов, обрывки фраз — всё перепутано и держится. Это и называют химерой. Развязать нельзя. Читать можно, но по куску за раз.",
      "legend.quote": "Часть записей восстановить нельзя.<br>Часть — не нужно было восстанавливать.",
      "legend.quoteSrc": "Из брифинга наблюдателя",
      "legend.p2": "Здесь ничего не склеено. Части держат друг друга только потому, что тянут в разные стороны. Ослабнет одна — расползётся всё. Поэтому вы не тянете. Подходите, снимаете слепок, отходите. Всё остаётся на месте — затянутым.",

      "frame.eyebrow": "Рамка",
      "frame.title": "Честно о том, что это",
      "frame.p1": "CHIMERA — интерактивная художественная игра. Она не получает доступ к вашим файлам, настройкам или устройству. Участие можно остановить в любой момент, прогресс сохраняется.",
      "frame.p2": "Геолокация и камера используются только там, где этого требует механика сканирования точки, и только с вашего разрешения.",
      "frame.p3": "Игра работает как Telegram Mini App — отдельно устанавливать ничего не нужно.",

      "mech.eyebrow": "Механики",
      "mech.title": "Что делает наблюдатель",
      "mech.1.num": "01 / СКАНИРОВАНИЕ",
      "mech.1.title": "Найти точку",
      "mech.1.text": "Радар показывает безопасную точку сканирования. Нужно подойти ближе радиуса и снять AR-слепок через камеру.",
      "mech.2.num": "02 / ВОССТАНОВЛЕНИЕ",
      "mech.2.title": "Собрать порядок",
      "mech.2.text": "Code Repair: из перемешанных блоков собрать правильную последовательность. Ошибка — попытка потрачена.",
      "mech.3.num": "03 / СВЕРКА",
      "mech.3.title": "Найти пары",
      "mech.3.text": "Memory: совместимые фрагменты совпадают попарно. Несовместимые остаются на поле до конца раунда.",
      "mech.4.num": "04 / ДОСТУП",
      "mech.4.title": "Вскрыть замок",
      "mech.4.text": "Cipher: кодовый замок повреждённой записи. Часть символов восстанавливается по логике самого текста.",
      "mech.5.num": "05 / КОМАНДА",
      "mech.5.title": "Собрать группу",
      "mech.5.text": "Командные миссии: все участники отмечаются в зоне. Волны проходят, пока в зоне есть хотя бы один.",
      "mech.6.num": "06 / ОБМЕН",
      "mech.6.title": "Передать ROOT",
      "mech.6.text": "Внутриигровая валюта переводится другим наблюдателям, тратится в магазине и выводится в TON.",

      "token.eyebrow": "Экономика",
      "token.title": "Один актив — ROOT",
      "token.lead": "ROOT в игре и ROOT в блокчейне — один и тот же актив. Заработанное можно вывести, внесённое — тратить наравне с заработанным.",
      "token.cardTitle": "ROOT · Jetton в сети TON",
      "token.cardText": "Стандартный jetton-минтер, 8 знаков после запятой, эмиссия зафиксирована один раз. Админство уже отозвано — допечатать токены или изменить метаданные не сможет никто.",

      "disclaimer.eyebrow": "Важно",
      "disclaimer.text": "CHIMERA — интерактивная художественная игра, а не финансовый инструмент. ROOT — игровой утилитарный токен; он не является инвестиционным продуктом, не обещает доходности и может использоваться только внутри проекта. Стоимость токенов может быть нулевой.",

      "foot.game": "Игра",
      "foot.token": "Токен",
      "foot.about": "О проекте",

      "tok.eyebrow": "Жетон · сеть TON",
      "tok.lead": "Утилитарный игровой токен проекта CHIMERA. Один актив: им платят за вход в миссии, покупают ключи в магазине, переводят другим игрокам и выводят в TON.",
      "specs.eyebrow": "Параметры",
      "specs.title": "Контракт",
      "specs.network": "Сеть",
      "specs.standard": "Стандарт",
      "specs.symbol": "Символ",
      "specs.name": "Название",
      "specs.supply": "Эмиссия",
      "specs.supplyValue": "1 000 000 000 ROOT · выпущена один раз",
      "specs.minter": "Минтер",
      "specs.admin": "Админство",
      "specs.adminValue": "отозвано → addr_none, эмиссия зафиксирована",
      "specs.adminTag": "необратимо",
      "specs.meta": "Метаданные",
      "notes.1.title": "Что значит «эмиссия зафиксирована»",
      "notes.1.text": "Весь объём создаётся одной операцией до отзыва админства. После этого допечатать токены не может никто — ни команда проекта, ни сервер, ни владелец кошелька.",
      "notes.2.title": "Один актив, не два",
      "notes.2.text": "ROOT в игре и ROOT в блокчейне — одно и то же. Моста и внутреннего курса нет: внесённый токен ничем не отличается от заработанного.",
      "notes.3.title": "Где смотреть",
      "notes.3.text": "Адрес минтера проверяется в эксплорере TON по сети mainnet — ссылка выше ведёт на контракт. Эмиссия и отзыв админства видны там же, в get_jetton_data.",
      "notes.4.title": "Приватные ключи",
      "notes.4.text": "Ключ хранится офлайн у владельца проекта. На сервере приватного ключа нет и не будет — выплаты подписываются вручную в кошельке.",
      "callout.eyebrow": "Важно",
      "callout.text": "ROOT — утилитарный игровой токен, а не инвестиционный продукт. Он не обещает доходности, не является ценной бумагой и может использоваться только внутри проекта CHIMERA. Стоимость токенов может быть нулевой.",
      "cta.play": "Открыть игру",
      "cta.about": "О проекте",

      "meta.index.title": "CHIMERA — затянутый город",
      "meta.index.desc": "CHIMERA — интерактивная художественная игра об исследовании города и восстановлении повреждённых записей. Telegram Mini App.",
      "meta.token.title": "ROOT — жетон сети TON · CHIMERA",
      "meta.token.desc": "ROOT — утилитарный jetton-токен проекта CHIMERA в сети TON: параметры контракта, эмиссия, отзыв админства.",
      "foot.privacy": "Конфиденциальность",
      "foot.terms": "Условия",
      "priv.eyebrow": "Документы",
      "priv.title": "Политика конфиденциальности",
      "priv.updated": "Обновлено 7 декабря 2026",
      "priv.lead": "Коротко: мы храним то, без чего игра не работает. Сырые координаты и изображение с камеры не сохраняются. Ниже — точный перечень.",
      "priv.s1.title": "1. Кто отвечает за данные",
      "priv.s1.text": "CHIMERA — интерактивная игра проекта Himera Protocol, работающая как Telegram Mini App. Данные обрабатываются командой проекта. Связаться можно через бота поддержки <a href=\"https://t.me/HIMERAPROTOCOLBOT\">@HIMERAPROTOCOLBOT</a>.",
      "priv.s2.title": "2. Что мы храним",
      "priv.s2.text": "Только то, что нужно для работы игры и защиты от злоупотреблений.",
      "priv.s2.yesTitle": "Храним",
      "priv.s2.y1": "Профиль Telegram: числовой ID, имя, фамилия, username, ссылка на аватар — если вы открываете игру через Telegram.",
      "priv.s2.y2": "Игровой ник и необязательные поля профиля: страна, пол, возраст. Их можно не заполнять.",
      "priv.s2.y3": "Игровой прогресс: миссии, инвентарь, баланс ROOT и история операций.",
      "priv.s2.y4": "TON-адрес — только если вы сами добавили его в профиле.",
      "priv.s2.y5": "Результат проверки местоположения: провайдер, статус, идентификатор зоны и время. Без координат.",
      "priv.s2.y6": "Технический журнал ошибок: тип ошибки, адрес запроса и время — без содержимого ваших данных.",
      "priv.s2.noTitle": "Не храним",
      "priv.s2.n1": "Сырые GPS-координаты. В базе остаётся только факт «проверка пройдена», а не где вы находились.",
      "priv.s2.n2": "Изображение с камеры. Кадры обрабатываются на устройстве при сканировании и не отправляются на сервер.",
      "priv.s2.n3": "Содержимое файлов, контактов, буфера обмена и других приложений.",
      "priv.s2.n4": "Идентификаторы устройства и рекламные идентификаторы.",
      "priv.s2.n5": "Приватные ключи. На сервере их нет: выплаты подписываются в кошельке владельца.",
      "priv.s3.title": "3. Зачем это нужно",
      "priv.s3.p1": "Показать ваш прогресс и баланс при следующем входе.",
      "priv.s3.p2": "Провести миссию: подтвердить, что вы в нужной точке, не сохраняя саму точку.",
      "priv.s3.p3": "Провести переводы ROOT между игроками и зачислить пополнения.",
      "priv.s3.p4": "Не дать накручивать награды и разбирать спорные операции.",
      "priv.s3.p5": "Починить ошибку, если что-то сломалось: по техническому журналу.",
      "priv.s4.title": "4. Кто ещё видит данные",
      "priv.s4.t1": "<strong>Telegram</strong> — платформа, через которую вы открываете игру. Обработка данных на стороне Telegram регулируется его собственными правилами.",
      "priv.s4.t2": "<strong>Блокчейн TON</strong> — публичный по своей природе. Переводы ROOT и адреса кошельков видны всем и не могут быть удалены или скрыты.",
      "priv.s4.t3": "<strong>Сервисы чтения блокчейна</strong> — TonCenter и TonAPI. Им передаются только адреса и запросы к сети, без ваших персональных данных.",
      "priv.s4.t4": "<strong>Хостинг-провайдер</strong> — сервер, на котором работает игра.",
      "priv.s4.text": "Мы не продаём данные и не передаём их рекламным сетям.",
      "priv.s5.title": "5. Журналы сервера",
      "priv.s5.text": "Веб-сервер ведёт стандартный журнал обращений: IP-адрес, время, адрес страницы и тип браузера. Это техническая необходимость для работоспособности и защиты от атак. Журналы хранятся ограниченное время и не используются для профилирования.",
      "priv.s6.title": "6. Сколько храним",
      "priv.s6.text": "Данные аккаунта — пока существует аккаунт. Технические журналы — ограниченный срок, после чего удаляются. Записи о переводах ROOT остаются в блокчейне навсегда: это свойство сети, а не наш выбор.",
      "priv.s7.title": "7. Ваши права",
      "priv.s7.text": "Вы можете запросить доступ к своим данным, их исправление или удаление аккаунта — через бота поддержки. При удалении аккаунта персональные данные удаляются; записи в блокчейне удалить невозможно.",
      "priv.s8.title": "8. Возраст",
      "priv.s8.text": "Игра не предназначена для детей. Если по законам вашей страны для использования таких сервисов требуется согласие родителей или определённый возраст, не пользуйтесь игрой, пока не достигнете его.",
      "priv.s9.title": "9. Изменения",
      "priv.s9.text": "Если политика изменится, дата обновления в начале страницы изменится вместе с ней. Существенные изменения мы дополнительно сообщим в игре.",
      "priv.callout.eyebrow": "Связаться",
      "priv.callout.text": "Вопросы о данных и запросы на удаление — через @HIMERAPROTOCOLBOT. Отвечаем в порядке очереди.",
      "priv.toTerms": "Условия и риски",
      "terms.eyebrow": "Документы",
      "terms.title": "Условия использования и риски",
      "terms.updated": "Обновлено 7 декабря 2026",
      "terms.lead": "Главное: CHIMERA — игра, а ROOT — игровой утилитарный токен. Он не является инвестицией и может ничего не стоить. Ниже — условия, на которых вы пользуетесь проектом.",
      "terms.s1.title": "1. Что такое CHIMERA",
      "terms.s1.text": "CHIMERA — интерактивная художественная игра об исследовании города и восстановлении повреждённых записей. Она работает как Telegram Mini App и не требует установки отдельного приложения.",
      "terms.s2.title": "2. Что такое ROOT",
      "terms.s2.text": "ROOT — утилитарный игровой токен проекта в сети TON. Он нужен, чтобы входить в миссии, покупать предметы в магазине, переводить их другим игрокам и выводить в блокчейн. Подробные параметры контракта — на странице <a href=\"/token\">Токен</a>.",
      "terms.s2.2": "ROOT <strong>не является</strong> инвестиционным продуктом, ценной бумагой, долей в проекте или обещанием дохода. У него нет гарантированной стоимости, и она может быть нулевой.",
      "terms.s3.title": "3. Риски, которые нужно понимать",
      "terms.s3.r1": "<strong>Цена.</strong> У токена может не быть рынка. То, что вы получили в игре, может не удаться продать — и это нормально для игрового предмета.",
      "terms.s3.r2": "<strong>Блокчейн необратим.</strong> Отправленный перевод нельзя отменить или вернуть. Ошибка в адресе означает потерю токенов — никто, включая нас, не сможет их восстановить.",
      "terms.s3.r3": "<strong>Игра может измениться.</strong> Механики, награды, магазин и правила могут меняться. Баланс, полученный по старым правилам, может обесцениться в новых.",
      "terms.s3.r4": "<strong>Проект может быть остановлен.</strong> Мы не обещаем бессрочную работу игры. Если проект закрывается, ROOT остаётся у вас в блокчейне, но игровые ценности перестанут применяться.",
      "terms.s3.r5": "<strong>Доступ к аккаунту.</strong> Вход выполняется через Telegram. Потеря доступа к аккаунту Telegram означает потерю доступа к игровому прогрессу.",
      "terms.s4.title": "4. Правила участия",
      "terms.s4.p1": "Не создавать несколько аккаунтов ради наград.",
      "terms.s4.p2": "Не накручивать прогресс автоматизацией, эмуляторами и поддельными координатами.",
      "terms.s4.p3": "Не пытаться получить доступ к чужим аккаунтам, данным и серверам.",
      "terms.s4.p4": "Не использовать игру для отмывания средств и иной незаконной деятельности.",
      "terms.s4.text": "При нарушении мы можем ограничить доступ к аккаунту. Если на балансе остаются ROOT, вопрос рассматривается отдельно — мы не присваиваем чужие токены автоматически.",
      "terms.s5.title": "5. Выплаты и пополнения",
      "terms.s5.text": "Вывод ROOT выполняется на указанный вами TON-адрес и подписывается вручную в кошельке проекта — значит, требует времени. Пополнение зачисляется автоматически, если вы указали код в комментарии к переводу или отправили его со своего привязанного кошелька. Платежи, которые не удалось сопоставить, разбираются вручную и не теряются.",
      "terms.s6.title": "6. Ограничение ответственности",
      "terms.s6.text": "Игра предоставляется «как есть». Мы не гарантируем непрерывную работу, отсутствие ошибок и сохранность игровых ценностей за пределами разумных усилий по резервному копированию. Мы не отвечаем за действия блокчейн-сетей, кошельков, бирж и платформы Telegram.",
      "terms.s7.title": "7. Данные и приватность",
      "terms.s7.text": "Какие данные собираются и как их удалить — в отдельном документе: <a href=\"/privacy\">Политика конфиденциальности</a>.",
      "terms.s8.title": "8. Как прекратить участие",
      "terms.s8.text": "Достаточно перестать открывать игру. Прогресс сохраняется; если нужно удалить аккаунт и данные — напишите через бота поддержки. ROOT, уже выведенный в блокчейн, остаётся у вас и не может быть удалён нами.",
      "terms.s9.title": "9. Изменения условий",
      "terms.s9.text": "Условия могут меняться: дата обновления в начале страницы изменится вместе с ними. Продолжая пользоваться игрой после изменений, вы принимаете новую версию.",
      "terms.callout.eyebrow": "Коротко",
      "terms.callout.text": "Играйте ради игры. ROOT — предмет внутри неё, а не способ заработать. Не вкладывайте в него средства, потерю которых не готовы принять.",
      "terms.toPrivacy": "Конфиденциальность",
      "meta.privacy.title": "Политика конфиденциальности · CHIMERA",
      "meta.privacy.desc": "Какие данные собирает CHIMERA, зачем они нужны, кому передаются и как их удалить. Сырые координаты и содержимое камеры не сохраняются.",
      "meta.terms.title": "Условия использования и риски · CHIMERA",
      "meta.terms.desc": "Условия использования CHIMERA: что такое ROOT, чем он не является, какие есть риски и как прекратить участие.",
    "trade.eyebrow": "Игроки",
    "trade.title": "Купить ROOT у других игроков",
    "trade.lead": "ROOT заморожен у продавца, платёж проверяется в блокчейне.",
    "trade.cta": "Открыть доску"
    },

    en: {
      "nav.legend": "Legend",
      "nav.mechanics": "Mechanics",
      "nav.tutorial": "Tutorial",
      "nav.token": "Token",
      "nav.play": "Open the game",
      "nav.about": "About",

      "hero.stamp": "Drawn tight · PROTOCOL 01",
      "hero.title": "An archive assembled<br>from <span>incompatible</span><br>fragments",
      "hero.lead": "CHIMERA — a city built out of other people's broken records. You are the observer who received an incoming packet from a sender who preferred not to be named. One task: restore what can still be restored.",
      "hero.cta": "Enter the knot",
      "hero.secondary": "What is this",

      "stats.mechanics": "techniques in the game",
      "stats.stages": "development stages",
      "stats.attempts": "attempts per mission",
      "stats.asset": "single asset — ROOT",

      "tutorial.eyebrow": "Tutorial",
      "tutorial.title": "How to play in two minutes",
      "tutorial.lead": "A short walkthrough in English — from launching the game to your first mission.",
      "tutorial.cta": "Open on YouTube",

      "legend.eyebrow": "Legend",
      "legend.title": "A city drawn tight",
      "legend.p1": "There are places in the city where records are pulled into one. Other people's names, house numbers, broken sentences — all tangled up and holding. That is what they call a chimera. It cannot be untied. It can be read, one piece at a time.",
      "legend.quote": "Some records cannot be restored.<br>Some were never meant to be.",
      "legend.quoteSrc": "From the observer briefing",
      "legend.p2": "Nothing here is glued. The parts hold each other only because they pull in different directions. Loosen one and the rest come apart. So you do not pull. You walk up, take an imprint, walk away. Everything stays where it was — drawn tight.",

      "frame.eyebrow": "Framing",
      "frame.title": "Straight about what this is",
      "frame.p1": "CHIMERA is an interactive work of fiction. It does not access your files, settings or device. You can stop participating at any moment; progress is saved.",
      "frame.p2": "Geolocation and camera are used only where the scan mechanic requires them, and only with your permission.",
      "frame.p3": "The game runs as a Telegram Mini App — there is nothing to install separately.",

      "mech.eyebrow": "Mechanics",
      "mech.title": "What the observer does",
      "mech.1.num": "01 / SCANNING",
      "mech.1.title": "Find the point",
      "mech.1.text": "The radar shows a safe scan point. You have to move inside its radius and take an AR imprint through the camera.",
      "mech.2.num": "02 / RESTORATION",
      "mech.2.title": "Assemble the order",
      "mech.2.text": "Code Repair: build the correct sequence out of shuffled blocks. A mistake costs an attempt.",
      "mech.3.num": "03 / MATCHING",
      "mech.3.title": "Find the pairs",
      "mech.3.text": "Memory: compatible fragments match in pairs. Incompatible ones stay on the field until the round ends.",
      "mech.4.num": "04 / ACCESS",
      "mech.4.title": "Pick the lock",
      "mech.4.text": "Cipher: a code lock on a damaged record. Some of the characters can be restored from the logic of the text itself.",
      "mech.5.num": "05 / TEAM",
      "mech.5.title": "Gather a group",
      "mech.5.text": "Team missions: everyone checks in inside the zone. Waves continue while at least one person is there.",
      "mech.6.num": "06 / EXCHANGE",
      "mech.6.title": "Transfer ROOT",
      "mech.6.text": "The in-game currency moves between observers, is spent in the shop and can be withdrawn to TON.",

      "token.eyebrow": "Economy",
      "token.title": "One asset — ROOT",
      "token.lead": "ROOT in the game and ROOT on-chain are the same asset. What you earn can be withdrawn; what you deposit is spent exactly like what you earned.",
      "token.cardTitle": "ROOT · a jetton on TON",
      "token.cardText": "A standard jetton minter, 8 decimal places, supply fixed once. Admin rights are already revoked — nobody can mint more tokens or change the metadata.",

      "disclaimer.eyebrow": "Important",
      "disclaimer.text": "CHIMERA is an interactive work of fiction, not a financial instrument. ROOT is a utility token for the game; it is not an investment product, promises no returns, and can only be used inside the project. The token may be worth nothing.",

      "foot.game": "Game",
      "foot.token": "Token",
      "foot.about": "About",

      "tok.eyebrow": "Jetton · TON network",
      "tok.lead": "The utility token of the CHIMERA project. One asset: it pays for mission entry, buys keys in the shop, moves between players and can be withdrawn to TON.",
      "specs.eyebrow": "Parameters",
      "specs.title": "Contract",
      "specs.network": "Network",
      "specs.standard": "Standard",
      "specs.symbol": "Symbol",
      "specs.name": "Name",
      "specs.supply": "Supply",
      "specs.supplyValue": "1,000,000,000 ROOT · issued once",
      "specs.minter": "Minter",
      "specs.admin": "Admin rights",
      "specs.adminValue": "revoked → addr_none, supply fixed",
      "specs.adminTag": "irreversible",
      "specs.meta": "Metadata",
      "notes.1.title": "What \u201csupply is fixed\u201d means",
      "notes.1.text": "The whole supply is created in a single operation before admin rights are revoked. After that nobody can mint more — not the team, not the server, not the wallet owner.",
      "notes.2.title": "One asset, not two",
      "notes.2.text": "ROOT in the game and ROOT on-chain are the same thing. There is no bridge and no internal rate: a deposited token is indistinguishable from an earned one.",
      "notes.3.title": "Where to check",
      "notes.3.text": "The minter address is verified in a TON explorer on mainnet — the link above opens the contract. Supply and admin revocation are visible there too, in get_jetton_data.",
      "notes.4.title": "Private keys",
      "notes.4.text": "The key is stored offline by the project owner. There is no private key on the server and there never will be — payouts are signed manually in the wallet.",
      "callout.eyebrow": "Important",
      "callout.text": "ROOT is a utility token for the game, not an investment product. It promises no returns, is not a security, and can only be used inside the CHIMERA project. The token may be worth nothing.",
      "cta.play": "Open the game",
      "cta.about": "About the project",

      "meta.index.title": "CHIMERA — a city drawn tight",
      "meta.index.desc": "CHIMERA is an interactive art game about exploring the city and restoring damaged records. Telegram Mini App.",
      "meta.token.title": "ROOT — a TON jetton · CHIMERA",
      "meta.token.desc": "ROOT is the utility jetton of the CHIMERA project on TON: contract parameters, supply, admin revocation.",
      "foot.privacy": "Privacy",
      "foot.terms": "Terms",
      "priv.eyebrow": "Documents",
      "priv.title": "Privacy Policy",
      "priv.updated": "Updated 7 December 2026",
      "priv.lead": "Short version: we keep what the game needs to work. Raw coordinates and camera footage are not stored. The exact list is below.",
      "priv.s1.title": "1. Who is responsible",
      "priv.s1.text": "CHIMERA is an interactive game by the Himera Protocol project, delivered as a Telegram Mini App. Data is processed by the project team. You can reach us through the support bot <a href=\"https://t.me/HIMERAPROTOCOLBOT\">@HIMERAPROTOCOLBOT</a>.",
      "priv.s2.title": "2. What we store",
      "priv.s2.text": "Only what the game needs to run and to prevent abuse.",
      "priv.s2.yesTitle": "We store",
      "priv.s2.y1": "Telegram profile: numeric ID, first and last name, username, avatar link — if you open the game through Telegram.",
      "priv.s2.y2": "In-game nickname and optional profile fields: country, gender, age. You may leave them empty.",
      "priv.s2.y3": "Game progress: missions, inventory, ROOT balance and transaction history.",
      "priv.s2.y4": "TON address — only if you added it to your profile yourself.",
      "priv.s2.y5": "The result of a location check: provider, status, zone identifier and time. No coordinates.",
      "priv.s2.y6": "A technical error log: error type, request path and time — without the content of your data.",
      "priv.s2.noTitle": "We do not store",
      "priv.s2.n1": "Raw GPS coordinates. The database keeps only the fact that a check passed, not where you were.",
      "priv.s2.n2": "Camera footage. Frames are processed on your device during scanning and are not sent to the server.",
      "priv.s2.n3": "Contents of your files, contacts, clipboard or other applications.",
      "priv.s2.n4": "Device identifiers or advertising identifiers.",
      "priv.s2.n5": "Private keys. The server does not hold them: payouts are signed in the owner's wallet.",
      "priv.s3.title": "3. Why we need it",
      "priv.s3.p1": "To show your progress and balance the next time you open the game.",
      "priv.s3.p2": "To run a mission: confirm you are at the right point without storing the point itself.",
      "priv.s3.p3": "To process ROOT transfers between players and credit deposits.",
      "priv.s3.p4": "To prevent reward farming and to resolve disputed operations.",
      "priv.s3.p5": "To fix a failure using the technical log.",
      "priv.s4.title": "4. Who else sees the data",
      "priv.s4.t1": "<strong>Telegram</strong> — the platform you open the game through. Telegram's own handling of data is governed by its rules.",
      "priv.s4.t2": "<strong>The TON blockchain</strong> — public by design. ROOT transfers and wallet addresses are visible to everyone and cannot be deleted or hidden.",
      "priv.s4.t3": "<strong>Blockchain reading services</strong> — TonCenter and TonAPI. They receive only addresses and network queries, never your personal data.",
      "priv.s4.t4": "<strong>The hosting provider</strong> — the server the game runs on.",
      "priv.s4.text": "We do not sell data and do not pass it to advertising networks.",
      "priv.s5.title": "5. Server logs",
      "priv.s5.text": "The web server keeps a standard access log: IP address, time, requested page and browser type. This is necessary for operation and attack protection. Logs are kept for a limited period and are not used for profiling.",
      "priv.s6.title": "6. Retention",
      "priv.s6.text": "Account data — while the account exists. Technical logs — for a limited period, then deleted. Records of ROOT transfers remain in the blockchain forever: that is a property of the network, not our choice.",
      "priv.s7.title": "7. Your rights",
      "priv.s7.text": "You may request access to your data, its correction, or deletion of your account through the support bot. Deleting an account removes personal data; blockchain records cannot be deleted.",
      "priv.s8.title": "8. Age",
      "priv.s8.text": "The game is not intended for children. If the law of your country requires parental consent or a certain age to use such services, do not use the game until you meet it.",
      "priv.s9.title": "9. Changes",
      "priv.s9.text": "If this policy changes, the update date at the top of the page changes with it. Significant changes will also be announced in the game.",
      "priv.callout.eyebrow": "Contact",
      "priv.callout.text": "Data questions and deletion requests — via @HIMERAPROTOCOLBOT. We reply in order of arrival.",
      "priv.toTerms": "Terms and risks",
      "terms.eyebrow": "Documents",
      "terms.title": "Terms of Use and Risks",
      "terms.updated": "Updated 7 December 2026",
      "terms.lead": "In short: CHIMERA is a game and ROOT is an in-game utility token. It is not an investment and may be worth nothing. Below are the terms on which you use the project.",
      "terms.s1.title": "1. What CHIMERA is",
      "terms.s1.text": "CHIMERA is an interactive art game about exploring the city and restoring damaged records. It runs as a Telegram Mini App and requires no separate installation.",
      "terms.s2.title": "2. What ROOT is",
      "terms.s2.text": "ROOT is the project's utility game token on TON. It is used to enter missions, buy items in the shop, transfer them to other players and withdraw to the blockchain. Contract details are on the <a href=\"/token\">Token</a> page.",
      "terms.s2.2": "ROOT <strong>is not</strong> an investment product, a security, an equity stake or a promise of income. It has no guaranteed value, and that value may be zero.",
      "terms.s3.title": "3. Risks you should understand",
      "terms.s3.r1": "<strong>Price.</strong> The token may have no market at all. What you earned in the game may not be sellable — and that is normal for an in-game item.",
      "terms.s3.r2": "<strong>The blockchain is irreversible.</strong> A sent transfer cannot be cancelled or reversed. A wrong address means lost tokens — nobody, including us, can recover them.",
      "terms.s3.r3": "<strong>The game may change.</strong> Mechanics, rewards, the shop and the rules may change. A balance earned under old rules may lose value under new ones.",
      "terms.s3.r4": "<strong>The project may be discontinued.</strong> We do not promise the game will run forever. If the project closes, ROOT stays in your blockchain wallet, but in-game value stops applying.",
      "terms.s3.r5": "<strong>Account access.</strong> Sign-in goes through Telegram. Losing access to your Telegram account means losing access to your game progress.",
      "terms.s4.title": "4. Rules of participation",
      "terms.s4.p1": "Do not create multiple accounts to farm rewards.",
      "terms.s4.p2": "Do not automate progress with bots, emulators or spoofed coordinates.",
      "terms.s4.p3": "Do not attempt to access other people's accounts, data or servers.",
      "terms.s4.p4": "Do not use the game for money laundering or other illegal activity.",
      "terms.s4.text": "On violation we may restrict access to the account. If ROOT remains on the balance, the matter is reviewed separately — we do not seize tokens automatically.",
      "terms.s5.title": "5. Withdrawals and deposits",
      "terms.s5.text": "ROOT withdrawals go to the TON address you specify and are signed manually in the project wallet, which takes time. A deposit is credited automatically if you put the code in the transfer comment or sent it from your linked wallet. Payments that could not be matched are reviewed manually and are not lost.",
      "terms.s6.title": "6. Limitation of liability",
      "terms.s6.text": "The game is provided as is. We do not guarantee uninterrupted operation, absence of errors, or preservation of in-game value beyond reasonable backup efforts. We are not responsible for the actions of blockchain networks, wallets, exchanges or the Telegram platform.",
      "terms.s7.title": "7. Data and privacy",
      "terms.s7.text": "What data is collected and how to delete it — see the separate <a href=\"/privacy\">Privacy Policy</a>.",
      "terms.s8.title": "8. How to stop participating",
      "terms.s8.text": "Simply stop opening the game. Progress is kept; if you need your account and data deleted, write through the support bot. ROOT already withdrawn to the blockchain stays with you and cannot be deleted by us.",
      "terms.s9.title": "9. Changes to the terms",
      "terms.s9.text": "These terms may change: the update date at the top of the page changes with them. By continuing to use the game after changes, you accept the new version.",
      "terms.callout.eyebrow": "In short",
      "terms.callout.text": "Play for the game itself. ROOT is an item inside it, not a way to earn. Do not put in money you are not prepared to lose.",
      "terms.toPrivacy": "Privacy",
      "meta.privacy.title": "Privacy Policy · CHIMERA",
      "meta.privacy.desc": "What data CHIMERA collects, why it is needed, who receives it and how to delete it. Raw coordinates and camera content are not stored.",
      "meta.terms.title": "Terms of Use and Risks · CHIMERA",
      "meta.terms.desc": "CHIMERA terms of use: what ROOT is, what it is not, which risks exist and how to stop participating.",
    "trade.eyebrow": "Players",
    "trade.title": "Buy ROOT from other players",
    "trade.lead": "ROOT is locked by the seller, and the payment is verified on-chain.",
    "trade.cta": "Open the board"
    },

    zh: {
      "nav.legend": "传说",
      "nav.mechanics": "玩法",
      "nav.tutorial": "教程",
      "nav.token": "代币",
      "nav.play": "进入游戏",
      "nav.about": "关于项目",

      "hero.stamp": "已拉紧 · PROTOCOL 01",
      "hero.title": "由<span>不相容</span><br>碎片拼合<br>而成的档案",
      "hero.lead": "CHIMERA——由别人破碎的记录堆成的城市。你是观察者，收到一个来自不愿具名者的来信包。任务只有一个：修复还能修复的部分。",
      "hero.cta": "进入结点",
      "hero.secondary": "这是什么",

      "stats.mechanics": "种玩法",
      "stats.stages": "开发阶段",
      "stats.attempts": "每次任务尝试次数",
      "stats.asset": "单一资产 — ROOT",

      "tutorial.eyebrow": "教程",
      "tutorial.title": "两分钟学会怎么玩",
      "tutorial.lead": "中文短视频：从启动游戏到完成第一个任务。",
      "tutorial.cta": "在 YouTube 上打开",

      "legend.eyebrow": "传说",
      "legend.title": "被拉紧的城市",
      "legend.p1": "城市里有这样的地方：记录被拉成一处。别人的名字、门牌号、断掉的句子——全都缠在一起，却还撑着。人们把这叫做喀迈拉。解不开。只能一块一块地读。",
      "legend.quote": "有些记录无法修复。<br>有些本就不该被修复。",
      "legend.quoteSrc": "摘自观察者简报",
      "legend.p2": "这里没有什么是粘起来的。各部分互相撑住，只因为它们朝不同方向拉。松开一处，其余就散开。所以你不要拉。走过去，取下印痕，走开。一切都留在原处——拉紧着。",

      "frame.eyebrow": "边界",
      "frame.title": "坦白说明这是什么",
      "frame.p1": "CHIMERA 是一部互动虚构作品。它不会访问你的文件、设置或设备。你可以随时停止参与，进度会保存。",
      "frame.p2": "定位与摄像头只在扫描玩法需要时使用，并且只在你授权的情况下使用。",
      "frame.p3": "游戏以 Telegram Mini App 形式运行——无需单独安装任何东西。",

      "mech.eyebrow": "玩法",
      "mech.title": "观察者要做什么",
      "mech.1.num": "01 / 扫描",
      "mech.1.title": "找到扫描点",
      "mech.1.text": "雷达会显示安全扫描点。你需要走进半径范围，通过摄像头采集 AR 印记。",
      "mech.2.num": "02 / 修复",
      "mech.2.title": "拼出顺序",
      "mech.2.text": "Code Repair：从打乱的区块中拼出正确序列。出错就消耗一次尝试。",
      "mech.3.num": "03 / 比对",
      "mech.3.title": "找出成对",
      "mech.3.text": "Memory：相容的片段两两配对。不相容的片段会留在场上直到本轮结束。",
      "mech.4.num": "04 / 进入",
      "mech.4.title": "打开锁",
      "mech.4.text": "Cipher：受损记录上的密码锁。部分符号可以按文本自身的逻辑还原。",
      "mech.5.num": "05 / 组队",
      "mech.5.title": "召集队伍",
      "mech.5.text": "团队任务：所有成员在区域内打卡。只要还有一个人在场，波次就会继续。",
      "mech.6.num": "06 / 交换",
      "mech.6.title": "转出 ROOT",
      "mech.6.text": "游戏内货币可以在观察者之间转移、在商店消费，并可以提现到 TON。",

      "token.eyebrow": "经济",
      "token.title": "单一资产 — ROOT",
      "token.lead": "游戏内的 ROOT 与链上的 ROOT 是同一资产。赚到的可以提现，充入的与赚到的同样使用。",
      "token.cardTitle": "ROOT · TON 上的 jetton",
      "token.cardText": "标准 jetton 铸币合约，8 位小数，发行量一次性固定。管理员权限已撤销——任何人都无法增发代币或修改元数据。",

      "disclaimer.eyebrow": "重要",
      "disclaimer.text": "CHIMERA 是一部互动虚构作品，不是金融工具。ROOT 是游戏的功能型代币；它不是投资产品，不承诺任何收益，且仅可在项目内部使用。代币价值可能为零。",

      "foot.game": "游戏",
      "foot.token": "代币",
      "foot.about": "关于项目",

      "tok.eyebrow": "代币 · TON 网络",
      "tok.lead": "CHIMERA 项目的功能型代币。单一资产：用于支付任务入场、在商店购买钥匙、在玩家之间转移，并可提现到 TON。",
      "specs.eyebrow": "参数",
      "specs.title": "合约",
      "specs.network": "网络",
      "specs.standard": "标准",
      "specs.symbol": "符号",
      "specs.name": "名称",
      "specs.supply": "发行量",
      "specs.supplyValue": "1 000 000 000 ROOT · 一次性发行",
      "specs.minter": "铸币合约",
      "specs.admin": "管理员权限",
      "specs.adminValue": "已撤销 → addr_none，发行量已固定",
      "specs.adminTag": "不可逆",
      "specs.meta": "元数据",
      "notes.1.title": "「发行量已固定」的含义",
      "notes.1.text": "全部发行量在撤销管理员权限之前通过一次操作创建。此后任何人都无法增发——项目团队、服务器、钱包持有人都不行。",
      "notes.2.title": "单一资产，而非两种",
      "notes.2.text": "游戏内的 ROOT 与链上的 ROOT 是同一资产。没有跨链桥，也没有内部汇率：充入的代币与赚到的代币毫无区别。",
      "notes.3.title": "在哪里查看",
      "notes.3.text": "铸币合约地址可在 TON 主网浏览器中核对——上方链接直接打开合约。发行量与管理员权限撤销同样可在 get_jetton_data 中查看。",
      "notes.4.title": "私钥",
      "notes.4.text": "私钥由项目所有者离线保存。服务器上既没有私钥，今后也不会有——提现由本人在钱包中手动签名。",
      "callout.eyebrow": "重要",
      "callout.text": "ROOT 是游戏的功能型代币，不是投资产品。它不承诺任何收益，不是证券，且仅可在 CHIMERA 项目内部使用。代币价值可能为零。",
      "cta.play": "进入游戏",
      "cta.about": "关于项目",

      "meta.index.title": "CHIMERA——被拉紧的城市",
      "meta.index.desc": "CHIMERA 是一款关于探索城市、修复受损记录的互动艺术游戏。Telegram Mini App。",
      "meta.token.title": "ROOT — TON 上的 jetton · CHIMERA",
      "meta.token.desc": "ROOT 是 CHIMERA 项目在 TON 上的功能型 jetton：合约参数、发行量、管理员权限撤销。",
      "foot.privacy": "隐私",
      "foot.terms": "条款",
      "priv.eyebrow": "文档",
      "priv.title": "隐私政策",
      "priv.updated": "更新于 2026 年 12 月 7 日",
      "priv.lead": "简单说：我们只保留游戏运行所必需的数据。原始坐标和摄像头画面不会被保存。以下为完整清单。",
      "priv.s1.title": "1. 谁负责处理数据",
      "priv.s1.text": "CHIMERA 是 Himera Protocol 项目的互动游戏，以 Telegram Mini App 形式运行。数据由项目团队处理。可通过支持机器人 <a href=\"https://t.me/HIMERAPROTOCOLBOT\">@HIMERAPROTOCOLBOT</a> 联系我们。",
      "priv.s2.title": "2. 我们保存什么",
      "priv.s2.text": "只保存游戏运行和防止滥用所必需的数据。",
      "priv.s2.yesTitle": "保存",
      "priv.s2.y1": "Telegram 资料：数字 ID、名字、姓氏、用户名、头像链接——前提是您通过 Telegram 打开游戏。",
      "priv.s2.y2": "游戏昵称和可选的个人资料：国家、性别、年龄。可以留空。",
      "priv.s2.y3": "游戏进度：任务、物品栏、ROOT 余额和交易记录。",
      "priv.s2.y4": "TON 地址——仅在您自行添加到资料时保存。",
      "priv.s2.y5": "位置校验结果：验证方、状态、区域标识和时间。不含坐标。",
      "priv.s2.y6": "技术错误日志：错误类型、请求地址和时间——不含您的数据内容。",
      "priv.s2.noTitle": "不保存",
      "priv.s2.n1": "原始 GPS 坐标。数据库中只保留“校验通过”这一事实，而不保留您所在的位置。",
      "priv.s2.n2": "摄像头画面。扫描时的画面在您的设备上处理，不会发送到服务器。",
      "priv.s2.n3": "文件、联系人、剪贴板及其他应用的内容。",
      "priv.s2.n4": "设备标识符和广告标识符。",
      "priv.s2.n5": "私钥。服务器不持有私钥：提现由所有者钱包签名。",
      "priv.s3.title": "3. 用途",
      "priv.s3.p1": "下次进入游戏时显示您的进度和余额。",
      "priv.s3.p2": "执行任务：确认您在正确地点，但不保存该地点。",
      "priv.s3.p3": "处理玩家之间的 ROOT 转账并为充值入账。",
      "priv.s3.p4": "防止刷取奖励并处理争议操作。",
      "priv.s3.p5": "根据技术日志排查故障。",
      "priv.s4.title": "4. 还有谁能看到数据",
      "priv.s4.t1": "<strong>Telegram</strong>——您打开游戏所依赖的平台。Telegram 侧的数据处理受其自身规则约束。",
      "priv.s4.t2": "<strong>TON 区块链</strong>——本质上是公开的。ROOT 转账和钱包地址对所有人可见，无法删除或隐藏。",
      "priv.s4.t3": "<strong>区块链读取服务</strong>——TonCenter 和 TonAPI。它们只接收地址和网络查询，不接收您的个人数据。",
      "priv.s4.t4": "<strong>托管服务商</strong>——运行游戏的服务器。",
      "priv.s4.text": "我们不出售数据，也不将其提供给广告网络。",
      "priv.s5.title": "5. 服务器日志",
      "priv.s5.text": "Web 服务器保留标准访问日志：IP 地址、时间、请求页面和浏览器类型。这是运行和防御攻击所必需的。日志仅保留有限时间，不用于画像分析。",
      "priv.s6.title": "6. 保存期限",
      "priv.s6.text": "账户数据——账户存在期间。技术日志——有限期限，之后删除。ROOT 转账记录将永久保留在区块链上：这是网络属性，不是我们的选择。",
      "priv.s7.title": "7. 您的权利",
      "priv.s7.text": "您可以通过支持机器人请求访问、更正数据或删除账户。删除账户将移除个人数据；区块链记录无法删除。",
      "priv.s8.title": "8. 年龄",
      "priv.s8.text": "本游戏并非面向儿童。若您所在国家的法律要求使用此类服务须获得监护人同意或达到一定年龄，请在达到后再使用本游戏。",
      "priv.s9.title": "9. 变更",
      "priv.s9.text": "若本政策变更，页面顶部的更新日期会随之变化。重大变更我们还会在游戏内另行通知。",
      "priv.callout.eyebrow": "联系方式",
      "priv.callout.text": "数据相关问题与删除请求——请通过 @HIMERAPROTOCOLBOT。我们按顺序回复。",
      "priv.toTerms": "条款与风险",
      "terms.eyebrow": "文档",
      "terms.title": "使用条款与风险",
      "terms.updated": "更新于 2026 年 12 月 7 日",
      "terms.lead": "要点：CHIMERA 是一款游戏，ROOT 是游戏内的功能型代币。它不是投资品，可能毫无价值。以下是您使用本项目的条款。",
      "terms.s1.title": "1. CHIMERA 是什么",
      "terms.s1.text": "CHIMERA 是一款关于探索城市、修复受损记录的互动艺术游戏。它以 Telegram Mini App 形式运行，无需单独安装。",
      "terms.s2.title": "2. ROOT 是什么",
      "terms.s2.text": "ROOT 是项目在 TON 上的游戏功能型代币。用于进入任务、在商店购买物品、转给其他玩家以及提现到区块链。合约详情见<a href=\"/token\">“代币”</a>页面。",
      "terms.s2.2": "ROOT <strong>不是</strong>投资产品、证券、项目股权或收益承诺。它没有保证价值，其价值可能为零。",
      "terms.s3.title": "3. 需要了解的风险",
      "terms.s3.r1": "<strong>价格。</strong>代币可能根本没有市场。您在游戏中获得的东西可能无法卖出——这对游戏道具来说是正常的。",
      "terms.s3.r2": "<strong>区块链不可逆。</strong>已发送的转账无法取消或退回。地址错误意味着代币丢失——包括我们在内，任何人都无法找回。",
      "terms.s3.r3": "<strong>游戏可能变化。</strong>玩法、奖励、商店和规则都可能改变。按旧规则获得的余额可能在新规则下贬值。",
      "terms.s3.r4": "<strong>项目可能停止。</strong>我们不承诺游戏永久运行。若项目关闭，ROOT 仍在您的区块链钱包中，但游戏内价值将不再适用。",
      "terms.s3.r5": "<strong>账户访问。</strong>登录通过 Telegram 完成。失去 Telegram 账户即失去游戏进度的访问权。",
      "terms.s4.title": "4. 参与规则",
      "terms.s4.p1": "不得为获取奖励而创建多个账户。",
      "terms.s4.p2": "不得使用自动化、模拟器或伪造坐标刷取进度。",
      "terms.s4.p3": "不得试图访问他人的账户、数据或服务器。",
      "terms.s4.p4": "不得将本游戏用于洗钱或其他非法活动。",
      "terms.s4.text": "若违反，我们可能限制账户访问。若余额中仍有 ROOT，将单独处理——我们不会自动没收他人代币。",
      "terms.s5.title": "5. 提现与充值",
      "terms.s5.text": "ROOT 提现会发送到您指定的 TON 地址，并由项目钱包手动签名，因此需要时间。若您在转账备注中填写了代码，或从已绑定的钱包发送，充值将自动入账。无法匹配的付款会人工处理，不会丢失。",
      "terms.s6.title": "6. 责任限制",
      "terms.s6.text": "本游戏按“现状”提供。我们不保证不间断运行、无错误，也不保证超出合理备份努力之外的游戏价值保全。我们不对区块链网络、钱包、交易所和 Telegram 平台的行为负责。",
      "terms.s7.title": "7. 数据与隐私",
      "terms.s7.text": "关于收集哪些数据以及如何删除，请见单独的<a href=\"/privacy\">《隐私政策》</a>。",
      "terms.s8.title": "8. 如何停止参与",
      "terms.s8.text": "只需停止打开游戏即可。进度会保留；若需删除账户和数据，请通过支持机器人联系。已提现到区块链的 ROOT 仍归您所有，我们无法删除。",
      "terms.s9.title": "9. 条款变更",
      "terms.s9.text": "条款可能变更：页面顶部的更新日期会随之变化。变更后继续使用游戏，即视为您接受新版本。",
      "terms.callout.eyebrow": "简要",
      "terms.callout.text": "请为游戏本身而玩。ROOT 是游戏内的道具，而不是赚钱方式。不要投入您不愿承受损失的资金。",
      "terms.toPrivacy": "隐私政策",
      "meta.privacy.title": "隐私政策 · CHIMERA",
      "meta.privacy.desc": "CHIMERA 收集哪些数据、用途、提供给谁以及如何删除。原始坐标和摄像头内容不会被保存。",
      "meta.terms.title": "使用条款与风险 · CHIMERA",
      "meta.terms.desc": "CHIMERA 使用条款：ROOT 是什么、不是什么、存在哪些风险以及如何停止参与。",
    "trade.eyebrow": "玩家",
    "trade.title": "从其他玩家购买 ROOT",
    "trade.lead": "ROOT 由卖家锁定，付款在链上核对。",
    "trade.cta": "打开挂单板"
    }
  };

  var STORAGE_KEY = 'chimera.lang';
  var SUPPORTED = ['ru', 'en', 'zh'];

  function currentPage() {
    var p = location.pathname.replace(/\/+$/, '');
    if (p === '/token' || p === '/token.html') return 'token';
    if (p === '/privacy' || p === '/privacy.html') return 'privacy';
    if (p === '/terms' || p === '/terms.html') return 'terms';
    return 'index';
  }

  function apply(lang) {
    var dict = DICT[lang] || DICT.ru;
    document.documentElement.lang = (lang === 'zh' ? 'zh-CN' : lang);

    var nodes = document.querySelectorAll('[data-i18n]');
    for (var i = 0; i < nodes.length; i++) {
      var key = nodes[i].getAttribute('data-i18n');
      if (dict[key] != null) nodes[i].textContent = dict[key];
    }

    var htmlNodes = document.querySelectorAll('[data-i18n-html]');
    for (var j = 0; j < htmlNodes.length; j++) {
      var hkey = htmlNodes[j].getAttribute('data-i18n-html');
      if (dict[hkey] != null) htmlNodes[j].innerHTML = dict[hkey];
    }

    var page = currentPage();
    var tKey = 'meta.' + page + '.title';
    var dKey = 'meta.' + page + '.desc';
    if (dict[tKey]) document.title = dict[tKey];
    var md = document.querySelector('meta[name="description"]');
    if (md && dict[dKey]) md.setAttribute('content', dict[dKey]);

    var buttons = document.querySelectorAll('.lang button');
    for (var k = 0; k < buttons.length; k++) {
      buttons[k].setAttribute('aria-pressed',
        buttons[k].getAttribute('data-lang') === lang ? 'true' : 'false');
    }

    try { localStorage.setItem(STORAGE_KEY, lang); } catch (e) {}

    // The tutorial block lives in a separate script. Let it swap the player
    // after documentElement.lang and the visible labels have been updated.
    if (typeof document.dispatchEvent === 'function' && typeof CustomEvent === 'function') {
      document.dispatchEvent(new CustomEvent('chimera:lang', { detail: lang }));
    }
  }

  function detect() {
    var saved = null;
    try { saved = localStorage.getItem(STORAGE_KEY); } catch (e) {}
    if (saved && DICT[saved]) return saved;

    var list = navigator.languages && navigator.languages.length
      ? navigator.languages : [navigator.language || 'ru'];
    for (var i = 0; i < list.length; i++) {
      var tag = String(list[i] || '').toLowerCase();
      if (tag.indexOf('zh') === 0) return 'zh';
      if (tag.indexOf('ru') === 0) return 'ru';
      if (tag.indexOf('en') === 0) return 'en';
    }
    return 'ru';
  }

  function init() {
    document.addEventListener('click', function (e) {
      var btn = e.target.closest ? e.target.closest('.lang button') : null;
      if (!btn) return;
      var lang = btn.getAttribute('data-lang');
      if (SUPPORTED.indexOf(lang) !== -1) apply(lang);
    });
    apply(detect());
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();