/*
 * nac-pclblob: read or write a raw Persistence Client Library (PCL) record.
 *
 * A general companion to nac-securetime for keys that are not a 4-byte public
 * value. It initialises PCL under a chosen client name and reads or writes the
 * raw bytes of a key in a chosen logical database (ldbid), printing/accepting
 * them as hex.
 *
 * Its first use is the SWL update downgrade gate. swl-manager compares the
 * media version against an "installed version" it keeps in its own local
 * persistence (not the running system): app name "swl-manager", ldbid 0xff,
 * key ERG_OIP_SWL_VERSION_INFO, a 231-byte record whose four version bytes sit
 * at offsets 9..12. The record is validated only by its size and byte[0]==1,
 * with no checksum, so reading it, lowering bytes 9..12, and writing it back
 * makes any genuine (older) package compare as an upgrade -- "Upgrade allowed"
 * -- without touching the signed media. See SECURE_TIME_UPDATE_FIX.md and the
 * downgrade section of the docs.
 *
 *   nac-pclblob -r                         read KEY (default size 231) as hex
 *   nac-pclblob -r -n 1304 -k KEY          read a different key / size
 *   nac-pclblob -w DEADBEEF                 write the given raw bytes to KEY
 *   nac-pclblob -l 0 -k ERG_... -r          choose the ldbid (0x.. or decimal)
 *   nac-pclblob -a swl-manager ...          choose the PCL client name
 *   nac-pclblob --groups 10055,10569 -w HEX   setgroups first (secured-key write)
 *
 * Defaults target the version key: app "swl-manager", ldbid 0xff,
 * key ERG_OIP_SWL_VERSION_INFO. Needs
 * DBUS_SYSTEM_BUS_ADDRESS=unix:path=/run/dbus/system_bus_socket (pclInitLibrary
 * returns -36 otherwise). Writing needs a client name whose resource table
 * grants write to the key; -a overrides it. A "secure" key is additionally gated
 * by the caller's Unix groups (the secured-data daemon checks the connecting
 * process's groups, not the PCL name): for a public secured key run as root with
 * --groups 10055,10569 (persrw_pb, persistency), as the owning service does.
 *
 * Like nac-securetime: dynamically linked against the NAC's own libraries,
 * no libc, own _start and raw system calls only.
 */

#ifndef VERSION
#define VERSION "dev"
#endif

#define DEFAULT_APP "swl-manager"
#define DEFAULT_KEY "ERG_OIP_SWL_VERSION_INFO"
#define DEFAULT_LDBID 0xff
#define DEFAULT_SIZE 231
#define MAX_BUF 4096
#define SHUTDOWN_NONE 0

int pclInitLibrary(const char *appname, int shutdownMode);
int pclDeinitLibrary(void);
int pclKeyReadData(unsigned int ldbid, const char *resource_id, unsigned int user_no, unsigned int seat_no,
                   unsigned char *buffer, int buffer_size);
int pclKeyWriteData(unsigned int ldbid, const char *resource_id, unsigned int user_no, unsigned int seat_no,
                    const unsigned char *buffer, int buffer_size);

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

/* decimal, or 0x-prefixed hex, -> long; -1 on a bad or empty string */
static long parse_uint(const char *s)
{
    long v = 0;
    if (!s || !*s)
        return -1;
    if (s[0] == '0' && (s[1] == 'x' || s[1] == 'X')) {
        const char *p = s + 2;
        if (!*p)
            return -1;
        for (; *p; p++) {
            int d;
            if (*p >= '0' && *p <= '9') d = *p - '0';
            else if (*p >= 'a' && *p <= 'f') d = *p - 'a' + 10;
            else if (*p >= 'A' && *p <= 'F') d = *p - 'A' + 10;
            else return -1;
            if (v > (2147483647L - d) / 16)
                return -1;
            v = v * 16 + d;
        }
        return v;
    }
    for (const char *p = s; *p; p++) {
        if (*p < '0' || *p > '9')
            return -1;
        if (v > (2147483647L - (*p - '0')) / 10)
            return -1;
        v = v * 10 + (*p - '0');
    }
    return v;
}

/* setgroups(2): replace the supplementary group list, e.g. --groups 10055,10569
 * to gain persrw_pb + persistency so the secured-data daemon allows a write to a
 * public secured key -- it gates access by the caller's Unix groups, not by the
 * PCL application name. Comma-separated GIDs, decimal or 0x..; needs CAP_SETGID
 * (run as root). Returns 0, or -1 on a bad list / the syscall's negative errno. */
static int set_groups(const char *list)
{
    unsigned int gids[32];
    int n = 0;
    const char *p = list;
    while (*p) {
        char tok[16];
        int t = 0;
        while (*p && *p != ',') {
            if (t < 15)
                tok[t++] = *p;
            p++;
        }
        tok[t] = '\0';
        long g = parse_uint(tok);
        if (g < 0 || n >= 32)
            return -1;
        gids[n++] = (unsigned int)g;
        if (*p == ',')
            p++;
    }
    if (n == 0)
        return -1;
    return (int)sys3(206 /* setgroups32 */, n, (long)gids, 0);
}

static int hexval(char c)
{
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'a' && c <= 'f') return c - 'a' + 10;
    if (c >= 'A' && c <= 'F') return c - 'A' + 10;
    return -1;
}

/* decode a hex string into buf; returns byte count or -1 on a bad string */
static int hex_decode(const char *s, unsigned char *buf, int max)
{
    int n = 0;
    for (;;) {
        while (*s == ' ' || *s == ':')
            s++;
        if (!*s)
            break;
        int hi = hexval(*s++);
        int lo = hexval(*s++);
        if (hi < 0 || lo < 0 || n >= max)
            return -1;
        buf[n++] = (unsigned char)((hi << 4) | lo);
    }
    return n;
}

static const char HEX[] = "0123456789abcdef";

/* print buf as a hex string followed by a newline */
static void out_hex(const unsigned char *buf, int n)
{
    char line[2 * 64 + 1];
    int i = 0;
    while (n > 0) {
        int chunk = n > 64 ? 64 : n;
        for (i = 0; i < chunk; i++) {
            line[2 * i] = HEX[buf[i] >> 4];
            line[2 * i + 1] = HEX[buf[i] & 0xf];
        }
        line[2 * chunk] = '\0';
        out(line);
        buf += chunk;
        n -= chunk;
    }
    out("\n");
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
    if (v < 0) {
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

int pclblob_main(int argc, char **argv);

__asm__(".text\n.global _start\n.type _start,%function\n_start:\n"
        "  mov fp, #0\n  mov lr, #0\n  ldr r0, [sp]\n  add r1, sp, #4\n"
        "  bic sp, sp, #7\n  bl pclblob_main\n  mov r7, #248\n  svc #0\n");

static __attribute__((noreturn)) void fail_init(int r)
{
    line_long("PCLBLOB_ERROR=pclInitLibrary failed: ", r);
    if (r == -36)
        out("PCLBLOB_HINT=set DBUS_SYSTEM_BUS_ADDRESS=unix:path=/run/dbus/system_bus_socket\n");
    quit(1);
}

int pclblob_main(int argc, char **argv)
{
    const char *app = DEFAULT_APP;
    const char *key = DEFAULT_KEY;
    const char *writehex = 0;
    long ldbid = DEFAULT_LDBID;
    long size = DEFAULT_SIZE;
    int read = 0;
    const char *groups = 0;

    for (int i = 1; i < argc; i++) {
        if (streq(argv[i], "-V")) {
            out("nac-pclblob " VERSION "\n");
            quit(0);
        } else if (streq(argv[i], "-r")) {
            read = 1;
        } else if (streq(argv[i], "-a") && i + 1 < argc) {
            app = argv[++i];
        } else if (streq(argv[i], "-k") && i + 1 < argc) {
            key = argv[++i];
        } else if (streq(argv[i], "-w") && i + 1 < argc) {
            writehex = argv[++i];
        } else if (streq(argv[i], "-l") && i + 1 < argc) {
            ldbid = parse_uint(argv[++i]);
            if (ldbid < 0) { out("PCLBLOB_ERROR=bad ldbid (decimal or 0x..)\n"); quit(2); }
        } else if (streq(argv[i], "-n") && i + 1 < argc) {
            size = parse_uint(argv[++i]);
            if (size < 1 || size > MAX_BUF) { out("PCLBLOB_ERROR=bad size (1..4096)\n"); quit(2); }
        } else if (streq(argv[i], "--groups") && i + 1 < argc) {
            groups = argv[++i];
        } else {
            out("usage: nac-pclblob -r [-n size] | -w HEXBYTES "
                "[-k key] [-l ldbid] [-a application-name] [--groups g1,g2,..] [-V]\n");
            quit(2);
        }
    }

    if (read == (writehex != 0)) {
        out("PCLBLOB_ERROR=give exactly one of -r or -w\n");
        quit(2);
    }

    line("PCLBLOB_APP=", app);
    line("PCLBLOB_KEY=", key);
    line_long("PCLBLOB_LDBID=", ldbid);

    if (groups) {
        int gr = set_groups(groups);
        if (gr < 0) {
            line_long("PCLBLOB_ERROR=setgroups failed: ", gr);
            out("PCLBLOB_HINT=--groups needs CAP_SETGID (run as root); give a comma-separated GID list\n");
            quit(1);
        }
        line("PCLBLOB_GROUPS=", groups);
    }

    if (read) {
        int r = pclInitLibrary(app, SHUTDOWN_NONE);
        if (r < 0)
            fail_init(r);
        unsigned char buf[MAX_BUF];
        memset(buf, 0, (unsigned long)size);
        int n = pclKeyReadData((unsigned int)ldbid, key, 0, 0, buf, (int)size);
        pclDeinitLibrary();
        if (n < 0) {
            line_long("PCLBLOB_ERROR=pclKeyReadData returned ", n);
            quit(1);
        }
        line_long("PCLBLOB_LEN=", n);
        out("PCLBLOB_HEX=");
        out_hex(buf, n);
        quit(0);
    }

    unsigned char buf[MAX_BUF];
    int n = hex_decode(writehex, buf, MAX_BUF);
    if (n < 0) {
        out("PCLBLOB_ERROR=bad hex (even number of [0-9a-f], max 4096 bytes)\n");
        quit(2);
    }
    int r = pclInitLibrary(app, SHUTDOWN_NONE);
    if (r < 0)
        fail_init(r);
    int w = pclKeyWriteData((unsigned int)ldbid, key, 0, 0, buf, n);
    pclDeinitLibrary();
    if (w != n) {
        line_long("PCLBLOB_ERROR=pclKeyWriteData returned ", w);
        out("PCLBLOB_HINT=a negative value is a persistence error; try -a with the owning "
            "application name (the one whose resource table grants write to the key)\n");
        quit(1);
    }
    line_long("PCLBLOB_WROTE=", w);
    quit(0);
}
