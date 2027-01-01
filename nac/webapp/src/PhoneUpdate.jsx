import {useEffect, useRef, useState} from 'react';
import {Button} from './shared/ui';
import {updateFile, olderText} from './model';
import {DOWNLOADS, readRelease, hasRelease, sha256} from './release';
import {t} from './i18n';

const POLL = 2000;
const PATIENCE = 5 * 60 * 1000;     // for the updater to finish, nac-appserver restarts included
const STALLED = 20000;              // a download without a byte for so long has failed
const REACH = 10000;                // for the NAC to answer before a release is sent to it

// "Install an update" on a phone: the file goes to nac-appserver's POST /update/<name>, into the
// USB updater's inbox, which installs it as from a stick; GET /update/<job> says how it goes
// (nac/apps/appserver/src/upload.h). base: http://<NAC>:18303/. http: the phone launcher's NAC_HTTP.
// onDone: read the settings again, which shows "Reading..." in place of this view for a moment, so
// the state is kept by App: {busy, bad, text, lines, job, since}.
// The newest release comes from GitHub (release.js) with the launcher's NAC_DOWNLOAD (download; an
// older launcher has none). release, also kept by App: {info, file} or {problem: true}. The phone may
// have the internet or the NAC, but not both at once: file is what was downloaded, kept until the
// NAC has it, so the person can change networks in between.
export default function PhoneUpdate({base, http, download, apps, onDone, state, setState, release, setRelease}) {
    const [ask, setAsk] = useState(null);           // {file, text}: older than installed; no file: the release
    const input = useRef(null);
    const cancel = useRef(null);
    const fetching = useRef(null);
    const timer = useRef(null);

    // Back here (or after a reload) while an install runs: follow it again.
    useEffect(() => {
        if (state && state.busy && state.job) { follow(state.job, state.since); }
        // left while something was sent or downloaded, which stopped it
        if (state && state.busy && !state.job) { setState(null); }
        if (download && !(release && release.info)) { look(); }
        return () => {
            clearTimeout(timer.current);
            if (fetching.current) { fetching.current(); }
            if (cancel.current) { cancel.current(); }
        };
    }, []);

    function send(method, url, body, done, progress) {
        cancel.current = http(method, url, body, (status, text) => {
            cancel.current = null;
            let reply = null;
            try { reply = JSON.parse(text); } catch (e) { reply = null; }
            done(reply ? '' : status ? t('Unexpected answer (HTTP {status})', {status}) : t('No connection to the NAC'), reply);
        }, progress);
    }
    function follow(job, since) {
        send('GET', base + 'update/' + job, null, (problem, reply) => {
            const late = Date.now() - since > PATIENCE;
            if (reply && reply.ok && reply.state === 'done') {
                const lines = reply.result.split('\n').filter(line => line);
                const bad = lines.some(line => !/: installed |is already installed$|^NAC (manager package|release) |: not used, /.test(line));
                setState({bad, text: bad ? t('Finished with problems:') : t('Installed.'), lines});
                onDone();
            } else if (reply && reply.ok && reply.state === 'gone') {
                setState({bad: true, text: t('The NAC no longer knows this update. See the log below.')});
                onDone();
            } else if (late) {
                setState({bad: true, text: reply && reply.state === 'waiting' ?
                    t('The USB updater hasn\'t taken the file. Is it installed and running?') :
                    t('No result from the NAC yet. Look at the log below later.')});
            } else {
                setState({busy: true, job, since, text: !reply ? t('Installing (waiting for the NAC to answer)...') :
                    reply.state === 'waiting' ? t('Waiting for the USB updater...') : t('Installing...')});
                timer.current = setTimeout(() => follow(job, since), POLL);
            }
        });
    }
    // done(status, ArrayBuffer), status 0: no connection. fetching.current stops it.
    function get(url, done, progress) {
        let stalled = null;
        let abort = null;
        function stop() {
            clearTimeout(stalled);
            fetching.current = null;
            if (abort) { abort(); }
        }
        function wait() {
            clearTimeout(stalled);
            stalled = setTimeout(() => { stop(); done(0, null); }, STALLED);
        }
        wait();
        fetching.current = stop;
        abort = download(url, (status, buffer) => {
            abort = null;
            stop();
            done(status, buffer);
        }, loaded => { wait(); if (progress) { progress(loaded); } });
    }
    function look() {
        setRelease(null);
        // a new address each time: GitHub keeps the last answer for some minutes
        get(DOWNLOADS + 'latest.json?' + new Date().getTime(), (status, buffer) => {
            const info = status === 200 ? readRelease(buffer) : null;
            setRelease(info ? {info} : {problem: true});
        });
    }
    function installRelease() {
        const info = release.info;
        setAsk(null);
        if (release.file) { sendRelease(info, release.file); return; }
        const downloading = loaded => setState({busy: true, text: t('Downloading {file}: {percent}%',
            {file: info.file, percent: Math.min(100, Math.round(100 * loaded / info.size))})});
        downloading(0);
        get(DOWNLOADS + info.file, (status, buffer) => {
            if (!status) {
                setState({bad: true, text: t('No connection to GitHub. Switch this device to mobile data or a Wi-Fi network ' +
                    'with internet, keep this page open and tap Install again.')});
            } else if (status !== 200) {
                setRelease({problem: true});        // a newer release has replaced it
                setState({bad: true, text: t('The release can\'t be downloaded now (HTTP {status}). Try again in a few minutes.',
                    {status})});
            } else if (buffer.byteLength !== info.size || sha256(buffer) !== info.sha256) {
                setState({bad: true, text: t('The downloaded file is damaged. Try again.')});
            } else {
                setRelease({info, file: buffer});
                sendRelease(info, buffer);
            }
        }, downloading);
    }
    // Asks the NAC for an answer first: without one the upload would only hang.
    function sendRelease(info, file) {
        let answered = false;
        function result(problem) {
            if (answered) { return; }
            answered = true;
            clearTimeout(timer.current);
            if (problem) {
                if (cancel.current) { cancel.current(); cancel.current = null; }
                setState({bad: true, text: t('The release is downloaded, but the NAC doesn\'t answer. Connect this device to ' +
                    'the NAC\'s Wi-Fi network again, keep this page open and tap Install.')});
            } else { upload(info.file, file, () => setRelease({info})); }
        }
        setState({busy: true, text: t('Connecting to the NAC...')});
        timer.current = setTimeout(() => result(true), REACH);
        send('GET', base + 'update/job-phone-0-0', null, (problem, reply) => result(!reply));
    }
    function upload(name, file, sent) {
        setAsk(null);
        setState({busy: true, text: t('Sending {file}...', {file: name})});
        send('POST', base + 'update/' + encodeURIComponent(name), file, (problem, reply) => {
            if (problem || !reply.ok) {
                setState({bad: true, text: t('Not sent: {why}', {why: problem || reply.error})});
            } else {
                const since = Date.now();
                if (sent) { sent(); }
                setState({busy: true, job: reply.job, since, text: t('Sent. Waiting for the USB updater...')});
                follow(reply.job, since);
            }
        }, part => setState({busy: true, text: t('Sending {file}: {percent}%', {file: name, percent: Math.round(part * 100)})}));
    }
    function chosen(e) {
        const file = e.target.files && e.target.files[0];
        e.target.value = '';
        if (!file) { return; }
        const update = updateFile(file.name);
        if (!update) {
            setState({bad: true, text: t('{file} isn\'t a NAC update file. Choose nac-release-<version>.tar.gz, ' +
                'nac-update-<app>-<version>.tar.gz or nac-speedmap-<region>-<date>.dat, renamed back if the ' +
                'phone added something like " (1)" to the name.', {file: file.name})});
            return;
        }
        const older = olderText(update, apps);
        if (older) { setState(null); setAsk({file, text: older}); } else { upload(file.name, file); }
    }

    const busy = !!state && !!state.busy;
    const info = release && release.info;
    const installed = !!info && hasRelease(info, apps);
    function chooseRelease() {
        const older = olderText(updateFile(info.file), apps);
        if (older) { setState(null); setAsk({text: older}); } else { installRelease(); }
    }
    // under the release, whose button is at the top: further down it is off a small screen
    const status = state ? <div>
        <div className={'np-copy' + (state.bad ? ' st-bad' : '')} role="status"
            data-testid="np-upload-status">{state.text}</div>
        {state.lines ? <pre className="np-log">{state.lines.join('\n')}</pre> : null}
    </div> : null;
    return <div className="np-transfers" data-testid="np-upload">
        <input ref={input} type="file" accept=".gz,.dat" style={{display: 'none'}} onChange={chosen}
            data-testid="np-upload-file" />
        {ask ? <div className="np-downgrade" role="alertdialog" aria-label={t('Install older version')} data-testid="np-upload-ask">
            <h2>{t('Install an older version?')}</h2>
            <div>{ask.text} {t('Installation will briefly stop affected apps.')}</div>
            <div className="np-btns np-confirm"><Button onClick={() => setAsk(null)}>{t('Cancel')}</Button>
                <Button primary onClick={() => ask.file ? upload(ask.file.name, ask.file) : installRelease()}>{t('Install')}</Button></div></div> : null}
        {download && !ask ? <div className="np-transfer" data-testid="np-release">
            <div><h2>{info ? t('NAC release {version}', {version: info.version}) : t('Newest NAC release')}</h2>
                {!release ? t('Looking for the newest release...') :
                    !info ? t('GitHub can\'t be reached, or has no release to download. This device needs internet for this.') :
                        installed ? t('This is the newest release, and it is installed.') :
                            release.file ? t('Downloaded, not sent to the NAC yet.') :
                                t('This is the newest release. This device downloads it from GitHub and sends it to the NAC.')}{' '}
                {info && !installed ? <strong className="np-install-warning">
                    {t('Installation will briefly stop affected apps.')}</strong> : null}
            </div>
            {release && !installed ? <div className="np-btns">{info ?
                <Button primary disabled={busy} onClick={chooseRelease}>{t('Install')}</Button> :
                <Button primary disabled={busy} onClick={look}>{t('Try again')}</Button>}</div> : null}
        </div> : null}
        {download ? status : null}
        {ask ? null :
            <div className="np-transfer">
                <div><h2>{t('Install an update from this device')}</h2>
                    {t('Choose a NAC release, app update or speed limit map.')}{' '}
                    <strong className="np-install-warning">
                        {t('Installation starts immediately and briefly stops affected apps.')}</strong>
                </div>
                <div className="np-btns"><Button primary disabled={busy} onClick={() => input.current.click()}>
                    {t('Choose file')}</Button></div>
            </div>}
        {download ? null : status}
    </div>;
}
