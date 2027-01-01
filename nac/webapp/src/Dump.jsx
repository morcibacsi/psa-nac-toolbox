import {useEffect, useRef, useState} from 'react';
import {Button} from './shared/ui';
import {readDump, dumpText, dumpActive, minutesLeft, serverText} from './model';
import {t} from './i18n';
import DriveChoice from './DriveChoice';

const POLL = 2000;

// A dump of the NAC for the PSA NAC Emulator on a USB drive. GET dump.json lists the drives and
// says how the dump goes, POST dump.json starts or stops it (nac/apps/appserver/src/dump.h). The
// dump goes on when this view or the page is closed, and is shown again when it is opened. With one
// drive it starts at once; with more, a popup asks which.
export default function Dump({bridge, choices, setChoices}) {
    const [dump, setDump] = useState(null);         // the running or last one
    const [note, setNote] = useState('');           // why none was started
    const [busy, setBusy] = useState(false);        // a request of a button is on its way
    const [left, setLeft] = useState(0);            // minutes, 0: not known
    const cancel = useRef(null);
    const timer = useRef(null);
    const first = useRef(null);                     // {bytes, time}: for the speed since this view follows it

    function ask(method, data, done) {
        clearTimeout(timer.current);
        if (cancel.current) { cancel.current(); }
        cancel.current = bridge.request(method, 'dump.json', data, (problem, reply) => {
            cancel.current = null;
            const read = problem ? null : readDump(reply);
            done(problem ? serverText(problem.message) : read ? '' : t('Unexpected answer from the App service.'), read);
        });
    }
    function show(state) {
        const now = {bytes: state.bytes, time: Date.now()};
        if (state.state !== 'copying') { first.current = null; } else if (!first.current) { first.current = now; }
        setLeft(first.current ? minutesLeft(first.current, now, state.size) : 0);
        setDump(state);
        if (dumpActive(state)) { timer.current = setTimeout(poll, POLL); }
    }
    // One missed answer doesn't end it.
    function poll() {
        ask('GET', null, (problem, read) => {
            if (problem) { timer.current = setTimeout(poll, POLL); } else { show(read.dump); }
        });
    }
    function send(data) {
        setChoices(null);
        setNote('');
        setBusy(true);
        ask('POST', data, (problem, read) => {
            setBusy(false);
            if (problem) {
                setNote(data.stop ? problem : t('Not started: {why}', {why: problem}));
                if (data.stop) { timer.current = setTimeout(poll, POLL); }
            } else { show(read.dump); }
        });
    }
    function tap() {
        setNote('');
        setBusy(true);
        ask('GET', null, (problem, read) => {
            setBusy(false);
            if (problem) {
                setNote(t('Not started: {why}', {why: problem}));
            } else if (dumpActive(read.dump)) {
                show(read.dump);
            } else if (!read.drives.length) {
                setNote(t('No USB drive found. Plug in a drive formatted as FAT32, wait a few ' +
                    'seconds and try again.'));
            } else if (read.drives.length === 1) {
                send({drive: read.drives[0].id});
            } else {
                setChoices(read.drives);
            }
        });
    }

    useEffect(() => {
        ask('GET', null, (problem, read) => { if (!problem) { show(read.dump); } });
        return () => {
            clearTimeout(timer.current);
            if (cancel.current) { cancel.current(); }
        };
    }, []);

    if (choices) {
        return <DriveChoice drives={choices} pick={drive => send({drive: drive.id})} close={() => setChoices(null)}/>;
    }
    const active = !!dump && dumpActive(dump);
    const text = note || (dump && dump.state !== 'idle' ? dumpText(dump, left) : '');
    const part = active && (dump.state === 'copying' ? dump.bytes / dump.size :
        dump.state === 'checking' ? dump.number / dump.files : 0);
    return <div className="np-transfers">
        <div className="np-transfer">
            <div><h2>{t('USB drive')}</h2>{t('About 6 GB, to a FAT32 drive on the NAC. Takes about 15 minutes, longer with a slow drive.')}</div>
            <div className="np-btns">{active ?
                <Button primary disabled={busy || dump.state === 'stopping'} onClick={() => send({stop: '1'})}>{t('Stop')}</Button> :
                <Button primary disabled={busy} onClick={tap}>{t('Start dump')}</Button>}</div>
        </div>
        {part ? <div className="np-progress" aria-hidden="true"><div style={{width: Math.min(100, Math.round(part * 100)) + '%'}}/></div> : null}
        {text ? <div className={'np-copy' + (note || dump.state === 'failed' ? ' st-bad' : '')} role="status"
            data-testid="np-dump">{text}</div> : null}
        <div>{t('Keep the NAC on and the drive plugged in. You can leave this page meanwhile. An interrupted dump ' +
            'continues where it ended when you start it again with the same drive.')}</div>
    </div>;
}
