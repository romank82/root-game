/*
 * Проверка обучающего YouTube-плеера без браузера и без сети.
 *
 * Запуск: node deploy/check-tutorial-videos.mjs
 *
 * tutorial.js получает карту RU/EN/ZH из публичного API. В тесте fetch
 * подменён готовым ответом; проверяем, что iframe и ссылка меняются при
 * смене языка, а при отсутствии ролика секция и пункт меню скрываются.
 */
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import vm from 'node:vm';

const ROOT = path.join(path.dirname(fileURLToPath(import.meta.url)), '..');
const source = fs.readFileSync(path.join(ROOT, 'site', 'tutorial.js'), 'utf8');

let failures = 0;
const check = (condition, message) => {
  if (condition) console.log(`  OK   ${message}`);
  else {
    console.log(`  FAIL ${message}`);
    failures += 1;
  }
};

function element() {
  const attrs = new Map();
  return {
    hidden: true,
    getAttribute(name) { return attrs.has(name) ? attrs.get(name) : null; },
    setAttribute(name, value) { attrs.set(name, String(value)); },
  };
}

const videos = {
  ru: {
    videoId: 'ruAbCdEfGh1',
    url: 'https://www.youtube.com/watch?v=ruAbCdEfGh1',
    embedUrl: 'https://www.youtube-nocookie.com/embed/ruAbCdEfGh1?rel=0',
  },
  en: {
    videoId: 'enIjKlMnOp2',
    url: 'https://www.youtube.com/watch?v=enIjKlMnOp2',
    embedUrl: 'https://www.youtube-nocookie.com/embed/enIjKlMnOp2?rel=0',
  },
  zh: {
    videoId: 'zhQrStUvWx3',
    url: 'https://www.youtube.com/watch?v=zhQrStUvWx3',
    embedUrl: 'https://www.youtube-nocookie.com/embed/zhQrStUvWx3?rel=0',
  },
};

function mount(fetchImpl) {
  const nodes = {
    tutorial: element(),
    'tutorial-player': element(),
    'tutorial-youtube-link': element(),
    'nav-tutorial': element(),
  };
  const listeners = {};
  const document = {
    documentElement: { lang: 'ru' },
    getElementById(id) { return nodes[id] || null; },
    addEventListener(name, fn) { (listeners[name] ||= []).push(fn); },
  };
  vm.runInNewContext(source, { document, fetch: fetchImpl, console });
  return { nodes, listeners, document };
}

const flush = async () => {
  await new Promise((resolve) => setImmediate(resolve));
  await new Promise((resolve) => setImmediate(resolve));
};

const api = (payload) => () => Promise.resolve({
  ok: true, status: 200, json: () => Promise.resolve(payload),
});
const emitLanguage = (loaded, lang) => {
  loaded.document.documentElement.lang = lang;
  for (const listener of loaded.listeners['chimera:lang'] || []) listener({ detail: lang });
};

console.log('=== tutorial.js: выбор ролика по языку ===');
const loaded = mount(api(videos));
await flush();
check(loaded.nodes.tutorial.hidden === false, 'RU: секция показана после загрузки карты');
check(loaded.nodes['nav-tutorial'].hidden === false, 'RU: ссылка навигации показана');
check(
  loaded.nodes['tutorial-player'].getAttribute('src') === videos.ru.embedUrl,
  'RU: iframe получил youtube-nocookie embed URL',
);
check(loaded.nodes['tutorial-youtube-link'].getAttribute('href') === videos.ru.url, 'RU: ссылка ведёт на нужный watch URL');

emitLanguage(loaded, 'en');
check(
  loaded.nodes['tutorial-player'].getAttribute('src') === videos.en.embedUrl,
  'EN: переключение языка подменило ролик',
);
check(loaded.nodes['tutorial-youtube-link'].getAttribute('href') === videos.en.url, 'EN: ссылка сменилась вместе с языком');
emitLanguage(loaded, 'zh-CN');
check(
  loaded.nodes['tutorial-player'].getAttribute('src') === videos.zh.embedUrl,
  'ZH: документ с lang=zh-CN получает китайский ролик',
);

videos.zh = null;
emitLanguage(loaded, 'zh');
check(loaded.nodes.tutorial.hidden === true, 'нет ZH-ролика: секция скрыта');
check(loaded.nodes['nav-tutorial'].hidden === true, 'нет ZH-ролика: пункт меню скрыт');
check(
  loaded.nodes['tutorial-player'].getAttribute('src') === 'about:blank',
  'нет ZH-ролика: старый iframe не продолжает играть',
);
videos.zh = {
  videoId: 'zhQrStUvWx3',
  url: 'https://www.youtube.com/watch?v=zhQrStUvWx3',
  embedUrl: 'https://www.youtube-nocookie.com/embed/zhQrStUvWx3?rel=0',
};

console.log('\n=== ошибка API ===');
const failed = mount(() => Promise.reject(new Error('offline')));
await flush();
check(failed.nodes.tutorial.hidden === true, 'при ошибке загрузки секция остаётся скрытой');
check(failed.nodes['tutorial-player'].getAttribute('src') === null, 'при ошибке iframe не создаёт внешний запрос');

console.log('\n=== статическая обвязка ===');
const index = fs.readFileSync(path.join(ROOT, 'site', 'index.html'), 'utf8');
const i18n = fs.readFileSync(path.join(ROOT, 'site', 'i18n.js'), 'utf8');
const nginx = fs.readFileSync(path.join(ROOT, 'deploy', 'nginx.conf'), 'utf8');
const deploy = fs.readFileSync(path.join(ROOT, 'deploy', 'deploy.sh'), 'utf8');
check(index.includes('<script src="/tutorial.js" defer></script>'), 'index.html подключает tutorial.js');
check(index.includes('id="tutorial-player"') && index.includes('id="tutorial-youtube-link"'), 'index.html содержит плеер и ссылку');
check(i18n.includes("dispatchEvent(new CustomEvent('chimera:lang'"), 'i18n.js сообщает о смене языка');
check(
  /frame-src https:\/\/www\.youtube-nocookie\.com https:\/\/www\.youtube\.com;/.test(nginx),
  'CSP сайта разрешает только YouTube как frame-src',
);
check(nginx.includes('location = /tutorial.js'), 'nginx отдаёт tutorial.js с no-cache');
check(deploy.includes('site/i18n.js site/tutorial.js'), 'deploy.sh копирует tutorial.js на сайт');

console.log('');
if (failures > 0) {
  console.log(`ПРОВАЛЕНО: ${failures}`);
  process.exit(1);
}
console.log('Обучающий плеер согласован.');
