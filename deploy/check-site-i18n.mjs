/*
 * Проверка локализации статических страниц сайта.
 *
 * Зачем в репозитории, а не разово: страницы site/ правятся вручную, и
 * расхождение между HTML и словарём не видно глазом — страница просто
 * показывает русский текст в английской версии. Такое уже случалось с
 * i18n.js при правках переводов.
 *
 * Что ловится:
 *   1. data-i18n ставит textContent — если внутри элемента есть теги, они
 *      исчезнут после смены языка. У таких элементов вложенной разметки быть
 *      не должно, а значения в словаре — содержать HTML.
 *   2. data-i18n-html ставит innerHTML — значение обязано содержать разметку,
 *      и набор ссылок в нём должен совпадать со статичной разметкой
 *      (опечатка /term вместо /terms иначе проходит незамеченной).
 *   3. Каждый ключ есть во всех языках и не пустой.
 *   4. meta.<page>.title/desc есть для каждой страницы.
 *   5. currentPage() знает все страницы сайта, иначе title не переключится.
 *
 * Запуск: node deploy/check-site-i18n.mjs
 * Выход: 0 — всё согласовано, 1 — есть расхождения.
 */
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const SITE_DIR = path.join(HERE, '..', 'site');
const HTML_FILES = ['index.html', 'token.html', 'privacy.html', 'terms.html'];
const PAGES = ['index', 'token', 'privacy', 'terms'];

let failures = 0;
const fail = (message) => {
  console.log(`  FAIL ${message}`);
  failures += 1;
};
const ok = (message) => console.log(`  OK   ${message}`);

/** Достаём DICT из i18n.js: словарь замкнут в IIFE, поэтому дописываем возврат. */
function loadDictionary(source) {
  const sandbox = {
    document: {
      documentElement: {},
      querySelectorAll: () => [],
      querySelector: () => null,
      addEventListener: () => {},
    },
    window: { addEventListener: () => {} },
    navigator: { languages: ['ru'], language: 'ru' },
    localStorage: { getItem: () => null, setItem: () => {} },
    location: { pathname: '/' },
    console,
  };
  vm.createContext(sandbox);
  const patched = source.replace(
    /\}\)\(\);\s*$/,
    '  globalThis.__DICT__ = DICT;\n})();'
  );
  vm.runInContext(patched, sandbox);
  return sandbox.__DICT__;
}

/** Переводимые элементы страницы: вид атрибута, ключ и исходное содержимое. */
function collectElements(html) {
  const elements = [];
  const pattern = /<(\w+)([^>]*\bdata-i18n(?:-html)?="[^"]+"[^>]*)>([\s\S]*?)<\/\1>/g;
  for (const match of html.matchAll(pattern)) {
    const attributes = match[2];
    const inner = match[3];
    const rich = attributes.match(/data-i18n-html="([^"]+)"/);
    const plain = attributes.match(/data-i18n="([^"]+)"/);
    if (rich) elements.push({ kind: 'html', key: rich[1], inner });
    else if (plain) elements.push({ kind: 'text', key: plain[1], inner });
  }
  return elements;
}

const linksOf = (text) =>
  new Set([...text.matchAll(/href="([^"]+)"/g)].map((m) => m[1]));

const i18nSource = fs.readFileSync(path.join(SITE_DIR, 'i18n.js'), 'utf8');
const DICT = loadDictionary(i18nSource);
if (!DICT) {
  console.error('НЕ УДАЛОСЬ прочитать DICT из site/i18n.js');
  process.exit(1);
}
const languages = Object.keys(DICT);
console.log(`языки: ${languages.join(', ')}`);

const allUsed = new Set();

for (const file of HTML_FILES) {
  const html = fs.readFileSync(path.join(SITE_DIR, file), 'utf8');
  const elements = collectElements(html);
  console.log(`\n=== ${file}: ${elements.length} переводимых элементов ===`);

  const before = failures;
  for (const element of elements) {
    allUsed.add(element.key);
    const hasMarkup = /<[a-z]/i.test(element.inner);

    if (element.kind === 'text' && hasMarkup) {
      fail(
        `${file}: "${element.key}" на data-i18n, но внутри есть теги — ` +
          'они исчезнут после смены языка'
      );
    }
    if (element.kind === 'html' && !hasMarkup) {
      fail(
        `${file}: "${element.key}" на data-i18n-html, но внутри нет разметки — ` +
          'достаточно data-i18n'
      );
    }

    const expectedLinks = element.kind === 'html' ? linksOf(element.inner) : new Set();

    for (const language of languages) {
      const value = DICT[language][element.key];
      if (value == null) {
        fail(`${file}: ${language} не содержит "${element.key}"`);
        continue;
      }
      const text = String(value);
      if (text.trim() === '') {
        fail(`${file}: ${language} пустое значение "${element.key}"`);
        continue;
      }
      if (element.kind === 'text' && /<[a-z/]/i.test(text)) {
        fail(
          `${file}: ${language} "${element.key}" содержит теги, но элемент ` +
            'на data-i18n — теги покажутся как текст'
        );
      }
      if (element.kind === 'html') {
        const actual = linksOf(text);
        for (const href of expectedLinks) {
          if (!actual.has(href)) {
            fail(`${file}: ${language} "${element.key}" потеряла ссылку ${href}`);
          }
        }
        for (const href of actual) {
          if (!expectedLinks.has(href)) {
            fail(`${file}: ${language} "${element.key}" содержит лишнюю ссылку ${href}`);
          }
        }
      }
    }
  }
  if (failures === before) ok(`${elements.length} элементов согласованы во всех языках`);
}

console.log('\n=== meta-ключи ===');
const beforeMeta = failures;
for (const page of PAGES) {
  for (const language of languages) {
    for (const suffix of ['title', 'desc']) {
      if (!DICT[language][`meta.${page}.${suffix}`]) {
        fail(`${language}: нет "meta.${page}.${suffix}"`);
      }
    }
  }
}
if (failures === beforeMeta) ok('все страницы имеют title и desc во всех языках');

console.log('\n=== определение страницы ===');
const pageSource = i18nSource.match(/function currentPage\(\)[\s\S]*?\n  \}/);
if (!pageSource) {
  fail('currentPage не найдена в i18n.js');
} else {
  const body = pageSource[0];
  for (const page of PAGES) {
    const route = page === 'index' ? '/' : `/${page}`;
    if (page === 'index' || body.includes(route)) ok(`currentPage знает ${route}`);
    else fail(`currentPage НЕ знает ${route} — title не переключится`);
  }
}

console.log('\n=== ключи-сироты (в словаре, но не в HTML) ===');
const orphans = Object.keys(DICT.ru).filter(
  (key) => !key.startsWith('meta.') && !allUsed.has(key)
);
if (orphans.length === 0) ok('сирот нет');
else {
  console.log(`  ВНИМАНИЕ: ${orphans.length} не используются:`);
  for (const key of orphans) console.log(`    ${key}`);
}

console.log('');
if (failures > 0) {
  console.log(`ПРОВАЛЕНО: ${failures}`);
  process.exit(1);
}
console.log('Локализация согласована.');
