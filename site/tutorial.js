/*
 * CHIMERA — обучающий YouTube-ролик на языке страницы.
 *
 * Ссылки на RU / EN / ZH приходят из публичного API одного источника
 * (/api/v1/content/tutorial-videos). При переключении языка i18n.js
 * отправляет событие chimera:lang, и плеер сразу подменяет ролик.
 * Пока для языка нет ID, секция и ссылка в навигации скрыты.
 */
(function () {
  'use strict';

  var section = document.getElementById('tutorial');
  var frame = document.getElementById('tutorial-player');
  var link = document.getElementById('tutorial-youtube-link');
  var navLink = document.getElementById('nav-tutorial');
  if (!section || !frame || !link) return;

  var videos = null;

  function uiLanguage() {
    var tag = String(document.documentElement.lang || 'ru').toLowerCase();
    if (tag.indexOf('zh') === 0) return 'zh';
    if (tag.indexOf('en') === 0) return 'en';
    return 'ru';
  }

  function render() {
    var video = videos && videos[uiLanguage()];
    var available = !!(video && video.videoId && video.url && video.embedUrl);
    section.hidden = !available;
    if (navLink) navLink.hidden = !available;
    if (!available) {
      // Скрытый iframe всё ещё мог бы играть звук. Уводим его с ролика.
      if (frame.getAttribute('src') && frame.getAttribute('src') !== 'about:blank') {
        frame.setAttribute('src', 'about:blank');
      }
      return;
    }
    if (frame.getAttribute('src') !== video.embedUrl) {
      frame.setAttribute('src', video.embedUrl);
    }
    link.setAttribute('href', video.url);
  }

  function loadVideos() {
    fetch('/api/v1/content/tutorial-videos', {
      credentials: 'same-origin',
      cache: 'no-store',
      headers: { Accept: 'application/json' },
    })
      .then(function (response) {
        if (!response.ok) throw new Error('HTTP ' + response.status);
        return response.json();
      })
      .then(function (data) {
        videos = data && typeof data === 'object' ? data : null;
        render();
      })
      .catch(function () {
        videos = null;
        render();
      });
  }

  document.addEventListener('chimera:lang', render);
  loadVideos();
})();
