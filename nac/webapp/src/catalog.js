import {areaName, areaPresets} from './toolboxModel.js';import {t, tn} from './i18n.js';

// Presentation only. The server owns setting types, limits, labels and availability.
// Each platform can supply one or both apps. Keep their original identities for POSTs.
const platforms = [
    {key: '#android', title: 'Android Auto', wireless: 'aawifi', display: 'aafs'}
];

function page(key, title, icon, apps, rows) {
    return {key, title, icon, apps, rows, links: []};
}

function rowsOf(apps) {
    const rows = [];
    apps.forEach(app => (app.settings || []).forEach(setting => rows.push({app, setting})));
    return rows;
}

// The page's language is App service's setting, but its row is in Settings (App.jsx).
const isLanguage = row => row.app.app === 'appserver' && row.setting.key === 'LANGUAGE';
export function languageRows(apps) { return rowsOf(apps).filter(isLanguage); }

// Split a subset into a child view. Unrecognised settings always stay reachable.
function split(parent, key, title, select) {
    const rows = parent.rows.filter(row => select(row.setting.key));
    if (!rows.length) { return; }
    parent.rows = parent.rows.filter(row => !select(row.setting.key));
    const child = page(key, title, parent.icon, parent.apps, rows);
    if (parent.platform) { child.platform = parent.platform; }
    parent.links.push(child);
}

export function catalog(apps) {
    const tiles = [];
    const byId = name => apps.filter(app => app.app === name)[0];
    platforms.forEach(platform => {
        const members = [byId(platform.wireless), byId(platform.display)].filter(Boolean);
        if (!members.length) { return; }
        const item = page(platform.key, platform.title, 'phone', members, rowsOf(members));
        item.platform = platform;
        split(item, platform.key + '-advanced', t('Advanced'), key => key !== 'WIRELESS' && key !== 'FULLSCREEN');
        tiles.push(item);
    });

    function add(app) {
        const id = app.app;
        const item = page(id, app.title, id, [app], rowsOf([app]).filter(row => !isLanguage(row)));
        if (id === 'usbupdate') {
            const result = page('#result', t('Update log'), 'usbupdate', [app], []);
            result.links.push(page('#log', t('All logs'), 'logs', [], []));
            item.links.push(result);
        } else if (id === 'aanav') {
            item.title = t('Navigation');
            split(item, '#guidance', t('Advanced'), key => key !== 'ENABLED' && key !== 'CLUSTER');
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
        tiles.push(item);
    }
    ['aanav', 'topswipe', 'usbupdate'].map(byId).filter(Boolean).forEach(add);
    tiles.push(page('#log', t('Logs'), 'logs', [], []));
    if (byId('appserver')) { add(byId('appserver')); }
    apps.forEach(app => {
        if (!tiles.some(tile => tile.apps.indexOf(app) >= 0)) { add(app); }
    });
    if (tiles.length > 6) {
        const more = page('#more', t('More'), 'more', [], []);
        more.links = tiles.splice(5);
        tiles.push(more);
    }
    return tiles;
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
        if (parts.length) { return parts.join(' · '); }
    }
    if (item.key === '#log') { return t('Copy to USB, update log'); }
    if (item.key === '#more') { return tn(item.links.length, '{n} more app', '{n} more apps'); }
    const app = item.apps[0];
    const v = values[app.app];
    if (v && typeof v.ENABLED === 'boolean') {
        if (!v.ENABLED) { return t('Off'); }
        if (app.app === 'aanav') { return v.CLUSTER ? t('On the cluster') : t('Directions on'); }
        if (app.app === 'topswipe') { return areaName(app.settings, v); }
        if (app.app === 'speedlimit') { return t('Map limits on'); }
        return t('Enabled');
    }
    if (app.running !== null) { return app.running ? t('Running') : t('Not running'); }
    return app.version === 'manager' ? t('Installed by manager') :
        app.version ? t('Version {version}', {version: app.version}) : t('Installed');
}
