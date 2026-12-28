import {useEffect, useState} from 'react';
import {Row, Switch} from './shared/ui';
import {readLogs, serverText} from './model';
import {t, tn, N} from './i18n';
import {areaName, areaPresets, sensitivity} from './toolboxModel';

function Link({item, hint, enter}) {
    return <button type="button" className="st-item np-link" data-key={item.key} onClick={() => enter(item.key)}>
        <span className="st-ititle">{item.title}</span>
        {hint && <span className="st-isum">{hint}</span>}
    </button>;
}

function Toggle({row, label, on, flip, changed, state}) {
    return <Row path={row.setting.key} label={label} onTap={flip} changed={changed}
        tip={state && state.text} bad={!!(state && state.bad)}>
        <span className="np-toggle">{on ? t('On') : t('Off')}</span>
        <Switch id={'np-' + row.app.app + '-' + row.setting.key} label={label} on={on} onToggle={flip}/>
    </Row>;
}

const guidanceGroups = [
    [N('Directions'), ['START', 'TURN_IMAGE', 'STREET_MAP', 'QUIET_NAV']],
    [N('Track title'), ['TRACK_PROJECTION']],
    [N('Lane guidance'), ['LANES', 'LANE_TEXT']],
    [N('Voice prompts'), ['MUSIC_DUCK']],
    [N('Diagnostics'), ['LANE_TEST', 'LOG', 'CLUSTER_OFFSET']],
    [N('Other settings'), []]
];

export function GuidanceDetails({rows, renderRow}) {
    // Older versions can omit settings. Keep any new keys accessible too.
    return <div className="np-guidance">{guidanceGroups.map(([title, keys]) => {
        const group = rows.filter(({setting}) => keys.length ? keys.indexOf(setting.key) >= 0 :
            !guidanceGroups.some(entry => entry[1].indexOf(setting.key) >= 0));
        return group.length ? <section key={title}><h2>{t(title)}</h2>{group.map(renderRow)}</section> : null;
    })}</div>;
}

export function ServiceDetails({rows, values, saved, states, edit, latest, renderRow, remote}) {
    const access = rows.filter(row => row.setting.key === 'PHONE' && row.setting.type === 'bool')[0];
    const elm = rows.filter(row => row.setting.type === 'status' &&
        ['WEBSOCKET', 'ADAPTER', 'PIN'].indexOf(row.setting.key) >= 0);
    const other = rows.filter(row => row !== access && elm.indexOf(row) < 0);
    const changed = values.PHONE !== saved.PHONE;
    return <div className="np-service">
        {access && <div className="np-access">
            <Toggle row={access} label={t('Phone and PC access')} on={values.PHONE} changed={changed}
                state={states['appserver/PHONE']} flip={() => edit(access, !latest.current.appserver.PHONE)}/>
            {remote && changed && !values.PHONE ?
                <div role="alert" className="st-bad">
                    {t('Applying this change will disconnect this device. Turn access back on from the NAC.')}</div> :
                <div>{t('When enabled, anyone on the Bridge Wi-Fi can change settings.')}
                    {!remote && <div>{t('Add /nac to the Bridge’s web address.')}</div>}</div>}
        </div>}
        {elm.length > 0 && <div className="np-elm">
            <h2>ELM327 <span>{t('Edit in NAC Manager')}</span></h2>
            {elm.map(({setting}) => <Row key={setting.key} path={setting.key} mods="np-status-row"
                label={setting.label.replace(/^ELM327 /, '')}>{serverText(setting.value)}</Row>)}
        </div>}
        {other.map(renderRow)}
    </div>;
}

export function SwipeDetails({item, values, saved, states, edit, latest, enter, back, renderRow}) {
    const settings = item.apps[0].settings;
    const area = areaName(settings, values);
    const child = item.links[0];
    const presets = item.key === '#zone' && child ? areaPresets(settings) : [];
    const movement = item.key === '#gesture' && child && child.rows.filter(row =>
        row.setting.key === 'STEP_PX' && row.setting.type === 'int')[0];
    const amount = movement && sensitivity(movement.setting, values.STEP_PX);
    function adjust(direction) {
        const px = sensitivity(movement.setting, latest.current.topswipe.STEP_PX)[direction];
        if (px !== null) { edit(movement, px); }
    }
    function choose(preset) {
        child.rows.forEach(row => {
            const value = preset.values[row.setting.key];
            if (value !== undefined) { edit(row, value); }
        });
        back();
    }
    function hasError(link) {
        return link.rows.some(row => {
            const state = states['topswipe/' + row.setting.key];
            return state && state.bad;
        }) || link.links.some(hasError);
    }
    function hint(link) {
        if (hasError(link)) { return t('Check the highlighted value'); }
        if (link.key === '#zone') { return area; }
        if (link.key === '#bounds') { return t('Set the four edges in pixels'); }
        if (link.key === '#gesture') { return t('Sensitivity and direction'); }
        if (link.key === '#movement') { return t('Step size, dead zone and limits'); }
        return '';
    }
    function control(row) {
        const s = row.setting;
        if (s.key === 'AXIS' && s.type === 'enum' && s.choices.length === 2 &&
            s.choices.indexOf('x') >= 0 && s.choices.indexOf('y') >= 0) {
            return <Toggle key={s.key} row={row} label={t('Vertical swipe')} on={values.AXIS === 'y'}
                changed={saved.AXIS !== values.AXIS} state={states['topswipe/AXIS']}
                flip={() => edit(row, latest.current.topswipe.AXIS === 'x' ? 'y' : 'x')}/>;
        }
        if (s.type === 'bool' && (s.key === 'ENABLED' || s.key === 'INVERT')) {
            return <Toggle key={s.key} row={row} label={s.key === 'INVERT' ? t('Reverse direction') : t('Swipe to change volume')}
                on={values[s.key]} changed={saved[s.key] !== values[s.key]} state={states['topswipe/' + s.key]}
                flip={() => edit(row, !latest.current.topswipe[s.key])}/>;
        }
        return renderRow(row);
    }
    const compact = item.key === '#zone' || item.key === '#gesture' || item.key === '#bounds';
    return <div className={'np-detail' + (compact ? ' np-four' : '')}>
        {presets.map(preset => <button key={preset.title} type="button" className="np-preset"
            aria-pressed={preset.title === area} onClick={() => choose(preset)}>
            {preset.title}{preset.title === area && <span aria-hidden="true">✓</span>}
        </button>)}
        {amount && <Row label={t('Sensitivity')} stack tip={t('{n} px per step', {n: values.STEP_PX})} changed={values.STEP_PX !== saved.STEP_PX}>
            <span className="st-step">
                <button type="button" aria-label={t('Decrease sensitivity')} disabled={amount.minus === null}
                    onClick={() => adjust('minus')}>−</button>
                <span className="np-amount">{amount.label}</span>
                <button type="button" aria-label={t('Increase sensitivity')} disabled={amount.plus === null}
                    onClick={() => adjust('plus')}>+</button>
            </span>
        </Row>}
        {item.rows.map(control)}
        {item.links.map(link => <Link key={link.key} item={link} enter={enter} hint={hint(link)}/>)}
    </div>;
}

function UsbDrive({bridge}) {
    const [status, setStatus] = useState(t('Checking…'));
    useEffect(() => bridge.request('GET', 'logs.json', null, (problem, reply) => {
        const data = !problem && readLogs(reply);
        setStatus(!data ? t('Unavailable') : data.drives.length > 1 ?
            tn(data.drives.length, '{n} detected', '{n} detected') :
            data.drives.length ? t('Detected') : t('None detected'));
    }), [bridge]);
    return <Row label={t('USB drive')}>{status}</Row>;
}

export function UsbDetails({bridge, item, update, enter}) {
    if (item.key === '#result') {
        return <div className="np-detail np-usb np-four">
            {update.lines.length ? <div>
                <Row label={t('Packages')}>{update.invalid ? t('Invalid archive') :
                    tn(update.installed, '{n} installed', '{n} installed')}</Row>
                <Row label={t('Installation')}>{update.invalid ? t('Rejected') : update.title}</Row>
                <Row label={t('Errors')}>{update.issues ? tn(update.issues, '{n} flagged', '{n} flagged') : t('None reported')}</Row>
            </div> : <div className="np-empty">{t('No recent USB update details.')}</div>}
            <Link item={item.links[0]} hint={t('Recent updates and USB export')} enter={enter}/>
            {update.lines.length > 0 && <pre className="np-log">{update.lines.join('\n')}</pre>}
        </div>;
    }
    return <div className="np-detail np-usb">
        <UsbDrive bridge={bridge}/>
        <Row label={update.attempted ? t('Attempted release') : t('Release')}>{update.release}</Row>
        <Link item={item.links[0]} hint={t('Last installation')} enter={enter}/>
    </div>;
}
