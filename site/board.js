/* Доска заявок: список того, что продаётся, с поиском и сортировкой.
 *
 * Отдельный файл, а не инлайн: CSP сайта запрещает inline JS
 * (script-src 'self'). Своя политика не нужна — доска не грузит ничего
 * внешнего, в отличие от страницы оплаты с telegram.org.
 *
 * Доступна без входа. «Купить» ведёт на /trade/<код>, где покупатель уже
 * входит через Telegram и платит.
 */
(function () {
  'use strict';

  var API = '/api/v1/trade/board';
  var LANG_KEY = 'chimera.lang';
  var PAGE_SIZE = 20;

  /* --- Тексты ------------------------------------------------------------
   * Свой словарь, как у страницы оплаты: почти весь текст динамический
   * (суммы, имена, счётчики), и data-i18n для этого не подходит. Ключ
   * localStorage тот же, поэтому язык переезжает с сайта и обратно.
   */
  var DICT = {
    ru: {
      'nav.play': 'Открыть игру',
      'board.title': 'Торговля ROOT',
      'board.lead': 'Игроки продают ROOT за TON напрямую друг другу. ROOT уже заморожен у продавца, платёж проверяется в блокчейне — сервер деньги не держит.',
      'board.note': 'Покупатель платит напрямую на адрес продавца. ROOT зачисляются после подтверждения перевода в сети TON. <a href="/terms">Условия</a>',
      'control.search': 'Поиск по продавцу',
      'control.searchPlaceholder': 'Имя или ник',
      'control.sort': 'Сортировка',
      'sort.newest': 'Свежие',
      'sort.priceAsc': 'Дешевле за ROOT',
      'sort.priceDesc': 'Дороже за ROOT',
      'sort.amountDesc': 'Крупные лоты',
      'state.loading': 'Загружаем заявки…',
      'state.disabledTitle': 'Торговля пока закрыта',
      'state.disabledText': 'Продажа ROOT между игроками временно недоступна. Мы откроем её, когда закончим проверку правил.',
      'state.emptyTitle': 'Заявок пока нет',
      'state.emptyText': 'Никто ещё не выставил ROOT на продажу. Зайдите в игру и создайте заявку первым — или загляните позже.',
      'state.notFoundTitle': 'Ничего не найдено',
      'state.notFoundText': 'По этому запросу заявок нет. Попробуйте другое имя продавца или сбросьте поиск.',
      'state.errorTitle': 'Не удалось загрузить',
      'state.errorText': 'Сервер не ответил. Проверьте соединение и попробуйте снова.',
      'action.reset': 'Сбросить поиск',
      'action.retry': 'Повторить',
      'action.buy': 'Купить',
      'pager.prev': 'Назад',
      'pager.next': 'Дальше',
      'lot.unit': 'ROOT',
      'lot.rate': '{{price}} TON за ROOT',
      'lot.seller': 'Продавец: {{name}}',
      'lot.rep': 'Продано: {{sold}} · Отменено: {{cancelled}}',
      'lot.repNew': 'Новый продавец',
      'lot.left': 'до {{when}}',
      'count.one': '{{count}} заявка',
      'count.few': '{{count}} заявки',
      'count.many': '{{count}} заявок'
    },
    en: {
      'nav.play': 'Open game',
      'board.title': 'ROOT trading',
      'board.lead': 'Players sell ROOT for TON directly to each other. ROOT is already locked by the seller, and the payment is verified on-chain — the server holds no money.',
      'board.note': 'The buyer pays directly to the seller’s address. ROOT is credited after the TON transfer is confirmed. <a href="/terms">Terms</a>',
      'control.search': 'Search by seller',
      'control.searchPlaceholder': 'Name or nickname',
      'control.sort': 'Sort',
      'sort.newest': 'Newest',
      'sort.priceAsc': 'Cheapest per ROOT',
      'sort.priceDesc': 'Most expensive per ROOT',
      'sort.amountDesc': 'Largest lots',
      'state.loading': 'Loading offers…',
      'state.disabledTitle': 'Trading is closed for now',
      'state.disabledText': 'Selling ROOT between players is temporarily unavailable. We will open it once the rules review is done.',
      'state.emptyTitle': 'No offers yet',
      'state.emptyText': 'Nobody has listed ROOT for sale yet. Open the game and create the first offer — or check back later.',
      'state.notFoundTitle': 'Nothing found',
      'state.notFoundText': 'No offers match this search. Try another seller name or reset the search.',
      'state.errorTitle': 'Failed to load',
      'state.errorText': 'The server did not respond. Check your connection and try again.',
      'action.reset': 'Reset search',
      'action.retry': 'Retry',
      'action.buy': 'Buy',
      'pager.prev': 'Back',
      'pager.next': 'Next',
      'lot.unit': 'ROOT',
      'lot.rate': '{{price}} TON per ROOT',
      'lot.seller': 'Seller: {{name}}',
      'lot.rep': 'Sold: {{sold}} · Cancelled: {{cancelled}}',
      'lot.repNew': 'New seller',
      'lot.left': 'ends {{when}}',
      'count.one': '{{count}} offer',
      'count.few': '{{count}} offers',
      'count.many': '{{count}} offers'
    },
    zh: {
      'nav.play': '打开游戏',
      'board.title': 'ROOT 交易',
      'board.lead': '玩家之间直接用 TON 买卖 ROOT。ROOT 已由卖家锁定，付款在链上核对——服务器不持有资金。',
      'board.note': '买家直接付款到卖家地址。TON 转账确认后 ROOT 才会到账。<a href="/terms">条款</a>',
      'control.search': '按卖家搜索',
      'control.searchPlaceholder': '名字或昵称',
      'control.sort': '排序',
      'sort.newest': '最新',
      'sort.priceAsc': '每 ROOT 最便宜',
      'sort.priceDesc': '每 ROOT 最贵',
      'sort.amountDesc': '大额挂单',
      'state.loading': '正在加载挂单…',
      'state.disabledTitle': '交易暂时关闭',
      'state.disabledText': '玩家之间的 ROOT 出售暂时不可用。规则审核完成后我们会开放。',
      'state.emptyTitle': '暂无挂单',
      'state.emptyText': '还没有人挂出 ROOT。打开游戏成为第一个挂单者，或稍后再来。',
      'state.notFoundTitle': '没有找到',
      'state.notFoundText': '没有符合该搜索的挂单。请换一个卖家名字或重置搜索。',
      'state.errorTitle': '加载失败',
      'state.errorText': '服务器没有响应。请检查网络后重试。',
      'action.reset': '重置搜索',
      'action.retry': '重试',
      'action.buy': '购买',
      'pager.prev': '上一页',
      'pager.next': '下一页',
      'lot.unit': 'ROOT',
      'lot.rate': '每 ROOT {{price}} TON',
      'lot.seller': '卖家：{{name}}',
      'lot.rep': '已售：{{sold}} · 已取消：{{cancelled}}',
      'lot.repNew': '新卖家',
      'lot.left': '截止 {{when}}',
      'count.one': '{{count}} 个挂单',
      'count.few': '{{count}} 个挂单',
      'count.many': '{{count}} 个挂单'
    }
  };

  var state = {
    lang: 'ru',
    offers: [],
    total: 0,
    offset: 0,
    sort: 'newest',
    query: '',
    loading: false
  };

  /* --- Язык -------------------------------------------------------------- */

  function detectLang() {
    var saved = null;
    try { saved = localStorage.getItem(LANG_KEY); } catch (e) { /* приватный режим */ }
    if (saved && DICT[saved]) return saved;
    var nav = (navigator.language || 'ru').slice(0, 2).toLowerCase();
    return DICT[nav] ? nav : 'ru';
  }

  function t(key, vars) {
    var dict = DICT[state.lang] || DICT.ru;
    var text = dict[key];
    if (text === undefined) {
      // Не подставляем сам ключ в интерфейс: лучше пустая строка, чем
      // «board.xxx» на экране. В консоль — чтобы заметить при разработке.
      if (window.console) console.warn('[board] нет перевода:', key);
      return '';
    }
    if (!vars) return text;
    return text.replace(/\{\{(\w+)\}\}/g, function (match, name) {
      return vars[name] !== undefined ? String(vars[name]) : match;
    });
  }

  function applyStatic() {
    document.documentElement.lang = state.lang;
    document.querySelectorAll('[data-i18n]').forEach(function (node) {
      node.textContent = t(node.getAttribute('data-i18n'));
    });
    document.querySelectorAll('[data-i18n-html]').forEach(function (node) {
      node.innerHTML = t(node.getAttribute('data-i18n-html'));
    });
    document.querySelectorAll('[data-i18n-placeholder]').forEach(function (node) {
      node.setAttribute('placeholder', t(node.getAttribute('data-i18n-placeholder')));
    });
    document.querySelectorAll('#lang-switch button').forEach(function (button) {
      button.setAttribute(
        'aria-pressed',
        button.getAttribute('data-lang') === state.lang ? 'true' : 'false'
      );
    });
  }

  function setLang(lang) {
    if (!DICT[lang]) return;
    state.lang = lang;
    try { localStorage.setItem(LANG_KEY, lang); } catch (e) { /* приватный режим */ }
    applyStatic();
    render();
  }

  /* --- Форматирование ---------------------------------------------------- */

  function formatRoot(nano) {
    if (typeof nano !== 'number' || !isFinite(nano)) return '—';
    // До 8 знаков, но без хвостовых нулей: 100, а не 100.00000000.
    var text = nano.toFixed(8).replace(/\.?0+$/, '');
    return text.replace(/\B(?=(\d{3})+(?!\d))/g, ' ');
  }

  function formatTon(value) {
    if (typeof value !== 'number' || !isFinite(value)) return '—';
    return value.toFixed(4).replace(/\.?0+$/, '');
  }

  function formatRate(value) {
    if (typeof value !== 'number' || !isFinite(value)) return '—';
    // Цена за ROOT мелкая: 0.025. Нужны значащие цифры, а не 0.03.
    if (value >= 1) return value.toFixed(3).replace(/\.?0+$/, '');
    return value.toPrecision(3).replace(/\.?0+$/, '');
  }

  function plural(count) {
    // Русский: 1 заявка, 2 заявки, 5 заявок. Для en/zh хватает одной формы,
    // но ключи всё равно разные — так проще править переводы.
    if (state.lang !== 'ru') {
      return count === 1 ? t('count.one', { count: count })
                         : t('count.few', { count: count });
    }
    var mod10 = count % 10;
    var mod100 = count % 100;
    if (mod10 === 1 && mod100 !== 11) return t('count.one', { count: count });
    if (mod10 >= 2 && mod10 <= 4 && (mod100 < 12 || mod100 > 14)) {
      return t('count.few', { count: count });
    }
    return t('count.many', { count: count });
  }

  function formatLeft(iso) {
    if (!iso) return '';
    var when = new Date(iso);
    if (isNaN(when.getTime())) return '';
    var ms = when.getTime() - Date.now();
    if (ms <= 0) return '';
    var hours = Math.floor(ms / 3600000);
    if (hours >= 1) return hours + ' ч';
    var minutes = Math.max(1, Math.floor(ms / 60000));
    return minutes + ' мин';
  }

  /* --- Сеть -------------------------------------------------------------- */

  function load() {
    if (state.loading) return;
    state.loading = true;

    var params = new URLSearchParams();
    params.set('limit', String(PAGE_SIZE));
    params.set('offset', String(state.offset));
    params.set('sort', state.sort);
    if (state.query) params.set('q', state.query);

    fetch(API + '?' + params.toString(), { credentials: 'same-origin' })
      .then(function (response) {
        if (!response.ok) throw new Error('HTTP ' + response.status);
        return response.json();
      })
      .then(function (data) {
        state.loading = false;
        state.offers = data.offers || [];
        state.total = data.total || 0;

        if (data.enabled === false) {
          show('view-disabled');
          return;
        }
        if (state.offers.length === 0) {
          show(state.query ? 'view-notfound' : 'view-empty');
          return;
        }
        show('view-board');
        render();
      })
      .catch(function () {
        state.loading = false;
        show('view-error');
      });
  }

  function show(viewId) {
    ['view-loading', 'view-disabled', 'view-board', 'view-empty',
     'view-notfound', 'view-error'].forEach(function (id) {
      var node = document.getElementById(id);
      if (!node) return;
      node.classList.toggle('hidden', id !== viewId);
    });
  }

  /* --- Отрисовка --------------------------------------------------------- */

  function render() {
    if (state.offers.length === 0) return;

    var countNode = document.getElementById('count');
    if (countNode) {
      var shown = state.offers.length;
      countNode.textContent = state.total > shown
        ? plural(state.total) + ' · ' + (state.offset + 1) + '–' + (state.offset + shown)
        : plural(state.total);
    }

    var list = document.getElementById('lots');
    if (!list) return;
    list.innerHTML = '';

    state.offers.forEach(function (offer) {
      list.appendChild(buildLot(offer));
    });

    var pager = document.getElementById('pager');
    if (pager) {
      var hasPrev = state.offset > 0;
      var hasNext = state.offset + state.offers.length < state.total;
      pager.classList.toggle('hidden', !hasPrev && !hasNext);
      document.getElementById('prev').disabled = !hasPrev;
      document.getElementById('next').disabled = !hasNext;
    }
  }

  function buildLot(offer) {
    var lot = document.createElement('article');
    lot.className = 'lot';

    // Колонка 1: сумма. Крупно, единица под ней — так сумма читается
    // первой, а не теряется в строке.
    var amountBox = document.createElement('div');
    var amountValue = document.createElement('div');
    amountValue.className = 'lot-amount';
    amountValue.textContent = formatRoot(offer.amountRoot);
    amountBox.appendChild(amountValue);
    var unit = document.createElement('span');
    unit.className = 'lot-unit';
    unit.textContent = t('lot.unit');
    amountBox.appendChild(unit);
    lot.appendChild(amountBox);

    // Колонка 2: продавец, репутация, срок. Три строки, а не одна длинная:
    // в одну строку они сливаются и читаются как сплошной текст.
    var meta = document.createElement('div');
    meta.className = 'lot-meta';

    var seller = document.createElement('div');
    seller.className = 'lot-seller';
    seller.textContent = offer.sellerName || '—';
    meta.appendChild(seller);

    var rep = document.createElement('div');
    rep.className = 'lot-rep';
    var stats = offer.seller || {};
    var sold = stats.soldCount || 0;
    var cancelled = stats.cancelledCount || 0;
    // «Новый продавец» вместо нулей: ноль сделок ничего не говорит,
    // а подпись объясняет, почему репутации нет.
    rep.textContent = sold === 0
      ? t('lot.repNew')
      : t('lot.rep', { sold: sold, cancelled: cancelled });
    meta.appendChild(rep);

    var left = formatLeft(offer.expiresAt);
    if (left) {
      var leftNode = document.createElement('div');
      leftNode.className = 'lot-left';
      leftNode.textContent = t('lot.left', { when: left });
      meta.appendChild(leftNode);
    }
    lot.appendChild(meta);

    // Колонка 3: цена за лот, цена за ROOT, кнопка. Прижато вправо —
    // колонка цен выравнивается между строками.
    var action = document.createElement('div');
    action.className = 'lot-action';

    var price = document.createElement('div');
    price.className = 'lot-price';
    price.textContent = formatTon(offer.priceTon) + ' TON';
    action.appendChild(price);

    if (typeof offer.pricePerRoot === 'number') {
      var rate = document.createElement('div');
      rate.className = 'lot-rate';
      rate.textContent = t('lot.rate', { price: formatRate(offer.pricePerRoot) });
      action.appendChild(rate);
    }

    var link = document.createElement('a');
    link.className = 'btn-compact';
    link.href = '/trade/' + encodeURIComponent(offer.code);
    link.textContent = t('action.buy');
    action.appendChild(link);

    lot.appendChild(action);
    return lot;
  }

  /* --- События ----------------------------------------------------------- */

  function debounce(fn, delay) {
    var timer = null;
    return function () {
      var args = arguments;
      if (timer) clearTimeout(timer);
      timer = setTimeout(function () { fn.apply(null, args); }, delay);
    };
  }

  function init() {
    state.lang = detectLang();
    applyStatic();

    document.querySelectorAll('#lang-switch button').forEach(function (button) {
      button.addEventListener('click', function () {
        setLang(button.getAttribute('data-lang'));
      });
    });

    var search = document.getElementById('search');
    if (search) {
      search.addEventListener('input', debounce(function () {
        state.query = search.value.trim();
        state.offset = 0;
        load();
      }, 350));
    }

    var sort = document.getElementById('sort');
    if (sort) {
      sort.addEventListener('change', function () {
        state.sort = sort.value;
        state.offset = 0;
        load();
      });
    }

    var prev = document.getElementById('prev');
    if (prev) {
      prev.addEventListener('click', function () {
        state.offset = Math.max(0, state.offset - PAGE_SIZE);
        load();
      });
    }

    var next = document.getElementById('next');
    if (next) {
      next.addEventListener('click', function () {
        state.offset += PAGE_SIZE;
        load();
      });
    }

    var reset = document.getElementById('reset');
    if (reset) {
      reset.addEventListener('click', function () {
        state.query = '';
        state.offset = 0;
        if (search) search.value = '';
        load();
      });
    }

    var retry = document.getElementById('retry');
    if (retry) {
      retry.addEventListener('click', function () {
        show('view-loading');
        load();
      });
    }

    load();
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
