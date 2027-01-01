// The NAC page's logic, without components: reading nac-appserver's settings.json reply,
// the controls' limits and texts, and the order of writes to settings.json.

import {t, tn, N} from './i18n.js';

// The settings.json API this page was written for (nacpage.json and settings.json "api").
export const API = 1;

const isInt = value => typeof value === 'number' && value % 1 === 0;

// A copy of map with key set to value. ES5 only: the NAC's QtWebKit 5.5 has no Object.assign
// (nor Promise, Map, Set or Symbol; docs/research/NAC_BROWSER.md).
export function put(map, key, value) {
    const out = {};
    for (const name in map) {
        if (Object.prototype.hasOwnProperty.call(map, name)) { out[name] = map[name]; }
    }
    out[key] = value;
    return out;
}
// The same one level down: map[outer][inner] = value.
export function putIn(map, outer, inner, value) {
    return put(map, outer, put(map[outer] || {}, inner, value));
}
const KINDS = {bool: true, int: true, enum: true, status: true};

function validSetting(s) {
    if (!s || typeof s.key !== 'string' || !KINDS[s.type] || typeof s.label !== 'string') { return false; }
    if (s.type === 'status') { return typeof s.value === 'string'; }
    if (s.type === 'bool') { return typeof s.value === 'boolean' && typeof s.default === 'boolean'; }
    if (s.type === 'int') {
        return isInt(s.min) && isInt(s.max) && s.min <= s.max && isInt(s.value) && isInt(s.default);
    }
    return Array.isArray(s.choices) && s.choices.length > 0 && s.choices.every(c => typeof c === 'string') &&
        typeof s.value === 'string' && typeof s.default === 'string';
}

// The GET settings.json data as the page uses it: {api, apps, log}, or {problem} when it
// isn't one this page understands (another API version, or not this service's reply).
export function readSettings(data) {
    if (!data || typeof data !== 'object' || !Array.isArray(data.apps)) {
        return {problem: t('The App service sent no app list.')};
    }
    if (data.api !== API) {
        return {problem: t('This page needs settings API {page}, the App service has {service}.',
            {page: API, service: data.api})};
    }
    const apps = data.apps.filter(app => app && typeof app.app === 'string').map(app => {
        const settings = Array.isArray(app.settings) ?
            app.settings.filter(validSetting).map(s => put(s, 'label', t(s.label))) : null;
        return {
            app: app.app,
            title: t(typeof app.title === 'string' && app.title ? app.title : TITLES[app.app] || app.app),
            version: typeof app.version === 'string' ? app.version : '',
            // The process tracked for aanav is the optional monitor. The hook runs inside Android Auto.
            running: app.app !== 'aanav' && typeof app.running === 'boolean' ? app.running : null,
            apply: app.apply === 'reload' || app.apply === 'restart' ? app.apply : 'next start',
            problem: typeof app.problem === 'string' ? app.problem : '',
            settings
        };
    });
    const log = Array.isArray(data.log) ? data.log.filter(line => typeof line === 'string') : [];
    const language = typeof data.language === 'string' ? data.language : '';     // the NAC's, "hu"
    return {api: data.api, apps, log, language};
}

// Names for the apps without a description of their own (their records in apps/).
export const TITLES = {
    appserver: N('App service'),
    usbupdate: N('USB updates'),
    aanav: N('Android Auto turns'),
    aawifi: N('Wireless Android Auto'),
    topswipe: N('Swipe volume')
};

// "manager": installed by nac-uart-manager, not from a USB stick.
// An update file's name as the USB updater takes it (nac/apps/appserver/src/upload.h):
// {kind: 'release'|'app'|'map', name, version}, or null. A phone may have added " (1)" to it.
export function updateFile(file) {
    let m = /^nac-release-([0-9]+)\.tar\.gz$/.exec(file);
    if (m) { return {kind: 'release', name: '', version: m[1]}; }
    m = /^nac-update-([a-z0-9][a-z0-9-]*)-([0-9]+)\.tar\.gz$/.exec(file);
    if (m && m[1] !== 'all') { return {kind: 'app', name: m[1], version: m[2]}; }
    m = /^nac-speedmap-([a-z0-9][a-z0-9-]*)-([0-9]{8})\.dat$/.exec(file);
    if (m && m[1] !== 'all') { return {kind: 'map', name: m[1], version: m[2]}; }
    return null;
}

// Versions from here on are test builds, which give way to any normal version without a question
// (as in the USB updater, 40-usbupdate.sh; docs/development/RELEASES.md).
const TEST_FROM = 9000;

// Why the file would go back to an older version ('' when it wouldn't). The updater doesn't ask
// for files from the page (as for the PC manager's), so the page asks. apps: settings.json's.
export function olderText(update, apps) {
    if (!update || update.kind === 'map') { return ''; }
    const newer = apps.filter(app => (update.kind === 'release' || app.app === update.name) &&
        /^[0-9]+$/.test(app.version) && +app.version > +update.version &&
        (+app.version < TEST_FROM || +update.version >= TEST_FROM))[0];
    if (!newer) { return ''; }
    return t('{file} is older than what is installed ({installed}).', {
        file: update.kind === 'release' ? t('NAC release {version}', {version: update.version}) :
            update.name + ' ' + update.version,
        installed: newer.app + ': ' + newer.version});
}

export function versionText(version) {
    return !version ? t('version unknown') : version === 'manager' ? t('installed by the manager') :
        t('version {version}', {version});
}

// One line under an app's name in the list.
export function appSummary(app) {
    const parts = [versionText(app.version)];
    if (app.running === true) { parts.push(t('running')); }
    if (app.problem) { parts.push(t('settings unreadable')); } else if (!app.settings) { parts.push(t('no settings')); }
    return parts.join(' · ');
}

// The step of + and - for an int: about a hundredth of its range, in round numbers.
export function stepOf(setting) {
    const span = setting.max - setting.min;
    return span >= 1000 ? 10 : span >= 200 ? 5 : 1;
}

// Settings that must stay apart from another one, per app: [low key, high key]. Swipe volume
// keeps its old zone when an edge reaches the opposite one (nac/apps/topswipe/src/gesture.c), and
// each POST checks one key only, so the page doesn't let them cross.
export const PAIRS = {
    topswipe: [['ZONE_X0', 'ZONE_X1'], ['ZONE_Y0', 'ZONE_Y1']]
};

// The NAC screen in pixels, as Swipe volume's zone is given (nac/apps/topswipe/src).
export const SCREEN = {w: 1920, h: 720};

// Swipe volume's zone for the drawing of the screen: its edges in pixels (an edge without a
// whole number is the screen's), the box in percent of the screen, and a caption; null for
// other apps.
export function zoneOf(app, values) {
    if (app !== 'topswipe') { return null; }
    const edge = (key, fallback, size) => isInt(values[key]) ? Math.max(0, Math.min(size, values[key])) : fallback;
    const x0 = edge('ZONE_X0', 0, SCREEN.w);
    const x1 = Math.max(x0, edge('ZONE_X1', SCREEN.w, SCREEN.w));
    const y0 = edge('ZONE_Y0', 0, SCREEN.h);
    const y1 = Math.max(y0, edge('ZONE_Y1', SCREEN.h, SCREEN.h));
    const pct = (n, size) => Math.round(n / size * 100000) / 1000 + '%';
    const area = {width: x1 - x0, height: y1 - y0, x0, y0, x1, y1, w: SCREEN.w, h: SCREEN.h};
    return {x0, x1, y0, y1, on: values.ENABLED !== false,
        box: {left: pct(x0, SCREEN.w), width: pct(x1 - x0, SCREEN.w), top: pct(y0, SCREEN.h),
            height: pct(y1 - y0, SCREEN.h)},
        text: (values.ENABLED === false ? t('Off') + '. ' : '') + (values.AXIS === 'y' ?
            t('A drag up and down that starts in the area changes the volume.') :
            t('A drag left and right that starts in the area changes the volume.')) + ' ' +
            t('Area: {width} x {height} pixels, from {x0},{y0} to {x1},{y1} of the {w} x {h} screen.', area)};
}

// The range an int may take now: its own, narrowed by the other end of its pair.
export function limits(app, setting, values) {
    let lo = setting.min;
    let hi = setting.max;
    (PAIRS[app] || []).forEach(pair => {
        if (pair[0] === setting.key && isInt(values[pair[1]])) { hi = Math.min(hi, values[pair[1]] - 1); }
        if (pair[1] === setting.key && isInt(values[pair[0]])) { lo = Math.max(lo, values[pair[0]] + 1); }
    });
    return {lo, hi: Math.max(lo, hi)};
}

// A typed int: {value} when it is a whole number within lo..hi, else {error}.
export function parseInt10(text, lo, hi) {
    const trimmed = String(text).replace(/^\s+|\s+$/g, '');
    if (!/^-?[0-9]{1,9}$/.test(trimmed)) { return {error: t('A whole number, {lo} to {hi}', {lo, hi})}; }
    const value = Number(trimmed);
    if (value < lo || value > hi) { return {error: t('Must be {lo} to {hi}', {lo, hi})}; }
    return {value};
}

// The help text under a setting's label.
export function rangeText(setting, lo, hi) {
    if (setting.type === 'int') {
        const values = {lo, hi, value: setting.default};
        return lo !== setting.min || hi !== setting.max ?
            t('{lo} to {hi} (keeps the area from crossing), default {value}', values) :
            t('{lo} to {hi}, default {value}', values);
    }
    if (setting.type === 'enum') { return t('Default {value}', {value: setting.default}); }
    return setting.default ? t('Default on') : t('Default off');
}

// What happened after a save (the POST reply's "applied").
export function appliedText(applied) {
    return applied === 'reloaded' ? t('Saved, in use now') :
        applied === 'restarting' ? t('Saved, applying changes') :
        applied === 'not running' ? t('Saved; used when the app runs') : t('Saved; used from the next start');
}

// A text of nac-appserver's (a status row's value, an error; serverTexts.js), in the page's language
// where there is a translation. Some carry a number or a name.
export function serverText(text) {
    let m = /^(\d+) km\/h from (the map|the NAC's own navigation)(: .*)?$/.exec(text);
    if (m) {
        return (m[2] === 'the map' ? t('{n} km/h from the map', {n: m[1]}) :
            t('{n} km/h from the NAC\'s own navigation', {n: m[1]})) + (m[3] || '');
    }
    m = /^(No limit on this road|Off)(: .*)$/.exec(text);
    if (m) { return t(m[1]) + m[2]; }
    m = /^(\S+) could not be written whole/.exec(text);
    if (m) { return t('{file} could not be written. Is the drive full, or was it removed?', {file: m[1]}); }
    if (/^Read back differently from the drive:/.test(text)) {
        return t('Some files are damaged on the drive. Start the dump again to copy only these.');
    }
    m = /^Not enough space: (\d+) MB needed, (\d+) MB free$/.exec(text);
    return m ? t('Not enough space: {need} MB needed, {free} MB free', {need: m[1], free: m[2]}) : t(text);
}

// The settings' values by key.
export function valuesOf(app) {
    const out = {};
    (app.settings || []).forEach(s => { out[s.key] = s.value; });
    return out;
}

// API 1 writes one key at a time. Expand a swipe range before shrinking it, so
// even moving the entire area past its previous edge never sends a crossed pair.
export function changes(apps, saved, draft) {
    const list = [];
    apps.forEach(app => {
        const name = app.app;
        const before = saved[name];
        const after = draft[name];
        const pairs = PAIRS[name] || [];
        const changed = (app.settings || []).filter(s => s.type !== 'status' && before[s.key] !== after[s.key]);
        function expands(s) {
            return pairs.some(pair => (s.key === pair[0] && after[s.key] < before[s.key]) ||
                (s.key === pair[1] && after[s.key] > before[s.key]));
        }
        changed.filter(expands).concat(changed.filter(s => !expands(s))).forEach(s => {
            list.push({app: name, key: s.key, value: after[s.key]});
        });
    });
    return list;
}

// The logs.json data: {drives, copy, download}, or null when it isn't this service's reply.
// download is null from an App service that doesn't tell.
export function readLogs(data) {
    if (!data || typeof data !== 'object' || !Array.isArray(data.drives) || !data.copy ||
        typeof data.copy.state !== 'string') { return null; }
    const size = n => typeof n === 'number' && n >= 0 ? n : 0;
    const text = s => typeof s === 'string' ? s : '';
    return {
        drives: data.drives.filter(d => d && typeof d.id === 'string').map(d => ({id: d.id,
            name: text(d.name) || t('USB drive'), size: size(d.size), free: size(d.free)})),
        copy: {state: data.copy.state, files: size(data.copy.files), bytes: size(data.copy.bytes),
            folder: text(data.copy.folder), error: text(data.copy.error), full: data.copy.private === true},
        download: data.download && typeof data.download.state === 'string' ? {number: size(data.download.number),
            state: data.download.state, bytes: size(data.download.bytes)} : null,
        crashes: size(data.crashes)
    };
}

// The NAC's crash reports are lost when it restarts: say so before a copy is made without them.
export function crashText(n, full) {
    return full ? tn(n, '{n} crash report will be included. It can contain passwords.',
        '{n} crash reports will be included. They can contain passwords.') :
        tn(n, '{n} crash report is left out. To report a crash, include private data before restarting the NAC.',
            '{n} crash reports are left out. To report a crash, include private data before restarting the NAC.');
}

export function bytesText(n) {
    const units = [[1e9, 'GB'], [1e6, 'MB'], [1e3, 'kB']].filter(unit => n >= unit[0])[0];
    return units ? (Math.round(n / units[0] * 10) / 10) + ' ' + units[1] : tn(n, '{n} byte', '{n} bytes');
}

// The ID is on it too: two drives of one kind have the same name.
export function driveText(drive) {
    return t('{free} free of {size}', {free: bytesText(drive.free), size: bytesText(drive.size)}) + ' · ' + drive.id;
}

export function copyText(copy) {
    const files = tn(copy.files, '{n} file', '{n} files') + ', ' + bytesText(copy.bytes);
    if (copy.state === 'copying') {
        if (!copy.full && !copy.files) {    // the filter's first half: nothing is on the drive yet
            return t('Taking out the private data. This can take a few minutes. Leave the drive plugged in.');
        }
        return t('Copying... {files} Leave the drive plugged in.', {files: copy.files ? files : ''});
    }
    if (copy.state === 'failed') { return t('Not copied: {why}', {why: serverText(copy.error)}); }
    return t('Copied {files} to {folder}. You can remove the drive.', {files, folder: copy.folder});
}

// The dump.json data: {drives, dump}, or null when it isn't this service's reply.
export function readDump(data) {
    const read = data && data.dump && readLogs({drives: data.drives, copy: data.dump});
    if (!read) { return null; }
    const size = n => typeof n === 'number' && n >= 0 ? n : 0;
    const d = data.dump;
    return {drives: read.drives, dump: {state: d.state, bytes: read.copy.bytes, files: read.copy.files,
        folder: read.copy.folder, error: read.copy.error, number: size(d.number), size: size(d.size),
        writable: d.writable === true}};
}

export function dumpActive(dump) { return ['starting', 'copying', 'checking', 'stopping'].indexOf(dump.state) >= 0; }

// From two looks at the copied bytes, {bytes, time in ms}; 0 until they are far enough apart to tell.
export function minutesLeft(first, now, size) {
    const seconds = (now.time - first.time) / 1000;
    const copied = now.bytes - first.bytes;
    return seconds < 20 || copied <= 0 ? 0 : Math.max(1, Math.round((size - now.bytes) / copied * seconds / 60));
}

export function dumpText(dump, left) {
    if (dump.state === 'starting') { return t('Starting...'); }
    if (dump.state === 'stopping') { return t('Stopping...'); }
    if (dump.state === 'copying') {
        return t('Copying file {n} of {all}: {done} of about {size}.', {n: dump.number, all: dump.files,
            done: bytesText(dump.bytes), size: bytesText(dump.size)}) +
            (left ? ' ' + tn(left, 'About {n} minute left, then it is checked.', 'About {n} minutes left, then it is checked.') : '');
    }
    if (dump.state === 'checking') {
        return t('Reading everything back to check it: file {n} of {all}.', {n: dump.number, all: dump.files});
    }
    const text = dump.state === 'done' ? t('Dump finished: {folder}.', {folder: dump.folder}) :
        dump.state === 'stopped' ? t('Stopped. The finished files stay on the drive.') :
        t('Dump failed: {why}', {why: serverText(dump.error)});
    return text + (dump.writable ? ' ' + t('Wait 10 seconds before you remove the drive.') :
        dump.state === 'done' ? ' ' + t('You can remove the drive.') : '');
}

// A theme palette posted by the bridge app ({fill, bright, text, dim, chip}, as its theme.js
// derives them), or null when it isn't one.
export function readPalette(palette) {
    const names = ['fill', 'bright', 'text', 'dim', 'chip'];
    if (!palette || typeof palette !== 'object') { return null; }
    const ok = names.every(name => typeof palette[name] === 'string' && /^#[0-9a-fA-F]{6}$/.test(palette[name]));
    if (!ok) { return null; }
    const out = {};
    names.forEach(name => { out[name] = palette[name].toLowerCase(); });
    return out;
}
