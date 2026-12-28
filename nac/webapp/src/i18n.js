// The page's language. The English text in the source is the key: t('Off') gives the
// translation from share/appserver/lang-<code>.json (nac/apps/appserver), or 'Off' itself when
// there is none. nac-appserver sends that file for GET language.json {lang}; it isn't built into
// the page, which the bridge app takes only up to 128 KiB. Adding a language: docs/guides/TRANSLATING.md.

let code = 'en';
let texts = {};

const has = (map, key) => Object.prototype.hasOwnProperty.call(map, key);

// {name} in a text stands for values.name.
function fill(text, values) {
    return values ? text.replace(/\{(\w+)\}/g, (all, name) => has(values, name) ? String(values[name]) : all) : text;
}

export function t(text, values) {
    return fill(has(texts, text) && typeof texts[text] === 'string' && texts[text] || text, values);
}

// Which of a language's plural forms goes with n, in the order of gettext's tables.
export function pluralForm(lang, n) {
    const tens = n % 10;
    const few = tens >= 2 && tens <= 4 && (n % 100 < 10 || n % 100 >= 20);
    switch (lang) {
    case 'hu': case 'tr': case 'ja': case 'ko': case 'zh': case 'vi': case 'fa': return 0;
    case 'pl': return n === 1 ? 0 : few ? 1 : 2;
    case 'ru': case 'uk': case 'sr': case 'hr': return tens === 1 && n % 100 !== 11 ? 0 : few ? 1 : 2;
    case 'cs': case 'sk': return n === 1 ? 0 : n >= 2 && n <= 4 ? 1 : 2;
    case 'ro': return n === 1 ? 0 : n === 0 || (n % 100 > 0 && n % 100 < 20) ? 1 : 2;
    case 'fr': case 'pt': return n > 1 ? 1 : 0;
    default: return n === 1 ? 0 : 1;
    }
}

// A text with a number, {n}. The translation, under the plural English text, is a list of forms.
export function tn(n, one, many) {
    const forms = has(texts, many) ? texts[many] : null;
    const form = Array.isArray(forms) && forms[Math.min(pluralForm(code, n), forms.length - 1)];
    return fill(typeof form === 'string' && form || (n === 1 ? one : many), {n});
}

// Marks a text for the translators where t() gets it from a variable later (lang.cjs collects both).
export function N(text) { return text; }

// The language files' data, or null for English. False when it isn't one.
export function setLanguage(lang, data) {
    const ok = !!data && typeof data === 'object' && !!data.texts && typeof data.texts === 'object';
    code = ok ? lang : 'en';
    texts = ok ? data.texts : {};
    return ok;
}

// The languages by their own names, for the choice in Settings: those the NAC itself has.
const NAMES = {
    ar: 'العربية', bg: 'Български', cs: 'Čeština', da: 'Dansk', de: 'Deutsch', el: 'Ελληνικά', en: 'English',
    es: 'Español', et: 'Eesti', fa: 'فارسی', fi: 'Suomi', fr: 'Français', he: 'עברית', hr: 'Hrvatski', hu: 'Magyar',
    it: 'Italiano', ja: '日本語', ko: '한국어', nl: 'Nederlands', no: 'Norsk', pl: 'Polski', pt: 'Português',
    ro: 'Română', ru: 'Русский', sk: 'Slovenčina', sr: 'Srpski', sv: 'Svenska', tr: 'Türkçe', uk: 'Українська',
    vi: 'Tiếng Việt', zh: '中文'
};
export function languageName(lang) {
    return lang === 'auto' ? t('Automatic') : has(NAMES, lang) ? NAMES[lang] : lang;
}

// The language shown now, 'en' also when there was no translation.
export function shownLanguage() { return code; }

// Calls onChange when the driver changes the NAC's language, which the event doesn't name; returns
// cleanup. The page is in an iframe, and only the window around it has HMI (as with Device). That
// window outlives the page in the bridge app, so the handler goes when the page does. A phone has no HMI.
export function watchLanguage(onChange) {
    let active = true;
    let settings = null;
    const handler = () => { if (active) { onChange(); } };
    function stop() {
        if (!active) { return; }
        active = false;
        window.removeEventListener('unload', stop, false);
        try { settings.removeEventListener('languageSet', handler); } catch (error) { /* the handler does nothing now */ }
    }
    try {
        settings = window.parent.HMI.Settings;
        settings.addEventListener('languageSet', handler);
    } catch (error) { return () => { active = false; }; }
    window.addEventListener('unload', stop, false);
    return stop;
}

// The language to show: the one chosen (App service's LANGUAGE), or with "auto" the NAC's, as the
// App service tells it (interfaceLanguage). The NAC's browser is known by its user agent, "LANG:en-GB",
// also inside the bridge app's iframe, but that can name another language than the NAC's
// (docs/research/NAC_BROWSER.md): it counts only with an App service that doesn't tell. A phone's
// browser has no such mark: there it is the phone's language. English when there is no translation
// for it, or the App service is older than this setting.
export function chosenLanguage(apps, browser, interfaceLanguage) {
    const app = apps.filter(a => a.app === 'appserver')[0];
    const setting = app && (app.settings || []).filter(s => s.key === 'LANGUAGE' && s.type === 'enum')[0];
    if (!setting) { return 'en'; }
    if (setting.value !== 'auto') { return setting.value; }
    const nac = /\bLANG:\s*([a-z]{2})/i.exec(browser.userAgent || '');
    const lang = (nac ? interfaceLanguage || nac[1] : String(browser.language || '').slice(0, 2)).toLowerCase();
    return setting.choices.indexOf(lang) >= 0 ? lang : 'en';
}
