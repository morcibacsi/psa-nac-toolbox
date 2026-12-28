import {useEffect, useRef, useState} from 'react';
import {Button} from './shared/ui';
import {readLogs, driveText, copyText, serverText} from './model';
import {t} from './i18n';
import LogDownload from './LogDownload';

const POLL = 1000;

// "Copy logs to USB" and the updater's log. GET logs.json lists the drives and says how the
// copy goes, POST logs.json starts one (nac/apps/appserver/src/logcopy.h). With one drive the
// copy starts at once; with more, a popup asks which. `logging`: Android Auto turns' LOG
// setting, undefined when that app isn't installed or has no such setting. `logsUrl`: on a phone,
// nac-appserver's GET /logs.zip (the same files as one download); null on the NAC.
export default function Logs({bridge, log, logging, choices, setChoices, logsUrl}) {
    const [copy, setCopy] = useState(null);         // the running or last copy
    const [note, setNote] = useState(null);         // {bad, text}: why none was started
    const [busy, setBusy] = useState(false);        // a request is on its way
    const cancel = useRef(null);
    const timer = useRef(null);

    function ask(method, data, done) {
        if (cancel.current) { cancel.current(); }
        cancel.current = bridge.request(method, 'logs.json', data, (problem, reply) => {
            cancel.current = null;
            const read = problem ? null : readLogs(reply);
            done(problem ? serverText(problem.message) : read ? '' : t('The App service sent no drive list.'), read);
        });
    }
    // Follows a running copy until it ends; one missed answer doesn't end it.
    function follow(state) {
        setCopy(state);
        clearTimeout(timer.current);
        if (state.state === 'copying') { timer.current = setTimeout(poll, POLL); }
    }
    function poll() {
        ask('GET', null, (problem, read) => {
            if (problem) { timer.current = setTimeout(poll, POLL); } else { follow(read.copy); }
        });
    }
    function start(drive) {
        setChoices(null);
        setNote(null);
        setBusy(true);
        ask('POST', {drive: drive.id}, (problem, read) => {
            setBusy(false);
            if (problem) { setNote({bad: true, text: t('Not copied: {why}', {why: problem})}); } else { follow(read.copy); }
        });
    }
    function tap() {
        setNote(null);
        setBusy(true);
        ask('GET', null, (problem, read) => {
            setBusy(false);
            if (problem) {
                setNote({bad: true, text: t('Not copied: {why}', {why: problem})});
            } else if (read.copy.state === 'copying') {
                follow(read.copy);
            } else if (!read.drives.length) {
                setNote({bad: true, text: t('No USB drive found. Plug in a drive formatted as FAT32, wait a few ' +
                    'seconds and try again.')});
            } else if (read.drives.length === 1) {
                start(read.drives[0]);
            } else {
                setChoices(read.drives);
            }
        });
    }

    // Opened again while a copy runs: go on showing it.
    useEffect(() => {
        ask('GET', null, (problem, read) => { if (!problem && read.copy.state !== 'idle') { follow(read.copy); } });
        return () => {
            clearTimeout(timer.current);
            if (cancel.current) { cancel.current(); }
        };
    }, []);

    const copying = !!copy && copy.state === 'copying';
    const shown = note || (copy && copy.state !== 'idle' ? {bad: copy.state === 'failed', text: copyText(copy)} : null);
    if (choices) {
        return <div className="np-popup" role="dialog" aria-label={t('Choose a USB drive')}>
            <div className="np-note-title">{t('Copy to which drive?')}</div>
            {choices.map(drive => <button type="button" key={drive.id} className="np-drive" data-drive={drive.id}
                onClick={() => start(drive)}><span className="st-ititle">{drive.name}</span>
                <span className="st-isum">{driveText(drive)}</span></button>)}
            <div className="np-btns"><Button onClick={() => setChoices(null)}>{t('Cancel')}</Button></div>
        </div>;
    }
    return <div className="np-transfers">
        <div className="np-retention">{t('Save logs before restarting the NAC. Most logs will be cleared.')}</div>
        {logsUrl ? <LogDownload bridge={bridge} url={logsUrl} /> : null}
        <div className="np-transfer">
            <div><h2>{t('USB drive')}</h2>{t('Use a FAT32 drive on the NAC.')}</div>
            <div className="np-btns"><Button primary={!logsUrl} disabled={busy || copying} onClick={tap}>{t('Copy logs to USB')}</Button></div>
        </div>
        {shown ? <div className={'np-copy' + (shown.bad ? ' st-bad' : '')} role="status"
            data-testid="np-copy">{shown.text}</div> : null}
        {typeof logging === 'boolean' && <div className="np-recording" data-testid="np-logging">
            <h2>{t('Navigation logging')} <span className={logging ? 'np-running' : ''}>{logging ? t('On') : t('Off')}</span></h2>
            <div>{logging ? t('Android Auto\'s directions and the NAC\'s system log are being recorded, with the ' +
                'streets on your routes and the names of phones and networks. Review the files before sharing.') :
                t('Android Auto\'s directions and the NAC\'s system log aren\'t being recorded. Enable logging under ' +
                'Navigation → Advanced before driving. Earlier recordings stay until restart.')}</div>
        </div>}
        <h2>{t('USB update history')}</h2>
        {log.length ? <pre className="np-log">{log.join('\n')}</pre> :
            <div className="np-empty">{t('No USB stick has been used for updates yet.')}</div>}
    </div>;
}
