import {useEffect, useRef, useState} from 'react';
import {Button} from './shared/ui';
import {readLogs, bytesText, serverText} from './model';
import {t} from './i18n';

const POLL = 1000;
const PATIENCE = 30000;     // for the download to start, and for the NAC to answer

function active(download) { return download.state === 'preparing' || download.state === 'sending'; }

// "Download logs" on a phone. The browser saves nac-appserver's GET /logs.zip, but shows nothing
// until the NAC has collected the files, and the page can't see what the browser does. So it
// follows "download" in GET logs.json (nac/apps/appserver/src/logcopy.h), and the button waits
// until that ends: the NAC makes one download at a time.
// `started`: called once the browser was sent to url.
export default function LogDownload({bridge, url, started}) {
    const [state, setState] = useState(null);       // {busy, bad, button, text}
    const cancel = useRef(null);
    const timer = useRef(null);

    function ask(done) {
        cancel.current = bridge.request('GET', 'logs.json', null, (problem, reply) => {
            cancel.current = null;
            const read = problem ? null : readLogs(reply);
            done(problem ? serverText(problem.message) : read ? '' : t('Unexpected answer from the App service.'), read && read.download);
        });
    }
    // before: the number of the last download before this one (null: this one was seen running); since: the last sign of progress
    function later(before, since) {
        timer.current = setTimeout(() => ask((problem, download) => {
            const late = Date.now() - since > PATIENCE;
            if (download && (active(download) || download.number !== before)) {
                show(download);
            } else if (late) {
                setState({bad: true, text: problem ? t('No connection to the NAC. Check the download in the browser.') :
                    t('The download didn\'t start. Try again.')});
            } else {
                later(before, since);
            }
        }), POLL);
    }
    function show(download) {
        const size = bytesText(download.bytes);
        if (active(download)) {
            setState(download.state === 'preparing' ? preparing :
                {busy: true, button: t('Downloading...'), text: t('Downloading... {size} so far.', {size})});
            later(null, Date.now());                        // seen running: the next other state is its end
        } else if (download.state === 'done') {
            setState({text: t('Download finished ({size}). The ZIP file is with this device\'s downloads.', {size})});
        } else {
            setState({bad: true, text: t('The download was interrupted. Try again.')});
        }
    }
    const preparing = {busy: true, button: t('Preparing...'),
        text: t('Collecting the logs on the NAC. This can take a few minutes.')};

    function tap() {
        clearTimeout(timer.current);
        if (cancel.current) { cancel.current(); }
        setState(preparing);
        ask((problem, download) => {
            if (problem) {
                setState({bad: true, text: t('Not downloaded: {why}', {why: problem})});
            } else if (download && active(download)) {      // another device's, or from before a reload
                show(download);
            } else {
                window.location.href = url;                 // an attachment: the page stays
                started();
                if (download) {
                    later(download.number, Date.now());
                } else {                                    // an App service from before "download"
                    setState({text: t('Download requested. It can take a minute to start.')});
                }
            }
        });
    }

    // Opened again while a download runs: go on showing it.
    useEffect(() => {
        ask((problem, download) => { if (download && active(download)) { show(download); } });
        return () => {
            clearTimeout(timer.current);
            if (cancel.current) { cancel.current(); }
        };
    }, []);

    const busy = !!state && !!state.busy;
    return <div>
        <div className="np-transfer" data-testid="np-download">
            <div><h2>{t('This device')}</h2>{t('Save all logs in one ZIP file.')}</div>
            <div className="np-btns"><Button primary disabled={busy} onClick={tap}>
                {busy ? state.button : t('Download logs')}</Button></div>
        </div>
        {state ? <div className={'np-copy' + (state.bad ? ' st-bad' : '')} role="status"
            data-testid="np-download-status">{state.text}</div> : null}
    </div>;
}
