import {useEffect, useRef, useState} from 'react';
import {Button, Row, Switch} from './shared/ui';
import {readLogs, driveText, copyText, crashText, serverText} from './model';
import {t} from './i18n';
import LogDownload from './LogDownload';

const POLL = 1000;

// "Copy logs to USB" and the updater's log. GET logs.json lists the drives and says how the
// copy goes, POST logs.json starts one (nac/apps/appserver/src/logcopy.h). With one drive the
// copy starts at once; with more, a popup asks which. `children`: the
// recording switches of the installed apps. `logsUrl`: on a phone,
// nac-appserver's GET /logs.zip (the same files as one download); null on the NAC.
// The private data is left out of both unless its switch is on, and that holds for one copy.
export default function Logs({bridge, log, choices, setChoices, logsUrl, children}) {
    const [copy, setCopy] = useState(null);         // the running or last copy
    const [note, setNote] = useState(null);         // {bad, text}: why none was started
    const [busy, setBusy] = useState(false);        // a request is on its way
    const [full, setFull] = useState(false);        // the next copy is with the private data
    const [crashes, setCrashes] = useState(0);      // the crash reports there are now
    const cancel = useRef(null);
    const timer = useRef(null);

    function ask(method, data, done) {
        if (cancel.current) { cancel.current(); }
        cancel.current = bridge.request(method, 'logs.json', data, (problem, reply) => {
            cancel.current = null;
            const read = problem ? null : readLogs(reply);
            if (read) { setCrashes(read.crashes); }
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
        ask('POST', full ? {drive: drive.id, private: 'include'} : {drive: drive.id}, (problem, read) => {
            setBusy(false);
            if (problem) {
                setNote({bad: true, text: t('Not copied: {why}', {why: problem})});
            } else {
                setFull(false);
                follow(read.copy);
            }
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
        <div className="np-access np-private" data-testid="np-private">
            <Row label={t('Include private data')} onTap={() => setFull(on => !on)} bad={full} tip={full ?
                t('The next copy shows your routes, phones, networks and contacts. Give it only to someone you trust.') :
                t('Names, addresses and positions are replaced where known. The shape of a route stays.')}>
                <span className="np-toggle">{full ? t('On') : t('Off')}</span>
                <Switch id="np-private" label={t('Include private data')} on={full} onToggle={() => setFull(on => !on)} />
            </Row>
            {crashes ? <div className="np-crashes" data-testid="np-crashes">{crashText(crashes, full)}</div> : null}
        </div>
        {logsUrl ? <LogDownload bridge={bridge} url={full ? logsUrl + '?private=include' : logsUrl}
            started={() => setFull(false)} /> : null}
        <div className="np-transfer">
            <div><h2>{t('USB drive')}</h2>{t('Use a FAT32 drive on the NAC.')}</div>
            <div className="np-btns"><Button primary={!logsUrl} disabled={busy || copying} onClick={tap}>{t('Copy logs to USB')}</Button></div>
        </div>
        {shown ? <div className={'np-copy' + (shown.bad ? ' st-bad' : '')} role="status"
            data-testid="np-copy">{shown.text}</div> : null}
        {children ? <div className="np-recording" data-testid="np-logging">
            <h2>{t('Recording')}</h2>
            <div>{t('Switch on before driving. Recordings stay until the NAC restarts. Review the files before sharing.')}</div>
            {children}
        </div> : null}
        <h2>{t('USB update history')}</h2>
        {log.length ? <pre className="np-log">{log.join('\n')}</pre> :
            <div className="np-empty">{t('No USB stick has been used for updates yet.')}</div>}
    </div>;
}
