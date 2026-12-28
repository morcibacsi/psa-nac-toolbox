'use strict';

// The translations: the shipped files against the texts in the sources (lang.cjs), and the built
// page choosing and showing them.
const assert = require('node:assert/strict');
const test = require('node:test');
const fs = require('node:fs');
const path = require('node:path');
const {JSDOM} = require('jsdom');
const fakeServer = require('./fake-server.cjs');
const lang = require('../lang.cjs');

const page = fs.readFileSync(path.join(__dirname, '../dist/nac-page.js'), 'utf8');
const FILES = {};
lang.languages().forEach(code => { FILES[code] = JSON.parse(fs.readFileSync(lang.fileOf(code), 'utf8')); });

test('The shipped translations fit the texts in the sources', () => {
    assert.deepEqual(Object.keys(FILES).filter(code => ['hu', 'pl', 'ru'].includes(code)).sort(), ['hu', 'pl', 'ru']);
    Object.keys(FILES).forEach(code => {
        const {missing, unused, wrong} = lang.check(code);
        if (missing.length) { console.log(code + ': ' + missing.length + ' texts still in English (npm run lang)'); }
        assert.deepEqual({unused, wrong}, {unused: [], wrong: []}, code + ': run npm run lang -- ' + code);
    });
});

test('The page uses the NAC font that has the letters of the translations', () => {
    // the NAC's sans-serif leaves ő, ę and Cyrillic out (docs/research/NAC_BROWSER.md)
    assert.equal((page.match(/font:18px Peugeot,sans-serif/g) || []).length, 2);
    assert.doesNotMatch(page, /font:18px sans-serif/);
});

test('Plural forms and missing texts', async () => {
    const {t, tn, setLanguage} = await import('../src/i18n.js');
    const files = n => tn(n, '{n} file', '{n} files');
    assert.deepEqual([files(1), files(2)], ['1 file', '2 files']);
    setLanguage('pl', FILES.pl);
    assert.deepEqual([1, 2, 5, 12, 22, 25, 112].map(files),
        ['1 plik', '2 pliki', '5 plików', '12 plików', '22 pliki', '25 plików', '112 plików']);
    setLanguage('ru', FILES.ru);
    assert.deepEqual([1, 3, 5, 11, 21, 104].map(files),
        ['1 файл', '3 файла', '5 файлов', '11 файлов', '21 файл', '104 файла']);
    setLanguage('hu', FILES.hu);
    assert.deepEqual([1, 5].map(files), ['1 fájl', '5 fájl']);
    setLanguage('uk', {texts: {Off: '', On: 'Увімк.', '{n} files': ['']}});
    assert.deepEqual([t('Off'), t('On'), t('constructor'), files(2)], ['Off', 'Увімк.', 'constructor', '2 files']);
    assert.equal(setLanguage('uk', {texts: 'x'}), false);
    assert.equal(t('On'), 'On');
});

const service = language => ({app: 'appserver', version: '3', running: true, title: 'App service', apply: 'reload', settings: [
    {key: 'PHONE', type: 'bool', label: 'Open this page from a phone', default: false, value: false}].concat(language ? [
    {key: 'LANGUAGE', type: 'enum', label: 'Language of this page', choices: ['auto', 'en', 'hu', 'pl', 'ru'],
        default: 'auto', value: language}] : [])});
const limits = () => ({app: 'speedlimit', version: '2', running: null, title: 'Speed limits', apply: 'reload', settings: [
    {key: 'ENABLED', type: 'bool', label: 'Speed limits from OpenStreetMap', default: false, value: true},
    {key: 'STATE', type: 'status', label: 'Now', value: '50 km/h from the map: Fő utca'}]});

async function open(language, agent, options) {
    const dom = new JSDOM('<!DOCTYPE html><html><body></body></html>', {runScripts: 'outside-only', pretendToBeVisual: true});
    const w = dom.window;
    Object.defineProperty(w.navigator, 'userAgent', {value: agent});
    Object.defineProperty(w.navigator, 'language', {value: 'pl-PL'});
    const server = fakeServer(w, {api: 1, apps: [service(language), limits()], log: [],
        language: options && options.nac});
    server.languages = options && options.languages || FILES;
    w.NacPageManual = true;
    w.eval('delete Object.assign; delete Array.prototype.find; delete Array.prototype.includes;');
    w.eval(page);
    const stop = w.NacPage.start(w.document.body, {onClose: () => {}});
    const $ = selector => w.document.querySelector(selector);
    async function until(check, label) {
        for (let i = 0; i < 100; i++) {
            if (check()) { return; }
            await new Promise(resolve => setTimeout(resolve, 20));
        }
        assert.fail('Timed out waiting for ' + label);
    }
    async function tap(selector) { await until(() => $(selector), selector); $(selector).click(); }
    await until(() => $('.np-tiles'), 'the tiles');
    return {w, server, $, stop, until, tap, asked: () => server.requests.filter(r => r.path === 'language.json').map(r => r.data.lang)};
}
const settingsButton = t => t.$('.st-acts button:last-child').textContent;

test('Automatic follows the NAC browser\'s language, else the phone\'s; English without a translation', async () => {
    for (const [agent, asked, text] of [['LANG:hu-HU', ['hu'], 'Beállítások'], ['LANG:ru-RU', ['ru'], 'Настройки'],
        ['LANG:en-GB', [], 'Settings'], ['LANG:de-DE', [], 'Settings'], ['Mozilla/5.0 (Android)', ['pl'], 'Ustawienia']]) {
        const t = await open('auto', agent);
        assert.deepEqual(t.asked(), asked, agent);
        assert.equal(settingsButton(t), text, agent);
        t.stop();
    }
});

test('Automatic takes the NAC\'s language from the App service, not from the user agent; a phone keeps its own', async () => {
    // a NAC set to Hungarian had the user agent LANG:bg-BG
    for (const [agent, nac, asked, text] of [['LANG:bg-BG', 'hu', ['hu'], 'Beállítások'], ['LANG:hu-HU', 'en', [], 'Settings'],
        ['LANG:hu-HU', 'de', [], 'Settings'], ['Mozilla/5.0 (Android)', 'hu', ['pl'], 'Ustawienia']]) {
        const t = await open('auto', agent, {nac});
        assert.deepEqual(t.asked(), asked, agent + ' ' + nac);
        assert.equal(settingsButton(t), text, agent + ' ' + nac);
        t.stop();
    }
    const t = await open('pl', 'LANG:bg-BG', {nac: 'hu'});
    assert.deepEqual(t.asked(), ['pl']);
    t.stop();
});

test('An App service without the setting or the file leaves the page in English', async () => {
    let t = await open('', 'LANG:hu-HU');
    assert.deepEqual([t.asked().length, settingsButton(t)], [0, 'Settings']);
    t.stop();
    t = await open('auto', 'LANG:hu-HU', {languages: {}});
    assert.deepEqual([t.asked().length, settingsButton(t)], [1, 'Settings']);
    t.stop();
});

test('The language is chosen under Settings, and Apply changes the page at once', async () => {
    const t = await open('auto', 'LANG:en-GB');
    await t.tap('[data-key="appserver"]');
    await t.until(() => t.$('[data-path="PHONE"]'), 'App service');
    assert.equal(t.$('[data-path="LANGUAGE"]'), null);
    await t.tap('.st-back');
    await t.tap('.st-acts button:last-child');
    await t.until(() => t.$('[data-path="LANGUAGE"]'), 'the language row');
    assert.equal(t.$('[data-path="LANGUAGE"] .st-pick').textContent, 'Automatic');
    await t.tap('[data-path="LANGUAGE"] .st-pick');
    await t.until(() => t.$('.st-opt'), 'the choices');
    const options = Array.from(t.w.document.querySelectorAll('.st-opt'));
    assert.deepEqual(options.map(o => o.textContent), ['Automatic', 'English', 'Magyar', 'Polski', 'Русский']);
    options[2].click();
    await t.tap('.st-acts .st-primary');
    await t.until(() => t.$('.st-title').textContent === 'Beállítások', 'Hungarian');
    assert.deepEqual(t.server.requests.filter(r => r.method === 'POST').map(r => r.data),
        [{app: 'appserver', key: 'LANGUAGE', value: 'hu'}]);
    assert.equal(t.$('[data-testid="np-status"]').textContent, 'Módosítások mentve');
    assert.match(t.$('.nac-app').textContent, /content:"Vissza"/);
    await t.tap('.st-back');
    await t.tap('[data-key="speedlimit"]');
    await t.until(() => t.$('[data-status="STATE"]'), 'the speed limits');
    assert.equal(t.$('[data-status="STATE"]').textContent, 'Most50 km/h a térképről: Fő utca');
    assert.equal(t.$('.np-sign text').textContent, '50');
    t.stop();
});
