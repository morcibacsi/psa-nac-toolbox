/* The NAC's own navigation off the car's displays: see navmute.h */
#define _GNU_SOURCE
#include <ctype.h>
#include <dirent.h>
#include <fcntl.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#include "navmute.h"

/* One line per build, as tools/firmware_tables.py prints it: the send() of
 * InfoNavMsg (0x169), NavNomRueMsg (the street, 0x229), NavZoomMsg (the pop-up)
 * and NavLaneMsg (the lanes), then InfoNav2Msg::setAdvisedSpeed (0x1E9) */
const struct navmute_lib navmute_libs[NAVMUTE_LIBS] = {
    /* 42.01.72.32, 42.03.31.32, 42.03.33.42, 44.02.16.52, 44.06.44.22, 44.07.05.22, 44.07.33.32 */
    {{{0x16898, 0xebffbd24}, {0x0e6f0, 0xebffdd8e}, {0x0db8c, 0xebffe067}, {0x102b8, 0xebffd69c}}, 0x17028},
    /* 44.02.13.12 */
    {{{0x1688c, 0xebffbd27}, {0x0e6e8, 0xebffdd90}, {0x0db88, 0xebffe068}, {0x102b0, 0xebffd69e}}, 0x1701c},
};

/* ExportController: the CAN thread's call of the frame builder */
const struct exportmute_build exportmute_builds[EXPORTMUTE_BUILDS] = {
    {0x1f4b4, 0xebffff42},  /* 42.01.72.32 */
    {0x1f534, 0xebffff42},  /* 42.03.31.32, 42.03.33.42 */
    {0x1f528, 0xebffff3e},  /* 44.02.13.12, 44.02.16.52, 44.06.44.22 */
    {0x1f524, 0xebffff3e},  /* 44.07.05.22, 44.07.33.32 */
};

/* around the call, the same in all four */
static const struct { unsigned offset, word; } around[] = {
    {0x00, 0xe92d41f0},  /* push {r4-r8, lr} */
    {0x04, 0xe24dde82},  /* sub sp, sp, #0x820 */
    {0x24, 0xe58d1824},  /* str r1, [sp, #0x824] */
    {0x2c, 0xe2506000},  /* subs r6, r0, #0 */
    {0x30, 0x0a00001e},  /* beq: sent */
};

/* in InfoNav2Msg::setAdvisedSpeed, around NAVSPEED_AT */
static const struct { unsigned offset, word; } speed_around[] = {
    {0x04, 0xe92d43f0},  /* push {r4-r9, lr} */
    {0x08, 0xe1a04000},  /* mov r4, r0 */
    {0x14, 0xe594200c},  /* ldr r2, [r4, #12] */
    {0x1c, 0xe24dd00c},  /* sub sp, sp, #12 */
    {0x20, 0xe7936000},  /* ldr r6, [r3, r0] */
    {0xe0, 0xe7c87103},  /* strb r7, [r8, r3, lsl #2] */
};

/* around ExportController's call */
static const struct { int offset; unsigned word; } export_around[] = {
    {-0x2c, 0xe5901044},  /* ldr r1, [r0, #0x44]: the source */
    {-0x10, 0xe1a02005},  /* mov r2, r5: the list to fill */
    {0x04, 0xe3500000},   /* cmp r0, #0 */
    {0x08, 0xba000004},   /* blt: nothing to send */
    {0x18, 0xe5923020},   /* ldr r3, [r2, #0x20] */
    {0x1c, 0xe12fff33},   /* blx r3: send it */
};

/* in the function it calls */
static const struct { unsigned offset, word; } export_builder[] = {
    {0x04, 0xe92d43f0},  /* push {r4-r9, lr} */
    {0x18, 0xe1a05001},  /* mov r5, r1 */
    {0x50, 0xe2450009},  /* sub r0, r5, #9 */
    {0x54, 0xe3500007},  /* cmp r0, #7 */
};

/* around ExternalAmpDelegate's timer, from its MOV */
static const struct { int offset; unsigned word; } amp_around[] = {
    {-0x04, 0xe12fff3c},  /* blx ip: the amplifier's volume to 0 */
    {0x04, 0xe1a00004},   /* mov r0, r4 */
    {0x08, 0xe3a02000},   /* mov r2, #0: then QObject::startTimer */
    {AMPHOLD_BRANCH - 8, 0xe5d48018},  /* ldrb r8, [r4, #0x18]: the volume before the mute */
    {AMPHOLD_BRANCH - 4, 0xe1580005},  /* cmp r8, r5: the new one */
};

/* The programs changed: the process name (its file's too, if given), and the
 * mapped file the offsets are in */
struct program { const char *comm, *exe, *mapped; };
static const struct program navigation = {NAVMUTE_PROCESS, NULL, NAVMUTE_LIBRARY};
static const struct program exporter = {EXPORTMUTE_PROCESS, EXPORTMUTE_PROGRAM, EXPORTMUTE_PROGRAM};
static const struct program amplifier = {AMPHOLD_PROCESS, AMPHOLD_PROGRAM, AMPHOLD_PROGRAM};

static pthread_mutex_t lock = PTHREAD_MUTEX_INITIALIZER;
static int ended;
#define UNKNOWN "this firmware isn't in navmute.c's table"

static int is_program(const char *pid, const struct program *program)
{
    char path[64], name[32] = {0}, exe[256];
    if (program->exe) {  /* a thread may have been given another name */
        snprintf(path, sizeof path, "/proc/%.20s/exe", pid);
        ssize_t len = readlink(path, exe, sizeof exe - 1);
        size_t end = strlen(program->exe);
        if (len >= (ssize_t)end && !memcmp(exe + len - end, program->exe, end))
            return 1;
    }
    snprintf(path, sizeof path, "/proc/%.20s/comm", pid);
    int fd = open(path, O_RDONLY | O_CLOEXEC);
    if (fd < 0)
        return 0;
    ssize_t n = read(fd, name, sizeof name - 1);
    close(fd);
    if (n > 0 && name[n - 1] == '\n')
        name[n - 1] = 0;
    return n > 0 && !strcmp(name, program->comm);
}

/* Where the mapped file's code starts in the process, 0 when it isn't there */
static uint64_t code_base(const char *pid, const char *mapped)
{
    char path[64], line[512];
    uint64_t base = 0;
    snprintf(path, sizeof path, "/proc/%.20s/maps", pid);
    FILE *f = fopen(path, "re");
    while (f && !base && fgets(line, sizeof line, f)) {
        unsigned long long from, to, offset;
        char perms[8];
        if (strstr(line, mapped) &&
            sscanf(line, "%llx-%llx %7s %llx", &from, &to, perms, &offset) == 4 && perms[2] == 'x' && offset == 0)
            base = from;
    }
    if (f)
        fclose(f);
    return base;
}

static int get_word(int mem, uint64_t at, unsigned *word)
{
    return pread64(mem, word, sizeof *word, (off64_t)at) == (ssize_t)sizeof *word;
}

/* Its memory, with the code's base in *base; -1 with *why */
static int open_memory(const char *pid, const char *mapped, uint64_t *base, const char **why)
{
    char path[64];
    *base = code_base(pid, mapped);
    if (!*base) {
        *why = "its display code isn't loaded";
        return -1;
    }
    snprintf(path, sizeof path, "/proc/%.20s/mem", pid);
    int mem = open(path, O_RDWR | O_CLOEXEC);
    if (mem < 0)
        *why = "no access to its memory";
    return mem;
}

/* Every word checked is as this build has it, or as we left it: the calls now
 * in calls, the limit's instruction in *speed */
static int speed_is(int mem, uint64_t base, const struct navmute_lib *lib, unsigned *speed)
{
    unsigned word;
    for (size_t k = 0; k < sizeof speed_around / sizeof *speed_around; k++)
        if (!get_word(mem, base + lib->speed + speed_around[k].offset, &word) || word != speed_around[k].word)
            return 0;
    return get_word(mem, base + lib->speed + NAVSPEED_AT, speed) &&
           (*speed == NAVSPEED_OWN || (*speed & ~255u) == NAVSPEED_OURS);
}

static int calls_are(int mem, uint64_t base, const struct navmute_lib *lib, unsigned *calls)
{
    unsigned word;
    for (int i = 0; i < NAVMUTE_SITES; i++) {
        uint64_t start = base + lib->sites[i].start;
        for (size_t k = 0; k < sizeof around / sizeof *around; k++)
            if (!get_word(mem, start + around[k].offset, &word) || word != around[k].word)
                return 0;
        if (!get_word(mem, start + NAVMUTE_CALL, &calls[i]) ||
            (calls[i] != lib->sites[i].call && calls[i] != NAVMUTE_NOP))
            return 0;
    }
    return 1;
}

static int set_speed(const char *pid, int value, const char **why)
{
    uint64_t base;
    int mem = open_memory(pid, NAVMUTE_LIBRARY, &base, why);
    if (mem < 0)
        return 0;
    unsigned now, want = value < 0 ? NAVSPEED_OWN : NAVSPEED_OURS | (unsigned)(value & 255);
    const struct navmute_lib *lib = navmute_libs, *end = navmute_libs + NAVMUTE_LIBS;
    while (lib < end && !speed_is(mem, base, lib, &now))
        lib++;
    int result = 1;
    if (lib == end) {
        *why = UNKNOWN;
        result = 0;
    } else if (now != want) {
        result = 2;
        if (pwrite64(mem, &want, sizeof want, (off64_t)(base + lib->speed + NAVSPEED_AT)) != (ssize_t)sizeof want) {
            *why = "writing its memory failed";
            result = 0;
        }
    }
    close(mem);
    return result;
}

static int set_process(const char *pid, int on, const char **why)
{
    uint64_t base;
    int mem = open_memory(pid, NAVMUTE_LIBRARY, &base, why);
    if (mem < 0)
        return 0;
    /* everything checked before anything is written */
    unsigned now[NAVMUTE_SITES];
    const struct navmute_lib *lib = navmute_libs, *end = navmute_libs + NAVMUTE_LIBS;
    while (lib < end && !calls_are(mem, base, lib, now))
        lib++;
    int result = lib < end;
    if (!result)
        *why = UNKNOWN;
    for (int i = 0; i < NAVMUTE_SITES && result; i++) {
        unsigned want = on ? NAVMUTE_NOP : lib->sites[i].call;
        uint64_t at = base + lib->sites[i].start + NAVMUTE_CALL;
        if (now[i] == want)
            continue;
        if (pwrite64(mem, &want, sizeof want, (off64_t)at) != (ssize_t)sizeof want) {
            *why = "writing its memory failed";
            result = 0;
        } else {
            result = 2;
        }
    }
    close(mem);
    return result;
}

unsigned arm_branch(unsigned top, unsigned at, unsigned to)
{
    return top << 24 | ((to - at - 8) >> 2 & 0xffffff);
}

unsigned arm_target(unsigned at, unsigned word)
{
    unsigned distance = word & 0xffffff;
    if (distance & 0x800000)
        distance |= 0xff000000;
    return at + 8 + (distance << 2);
}

/* The program is this build, with its own call or ours in *call */
static int export_is(int mem, uint64_t base, const struct exportmute_build *build, unsigned *call)
{
    unsigned word;
    uint64_t at = base + build->call, builder = base + arm_target(build->call, build->word);
    for (size_t k = 0; k < sizeof export_around / sizeof *export_around; k++)
        if (!get_word(mem, at + (uint64_t)(int64_t)export_around[k].offset, &word) || word != export_around[k].word)
            return 0;
    for (size_t k = 0; k < sizeof export_builder / sizeof *export_builder; k++)
        if (!get_word(mem, builder + export_builder[k].offset, &word) || word != export_builder[k].word)
            return 0;
    return get_word(mem, at, call) &&
           (*call == build->word || *call == arm_branch(0xeb, build->call, EXPORTMUTE_CHECK));
}

static int set_export(const char *pid, int on, const char **why)
{
    uint64_t base;
    int mem = open_memory(pid, EXPORTMUTE_PROGRAM, &base, why);
    if (mem < 0)
        return 0;
    unsigned now, word;
    const struct exportmute_build *build = exportmute_builds, *end = exportmute_builds + EXPORTMUTE_BUILDS;
    while (build < end && !export_is(mem, base, build, &now))
        build++;
    if (build == end) {
        *why = UNKNOWN;
        close(mem);
        return 0;
    }
    const unsigned check[EXPORTMUTE_WORDS] = {
        0xe351000a,  /* cmp r1, #10: Android Auto? */
        0x03e00000,  /* mvneq r0, #0: -1 */
        0x012fff1e,  /* bxeq lr */
        arm_branch(0xea, EXPORTMUTE_CHECK + 12, arm_target(build->call, build->word)),
    };
    unsigned want = on ? arm_branch(0xeb, build->call, EXPORTMUTE_CHECK) : build->word;
    int result = now == want ? 1 : 2;
    for (unsigned i = 0; i < EXPORTMUTE_WORDS && on && result; i++) {  /* before anything calls them */
        uint64_t at = base + EXPORTMUTE_CHECK + 4 * i;
        if (get_word(mem, at, &word) && word == check[i])
            continue;
        if (pwrite64(mem, &check[i], sizeof word, (off64_t)at) != (ssize_t)sizeof word ||
            !get_word(mem, at, &word) || word != check[i])
            result = 0;
    }
    if (result == 2 && pwrite64(mem, &want, sizeof want, (off64_t)(base + build->call)) != (ssize_t)sizeof want)
        result = 0;
    if (!result)
        *why = "writing its memory failed";
    close(mem);
    return result;
}

unsigned amphold_timer(int ms)
{
    /* an ARM immediate: 8 bits, here also shifted left by 2 (rotated right by 30) */
    return ms < 256 ? 0xe3a01000u | (unsigned)ms : 0xe3a01f00u | (unsigned)ms >> 2;
}

/* The timer's MOV is there, its own or ours, with the branch that belongs to it */
static int amp_is(int mem, uint64_t at, unsigned *timer, unsigned *branch)
{
    unsigned word;
    for (size_t k = 0; k < sizeof amp_around / sizeof *amp_around; k++)
        if (!get_word(mem, at + (uint64_t)(int64_t)amp_around[k].offset, &word) || word != amp_around[k].word)
            return 0;
    return get_word(mem, at, timer) && (*timer & ~0xfffu) == 0xe3a01000u &&
           get_word(mem, at + AMPHOLD_BRANCH, branch) &&
           (*branch == AMPHOLD_OWN_BRANCH || *branch == AMPHOLD_OUR_BRANCH);
}

/* Where the timer's MOV is, from the program's start; 0 when not exactly once */
static unsigned find_amp(int mem, uint64_t base)
{
    static unsigned known;  /* under the lock: the last place, looked at first */
    unsigned page[1024], timer, branch, found = 0;
    if (known && amp_is(mem, base + known, &timer, &branch))
        return known;
    for (unsigned from = 0; from < 0x100000; from += sizeof page) {
        if (pread64(mem, page, sizeof page, (off64_t)(base + from)) != (ssize_t)sizeof page)
            break;  /* the end of its code */
        for (unsigned i = 0; i < sizeof page / sizeof *page; i++)
            if ((page[i] & ~0xfffu) == 0xe3a01000u && amp_is(mem, base + from + 4 * i, &timer, &branch)) {
                if (found)
                    return 0;
                found = from + 4 * i;
            }
    }
    return known = found;
}

static int set_amp(const char *pid, int ms, const char **why)
{
    uint64_t base;
    int mem = open_memory(pid, AMPHOLD_PROGRAM, &base, why);
    if (mem < 0)
        return 0;
    unsigned at = find_amp(mem, base), timer, branch;
    int result = 1;
    if (!at || !amp_is(mem, base + at, &timer, &branch)) {
        *why = "this firmware's ExternalAmpDelegate has other code";
        close(mem);
        return 0;
    }
    unsigned want_timer = ms > 0 ? amphold_timer(ms) : AMPHOLD_OWN_TIMER;
    unsigned want_branch = ms > 0 ? AMPHOLD_OUR_BRANCH : AMPHOLD_OWN_BRANCH;
    if (timer != want_timer || branch != want_branch) {
        result = 2;
        if (pwrite64(mem, &want_timer, sizeof want_timer, (off64_t)(base + at)) != (ssize_t)sizeof want_timer ||
            pwrite64(mem, &want_branch, sizeof want_branch, (off64_t)(base + at + AMPHOLD_BRANCH)) !=
                (ssize_t)sizeof want_branch) {
            *why = "writing its memory failed";
            result = 0;
        }
    }
    close(mem);
    return result;
}

/* set (set_process, set_speed, set_export or set_amp) on the running program */
static int set_locked(const struct program *program, int (*set)(const char *, int, const char **), int value,
                      const char **why)
{
    DIR *proc = opendir("/proc");
    struct dirent *entry;
    int result = 0;
    *why = "it isn't running";
    while (proc && !result && (entry = readdir(proc)))
        if (isdigit((unsigned char)entry->d_name[0]) && is_program(entry->d_name, program))
            result = set(entry->d_name, value, why);
    if (proc)
        closedir(proc);
    return result;
}

int navmute_set(int on, const char **why)
{
    const char *ignored;
    int result = 0;
    if (!why)
        why = &ignored;
    pthread_mutex_lock(&lock);
    if (on && ended)
        *why = "the service is ending";
    else
        result = set_locked(&navigation, set_process, on, why);
    pthread_mutex_unlock(&lock);
    return result;
}

int navspeed_set(int value, const char **why)
{
    const char *ignored;
    int result = 0;
    if (!why)
        why = &ignored;
    pthread_mutex_lock(&lock);
    if (value >= 0 && ended)
        *why = "the service is ending";
    else
        result = set_locked(&navigation, set_speed, value, why);
    pthread_mutex_unlock(&lock);
    return result;
}

int exportmute_set(int on, const char **why)
{
    const char *ignored;
    int result = 0;
    if (!why)
        why = &ignored;
    pthread_mutex_lock(&lock);
    if (on && ended)
        *why = "the service is ending";
    else
        result = set_locked(&exporter, set_export, on, why);
    pthread_mutex_unlock(&lock);
    return result;
}

int amphold_set(int ms, const char **why)
{
    const char *ignored;
    int result = 0;
    if (!why)
        why = &ignored;
    if (ms > AMPHOLD_MAX)
        ms = AMPHOLD_MAX;
    pthread_mutex_lock(&lock);
    if (ms > 0 && ended)
        *why = "the service is ending";
    else
        result = set_locked(&amplifier, set_amp, ms, why);
    pthread_mutex_unlock(&lock);
    return result;
}

void navmute_end(void)
{
    const char *why;
    pthread_mutex_lock(&lock);
    ended = 1;
    set_locked(&navigation, set_process, 0, &why);
    set_locked(&navigation, set_speed, -1, &why);
    set_locked(&exporter, set_export, 0, &why);
    set_locked(&amplifier, set_amp, 0, &why);
    pthread_mutex_unlock(&lock);
}
