import {N} from './i18n.js';

// Texts the page gets from elsewhere and shows through t() or serverText(). Only for lang.cjs,
// which collects the texts to translate: nothing imports this file, so it isn't in the page.

// Titles and labels of the settings descriptions (nac/apps/*/share/*/settings) without a text of
// the page's own (settingDescriptions in App.jsx)
N('Android Auto full screen');
N('Speed limits');
N('Texts');
N('Show your own texts (after the NAC restarts)');
N('Swipe volume');
N('Update unlock');
N('Prepare the NAC for a genuine firmware update inserted on USB');
N('Language of this page');

// Status rows (nac/apps/appserver/src/settings.c, speedlimit.c)
N('Now');
N('Maps');
N('ELM327 WebSocket port');
N('ELM327 Bluetooth adapter');
N('ELM327 Bluetooth PIN');
N('Automatic');
N('Default PIN');
N('Custom PIN');
N('Waiting for a GPS position');
N('No map installed');
N('No limit on this road');
N('The limit isn\'t known here');
N('The limit can\'t be sent to the car');
N('The GPS receiver doesn\'t answer');
N('None. Copy a nac-speedmap file to a USB drive');

// Errors (shared/socketBridge.js, nac/apps/appserver/src/logcopy.c and dump.c,
// nac/apps/appserver/share/appserver/nacdump*.sh)
N('The bridge did not answer in time.');
N('Cannot connect to the bridge.');
N('Could not send the request to the bridge.');
N('Invalid reply from the bridge.');
N('The bridge refused the request.');
N('The connection closed before the bridge answered.');
N('That drive isn\'t plugged in any more');
N('A copy is already running');
N('The USB updater is using the drive. Try again in a minute.');
N('A NAC dump is being written to a USB drive');
N('A dump is already running');
N('The dump\'s script is missing. Install the App service again');
N('The dump ended without a result. Start it again to continue');
N('This NAC\'s storage isn\'t laid out as the emulator expects');
N('Another program is using the drive');
N('The drive was removed');
N('The drive can\'t be written to');
N('The drive was removed too early, or is still in use');
