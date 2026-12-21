/*
 * nac-securetime: read or set the NAC's "secure time", the trusted clock the
 * firmware's signature verifier checks update certificates against.
 *
 * Old firmware can't install a genuine PSA update once the update's signing
 * certificate has expired relative to this clock: libsecuUtils.so calls
 * CMS_verify with X509_VERIFY_PARAM_set_time(secureTime), and secureTime is a
 * 4-byte Unix timestamp in persistence under ERG_OVIP_SECURE_DATE_AND_TIME
 * (ldbid 0, the public database). pkim_crlGetSecureTime() reads it with no
 * monotonic check, so setting it to the update's own creation time (which is
 * inside the certificate's validity window by construction) lets the genuine,
 * still-hash- and signature-checked package verify. See
 * docs/development/SECURE_TIME_UPDATE_FIX.md.
 *
 *   nac-securetime -g                     print the current secure time
 *   nac-securetime -d YYYYMMDDHHMMSS       set it from a MediaCreationDate
 *   nac-securetime -s UNIXSECONDS          set it from a Unix timestamp
 *   nac-securetime -n -d YYYYMMDDHHMMSS    show what -d would write, write nothing
 *   nac-securetime -a APP ...              use APP as the persistence client name
 *
 * The persistence library registers over D-Bus, so the caller must set
 * DBUS_SYSTEM_BUS_ADDRESS=unix:path=/run/dbus/system_bus_socket (an SSH shell
 * does not have it, and pclInitLibrary then fails with -36). Writing the key
 * may need a client name whose resource table grants write access to it; -a
 * overrides the default. Stop the SecureDateAndTime service first, or it may
 * overwrite the value from GPS/RTC before the update reads it.
 *
 * Like nac-urlpsa this program is dynamically linked against the NAC's own
 * libraries and carries no libc: its own _start and raw system calls only.
 */
#include "datetime.h"

#ifndef VERSION
#define VERSION "dev"
#endif

#define DEFAULT_APP "ovip-sys-brw-webbrowser"
#define KEY "ERG_OVIP_SECURE_DATE_AND_TIME"
#define LDBID_PUBLIC 0
#define SHUTDOWN_NONE 0

int pclInitLibrary(const char *appname, int shutdownMode);
int pclDeinitLibrary(void);
int pclKeyReadData(unsigned int ldbid, const char *resource_id, unsigned int user_no, unsigned int seat_no,
                   unsigned char *buffer, int buffer_size);
int pclKeyWriteData(unsigned int ldbid, const char *resource_id, unsigned int user_no, unsigned int seat_no,
                    const unsigned char *buffer, int buffer_size);

/* --- no libc: system calls (ARM EABI) ----------------------------------------- */

static long sys3(long nr, long a, long b, long c)
{
    register long r0 __asm__("r0") = a;
    register long r1 __asm__("r1") = b;
    register long r2 __asm__("r2") = c;
    register long r7 __asm__("r7") = nr;
    __asm__ volatile("svc #0" : "+r"(r0) : "r"(r1), "r"(r2), "r"(r7) : "memory");
    return r0;
}

static void out(const char *s)
{
    long n = 0;
    while (s[n])
        n++;
    sys3(4 /* write */, 1, (long)s, n);
}

static __attribute__((noreturn)) void quit(int code)
{
    for (;;)
        sys3(248 /* exit_group */, code, 0, 0);
}

/* gcc may turn loops into these calls. */
void *memset(void *d, int c, unsigned long n)
{
    unsigned char *p = d;
    while (n--)
        *p++ = (unsigned char)c;
    return d;
}

void *memcpy(void *d, const void *s, unsigned long n)
{
    unsigned char *p = d;
    const unsigned char *q = s;
    while (n--)
        *p++ = *q++;
    return d;
}

static int streq(const char *a, const char *b)
{
    while (*a && *a == *b)
        a++, b++;
    return *a == *b;
}

/* decimal string -> long, or -1 on a bad or empty string */
static long parse_long(const char *s)
{
    long v = 0;
    if (!s || !*s)
        return -1;
    for (const char *p = s; *p; p++) {
        if (*p < '0' || *p > '9')
            return -1;
        if (v > (2147483647L - (*p - '0')) / 10) /* checked first: long is 32 bits here */
            return -1;
        v = v * 10 + (*p - '0');
    }
    return v;
}

static void line(const char *name, const char *value)
{
    out(name);
    out(value);
    out("\n");
}

static void line_long(const char *name, long v)
{
    char buf[24], tmp[24];
    int n = 0, i = 0;
    unsigned long u = (unsigned long)v;
    if (v < 0) { /* the persistence library's error codes are negative */
        buf[i++] = '-';
        u = 0UL - u;
    }
    do {
        tmp[n++] = (char)('0' + u % 10);
        u /= 10;
    } while (u);
    while (n)
        buf[i++] = tmp[--n];
    buf[i] = '\0';
    line(name, buf);
}

/* --- entry -------------------------------------------------------------------- */

int securetime_main(int argc, char **argv);

__asm__(".text\n.global _start\n.type _start,%function\n_start:\n"
        "  mov fp, #0\n  mov lr, #0\n  ldr r0, [sp]\n  add r1, sp, #4\n"
        "  bic sp, sp, #7\n  bl securetime_main\n  mov r7, #248\n  svc #0\n");

static __attribute__((noreturn)) void fail_init(int r)
{
    line_long("SECURETIME_ERROR=pclInitLibrary failed: ", r);
    if (r == -36)
        out("SECURETIME_HINT=set DBUS_SYSTEM_BUS_ADDRESS=unix:path=/run/dbus/system_bus_socket\n");
    quit(1);
}

int securetime_main(int argc, char **argv)
{
    const char *app = DEFAULT_APP;
    const char *datetime = 0;
    const char *unixsec = 0;
    int get = 0, dry = 0;

    for (int i = 1; i < argc; i++) {
        if (streq(argv[i], "-V")) {
            out("nac-securetime " VERSION "\n");
            quit(0);
        } else if (streq(argv[i], "-g")) {
            get = 1;
        } else if (streq(argv[i], "-n")) {
            dry = 1;
        } else if (streq(argv[i], "-a") && i + 1 < argc) {
            app = argv[++i];
        } else if (streq(argv[i], "-d") && i + 1 < argc) {
            datetime = argv[++i];
        } else if (streq(argv[i], "-s") && i + 1 < argc) {
            unixsec = argv[++i];
        } else {
            out("usage: nac-securetime -g | -d YYYYMMDDHHMMSS | -s UNIXSECONDS "
                "[-n] [-a application-name] [-V]\n");
            quit(2);
        }
    }

    int modes = get + (datetime ? 1 : 0) + (unixsec ? 1 : 0);
    if (modes != 1) {
        out("SECURETIME_ERROR=give exactly one of -g, -d or -s\n");
        quit(2);
    }

    char iso[21];

    if (get) {
        int r = pclInitLibrary(app, SHUTDOWN_NONE);
        if (r < 0)
            fail_init(r);
        unsigned char raw[8];
        memset(raw, 0, sizeof raw);
        int n = pclKeyReadData(LDBID_PUBLIC, KEY, 0, 0, raw, 4);
        pclDeinitLibrary();
        if (n != 4) {
            line_long("SECURETIME_ERROR=pclKeyReadData returned ", n);
            quit(1);
        }
        long epoch = (long)raw[0] | ((long)raw[1] << 8) | ((long)raw[2] << 16) | ((long)raw[3] << 24);
        dt_epoch_to_iso(epoch, iso);
        line_long("SECURETIME_NOW=", epoch);
        line("SECURETIME_NOW_ISO=", iso);
        quit(0);
    }

    long epoch;
    if (datetime) {
        epoch = dt_basic_to_epoch(datetime);
        if (epoch < 0) {
            out("SECURETIME_ERROR=bad datetime (want 14 digits YYYYMMDDHHMMSS, UTC, <= 2037)\n");
            quit(2);
        }
    } else {
        epoch = parse_long(unixsec);
        if (epoch < 0) {
            out("SECURETIME_ERROR=bad unix timestamp (want decimal seconds, <= 2147483647)\n");
            quit(2);
        }
    }

    dt_epoch_to_iso(epoch, iso);
    if (dry) {
        line_long("SECURETIME_DRYRUN=", epoch);
        line("SECURETIME_DRYRUN_ISO=", iso);
        quit(0);
    }

    unsigned char raw[4];
    raw[0] = (unsigned char)(epoch & 0xFF);
    raw[1] = (unsigned char)((epoch >> 8) & 0xFF);
    raw[2] = (unsigned char)((epoch >> 16) & 0xFF);
    raw[3] = (unsigned char)((epoch >> 24) & 0xFF);

    int r = pclInitLibrary(app, SHUTDOWN_NONE);
    if (r < 0)
        fail_init(r);
    int n = pclKeyWriteData(LDBID_PUBLIC, KEY, 0, 0, raw, 4);
    pclDeinitLibrary();
    if (n != 4) {
        line_long("SECURETIME_ERROR=pclKeyWriteData returned ", n);
        out("SECURETIME_HINT=a negative value is a persistence error; try -a with the owning "
            "application name (the one whose resource table grants write to the key)\n");
        quit(1);
    }
    line_long("SECURETIME_SET=", epoch);
    line("SECURETIME_SET_ISO=", iso);
    quit(0);
}
