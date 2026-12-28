/* navmute.c against a child process that looks like NavigationApp: its name, and
 * a mapped file with the library's name and the words navmute checks. Then the
 * same with ExportController and ExternalAmpDelegate. */
#define _GNU_SOURCE
#include <fcntl.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/prctl.h>
#include <sys/wait.h>
#include <unistd.h>

#include "navmute.h"

static int failures;
#define CHECK(c, ...) do { if (!(c)) { failures++; printf("FAIL %s:%d: ", __FILE__, __LINE__); \
                           printf(__VA_ARGS__); printf("\n"); } } while (0)

#define SIZE 0x18000
static unsigned words[SIZE / 4];
static const struct navmute_lib *build;  /* the one the child looks like */
static char dir[] = "/tmp/test_navmuteXXXXXX", lib[64];

static void fill(void)
{
    memset(words, 0, sizeof words);
    for (int i = 0; i < NAVMUTE_SITES; i++) {
        unsigned *fn = words + build->sites[i].start / 4;
        fn[0] = 0xe92d41f0; fn[1] = 0xe24dde82; fn[9] = 0xe58d1824;
        fn[10] = build->sites[i].call; fn[11] = 0xe2506000; fn[12] = 0x0a00001e;
    }
    unsigned *limit = words + build->speed / 4;
    limit[1] = 0xe92d43f0; limit[2] = 0xe1a04000; limit[5] = 0xe594200c;
    limit[7] = 0xe24dd00c; limit[8] = 0xe7936000; limit[0xe0 / 4] = 0xe7c87103;
    limit[NAVSPEED_AT / 4] = NAVSPEED_OWN;
}

/* The child: answers each byte on its pipe with its four call words, then the limit's */
static pid_t start(const char *name, int *ask, int *answer)
{
    int in[2], out[2];
    FILE *f = fopen(lib, "w");
    if (!f || fwrite(words, sizeof words, 1, f) != 1 || fclose(f) || pipe(in) || pipe(out))
        exit(2);
    pid_t pid = fork();
    if (!pid) {
        int fd = open(lib, O_RDONLY);
        volatile unsigned *p = mmap(NULL, SIZE, PROT_READ | PROT_EXEC, MAP_PRIVATE, fd, 0);
        char c = 0;
        prctl(PR_SET_NAME, name);
        prctl(PR_SET_PDEATHSIG, SIGKILL);
        if (p == MAP_FAILED || write(out[1], &c, 1) != 1)
            _exit(2);
        while (read(in[0], &c, 1) == 1) {
            unsigned now[NAVMUTE_SITES + 1];
            for (int i = 0; i < NAVMUTE_SITES; i++)
                now[i] = p[(build->sites[i].start + NAVMUTE_CALL) / 4];
            now[NAVMUTE_SITES] = p[(build->speed + NAVSPEED_AT) / 4];
            if (write(out[1], now, sizeof now) != sizeof now)
                break;
        }
        _exit(0);
    }
    char c;
    if (read(out[0], &c, 1) != 1)
        exit(2);
    *ask = in[1];
    *answer = out[0];
    return pid;
}

static unsigned speed;  /* the limit's word in the last answer */

static int muted(int ask, int answer)  /* 1 all, 0 none, -1 mixed or other words */
{
    unsigned now[NAVMUTE_SITES + 1];
    int nops = 0, calls = 0;
    if (write(ask, "?", 1) != 1 || read(answer, now, sizeof now) != sizeof now)
        return -2;
    speed = now[NAVMUTE_SITES];
    for (int i = 0; i < NAVMUTE_SITES; i++) {
        nops += now[i] == NAVMUTE_NOP;
        calls += now[i] == build->sites[i].call;
    }
    return nops == NAVMUTE_SITES ? 1 : calls == NAVMUTE_SITES ? 0 : -1;
}

static void stop(pid_t pid)
{
    kill(pid, SIGKILL);
    waitpid(pid, NULL, 0);
}

/* A second build: found by its own words, and put back with its own calls */
static void other_build_tests(void)
{
    const char *why = "";
    int ask, answer;
    for (int i = 1; i < NAVMUTE_LIBS; i++) {
        build = &navmute_libs[i];
        fill();
        pid_t pid = start(NAVMUTE_PROCESS, &ask, &answer);
        CHECK(navmute_set(1, &why) == 2 && muted(ask, answer) == 1, "build %d: muted: %s", i, why);
        CHECK(navspeed_set(50, &why) == 2 && muted(ask, answer) == 1 && speed == 0xe3a07032, "build %d: %s", i, why);
        CHECK(navmute_set(0, &why) == 2 && navspeed_set(-1, &why) == 2 && muted(ask, answer) == 0 &&
                  speed == NAVSPEED_OWN, "build %d: as it was", i);
        stop(pid);
    }
}

/* ---- ExportController ---------------------------------------------------- */

#define PROGRAM_SIZE 0x29000
static unsigned program[PROGRAM_SIZE / 4];

static void fill_program(const struct exportmute_build *b)
{
    memset(program, 0x5a, sizeof program);
    unsigned *call = program + b->call / 4, *builder = program + arm_target(b->call, b->word) / 4;
    call[-11] = 0xe5901044; call[-4] = 0xe1a02005; call[0] = b->word; call[1] = 0xe3500000;
    call[2] = 0xba000004; call[6] = 0xe5923020; call[7] = 0xe12fff33;
    builder[1] = 0xe92d43f0; builder[6] = 0xe1a05001; builder[20] = 0xe2450009; builder[21] = 0xe3500007;
}

/* The child: answers each byte with its whole program as it is in its memory */
static pid_t start_program(const char *path, const char *name, int *ask, int *answer)
{
    int in[2], out[2];
    FILE *f = fopen(path, "w");
    if (!f || fwrite(program, sizeof program, 1, f) != 1 || fclose(f) || pipe(in) || pipe(out))
        exit(2);
    pid_t pid = fork();
    if (!pid) {
        int fd = open(path, O_RDONLY);
        const char *p = mmap(NULL, PROGRAM_SIZE, PROT_READ | PROT_EXEC, MAP_PRIVATE, fd, 0);
        char c = 0;
        prctl(PR_SET_NAME, name);
        prctl(PR_SET_PDEATHSIG, SIGKILL);
        if (p == MAP_FAILED || write(out[1], &c, 1) != 1)
            _exit(2);
        while (read(in[0], &c, 1) == 1)
            for (size_t done = 0; done < PROGRAM_SIZE;) {
                ssize_t n = write(out[1], p + done, PROGRAM_SIZE - done);
                if (n <= 0)
                    _exit(2);
                done += (size_t)n;
            }
        _exit(0);
    }
    char c;
    if (read(out[0], &c, 1) != 1)
        exit(2);
    *ask = in[1];
    *answer = out[0];
    return pid;
}

static unsigned seen[PROGRAM_SIZE / 4];

static int differing(int ask, int answer)  /* words that aren't as in the file */
{
    int n = 0;
    if (write(ask, "?", 1) != 1)
        return -1;
    for (size_t done = 0; done < sizeof seen;) {
        ssize_t got = read(answer, (char *)seen + done, sizeof seen - done);
        if (got <= 0)
            return -1;
        done += (size_t)got;
    }
    for (size_t i = 0; i < PROGRAM_SIZE / 4; i++)
        n += seen[i] != program[i];
    return n;
}

static void export_tests(void)
{
    const char *why = "";
    char path[64];
    int ask, answer;
    const unsigned at = EXPORTMUTE_CHECK / 4;
    snprintf(path, sizeof path, "%s" EXPORTMUTE_PROGRAM, dir);
    CHECK(arm_target(0x1f528, 0xebffff3e) == 0x1f228 && arm_branch(0xeb, 0x1f528, 0x1f228) == 0xebffff3e &&
              arm_target(0x1f528, arm_branch(0xeb, 0x1f528, 0x28ff0)) == 0x28ff0, "branches, back and forward");
    CHECK(exportmute_set(1, &why) == 0 && strstr(why, "running"), "no ExportController: %s", why);
    for (int i = 0; i < EXPORTMUTE_BUILDS; i++) {
        const struct exportmute_build *b = &exportmute_builds[i];
        fill_program(b);
        pid_t pid = start_program(path, EXPORTMUTE_PROCESS, &ask, &answer);
        CHECK(exportmute_set(0, &why) == 1 && differing(ask, answer) == 0, "build %d: nothing to undo", i);
        CHECK(exportmute_set(1, &why) == 2 && differing(ask, answer) == 1 + EXPORTMUTE_WORDS,
              "build %d: muted, the call and our words only: %s", i, why);
        CHECK(seen[b->call / 4] >> 24 == 0xeb && arm_target(b->call, seen[b->call / 4]) == EXPORTMUTE_CHECK,
              "build %d: the call goes to our words: %08x", i, seen[b->call / 4]);
        CHECK(seen[at] == 0xe351000a && seen[at + 1] == 0x03e00000 && seen[at + 2] == 0x012fff1e &&
                  seen[at + 3] >> 24 == 0xea &&
                  arm_target(EXPORTMUTE_CHECK + 12, seen[at + 3]) == arm_target(b->call, b->word),
              "build %d: source 10 answers -1, the others go on to the builder", i);
        CHECK(exportmute_set(1, &why) == 1, "build %d: again: already so", i);
        CHECK(exportmute_set(0, &why) == 2 && differing(ask, answer) == EXPORTMUTE_WORDS &&
                  seen[b->call / 4] == b->word, "build %d: the call is back, our words stay", i);
        CHECK(exportmute_set(1, &why) == 2 && differing(ask, answer) == 1 + EXPORTMUTE_WORDS, "build %d: once more", i);
        stop(pid);
    }
    program[exportmute_builds[EXPORTMUTE_BUILDS - 1].call / 4 + 7]++;
    pid_t pid = start_program(path, EXPORTMUTE_PROCESS, &ask, &answer);
    CHECK(exportmute_set(1, &why) == 0 && strstr(why, "firmware") && differing(ask, answer) == 0,
          "another build is left alone: %s", why);
    stop(pid);
    fill_program(&exportmute_builds[0]);
    pid = start_program(path, "SomethingElse", &ask, &answer);
    CHECK(exportmute_set(1, &why) == 0 && differing(ask, answer) == 0, "another program is left alone");
    stop(pid);
    pid = start_program(path, EXPORTMUTE_PROCESS, &ask, &answer);
    CHECK(exportmute_set(1, &why) == 2, "muted: %s", why);
    navmute_end();
    CHECK(differing(ask, answer) == EXPORTMUTE_WORDS && seen[exportmute_builds[0].call / 4] == exportmute_builds[0].word,
          "the service's end puts the call back");
    CHECK(exportmute_set(1, &why) == 0 && strstr(why, "ending"), "and it stays so: %s", why);
    stop(pid);
    unlink(path);
}

/* ---- ExternalAmpDelegate ------------------------------------------------- */

static void fill_amp(unsigned at)
{
    unsigned *timer = program + at / 4;
    timer[-1] = 0xe12fff3c; timer[0] = AMPHOLD_OWN_TIMER; timer[1] = 0xe1a00004; timer[2] = 0xe3a02000;
    timer[AMPHOLD_BRANCH / 4 - 2] = 0xe5d48018; timer[AMPHOLD_BRANCH / 4 - 1] = 0xe1580005;
    timer[AMPHOLD_BRANCH / 4] = AMPHOLD_OWN_BRANCH;
}

static void amp_tests(void)
{
    /* 42.x, 44.x, and across a page's end */
    static const unsigned places[] = {0x225c0, 0x226e0, 0x20ffc};
    const char *why = "";
    char path[64];
    int ask, answer;
    pid_t pid;
    snprintf(path, sizeof path, "%s" AMPHOLD_PROGRAM, dir);
    CHECK(amphold_timer(60) == AMPHOLD_OWN_TIMER && amphold_timer(255) == 0xe3a010ff &&
              amphold_timer(256) == 0xe3a01f40 && amphold_timer(300) == 0xe3a01f4b &&
              amphold_timer(303) == 0xe3a01f4b && amphold_timer(400) == 0xe3a01f64, "the timer's numbers");
    CHECK(amphold_set(60, &why) == 0 && strstr(why, "running"), "no amplifier: %s", why);
    for (int i = 0; i < 3; i++) {
        unsigned timer = places[i] / 4, branch = (places[i] + AMPHOLD_BRANCH) / 4;
        memset(program, 0x5a, sizeof program);
        program[100] = AMPHOLD_OWN_TIMER;  /* the same instruction elsewhere */
        fill_amp(places[i]);
        pid = start_program(path, AMPHOLD_PROCESS, &ask, &answer);
        CHECK(amphold_set(0, &why) == 1 && differing(ask, answer) == 0, "place %d: nothing to undo", i);
        CHECK(amphold_set(60, &why) == 2 && differing(ask, answer) == 1 && seen[branch] == AMPHOLD_OUR_BRANCH,
              "place %d: 60 ms: only the branch: %s", i, why);
        CHECK(amphold_set(60, &why) == 1, "place %d: again: already so", i);
        CHECK(amphold_set(300, &why) == 2 && differing(ask, answer) == 2 && seen[timer] == 0xe3a01f4b,
              "place %d: 300 ms", i);
        CHECK(amphold_set(5000, &why) == 2 && differing(ask, answer) == 2 && seen[timer] == amphold_timer(AMPHOLD_MAX),
              "place %d: no longer than the most", i);
        CHECK(amphold_set(0, &why) == 2 && differing(ask, answer) == 0, "place %d: as it was", i);
        stop(pid);
    }
    /* There twice: neither is touched. The last place found is looked at first, so
     * these two are elsewhere. */
    program[(places[2] + 4) / 4]++;
    fill_amp(0x10000);
    fill_amp(0x18000);
    pid = start_program(path, AMPHOLD_PROCESS, &ask, &answer);
    CHECK(amphold_set(60, &why) == 0 && strstr(why, "other code") && differing(ask, answer) == 0, "twice: %s", why);
    stop(pid);
    memset(program, 0x5a, sizeof program);
    fill_amp(places[1]);
    program[(places[1] + AMPHOLD_BRANCH) / 4]++;
    pid = start_program(path, AMPHOLD_PROCESS, &ask, &answer);
    CHECK(amphold_set(60, &why) == 0 && differing(ask, answer) == 0, "another branch is left alone: %s", why);
    stop(pid);
    fill_amp(places[1]);
    pid = start_program(path, AMPHOLD_PROCESS, &ask, &answer);
    CHECK(amphold_set(152, &why) == 2 && differing(ask, answer) == 2, "held: %s", why);
    navmute_end();
    CHECK(differing(ask, answer) == 0, "the service's end undoes it");
    CHECK(amphold_set(60, &why) == 0 && strstr(why, "ending") && differing(ask, answer) == 0, "and it stays so: %s", why);
    stop(pid);
    unlink(path);
}

int main(void)
{
    const char *why = "";
    int ask, answer;
    if (!mkdtemp(dir))
        return 2;
    pid_t other = fork();  /* a process of its own: navmute_end() is for good */
    int status = 0;
    if (!other) {
        export_tests();
        fflush(stdout);
        _exit(failures != 0);
    }
    CHECK(waitpid(other, &status, 0) == other && status == 0, "ExportController's tests: %x", (unsigned)status);
    other = fork();
    if (!other) {
        failures = 0;
        amp_tests();
        fflush(stdout);
        _exit(failures != 0);
    }
    CHECK(waitpid(other, &status, 0) == other && status == 0, "ExternalAmpDelegate's tests: %x", (unsigned)status);
    snprintf(lib, sizeof lib, "%s" NAVMUTE_LIBRARY ".1.0.0", dir);
    other_build_tests();
    build = &navmute_libs[0];
    fill();

    CHECK(navmute_set(1, &why) == 0 && strstr(why, "running"), "nothing to mute: %s", why);
    pid_t pid = start("SomethingElse", &ask, &answer);
    CHECK(navmute_set(1, &why) == 0 && muted(ask, answer) == 0, "another program is left alone");
    stop(pid);

    pid = start(NAVMUTE_PROCESS, &ask, &answer);
    CHECK(navmute_set(0, &why) == 1 && muted(ask, answer) == 0, "not muted: nothing to undo");
    CHECK(navmute_set(1, &why) == 2 && muted(ask, answer) == 1, "muted: %s", why);
    CHECK(navmute_set(1, &why) == 1 && muted(ask, answer) == 1, "again: already so");
    CHECK(navmute_set(0, &why) == 2 && muted(ask, answer) == 0, "unmuted");
    CHECK(navspeed_set(-1, &why) == 1 && muted(ask, answer) == 0 && speed == NAVSPEED_OWN, "its own limit");
    CHECK(navspeed_set(50, &why) == 2 && muted(ask, answer) == 0 && speed == 0xe3a07032, "our limit: %s", why);
    CHECK(navspeed_set(50, &why) == 1 && navspeed_set(255, &why) == 2 && muted(ask, answer) == 0 &&
              speed == 0xe3a070ff, "another one");
    CHECK(navspeed_set(-1, &why) == 2 && muted(ask, answer) == 0 && speed == NAVSPEED_OWN, "its own again");
    navmute_set(1, NULL);
    stop(pid);
    unsigned now[SIZE / 4];
    FILE *f = fopen(lib, "r");
    CHECK(f && fread(now, sizeof now, 1, f) == 1 && !memcmp(now, words, sizeof now), "the file is untouched");
    if (f)
        fclose(f);

    pid = start(NAVMUTE_PROCESS, &ask, &answer);
    CHECK(muted(ask, answer) == 0 && navmute_set(1, &why) == 2, "restarted: muted again");
    navspeed_set(90, NULL);
    navmute_end();
    CHECK(muted(ask, answer) == 0 && speed == NAVSPEED_OWN, "the end undoes both");
    CHECK(navspeed_set(90, &why) == 0 && muted(ask, answer) == 0 && speed == NAVSPEED_OWN, "the limit too");
    CHECK(navmute_set(1, &why) == 0 && muted(ask, answer) == 0, "and stays so");
    stop(pid);

    words[(build->speed + 0xe0) / 4]++;
    words[build->sites[3].start / 4 + 11]++;  /* the last one differs: none is touched */
    pid = start(NAVMUTE_PROCESS, &ask, &answer);
    CHECK(navmute_set(0, &why) == 0 && strstr(why, "firmware") && muted(ask, answer) == 0, "another build: %s", why);
    CHECK(navspeed_set(-1, &why) == 0 && strstr(why, "firmware"), "another build, the limit: %s", why);
    stop(pid);

    unlink(lib);
    rmdir(dir);
    printf(failures ? "%d navmute test(s) failed\n" : "navmute tests passed\n", failures);
    return failures != 0;
}
