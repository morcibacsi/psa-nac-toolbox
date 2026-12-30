import {areaName, areaPresets} from './toolboxModel.js';
import {t, tn} from './i18n.js';

// Presentation only. The server owns setting types, limits, labels and availability.
// By phone: everything a phone system does is under its own tile, whichever app does it.
// The apps keep their identities for POSTs, and any of them may be missing.
const platforms = [
    {key: '#android', title: 'Android Auto', wireless: 'aawifi', display: 'aafs', directions: 'aanav',
        main: ['aawifi/WIRELESS', 'aafs/FULLSCREEN', 'aanav/ENABLED', 'aanav/TRACK_PROJECTION'],
        experimental: ['aanav/LANES', 'aanav/LANE_TEXT', 'aanav/MUSIC_DUCK']}
];
// About the car's displays, whichever phone is used
const CLUSTER = ['aanav/CLUSTER_OFFSET', 'aanav/LANE_TEST'];
// The recording switches, in the Logs view
const RECORDING = ['appserver/SYSLOG', 'aanav/LOG', 'speedlimit/LOG'];
// Right for everyone as far as we know: shown only where one was changed (in the manager or a
// file), so that it can be put back.
const QUIET = ['aanav/START', 'aanav/TURN_IMAGE', 'aanav/STREET_MAP', 'aawifi/RESCUE', 'aawifi/IDLE', 'aawifi/STUCK'];
// Settings of older apps that nothing asks for any more
const RETIRED = ['aanav/CLUSTER', 'aanav/QUIET_NAV', 'aafs/HIDE_COLUMNS'];

function page(key, title, icon, apps, rows) {
    return {key, title, icon, apps, rows, links: []};
}

const nameOf = row => row.app.app + '/' + row.setting.key;
const isIn = list => row => list.indexOf(nameOf(row)) >= 0;

function rowsOf(apps) {
    const rows = [];
    apps.forEach(app => (app.settings || []).forEach(setting => rows.push({app, setting})));
    return rows.filter(row => !isIn(RETIRED)(row) &&
        !(isIn(QUIET)(row) && row.setting.value === row.setting.default));
}
// The rows named in list, in its order
function pick(rows, list) {
    const found = [];
    list.forEach(name => rows.forEach(row => { if (nameOf(row) === name) { found.push(row); } }));
    return found;
}

// The page's language is App service's setting, but its row is in Settings (App.jsx).
const isLanguage = row => row.app.app === 'appserver' && row.setting.key === 'LANGUAGE';
export function languageRows(apps) { return rowsOf(apps).filter(isLanguage); }

// Split a subset into a child view. Unrecognised settings always stay reachable.
function split(parent, key, title, select) {
    const rows = parent.rows.filter(row => select(row.setting.key));
    if (!rows.length) { return; }
    parent.rows = parent.rows.filter(row => !select(row.setting.key));
    parent.links.push(page(key, title, parent.icon, parent.apps, rows));
}

function platformTile(platform, byId) {
    const members = [platform.wireless, platform.display, platform.directions].map(byId).filter(Boolean);
    if (!members.length) { return null; }
    const elsewhere = isIn(CLUSTER.concat(RECORDING));
    const all = rowsOf(members).filter(row => !elsewhere(row));
    const experimental = pick(all, platform.experimental);
    // what an app says about itself (why it can't run) shows at once, not under Advanced
    const item = page(platform.key, platform.title, 'phone', members,
        pick(all, platform.main).concat(all.filter(row => row.setting.type === 'status')));
    item.platform = platform;
    [['-advanced', t('Advanced'), all.filter(row => item.rows.indexOf(row) < 0 && experimental.indexOf(row) < 0)],
        ['-experimental', t('Experimental'), experimental]].forEach(([suffix, title, rows]) => {
        if (!rows.length) { return; }
        const apps = members.filter(app => rows.some(row => row.app === app));
        const child = page(platform.key + suffix, title, 'phone', apps, rows);
        child.platform = platform;
        item.links.push(child);
    });
    return item;
}

// One app's own view
function appPage(app, logs) {
    const id = app.app;
    const recording = isIn(RECORDING);
    const item = page(id, app.title, id, [app], rowsOf([app]).filter(row => !isLanguage(row) && !recording(row)));
    if (id === 'usbupdate') {
        const result = page('#result', t('Update log'), 'usbupdate', [app], []);
        result.links.push(logs);
        item.links.push(result);
    } else if (id === 'topswipe') {
        split(item, '#zone', t('Swipe area'), key => key.indexOf('ZONE_') === 0);
        split(item, '#gesture', t('Gesture settings'), key => key !== 'ENABLED');
        item.links.forEach(child => {
            if (child.key === '#zone' && areaPresets(app.settings).length) {
                split(child, '#bounds', t('Custom area'), () => true);
            }
            if (child.key === '#gesture') {
                split(child, '#movement', t('Advanced'), key => key !== 'AXIS' && key !== 'INVERT');
            }
        });
    }
    return item;
}

const GROUPS = ['#cluster', '#personal', '#updates', '#system', '#more'];
// A tile that only leads to other views. Leaving a view for one asks about edits, as for Home.
export function isGroup(key) { return GROUPS.indexOf(key) >= 0; }

function group(key, title, icon, links) {
    const item = page(key, title, icon, [], []);
    item.links = links;
    return item;
}

export function catalog(apps) {
    const tiles = [];
    const byId = name => apps.filter(app => app.app === name)[0];
    const logs = page('#log', t('Logs'), 'logs', [], pick(rowsOf(apps), RECORDING));
    const views = names => names.map(byId).filter(Boolean).map(app => appPage(app, logs));
    const placed = ['speedlimit', 'topswipe', 'texts', 'usbupdate', 'updateunlock', 'appserver'];
    platforms.forEach(platform => {
        const item = platformTile(platform, byId);
        placed.push(platform.wireless, platform.display, platform.directions);
        if (item) { tiles.push(item); }
    });
    // A group with one app is that app's tile
    function add(key, title, icon, links) {
        if (links.length === 1 && links[0].apps.length && links[0].key.charAt(0) !== '#') { tiles.push(links[0]); }
        else if (links.length) { tiles.push(group(key, title, icon, links)); }
    }
    const displays = pick(rowsOf(apps), CLUSTER);
    add('#cluster', t('Instrument cluster'), 'cluster', views(['speedlimit']).concat(displays.length ?
        page('#cluster-advanced', t('Advanced'), 'cluster', [byId('aanav')], displays) : []));
    add('#personal', t('Personalise'), 'personal', views(['topswipe', 'texts']));
    add('#updates', t('Updates'), 'usbupdate', views(['usbupdate', 'updateunlock']));
    const service = views(['appserver']);
    if (service.length) { add('#system', t('System'), 'appserver', [logs].concat(service)); } else { tiles.push(logs); }
    apps.forEach(app => { if (placed.indexOf(app.app) < 0) { tiles.push(appPage(app, logs)); } });
    if (tiles.length > 6) { tiles.push(group('#more', t('More'), 'more', tiles.splice(5))); }
    return tiles;
}

// The keys from the home screen to the first view of an app
export function pathTo(items, id) {
    for (let i = 0; i < items.length; i++) {
        if (items[i].apps.some(app => app.app === id)) { return [items[i].key]; }
        const rest = isGroup(items[i].key) && pathTo(items[i].links, id);
        if (rest && rest.length) { return [items[i].key].concat(rest); }
    }
    return [];
}

export function summary(item, values) {
    if (item.apps.some(app => app.problem)) { return t('Settings unreadable'); }
    if (item.platform) {
        const wireless = values[item.platform.wireless];
        const display = values[item.platform.display];
        const parts = [];
        if (wireless && typeof wireless.WIRELESS === 'boolean') {
            parts.push(wireless.WIRELESS ? t('Wireless on') : t('Wireless off'));
        }
        if (display && typeof display.FULLSCREEN === 'boolean') {
            parts.push(display.FULLSCREEN ? t('Full screen') : t('Standard'));
        }
        const directions = values[item.platform.directions];
        if (parts.length < 2 && directions && typeof directions.ENABLED === 'boolean') {
            parts.push(directions.ENABLED ? t('Directions on') : t('Directions off'));
        }
        if (parts.length) { return parts.join(' · '); }
    }
    if (item.key === '#log') { return t('Copy to USB, update log'); }
    if (item.key === '#more') { return tn(item.links.length, '{n} more app', '{n} more apps'); }
    if (isGroup(item.key)) {
        const views = item.links.filter(link => link.key !== '#cluster-advanced');
        return (views.length ? views : item.links).map(link => link.title).join(', ');
    }
    const app = item.apps[0];
    const v = values[app.app];
    if (v && typeof v.ENABLED === 'boolean') {
        if (!v.ENABLED) { return t('Off'); }
        if (app.app === 'topswipe') { return areaName(app.settings, v); }
        if (app.app === 'speedlimit') { return t('Map limits on'); }
        return t('Enabled');
    }
    if (app.running !== null) { return app.running ? t('Running') : t('Not running'); }
    return app.version === 'manager' ? t('Installed by manager') :
        app.version ? t('Version {version}', {version: app.version}) : t('Installed');
}
