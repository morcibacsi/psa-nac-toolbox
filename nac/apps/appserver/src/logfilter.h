/* Takes the private data out of the logs, so that the events can still be
 * followed (logcopy.h copies them).
 *
 * Each private value becomes a stand-in, the same one everywhere in one copy:
 * street-3, wifi-1, mac-2, phone-1, vin-1. Empty and zero values stay as they
 * are: they are often the fault. Passwords and keys become <secret>.
 *
 * Positions are moved, all by the same distance in metres: the first one comes
 * to 30 N 40 W, in the Atlantic. Distances, turns, jumps and differences between
 * the programs stay. A position in a form that isn't known becomes <position>.
 * The shape of the route stays too: who has a map and time can find a long one.
 *
 * The system log (DLT) has far more sources than can be checked. Only the text
 * of the ones in sources[] is kept; of the others the time, the source and the
 * level, with <removed> for the text.
 *
 * Everything goes through twice: the first time to learn the values (a name can
 * come without quotes before it comes with them), the second time to write:
 *     f = logfilter_new();
 *     logfilter_dlt(f, ...), logfilter_text(f, ...) for every log;
 *     logfilter_write(f);
 *     the same again, now with the output
 *     logfilter_free(f);
 * The list of real values is only in memory. */
#ifndef APPSERVER_LOGFILTER_H
#define APPSERVER_LOGFILTER_H

#include <stddef.h>

struct logfilter;

enum logfilter_kind {
    LOGFILTER_APP,          /* our apps' logs, and what ps, netstat, ... print */
    LOGFILTER_JSON,         /* nac-aanav.log: one object per line */
    LOGFILTER_SPEEDLIMIT,   /* nac-speedlimit.log: CSV */
    LOGFILTER_KERNEL,       /* dmesg */
    LOGFILTER_JOURNAL,      /* journalctl */
};

/* Takes the output; not 0: stop */
typedef int (*logfilter_out)(void *ctx, const void *data, size_t len);

struct logfilter *logfilter_new(void);      /* NULL: no memory */
void logfilter_free(struct logfilter *f);

/* From now on the output is written */
void logfilter_write(struct logfilter *f);

/* One line, without its line end. The result is valid until the next call;
 * NULL: no memory. */
const char *logfilter_text(struct logfilter *f, enum logfilter_kind kind, const char *line, size_t len, size_t *out_len);

/* The next piece of a DLT file, of any size. end: it was the last one (what is
 * left of a cut-off message is dropped). Returns 0, or -1: no memory, or out
 * asked to stop. */
int logfilter_dlt(struct logfilter *f, const void *data, size_t len, int end, logfilter_out out, void *ctx);

#endif
