/*
 * nac-rawcan: hand one raw CAN frame to the VUC (bench test only).
 *
 *   nac-rawcan [-n] [-d device] [-S socket] [-s spy] [-l log] [-w seconds] ID BYTE x 8   (hex)
 *   nac-rawcan 268 32 10 00 00 00 00 00 00
 *
 *   -n   print the message, don't write it
 *   -d   write somewhere else than /dev/vuc_can (a file, for testing)
 *   -w   how long to watch the link after the write (default 2)
 *   -l   the log, added to (default /tmp/nac-rawcan.log); the same lines are printed
 *   -S, -s   where the copies of the link's frames come from: nac-appserver's
 *        socket, or without it the device (/tmp/nac-appserver.spy, /dev/vuc_spy)
 *
 * What the log can show: that the driver took the message, that it went over the
 * link to the VUC, that the VUC acknowledged it, and what the VUC wrote to its own
 * text log meanwhile. NOT that the frame reached the CAN bus: the VUC may drop it
 * after the acknowledgement. Only something on the bus can tell (run_test.py).
 * A copy can be missing: the driver drops the oldest when its queue is full.
 *
 * The question it answers: does the VUC put a frame on the bus that the NAC
 * only receives in its own tables (0x268, the camera's speed limit)?
 * SensorFramework's setSignals refuses such a frame, so this writes the message
 * libCanPlugIn.so's sendSensorData would: 42 01 <ID, 2 bytes> 08 <8 bytes>.
 *
 * Only 0x169 (the control: the NAC sends it normally) and 0x268 are accepted.
 * One write per run. The VUC may keep repeating a frame, also over a reboot of
 * the NAC: send the idle values afterwards. The device is opened write-only,
 * so nothing is taken from SensorFramework, which reads it.
 */

#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <signal.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <time.h>
#include <unistd.h>

static int hex(const char *s, unsigned long max, unsigned long *out)
{
    char *end;
    if (!*s || strspn(s, "0123456789abcdefABCDEF") != strlen(s)) return -1;
    errno = 0;
    *out = strtoul(s, &end, 16);
    return errno || *end || *out > max ? -1 : 0;
}

static FILE *logfile;
static long started;

static long now_ms(void)
{
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return ts.tv_sec * 1000L + ts.tv_nsec / 1000000L;
}

/* One line, printed and logged, with the ms since the start */
static void say(const char *fmt, ...)
{
    char line[1024];
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(line, sizeof line, fmt, ap);
    va_end(ap);
    long t = now_ms() - started;
    printf("%5ld ms  %s\n", t, line);
    fflush(stdout);
    if (logfile) {
        fprintf(logfile, "%5ld ms  %s\n", t, line);
        fflush(logfile);
    }
}

static int spy_open(const char *sock_path, const char *dev)
{
    struct sockaddr_un a;
    memset(&a, 0, sizeof a);
    a.sun_family = AF_UNIX;
    snprintf(a.sun_path, sizeof a.sun_path, "%s", sock_path);
    int fd = socket(AF_UNIX, SOCK_SEQPACKET, 0);
    if (fd >= 0 && connect(fd, (struct sockaddr *)&a, sizeof a) == 0) {
        say("watching the link through nac-appserver (%s)", sock_path);
        return fd;
    }
    if (fd >= 0) close(fd);
    fd = open(dev, O_RDONLY | O_NONBLOCK);
    if (fd >= 0) say("watching the link on %s", dev);
    else say("can't watch the link: %s: %s", dev, strerror(errno));
    return fd;
}

/* The copies of the link's frames (docs/research/CAN.md): byte 0 is 1 from the
 * VUC, 0 to it; from byte 8 "aa aa", sequence, length, payload. An
 * acknowledgement has length 0 and the frame's sequence with 0x20 set. */
static void watch(int fd, const unsigned char *msg, size_t msg_len, double seconds)
{
    int sent = 0, acked = 0, seq = -1;
    long copies = 0, until = now_ms() + (long)(seconds * 1000), left;
    while ((left = until - now_ms()) > 0) {
        struct pollfd p = {.fd = fd, .events = POLLIN};
        if (poll(&p, 1, (int)left) <= 0) continue;
        unsigned char b[4096];
        ssize_t n = read(fd, b, sizeof b);
        if (n < 0 && (errno == EAGAIN || errno == EINTR)) continue;
        if (n <= 0) {
            say("the link's copies stopped");
            break;
        }
        copies++;
        if (n < 12 || b[8] != 0xaa || b[9] != 0xaa) continue;
        const unsigned char *pay = b + 12;
        size_t have = (size_t)n - 12, len = b[11] < have ? b[11] : have;
        if (b[0] == 0 && len >= msg_len && (pay[0] & 0x3f) == 2 && memcmp(pay + 1, msg + 1, msg_len - 1) == 0) {
            sent = 1;
            seq = b[10];
            say("on the link to the VUC (sequence %02x)", seq);
        } else if (b[0] == 1 && b[11] == 0 && sent && !acked && b[10] == (seq | 0x20)) {
            acked = 1;
            say("acknowledged by the VUC");
        } else if (b[0] == 1 && len > 1 && (pay[0] & 0x3f) == 7) {
            char text[256];
            size_t k = 0;
            for (size_t i = 1; i < len && k + 1 < sizeof text; i++)
                if (pay[i] >= 0x20 && pay[i] < 0x7f) text[k++] = (char)pay[i];
            text[k] = 0;
            say("VUC log: %s", text);
        }
    }
    say("SUMMARY: %s, %s (%ld copies seen). The bus itself isn't visible from here.",
        sent ? "sent to the VUC" : "NOT seen on the link", acked ? "acknowledged" : "no acknowledgement seen", copies);
}

int main(int argc, char **argv)
{
    const char *sock_path = "/tmp/nac-appserver.spy", *spy_dev = "/dev/vuc_spy", *log_path = "/tmp/nac-rawcan.log";
    double seconds = 2;
    const char *dev = "/dev/vuc_can";
    int dry = 0, i = 1;
    for (; i < argc && argv[i][0] == '-'; i++) {
        if (strcmp(argv[i], "-n") == 0) dry = 1;
        else if (strcmp(argv[i], "-d") == 0 && i + 1 < argc) dev = argv[++i];
        else if (strcmp(argv[i], "-S") == 0 && i + 1 < argc) sock_path = argv[++i];
        else if (strcmp(argv[i], "-s") == 0 && i + 1 < argc) spy_dev = argv[++i];
        else if (strcmp(argv[i], "-l") == 0 && i + 1 < argc) log_path = argv[++i];
        else if (strcmp(argv[i], "-w") == 0 && i + 1 < argc) seconds = atof(argv[++i]);
        else break;
    }
    unsigned long id, v;
    if (argc - i != 9 || hex(argv[i], 0x7ff, &id)) {
        fprintf(stderr, "usage: nac-rawcan [-n] [-d device] [-S socket] [-s spy] [-l log] [-w seconds] ID BYTE x 8 (hex)\n");
        return 2;
    }
    if (id != 0x169 && id != 0x268) {
        fprintf(stderr, "only 169 and 268 are allowed\n");
        return 2;
    }
    unsigned char m[13] = {0x42, 0x01, (unsigned char)(id >> 8), (unsigned char)id, 8};
    for (int k = 0; k < 8; k++) {
        if (hex(argv[i + 1 + k], 0xff, &v)) {
            fprintf(stderr, "bad byte: %s\n", argv[i + 1 + k]);
            return 2;
        }
        m[5 + k] = (unsigned char)v;
    }
    char shown[3 * sizeof m + 1];
    for (size_t k = 0; k < sizeof m; k++) snprintf(shown + 3 * k, 4, "%02x ", m[k]);
    shown[3 * sizeof m - 1] = 0;
    if (dry) {
        printf("would write: %s -> %s\n", shown, dev);
        return 0;
    }

    signal(SIGPIPE, SIG_IGN);
    started = now_ms();
    logfile = fopen(log_path, "a");
    if (!logfile) say("no log file: %s: %s", log_path, strerror(errno));
    time_t wall = time(NULL);
    char date[32];
    strftime(date, sizeof date, "%Y-%m-%d %H:%M:%S", localtime(&wall));
    say("---- %s, frame 0x%03lx", date, id);
    int spy = spy_open(sock_path, spy_dev);  /* before the write, or its copy is missed */

    int fd = open(dev, O_WRONLY);
    if (fd < 0) {
        say("FAILED: open %s: %s", dev, strerror(errno));
        return 1;
    }
    say("writing %s -> %s", shown, dev);
    ssize_t n = write(fd, m, sizeof m);
    int e = errno;
    close(fd);
    if (n != (ssize_t)sizeof m) {
        say("FAILED: write: %ld (%s)", (long)n, n < 0 ? strerror(e) : "short");
        return 1;
    }
    say("the driver took %ld bytes", (long)n);
    if (spy >= 0) {
        watch(spy, m, sizeof m, seconds);
        close(spy);
    }
    if (logfile) fclose(logfile);
    return 0;
}
