/* A dump of the NAC for the PSA NAC Emulator (github.com/DrumSlayers/psa-nac-emulator) on a
 * USB drive, for the NAC settings page.
 *
 * GET dump.json:
 *   {"ok":true,"data":{"api":1,
 *     "drives":[...],                       as in logs.json (logcopy.h)
 *     "dump":{"state":"idle"|"starting"|"copying"|"checking"|"stopping"|"done"|"stopped"|"failed",
 *             "drive":"1234-ABCD","folder":"nac-dump-20270101-120000",
 *             "file":"mmcblk1p2.part0003","number":7,"files":23,     the file it is at
 *             "bytes":1300000000,"size":6000000000,                  copied, and about in all
 *             "error":"","writable":false}}}
 *   "checking": everything is read back from the drive. "writable": the drive couldn't be made
 *   read-only again at the end. An unfinished dump of this NAC on the drive is continued, and
 *   then "files" and "size" are of what was missing.
 * POST dump.json, data {"drive":"1234-ABCD"}: starts one and replies as GET does. Refused
 *   while another dump or a copy of the logs runs.
 * POST dump.json, data {"stop":"1"}: stops it. The finished files stay.
 *
 * The work is done by share/appserver/nacdump.sh and nacdump-job.sh, which go on when this
 * service restarts. All that is known about a dump is in their files in DUMP_JOB, so a dump
 * that NAC Manager started is shown too, and the other way round. */
#ifndef APPSERVER_DUMP_H
#define APPSERVER_DUMP_H

#define DUMP_JOB "/tmp/.nacdump"

/* 1 when the api=1 request is for dump.json, with its reply in *reply (malloc'd; NULL: no
 * memory); 0 when it is for another path. */
int dump_api(const char *request, char **reply);

/* Whether a dump runs now */
int dump_running(void);

#endif
