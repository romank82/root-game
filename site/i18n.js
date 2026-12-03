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
      "nav.token": "Токен",
      "nav.play": "Открыть игру",
      "nav.about": "О проекте",

      "hero.stamp": "Контур активен · PROTOCOL 01",
      "hero.title": "Архив, собранный<br>из <span>несовместимых</span><br>фрагментов",
      "hero.lead": "CHIMERA — архивный контур, который собирает себя из обломков записей. Вы — наблюдатель, получивший входящий пакет от отправителя, который не пожелал быть названным. Задача одна: восстановить то, что ещё поддаётся восстановлению.",
      "hero.cta": "Открыть контур",
      "hero.secondary": "Что это такое",

      "stats.mechanics": "механик в контуре",
      "stats.stages": "этапов разработки",
      "stats.attempts": "попытки на миссию",
      "stats.asset": "актив — ROOT",

      "legend.eyebrow": "Легенда",
      "legend.title": "Химера — это не существо",
      "legend.p1": "Химера в мифологии — то, что собрано из частей, которые не должны были соединиться. В игре это буквально: архивный контур, сшитый из повреждённых пакетов, потерянных записей и чужих сегментов.",
      "legend.quote": "Часть записей восстановить нельзя.<br>Часть — не нужно было восстанавливать.",
      "legend.quoteSrc": "Из брифинга наблюдателя",
      "legend.p2": "Поэтому здесь нет врага, которого надо победить. Есть работа: прочитать пакет, найти безопасную точку, снять слепок, собрать последовательность из перемешанных блоков. Контур либо держится, либо рассыпается снова.",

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
      "mech.4.title": "Вскрыть узел",
      "mech.4.text": "Cipher: кодовый замок повреждённого узла. Часть символов восстанавливается по логике самого архива.",
      "mech.5.num": "05 / КОМАНДА",
      "mech.5.title": "Собрать группу",
      "mech.5.text": "Командные миссии: все участники отмечаются в зоне. Волны проходят, пока хотя бы один держит контур.",
      "mech.6.num": "06 / ОБМЕН",
      "mech.6.title": "Передать ROOT",
      "mech.6.text": "Внутриигровая валюта переводится другим наблюдателям, тратится в магазине и выводится в TON.",

      "token.eyebrow": "Экономика",
      "token.title": "Один актив — ROOT",
      "token.lead": "ROOT в игре и ROOT в блокчейне — один и тот же актив. Заработанное можно вывести, внесённое — тратить наравне с заработанным.",
      "token.cardTitle": "ROOT · Jetton в сети TON",
      "token.cardText": "Стандартный jetton-минтер, 8 знаков после запятой, эмиссия зафиксирована один раз. Админство отзывается после выпуска — допечатать или изменить метаданные не сможет никто.",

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
      "specs.minterValue": "уточняется перед публикацией mainnet",
      "specs.minterTag": "mainnet не запущен",
      "specs.admin": "Админство",
      "specs.adminValue": "отзывается после выпуска эмиссии → addr_none",
      "specs.adminTag": "необратимо",
      "specs.meta": "Метаданные",
      "notes.1.title": "Что значит «эмиссия зафиксирована»",
      "notes.1.text": "Весь объём создаётся одной операцией до отзыва админства. После этого допечатать токены не может никто — ни команда проекта, ни сервер, ни владелец кошелька.",
      "notes.2.title": "Один актив, не два",
      "notes.2.text": "ROOT в игре и ROOT в блокчейне — одно и то же. Моста и внутреннего курса нет: внесённый токен ничем не отличается от заработанного.",
      "notes.3.title": "Где смотреть",
      "notes.3.text": "Адрес минтера проверяется в эксплорере TON по сети mainnet. Ссылка появится здесь после публикации контракта.",
      "notes.4.title": "Приватные ключи",
      "notes.4.text": "Ключ хранится офлайн у владельца проекта. На сервере приватного ключа нет и не будет — выплаты подписываются вручную в кошельке.",
      "callout.eyebrow": "Важно",
      "callout.text": "ROOT — утилитарный игровой токен, а не инвестиционный продукт. Он не обещает доходности, не является ценной бумагой и может использоваться только внутри проекта CHIMERA. Стоимость токенов может быть нулевой.",
      "cta.play": "Открыть игру",
      "cta.about": "О проекте",

      "meta.index.title": "CHIMERA — архивный контур",
      "meta.index.desc": "CHIMERA — интерактивная художественная игра об исследовании города и восстановлении повреждённого архивного контура. Telegram Mini App.",
      "meta.token.title": "ROOT — жетон сети TON · CHIMERA",
      "meta.token.desc": "ROOT — утилитарный jetton-токен проекта CHIMERA в сети TON: параметры контракта, эмиссия, отзыв админства."
    },

    en: {
      "nav.legend": "Legend",
      "nav.mechanics": "Mechanics",
      "nav.token": "Token",
      "nav.play": "Open the game",
      "nav.about": "About",

      "hero.stamp": "Contour online · PROTOCOL 01",
      "hero.title": "An archive assembled<br>from <span>incompatible</span><br>fragments",
      "hero.lead": "CHIMERA is an archival contour that reassembles itself from the debris of records. You are an observer who received an inbound packet from a sender who declined to be named. There is one task: restore what can still be restored.",
      "hero.cta": "Open the contour",
      "hero.secondary": "What is this",

      "stats.mechanics": "mechanics in the contour",
      "stats.stages": "development stages",
      "stats.attempts": "attempts per mission",
      "stats.asset": "single asset — ROOT",

      "legend.eyebrow": "Legend",
      "legend.title": "The chimera is not a creature",
      "legend.p1": "In myth a chimera is something assembled from parts that were never meant to join. In the game this is literal: an archival contour stitched together from damaged packets, lost records and foreign segments.",
      "legend.quote": "Some records cannot be restored.<br>Some were never meant to be.",
      "legend.quoteSrc": "From the observer briefing",
      "legend.p2": "So there is no enemy here to defeat. There is work: read the packet, reach a safe point, take an imprint, assemble a sequence out of shuffled blocks. The contour either holds, or it comes apart again.",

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
      "mech.4.title": "Break the node",
      "mech.4.text": "Cipher: a code lock on a damaged node. Some characters can be recovered from the archive's own logic.",
      "mech.5.num": "05 / TEAM",
      "mech.5.title": "Gather a group",
      "mech.5.text": "Team missions: every participant checks in inside the zone. Waves continue while at least one player holds the contour.",
      "mech.6.num": "06 / EXCHANGE",
      "mech.6.title": "Transfer ROOT",
      "mech.6.text": "The in-game currency moves between observers, is spent in the shop and can be withdrawn to TON.",

      "token.eyebrow": "Economy",
      "token.title": "One asset — ROOT",
      "token.lead": "ROOT in the game and ROOT on-chain are the same asset. What you earn can be withdrawn; what you deposit is spent exactly like what you earned.",
      "token.cardTitle": "ROOT · a jetton on TON",
      "token.cardText": "A standard jetton minter, 8 decimal places, supply fixed once. Admin rights are revoked after issuance — nobody can mint more or change the metadata.",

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
      "specs.minterValue": "to be published before mainnet launch",
      "specs.minterTag": "mainnet not launched",
      "specs.admin": "Admin rights",
      "specs.adminValue": "revoked after issuance → addr_none",
      "specs.adminTag": "irreversible",
      "specs.meta": "Metadata",
      "notes.1.title": "What \u201csupply is fixed\u201d means",
      "notes.1.text": "The whole supply is created in a single operation before admin rights are revoked. After that nobody can mint more — not the team, not the server, not the wallet owner.",
      "notes.2.title": "One asset, not two",
      "notes.2.text": "ROOT in the game and ROOT on-chain are the same thing. There is no bridge and no internal rate: a deposited token is indistinguishable from an earned one.",
      "notes.3.title": "Where to check",
      "notes.3.text": "The minter address is verified in a TON explorer on mainnet. The link will appear here once the contract is published.",
      "notes.4.title": "Private keys",
      "notes.4.text": "The key is stored offline by the project owner. There is no private key on the server and there never will be — payouts are signed manually in the wallet.",
      "callout.eyebrow": "Important",
      "callout.text": "ROOT is a utility token for the game, not an investment product. It promises no returns, is not a security, and can only be used inside the CHIMERA project. The token may be worth nothing.",
      "cta.play": "Open the game",
      "cta.about": "About the project",

      "meta.index.title": "CHIMERA — archival contour",
      "meta.index.desc": "CHIMERA is an interactive game about exploring the city and restoring a damaged archival contour. Telegram Mini App.",
      "meta.token.title": "ROOT — a TON jetton · CHIMERA",
      "meta.token.desc": "ROOT is the utility jetton of the CHIMERA project on TON: contract parameters, supply, admin revocation."
    },

    zh: {
      "nav.legend": "传说",
      "nav.mechanics": "玩法",
      "nav.token": "代币",
      "nav.play": "进入游戏",
      "nav.about": "关于项目",

      "hero.stamp": "轮廓已激活 · PROTOCOL 01",
      "hero.title": "由<span>不相容</span><br>碎片拼合<br>而成的档案",
      "hero.lead": "CHIMERA 是一个档案轮廓，它用记录的残骸把自身重新拼合起来。你是观察者，收到了一个来自不愿具名发送者的入站数据包。任务只有一个：修复仍然可以修复的部分。",
      "hero.cta": "进入轮廓",
      "hero.secondary": "这是什么",

      "stats.mechanics": "轮廓中的玩法",
      "stats.stages": "开发阶段",
      "stats.attempts": "每次任务尝试次数",
      "stats.asset": "单一资产 — ROOT",

      "legend.eyebrow": "传说",
      "legend.title": "喀迈拉不是生物",
      "legend.p1": "神话中的喀迈拉，是由本不该相连的部分拼合而成之物。在游戏里这是字面意思：一个由损坏的数据包、遗失的记录和他人的片段缝合起来的档案轮廓。",
      "legend.quote": "有些记录无法修复。<br>有些本就不该被修复。",
      "legend.quoteSrc": "摘自观察者简报",
      "legend.p2": "所以这里没有需要击败的敌人。只有工作：读取数据包，抵达安全点，采集印记，从打乱的区块中拼出正确的序列。轮廓要么保持住，要么再次散开。",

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
      "mech.4.title": "破解节点",
      "mech.4.text": "Cipher：损坏节点的密码锁。部分字符可以依据档案自身的逻辑还原。",
      "mech.5.num": "05 / 组队",
      "mech.5.title": "召集队伍",
      "mech.5.text": "团队任务：所有成员在区域内签到。只要还有一人守住轮廓，波次就会继续。",
      "mech.6.num": "06 / 交换",
      "mech.6.title": "转出 ROOT",
      "mech.6.text": "游戏内货币可以在观察者之间转移、在商店消费，并可以提现到 TON。",

      "token.eyebrow": "经济",
      "token.title": "单一资产 — ROOT",
      "token.lead": "游戏内的 ROOT 与链上的 ROOT 是同一资产。赚到的可以提现，充入的与赚到的同样使用。",
      "token.cardTitle": "ROOT · TON 上的 jetton",
      "token.cardText": "标准 jetton 铸币合约，8 位小数，发行量一次性固定。发行后撤销管理员权限——任何人都无法增发或修改元数据。",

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
      "specs.minterValue": "主网上线前公布",
      "specs.minterTag": "主网尚未上线",
      "specs.admin": "管理员权限",
      "specs.adminValue": "发行后撤销 → addr_none",
      "specs.adminTag": "不可逆",
      "specs.meta": "元数据",
      "notes.1.title": "「发行量已固定」的含义",
      "notes.1.text": "全部发行量在撤销管理员权限之前通过一次操作创建。此后任何人都无法增发——项目团队、服务器、钱包持有人都不行。",
      "notes.2.title": "单一资产，而非两种",
      "notes.2.text": "游戏内的 ROOT 与链上的 ROOT 是同一资产。没有跨链桥，也没有内部汇率：充入的代币与赚到的代币毫无区别。",
      "notes.3.title": "在哪里查看",
      "notes.3.text": "铸币合约地址可在 TON 主网浏览器中核对。合约发布后此处会出现链接。",
      "notes.4.title": "私钥",
      "notes.4.text": "私钥由项目所有者离线保存。服务器上既没有私钥，今后也不会有——提现由本人在钱包中手动签名。",
      "callout.eyebrow": "重要",
      "callout.text": "ROOT 是游戏的功能型代币，不是投资产品。它不承诺任何收益，不是证券，且仅可在 CHIMERA 项目内部使用。代币价值可能为零。",
      "cta.play": "进入游戏",
      "cta.about": "关于项目",

      "meta.index.title": "CHIMERA — 档案轮廓",
      "meta.index.desc": "CHIMERA 是一款关于探索城市、修复损坏档案轮廓的互动游戏。Telegram Mini App。",
      "meta.token.title": "ROOT — TON 上的 jetton · CHIMERA",
      "meta.token.desc": "ROOT 是 CHIMERA 项目在 TON 上的功能型 jetton：合约参数、发行量、管理员权限撤销。"
    }
  };

  var STORAGE_KEY = 'chimera.lang';
  var SUPPORTED = ['ru', 'en', 'zh'];

  function currentPage() {
    var p = location.pathname.replace(/\/+$/, '');
    if (p === '/token' || p === '/token.html') return 'token';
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