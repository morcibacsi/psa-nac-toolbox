import {Button} from './shared/ui';
import {driveText} from './model';
import {t} from './i18n';

// With more than one USB drive on the NAC: which one. pick(drive), or close() for Cancel.
export default function DriveChoice({drives, pick, close}) {
    return <div className="np-popup" role="dialog" aria-label={t('Choose a USB drive')}>
        <div className="np-note-title">{t('Copy to which drive?')}</div>
        {drives.map(drive => <button type="button" key={drive.id} className="np-drive" data-drive={drive.id}
            onClick={() => pick(drive)}><span className="st-ititle">{drive.name}</span>
            <span className="st-isum">{driveText(drive)}</span></button>)}
        <div className="np-btns"><Button onClick={close}>{t('Cancel')}</Button></div>
    </div>;
}
