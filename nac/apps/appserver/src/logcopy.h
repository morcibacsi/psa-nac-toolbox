/* Copies the custom apps' logs to a USB drive, for the NAC settings page.
 *
 * GET logs.json:
 *   {"ok":true,"data":{"api":1,
 *     "drives":[{"id":"1234-ABCD","name":"Kingston DataTraveler","size":15518924800,"free":15000000000}],
 *     "copy":{"state":"idle"|"copying"|"done"|"failed","drive":"1234-ABCD","files":7,"bytes":1300000,
 *             "folder":"nac-logs/2026-12-15_18-30-05","error":"","private":false},
 *     "download":{"number":1,"state":"idle"|"preparing"|"sending"|"done"|"failed","bytes":1300000},
 *     "crashes":0}}
 *   The drives are the FAT partitions of USB disks the NAC has mounted under
 *   /media; "id" is the folder there (the volume's UUID). "copy" is the
 *   latest copy since the service started, "download" the latest GET /logs.zip
 *   (logcopy_zip below); its number goes up with each one.
 *   "crashes" is how many crash reports there are now.
 * POST logs.json, data {"drive":"1234-ABCD"}: starts a copy in the background
 *   and replies as GET does. Refused for a drive that isn't in the list and
 *   while another copy or a dump (dump.h) runs. With "private":"include" in the data the private
 *   data goes along; anything else, and the default, is without it.
 *
 * Without the private data (logfilter.h) every text goes through the filter,
 * twice, which takes up to some minutes: "files" stays 0 through the first
 * half. The system log is packed again, and the crash reports and
 * nac-aanav-raw.log are left out. A copy with it is in <date>_<time>-PRIVATE.
 *
 * Each copy has its own folder on the drive, nac-logs/<date>_<time>/:
 *   info.txt         whether the private data is in it, versions, uptime, the clock the logs use, the apps'
 *                    settings (the values of PINs, keys and passwords left out)
 *   nac-*.log        from /tmp, the older half of a rotated one as *.log.1
 *   startup/         the logs in /tmp/nac-custom, the start.d scripts' output
 *   syslog/          the NAC's system log, if logging was on (dltlog.h)
 *   system/          what dmesg, journalctl, ps, ... print now
 *   crash/           the NAC's own crash reports (only with the private data)
 *   update.log, aawifi-events.log   from the custom folder
 *
 * The NAC mounts drives read-only: the copy remounts the drive read-write and
 * back. The USB updater (start.d/40-usbupdate.sh) does the same, so both hold
 * LOGCOPY_LOCK while they use a drive: a symbolic link to "pid-<their pid>",
 * which is made in one step and tells a lock left by a killed process. */
#ifndef APPSERVER_LOGCOPY_H
#define APPSERVER_LOGCOPY_H

#include <stddef.h>
#include <stdio.h>

#define LOGCOPY_LOCK "/tmp/nac-usbdrive.lock"
#define LOGCOPY_PRIVATE "include"   /* "private" in the requests */

/* Tests: use dir/proc/mounts, dir/sys, dir/media, dir/tmp and dir/bin/mount
 * instead of the NAC's own. */
void logcopy_root(const char *dir);

/* For dump.c, which writes to the same drives: that folder ("" on the NAC), the drives as the
 * members of a JSON array, the mount point of the drive id (-1: not plugged in), and whether
 * a copy of the logs runs. */
const char *logcopy_root_dir(void);
void logcopy_put_drives(FILE *out);
int logcopy_drive(const char *id, char *mount, size_t size);
int logcopy_busy(void);

/* 1 when the api=1 request is for logs.json, with its reply in *reply
 * (malloc'd; NULL: no memory); 0 when it is for another path. */
int logcopy_api(const char *request, const char *version, char **reply);

/* The download for the phone page (GET /logs.zip on nac-appserver's -W port):
 * head (the HTTP response head), then the files a copy to USB has, as one ZIP
 * archive written to fd as it is read: nac-logs_<date>_<time>/info.txt,
 * system/, the logs. private: with the private data, as above (and -PRIVATE
 * in the folder's name). Stored, not compressed. 0 when it was all written, -1
 * when not (the client went away, no memory), -2 when another download runs
 * (nothing written). */
int logcopy_zip(int fd, const char *version, const char *head, int private);

#endif
