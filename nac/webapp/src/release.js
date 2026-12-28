// The newest NAC release, for "Install" on a phone: the branch "downloads" of the project has it and
// latest.json about it (.github/workflows/downloads.yml). The files attached to a release on GitHub
// can't be read by another site's page; those in a branch can.
import {repoUrl} from './repoLink.js';

export const DOWNLOADS = repoUrl.replace('//github.com/', '//raw.githubusercontent.com/') + '/downloads/';
const MAX_SIZE = 64 * 1024 * 1024;      // UPLOAD_MAX in nac/apps/appserver/src/upload.h

// The text of a small ASCII file, from an ArrayBuffer.
function ascii(buffer) {
    const bytes = new Uint8Array(buffer);
    let out = '';
    for (let i = 0; i < bytes.length && i < 4096; i++) { out += String.fromCharCode(bytes[i]); }
    return out;
}

// latest.json as {version, file, size, sha256}, or null when it isn't one.
export function readRelease(buffer) {
    let data = null;
    try { data = JSON.parse(ascii(buffer)); } catch (error) { return null; }
    return data && /^[0-9]{1,9}$/.test(data.version) && data.file === 'nac-release-' + data.version + '.tar.gz' &&
        data.size > 0 && data.size <= MAX_SIZE && /^[0-9a-f]{64}$/.test(data.sha256) ? data : null;
}

// Whether the release is what the NAC has: every release brings these two apps under its number.
// An app without a version is one whose install broke off, so the release is offered again.
export function hasRelease(release, apps) {
    return apps.every(app => app.version) && ['appserver', 'usbupdate'].every(name =>
        apps.some(app => app.app === name && app.version === release.version));
}

// SHA-256 in hex. The browser's own (crypto.subtle) isn't there on a page over plain http.
export function sha256(buffer) {
    const bytes = new Uint8Array(buffer);
    const n = bytes.length;
    const total = ((n + 8 >> 6) + 1) * 64;
    const root = (value, power) => { const r = Math.pow(value, power); return (r - Math.floor(r)) * 4294967296 | 0; };
    const k = [];
    const h = [];
    for (let p = 2; k.length < 64; p++) {
        let prime = true;
        for (let d = 2; d * d <= p; d++) { if (p % d === 0) { prime = false; } }
        if (!prime) { continue; }
        if (h.length < 8) { h.push(root(p, 1 / 2)); }
        k.push(root(p, 1 / 3));
    }
    const byte = i => i < n ? bytes[i] : i === n ? 128 : i < total - 4 ? 0 : n * 8 >>> (total - 1 - i) * 8 & 255;
    const turn = (x, by) => x >>> by | x << 32 - by;
    const w = [];
    for (let at = 0; at < total; at += 64) {
        let [a, b, c, d, e, f, g, last] = h;
        for (let i = 0; i < 64; i++) {
            if (i < 16) {
                const j = at + i * 4;
                w[i] = byte(j) << 24 | byte(j + 1) << 16 | byte(j + 2) << 8 | byte(j + 3);
            } else {
                const x = w[i - 15];
                const y = w[i - 2];
                w[i] = w[i - 16] + (turn(x, 7) ^ turn(x, 18) ^ x >>> 3) + w[i - 7] + (turn(y, 17) ^ turn(y, 19) ^ y >>> 10) | 0;
            }
            const one = last + (turn(e, 6) ^ turn(e, 11) ^ turn(e, 25)) + (e & f ^ ~e & g) + k[i] + w[i] | 0;
            const two = (turn(a, 2) ^ turn(a, 13) ^ turn(a, 22)) + (a & b ^ a & c ^ b & c) | 0;
            last = g; g = f; f = e; e = d + one | 0; d = c; c = b; b = a; a = one + two | 0;
        }
        [a, b, c, d, e, f, g, last].forEach((value, i) => { h[i] = h[i] + value | 0; });
    }
    return h.map(value => ('0000000' + (value >>> 0).toString(16)).slice(-8)).join('');
}
