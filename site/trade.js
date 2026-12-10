/* Страница заявки на ROOT: покупатель открывает ссылку и покупает.
 *
 * Отдельный файл, а не инлайн-скрипт: CSP сайта запрещает inline JS
 * (script-src 'self'). Для этой страницы политика расширена только на
 * telegram.org — виджет входа живёт там.
 *
 * Состояния: loading → missing | disabled | offer → login → pay → done | rejected
 */
(function () {
  'use strict';

  var API = '/api/v1/trade';
  var LANG_KEY = 'chimera.lang';

  /* --- Тексты ------------------------------------------------------------
   * Свой словарь, а не общий i18n.js: у страницы почти весь текст
   * динамический (суммы, статусы, причины отказа), и data-i18n там не
   * поможет. Ключ localStorage тот же, поэтому язык переезжает с сайта.
   */
  var DICT = {
    ru: {
      'nav.home': 'На главную',
      'state.loading': 'Загружаем заявку…',
      'state.missingTitle': 'Заявка не найдена',
      'state.missingText': 'Возможно, срок истёк или продавец её отменил. Попросите у продавца новую ссылку.',
      'state.disabledTitle': 'Торговля пока закрыта',
      'state.disabledText': 'Продажа ROOT между игроками временно недоступна. Заявка сохранится — попробуйте позже.',
      'state.doneTitle': 'ROOT зачислены',
      'state.doneText': 'Платёж найден в блокчейне, токены переведены на ваш игровой кошелёк. Откройте игру, чтобы их увидеть.',
      'state.rejectTitle': 'Платёж не подтверждён',
      'action.buy': 'Купить',
      'action.payWallet': 'Оплатить кошельком',
      'pay.walletHint': 'Откроется кошелёк с уже заполненными адресом, суммой и кодом. Ничего вводить не нужно.',
      'pay.waiting': 'Ждём подтверждения в сети…',
      'pay.or': 'или',
      'pay.manualTitle': 'Перевести вручную',
      'pay.manualNote': 'Подходит, если платите со счёта биржи или из кошелька без TON Connect. Скопируйте адрес и код и укажите код в комментарии к переводу.',
      'pay.sent': 'Перевод отправлен. Подтверждение обычно занимает до минуты.',
      'error.walletUnavailable': 'Кошелёк недоступен: не загрузился TON Connect. Обновите страницу или оплатите вручную.',
      'error.walletRejected': 'Подпись отменена. Можно попробовать снова или оплатить вручную.',
      'error.walletTimeout': 'Перевод пока не виден в сети. Подождите минуту и нажмите «Проверить снова».',
      'action.copy': 'Копировать',
      'action.copied': 'Скопировано',
      'action.paid': 'Я оплатил',
      'action.release': 'Отказаться от покупки',
      'action.retry': 'Проверить снова',
      'action.openGame': 'Открыть игру',
      'login.title': 'Войдите, чтобы получить ROOT',
      'login.hint': 'Вход нужен, чтобы было куда зачислить ROOT. Аккаунт создаётся автоматически.',
      'login.failed': 'Не удалось войти. Попробуйте ещё раз.',
      'pay.step1': 'Переведите указанную сумму в TON на адрес продавца.',
      'pay.step2': 'В комментарии укажите код — без него платёж не найдётся.',
      'pay.step3': 'Нажмите «Я оплатил»: сервер проверит перевод в сети.',
      'pay.address': 'Адрес продавца',
      'pay.comment': 'Код в комментарии',
      'pay.hash': 'Хеш перевода (необязательно)',
      'note.escrow': 'ROOT уже заморожен у продавца. Платёж идёт напрямую ему в TON — сервер деньги не держит и проверяет перевод в блокчейне. <a href="/terms">Условия</a>',
      'status.open': 'Открыта',
      'status.reserved': 'Кем-то занимается',
      'status.completed': 'Продана',
      'status.cancelled': 'Отменена',
      'status.expired': 'Истекла',
      'seller.deals': 'сделок',
      'seller.disputes': 'споров',
      'seller.none': 'Новый продавец',
      'rate.perRoot': 'за 1 ROOT',
      'timer.left': 'Осталось',
      'reason.not_found': 'Перевод ещё не виден в сети. Подождите минуту и проверьте снова.',
      'reason.no_comment': 'В переводе нет кода заявки. Без него нельзя понять, что это оплата.',
      'reason.amount_mismatch': 'Сумма меньше цены заявки.',
      'reason.wrong_destination': 'Перевод ушёл не на адрес продавца.',
      'reason.too_old': 'Перевод сделан раньше, чем вы заняли заявку.',
      'reason.already_used': 'Этот перевод уже использован в другой сделке.',
      'reason.offer_not_reserved': 'Заявка больше не за вами: резерв истёк. Начните заново.',
      'reason.reserved_by_other': 'Заявку занял другой покупатель.',
      'error.generic': 'Что-то пошло не так. Попробуйте ещё раз.',
      'error.network': 'Нет связи с сервером. Проверьте интернет.',
      'error.loginRequired': 'Сначала войдите через Telegram.'
    },
    en: {
      'nav.home': 'Home',
      'state.loading': 'Loading offer…',
      'state.missingTitle': 'Offer not found',
      'state.missingText': 'It may have expired or the seller cancelled it. Ask the seller for a new link.',
      'state.disabledTitle': 'Trading is closed for now',
      'state.disabledText': 'Player-to-player ROOT sales are temporarily unavailable. The offer stays — try again later.',
      'state.doneTitle': 'ROOT credited',
      'state.doneText': 'The payment was found on-chain and the tokens are in your game wallet. Open the game to see them.',
      'state.rejectTitle': 'Payment not confirmed',
      'action.buy': 'Buy',
      'action.payWallet': 'Pay with wallet',
      'pay.walletHint': 'Your wallet opens with the address, amount and code already filled in. Nothing to type.',
      'pay.waiting': 'Waiting for on-chain confirmation…',
      'pay.or': 'or',
      'pay.manualTitle': 'Send manually',
      'pay.manualNote': 'Use this if you pay from an exchange account or a wallet without TON Connect. Copy the address and code, and put the code in the transfer comment.',
      'pay.sent': 'Transfer sent. Confirmation usually takes under a minute.',
      'error.walletUnavailable': 'Wallet unavailable: TON Connect did not load. Reload the page or pay manually.',
      'error.walletRejected': 'Signature cancelled. You can try again or pay manually.',
      'error.walletTimeout': 'The transfer is not visible on-chain yet. Wait a minute and press “Check again”.',
      'action.copy': 'Copy',
      'action.copied': 'Copied',
      'action.paid': 'I paid',
      'action.release': 'Cancel purchase',
      'action.retry': 'Check again',
      'action.openGame': 'Open the game',
      'login.title': 'Sign in to receive ROOT',
      'login.hint': 'Signing in gives ROOT somewhere to go. The account is created automatically.',
      'login.failed': 'Sign-in failed. Please try again.',
      'pay.step1': 'Send the amount in TON to the seller address.',
      'pay.step2': 'Put the code in the comment — without it the payment cannot be found.',
      'pay.step3': 'Press “I paid”: the server checks the transfer on-chain.',
      'pay.address': 'Seller address',
      'pay.comment': 'Code for the comment',
      'pay.hash': 'Transfer hash (optional)',
      'note.escrow': 'ROOT is already locked by the seller. Payment goes directly to them in TON — the server holds no money and verifies the transfer on-chain. <a href="/terms">Terms</a>',
      'status.open': 'Open',
      'status.reserved': 'Reserved',
      'status.completed': 'Sold',
      'status.cancelled': 'Cancelled',
      'status.expired': 'Expired',
      'seller.deals': 'deals',
      'seller.disputes': 'disputes',
      'seller.none': 'New seller',
      'rate.perRoot': 'per 1 ROOT',
      'timer.left': 'Left',
      'reason.not_found': 'The transfer is not visible on-chain yet. Wait a minute and check again.',
      'reason.no_comment': 'The transfer has no offer code, so it cannot be matched to this offer.',
      'reason.amount_mismatch': 'The amount is below the offer price.',
      'reason.wrong_destination': 'The transfer went to a different address.',
      'reason.too_old': 'The transfer was made before you reserved the offer.',
      'reason.already_used': 'This transfer was already used in another deal.',
      'reason.offer_not_reserved': 'The offer is no longer held for you: the reservation expired. Start again.',
      'reason.reserved_by_other': 'Another buyer reserved this offer.',
      'error.generic': 'Something went wrong. Please try again.',
      'error.network': 'No connection to the server. Check your network.',
      'error.loginRequired': 'Sign in with Telegram first.'
    },
    zh: {
      'nav.home': '返回首页',
      'state.loading': '正在加载订单…',
      'state.missingTitle': '订单不存在',
      'state.missingText': '可能已过期或卖家已取消。请向卖家索取新链接。',
      'state.disabledTitle': '交易暂未开放',
      'state.disabledText': '玩家之间的 ROOT 交易暂时不可用。订单会保留，请稍后再试。',
      'state.doneTitle': 'ROOT 已到账',
      'state.doneText': '已在链上找到付款，代币已转入你的游戏钱包。打开游戏即可查看。',
      'state.rejectTitle': '付款未确认',
      'action.buy': '购买',
      'action.payWallet': '用钱包支付',
      'pay.walletHint': '钱包会自动填入地址、金额和代码，无需手动输入。',
      'pay.waiting': '正在等待链上确认…',
      'pay.or': '或',
      'pay.manualTitle': '手动转账',
      'pay.manualNote': '适用于从交易所账户或不支持 TON Connect 的钱包付款。复制地址和代码，并在转账备注中填写代码。',
      'pay.sent': '转账已发送。确认通常需要一分钟以内。',
      'error.walletUnavailable': '钱包不可用：TON Connect 未加载。请刷新页面或手动支付。',
      'error.walletRejected': '已取消签名。可以重试或手动支付。',
      'error.walletTimeout': '链上还看不到这笔转账。请稍等一分钟再点击「重新检查」。',
      'action.copy': '复制',
      'action.copied': '已复制',
      'action.paid': '我已付款',
      'action.release': '取消购买',
      'action.retry': '重新检查',
      'action.openGame': '打开游戏',
      'login.title': '登录后领取 ROOT',
      'login.hint': '登录是为了让 ROOT 有地方入账。账号会自动创建。',
      'login.failed': '登录失败，请重试。',
      'pay.step1': '将相应数量的 TON 转到卖家地址。',
      'pay.step2': '在备注中填写订单代码——没有它无法匹配付款。',
      'pay.step3': '点击「我已付款」：服务器会在链上核对转账。',
      'pay.address': '卖家地址',
      'pay.comment': '备注中的代码',
      'pay.hash': '转账哈希（可选）',
      'note.escrow': 'ROOT 已被卖家锁定。付款直接以 TON 支付给卖家——服务器不持有资金，只在链上核对转账。<a href="/terms">条款</a>',
      'status.open': '可购买',
      'status.reserved': '已被占用',
      'status.completed': '已售出',
      'status.cancelled': '已取消',
      'status.expired': '已过期',
      'seller.deals': '笔成交',
      'seller.disputes': '笔争议',
      'seller.none': '新卖家',
      'rate.perRoot': '每 1 ROOT',
      'timer.left': '剩余',
      'reason.not_found': '链上还看不到这笔转账。请稍等一分钟再检查。',
      'reason.no_comment': '转账里没有订单代码，无法判断这是本单付款。',
      'reason.amount_mismatch': '金额低于订单价格。',
      'reason.wrong_destination': '转账发往了其他地址。',
      'reason.too_old': '转账发生在你占用该订单之前。',
      'reason.already_used': '这笔转账已在其他交易中使用过。',
      'reason.offer_not_reserved': '订单已不再为你保留：预留已过期。请重新开始。',
      'reason.reserved_by_other': '该订单已被其他买家占用。',
      'error.generic': '出了点问题，请重试。',
      'error.network': '无法连接服务器，请检查网络。',
      'error.loginRequired': '请先用 Telegram 登录。'
    }
  };

  var lang = 'ru';
  var state = {
    code: '',
    offer: null,
    config: null,
    reserved: null,
    timerId: null,
    pollId: null,
    loggedIn: false,
    tonConnect: null,
    paying: false
  };

  /* --- Утилиты ---------------------------------------------------------- */

  function t(key) {
    var table = DICT[lang] || DICT.ru;
    return table[key] || (DICT.ru[key] || key);
  }

  function applyStatic() {
    document.documentElement.lang = lang === 'zh' ? 'zh-CN' : lang;
    var nodes = document.querySelectorAll('[data-i18n]');
    for (var i = 0; i < nodes.length; i++) {
      nodes[i].textContent = t(nodes[i].getAttribute('data-i18n'));
    }
    var htmlNodes = document.querySelectorAll('[data-i18n-html]');
    for (var j = 0; j < htmlNodes.length; j++) {
      htmlNodes[j].innerHTML = t(htmlNodes[j].getAttribute('data-i18n-html'));
    }
    var buttons = document.querySelectorAll('#lang-switch button');
    for (var k = 0; k < buttons.length; k++) {
      buttons[k].setAttribute(
        'aria-pressed',
        buttons[k].getAttribute('data-lang') === lang ? 'true' : 'false'
      );
    }
    if (state.offer) {
      renderOffer(state.offer);
    }
    if (state.reserved) {
      renderPay(state.reserved);
    }
  }

  function setLang(next) {
    if (!DICT[next]) return;
    lang = next;
    try { localStorage.setItem(LANG_KEY, next); } catch (e) {}
    applyStatic();
  }

  function show(id) {
    var views = ['view-loading', 'view-missing', 'view-disabled', 'view-offer',
                 'view-login', 'view-pay', 'view-done', 'view-rejected'];
    for (var i = 0; i < views.length; i++) {
      var el = document.getElementById(views[i]);
      if (el) el.classList.toggle('hidden', views[i] !== id);
    }
  }

  function rootAmount(nano) {
    return (Number(nano) / 1e8).toFixed(2).replace(/\.00$/, '');
  }

  function tonAmount(nano) {
    return (Number(nano) / 1e9).toFixed(4).replace(/0+$/, '').replace(/\.$/, '');
  }

  function api(path, options) {
    var opts = options || {};
    opts.credentials = 'same-origin';
    opts.headers = opts.headers || {};
    if (opts.body) opts.headers['Content-Type'] = 'application/json';
    return fetch(API + path, opts).then(function (response) {
      return response.text().then(function (text) {
        var data = null;
        try { data = text ? JSON.parse(text) : null; } catch (e) {}
        if (!response.ok) {
          var detail = data && data.detail;
          var error = new Error(
            typeof detail === 'string' ? detail : t('error.generic')
          );
          error.status = response.status;
          throw error;
        }
        return data;
      });
    });
  }

  /* --- Отрисовка -------------------------------------------------------- */

  function renderOffer(offer) {
    state.offer = offer;
    document.getElementById('offer-amount').textContent = rootAmount(offer.amountNano);
    document.getElementById('offer-price').textContent =
      tonAmount(offer.priceNano) + ' TON';
    var perRoot = Number(offer.priceNano) / Number(offer.amountNano);
    document.getElementById('offer-rate').textContent =
      (perRoot / 10).toFixed(4).replace(/0+$/, '').replace(/\.$/, '') +
      ' TON ' + t('rate.perRoot');

    var badge = document.getElementById('offer-status');
    badge.textContent = t('status.' + offer.status) || offer.status;
    badge.classList.toggle('badge-warn',
      offer.status === 'reserved' || offer.status === 'expired');

    var seller = offer.seller || {};
    var name = offer.sellerName || (offer.code ? '#' + offer.code.slice(0, 4) : '—');
    document.getElementById('seller-name').textContent = name;
    var deals = seller.soldCount || 0;
    var disputes = seller.disputeCount || 0;
    document.getElementById('seller-stats').textContent = deals
      ? deals + ' ' + t('seller.deals') + ' · ' + disputes + ' ' + t('seller.disputes')
      : t('seller.none');

    var buy = document.getElementById('btn-buy');
    buy.disabled = offer.status !== 'open';
    if (offer.status !== 'open') {
      buy.textContent = t('status.' + offer.status);
    } else {
      buy.textContent = t('action.buy');
    }
  }

  function renderPay(reserved) {
    state.reserved = reserved;
    document.getElementById('pay-amount').textContent = rootAmount(reserved.amountNano);
    document.getElementById('pay-price').textContent =
      tonAmount(reserved.priceNano) + ' TON';
    document.getElementById('pay-address').textContent = reserved.payoutAddress;
    document.getElementById('pay-comment').textContent = reserved.comment;
    document.getElementById('pay-error').textContent = '';
    setWaiting(false);
    startTimer(reserved.reservedUntil);
  }

  function startTimer(until) {
    if (state.timerId) clearInterval(state.timerId);
    var deadline = new Date(until).getTime();
    var node = document.getElementById('pay-timer');

    function tick() {
      var left = Math.max(0, Math.floor((deadline - Date.now()) / 1000));
      var mm = String(Math.floor(left / 60)).padStart(2, '0');
      var ss = String(left % 60).padStart(2, '0');
      node.innerHTML = t('timer.left') + ': <b>' + mm + ':' + ss + '</b>';
      if (left <= 0) {
        clearInterval(state.timerId);
        state.timerId = null;
        node.textContent = t('reason.offer_not_reserved');
      }
    }
    tick();
    state.timerId = setInterval(tick, 1000);
  }

  /* --- Вход через Telegram ---------------------------------------------- */

  function loadTelegramWidget() {
    var slot = document.getElementById('telegram-widget-slot');
    if (!slot || slot.getAttribute('data-loaded') === 'true') return;
    var bot = state.config && state.config.botUsername;
    if (!bot) {
      document.getElementById('login-error').textContent = t('login.failed');
      return;
    }
    slot.setAttribute('data-loaded', 'true');

    window.onTelegramAuth = function (user) {
      api('/auth/telegram-widget', {
        method: 'POST',
        body: JSON.stringify(user)
      }).then(function () {
        state.loggedIn = true;
        proceedAfterLogin();
      }).catch(function (error) {
        document.getElementById('login-error').textContent =
          error.message || t('login.failed');
      });
    };

    var script = document.createElement('script');
    script.async = true;
    script.src = 'https://telegram.org/js/telegram-widget.js?22';
    script.setAttribute('data-telegram-login', bot);
    script.setAttribute('data-size', 'large');
    script.setAttribute('data-radius', '2');
    script.setAttribute('data-onauth', 'onTelegramAuth(user)');
    script.setAttribute('data-request-access', 'write');
    slot.appendChild(script);
  }

  function proceedAfterLogin() {
    // После входа сразу занимаем заявку — человек уже нажал «Купить».
    reserve();
  }

  /* --- TON Connect ------------------------------------------------------ */

  function initTonConnect() {
    if (state.tonConnect || !window.TON_CONNECT_UI) return state.tonConnect;
    try {
      state.tonConnect = new window.TON_CONNECT_UI.TonConnectUI({
        // Манифест показывает в кошельке, кому подписываем. Для торговли
        // отдельный: «ROOT Game Admin» сбивал бы покупателя с толку.
        manifestUrl: window.location.origin + '/tonconnect-trade.json'
      });
    } catch (error) {
      state.tonConnect = null;
    }
    return state.tonConnect;
  }

  function walletButtonReady() {
    var button = document.getElementById('btn-wallet');
    if (!button) return;
    // Если бандл TON Connect не загрузился, кнопка бессмысленна: оставляем
    // только ручной путь и говорим об этом прямо.
    if (!window.TON_CONNECT_UI) {
      // Ручной способ всё равно на экране: адрес и код видны ниже.
      button.disabled = true;
      document.getElementById('wallet-hint').textContent =
        t('error.walletUnavailable');
    }
  }

  function payWithWallet() {
    var reserved = state.reserved;
    var errorNode = document.getElementById('pay-error');
    var button = document.getElementById('btn-wallet');

    if (state.paying) return;
    if (!reserved || !reserved.payload) {
      errorNode.textContent = t('error.generic');
      return;
    }

    var tc = initTonConnect();
    if (!tc) {
      errorNode.textContent = t('error.walletUnavailable');
      return;
    }

    state.paying = true;
    button.disabled = true;
    errorNode.textContent = '';

    var connect = tc.connected ? Promise.resolve() : tc.connectWallet();
    connect.then(function () {
      return tc.sendTransaction({
        // 5 минут на подпись: столько же, сколько у выплат в админке.
        validUntil: Math.floor(Date.now() / 1000) + 300,
        messages: [
          {
            address: reserved.payoutAddress,
            amount: String(reserved.priceNano),
            payload: reserved.payload
          }
        ]
      });
    }).then(function () {
      // Подпись получена, сообщение ушло в сеть. Дальше ждём подтверждения.
      state.paying = false;
      button.disabled = false;
      errorNode.textContent = t('pay.sent');
      startPolling();
    }).catch(function (error) {
      state.paying = false;
      button.disabled = false;
      var message = error && error.message ? error.message : '';
      // Пользователь закрыл окно кошелька — это не сбой, но сказать надо.
      if (/reject|cancel|close|abort/i.test(message)) {
        errorNode.textContent = t('error.walletRejected');
      } else {
        errorNode.textContent = message || t('error.walletRejected');
      }
    });
  }

  function setWaiting(active) {
    var node = document.getElementById('pay-wait');
    if (node) node.classList.toggle('hidden', !active);
  }

  function startPolling() {
    if (state.pollId) clearInterval(state.pollId);
    setWaiting(true);

    var attempts = 0;
    // 24 попытки по 5 секунд — две минуты. Дольше держать человека на
    // странице бессмысленно: если перевод завис, он вернётся по ссылке.
    var maxAttempts = 24;

    state.pollId = setInterval(function () {
      attempts += 1;
      api('/offer/' + encodeURIComponent(state.code) + '/pay', {
        method: 'POST',
        body: JSON.stringify({ txHash: null })
      }).then(function (result) {
        if (result.status === 'completed') {
          stopPolling();
          show('view-done');
          return;
        }
        if (result.status === 'rejected') {
          stopPolling();
          document.getElementById('reject-reason').textContent =
            t('reason.' + (result.reason || '')) || t('error.generic');
          show('view-rejected');
          return;
        }
        if (attempts >= maxAttempts) {
          stopPolling();
          document.getElementById('pay-error').textContent =
            t('error.walletTimeout');
        }
      }).catch(function () {
        // Сетевая ошибка при опросе не повод сдаваться: следующий тик
        // повторит запрос.
        if (attempts >= maxAttempts) stopPolling();
      });
    }, 5000);
  }

  function stopPolling() {
    if (state.pollId) clearInterval(state.pollId);
    state.pollId = null;
    setWaiting(false);
  }

  /* --- Действия --------------------------------------------------------- */

  function reserve() {
    api('/offer/' + encodeURIComponent(state.code) + '/reserve', {
      method: 'POST'
    }).then(function (reserved) {
      renderPay(reserved);
      show('view-pay');
    }).catch(function (error) {
      if (error.status === 401) {
        state.loggedIn = false;
        show('view-login');
        loadTelegramWidget();
        return;
      }
      show('view-offer');
      alert(error.message || t('error.generic'));
    });
  }

  function submitPayment() {
    var hash = (document.getElementById('pay-hash').value || '').trim();
    var button = document.getElementById('btn-paid');
    var errorNode = document.getElementById('pay-error');
    button.disabled = true;
    errorNode.textContent = '';

    api('/offer/' + encodeURIComponent(state.code) + '/pay', {
      method: 'POST',
      body: JSON.stringify({ txHash: hash || null })
    }).then(function (result) {
      button.disabled = false;
      if (result.status === 'completed') {
        if (state.timerId) clearInterval(state.timerId);
        show('view-done');
        return;
      }
      if (result.status === 'pending') {
        errorNode.textContent = t('reason.' + (result.reason || 'not_found'));
        return;
      }
      document.getElementById('reject-reason').textContent =
        t('reason.' + (result.reason || '')) || t('error.generic');
      show('view-rejected');
    }).catch(function (error) {
      button.disabled = false;
      errorNode.textContent = error.message || t('error.generic');
    });
  }

  function releaseReservation() {
    // Отказ от покупки: резерв снимется таймером на сервере, здесь просто
    // возвращаемся к карточке. Отменять заявку покупатель не может — она
    // не его.
    if (state.timerId) clearInterval(state.timerId);
    state.timerId = null;
    stopPolling();
    state.reserved = null;
    loadOffer();
  }

  /* --- Инициализация ---------------------------------------------------- */

  function parseCode() {
    var match = window.location.pathname.match(/\/trade\/([A-Za-z0-9_-]+)/);
    return match ? match[1].toUpperCase() : '';
  }

  function loadOffer() {
    api('/offer/' + encodeURIComponent(state.code))
      .then(function (offer) {
        if (offer.status === 'completed') {
          show('view-missing');
          return;
        }
        renderOffer(offer);
        show('view-offer');
      })
      .catch(function (error) {
        show(error.status === 404 ? 'view-missing' : 'view-missing');
      });
  }

  function boot() {
    try {
      var saved = localStorage.getItem(LANG_KEY);
      if (saved && DICT[saved]) lang = saved;
    } catch (e) {}
    applyStatic();

    var buttons = document.querySelectorAll('#lang-switch button');
    for (var i = 0; i < buttons.length; i++) {
      buttons[i].addEventListener('click', function () {
        setLang(this.getAttribute('data-lang'));
      });
    }

    state.code = parseCode();
    if (!state.code) {
      show('view-missing');
      return;
    }

    Promise.all([
      api('/config').catch(function () { return { enabled: true }; }),
      api('/offer/' + encodeURIComponent(state.code)).catch(function (e) {
        return { __error: e };
      })
    ]).then(function (results) {
      state.config = results[0];
      var offer = results[1];

      if (offer && offer.__error) {
        show('view-missing');
        return;
      }
      if (state.config && state.config.enabled === false) {
        renderOffer(offer);
        show('view-disabled');
        return;
      }
      renderOffer(offer);
      // Покупатель держит резерв и просто перезагрузил страницу — сразу
      // показываем экран оплаты. Иначе он видел бы «занято» и терял
      // адрес с кодом, хотя резерв ещё жив.
      if (offer.reservedByYou && offer.payoutAddress) {
        state.loggedIn = true;
        renderPay({
          amountNano: offer.amountNano,
          priceNano: offer.priceNano,
          payoutAddress: offer.payoutAddress,
          comment: offer.comment || offer.code,
          payload: offer.payload,
          reservedUntil: offer.reservedUntil
        });
        show('view-pay');
        return;
      }
      show('view-offer');
    });

    document.getElementById('btn-buy').addEventListener('click', function () {
      if (!state.loggedIn) {
        show('view-login');
        loadTelegramWidget();
        return;
      }
      reserve();
    });

    document.getElementById('btn-wallet').addEventListener('click', payWithWallet);
    walletButtonReady();
    document.getElementById('btn-paid').addEventListener('click', submitPayment);
    document.getElementById('btn-retry').addEventListener('click', function () {
      show('view-pay');
      submitPayment();
    });
    document.getElementById('btn-release').addEventListener('click', releaseReservation);

    var copyButtons = document.querySelectorAll('[data-copy]');
    for (var c = 0; c < copyButtons.length; c++) {
      copyButtons[c].addEventListener('click', function () {
        var target = document.getElementById(this.getAttribute('data-copy'));
        var text = target ? (target.textContent || '') : '';
        var button = this;
        var done = function () {
          button.textContent = t('action.copied');
          button.classList.add('done');
          setTimeout(function () {
            button.textContent = t('action.copy');
            button.classList.remove('done');
          }, 1600);
        };
        if (navigator.clipboard && navigator.clipboard.writeText) {
          navigator.clipboard.writeText(text).then(done).catch(done);
        } else {
          var range = document.createRange();
          range.selectNodeContents(target);
          var sel = window.getSelection();
          sel.removeAllRanges();
          sel.addRange(range);
          try { document.execCommand('copy'); } catch (e) {}
          done();
        }
      });
    }
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', boot);
  } else {
    boot();
  }
})();
