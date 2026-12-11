/* Превью заявок на главной: четыре реальные заявки под секцией торговли.
 *
 * Отдельный файл, а не инлайн: CSP сайта запрещает inline JS.
 *
 * Зачем: абзац текста не показывает, что рынок живой. Миниатюра реальных
 * заявок показывает. Если торговля выключена или заявок нет — блок остаётся
 * скрытым, секция работает как обычный призыв с кнопкой.
 *
 * Ошибки гасим молча: это украшение, а не функция. Если запрос не прошёл,
 * страница не должна показывать битую секцию.
 */
(function () {
  'use strict';

  var API = '/api/v1/trade/board?limit=4&sort=price_asc';
  var MAX = 4;

  function formatRoot(nano) {
    if (typeof nano !== 'number' || !isFinite(nano)) return '';
    // Компактно: 1000, 250.5 — на превью места мало.
    return nano.toFixed(2).replace(/\.?0+$/, '').replace(/\B(?=(\d{3})+(?!\d))/g, ' ');
  }

  function formatTon(value) {
    if (typeof value !== 'number' || !isFinite(value)) return '';
    return value.toFixed(4).replace(/\.?0+$/, '');
  }

  function render(offers) {
    var box = document.getElementById('trade-preview');
    if (!box || !offers.length) return;

    box.innerHTML = '';
    offers.slice(0, MAX).forEach(function (offer) {
      var link = document.createElement('a');
      link.href = '/trade/' + encodeURIComponent(offer.code);

      var amount = document.createElement('span');
      amount.className = 'pv-amount';
      amount.textContent = formatRoot(offer.amountRoot) + ' ROOT';

      var price = document.createElement('span');
      price.className = 'pv-price';
      price.textContent = formatTon(offer.priceTon) + ' TON';

      link.appendChild(amount);
      link.appendChild(price);
      box.appendChild(link);
    });

    box.hidden = false;
  }

  function load() {
    if (!window.fetch) return;
    fetch(API, { credentials: 'same-origin' })
      .then(function (response) {
        if (!response.ok) throw new Error('HTTP ' + response.status);
        return response.json();
      })
      .then(function (data) {
        if (data && data.enabled && data.offers && data.offers.length) {
          render(data.offers);
        }
      })
      .catch(function () {
        // Секция остаётся без превью — это нормальный вид.
      });
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', load);
  } else {
    load();
  }
})();
