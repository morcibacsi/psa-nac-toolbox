/* libnac-aafs.so: Android Auto across the whole 1920x720 screen (AA_FULLSCREEN.md).
 *
 * An LD_PRELOAD library for the NAC's AndroidAutoApp
 * (ovip-sys-connsrv-androidauto.service), loaded through a systemd drop-in
 * in /run by start.d/64-aafs.sh. Both libraries it patches are among the
 * app's DT_NEEDED libraries, so they are mapped when this constructor runs,
 * before main(). Two patches, each only when every word it checks is what
 * the firmware has there (or already the patch). The words below are
 * 42.01.72.32's; 42.03.31.32 and 42.03.33.42 (the same code at the same
 * addresses) have their own tables further down, which do the same. The
 * firmware is the one whose first table fits; none fits: nothing is patched.
 *
 * 1. Where the picture goes (libAAutoHMILib.so.1). AndroidAutoApp asks
 *    AAutoHMIUIFwkAdaptor::getVisibleArea() once, early, and the stock code
 *    caps the width at 1200 and centres it. 7 words at +0xa0 become
 *
 *      mov r3, #0x780 ; mov r2, #0 ; str r3, [r4, #0x2c] ; str r2, [r4, #0x24] ; nop x3
 *
 *    (x = 0, width = 1920). Without it there is no full screen: anything
 *    else leaves the app as it is.
 *
 * 2. The fallback video configurations (libAndroidAutoAppLogic.so).
 *    CAAPVideoScreenSize::getListOfAllPossibleVideoConfigurations() offers
 *    the phone the configured one (1080p, from /home/root/cfg, height margin
 *    360) plus 720p and 480p, but copies the 1080p margins into them. A phone
 *    that takes 720p (wireless phones do) then draws 1280x360 of picture,
 *    shown letterboxed and too big. Three words of the 1080p branch become
 *
 *      +0xec  str r3, [sp, #0xc]   720p: height margin 240 (r3 = 0xf0 there)
 *      +0xfc  nop                  (was: additional depth = 0, as inherited)
 *      +0x118 str r2, [sp, #0xc]   480p: height margin 160 (r2 = 0xa0 there)
 *
 *    so each frame keeps 1920x720 worth of picture once scaled to the
 *    1920x1080 surface. Fits 64-aafs.sh's cfg (margin 360) only.
 *
 * 3. The 720p crop (conn_AndroidAutoProjection.out, the Android Auto
 *    service: 65-aanav.sh adds this library to its LD_PRELOAD while the full
 *    screen is on). CGraphic::onSetVideoParams crops a 720p frame to its
 *    picture and places it at the same coordinates in the service's surface
 *    (stock: 1280x720, so 1:1). With the full screen the surface is
 *    1920x1080, and a 720p phone's 1280x480 picture sat unscaled in its top
 *    left. 8 words of the 720p branch (fixed addresses: the executable isn't
 *    position independent) become
 *
 *      mov r1, #0x500 ; mov r2, #0x258 ; mov r3, #0 ; mov r5, #0xb4
 *      mov fp, #0x780 ; mov ip, #0x384 ; add lr, sp, #0x394
 *      stm lr, {r1, r2, r3, r5, fp, ip}
 *
 *    source right/bottom 1280, 600 (left/top stay 0, 120), target 0, 180,
 *    1920, 900: the picture x1.5 on the visible middle of the surface. Fits
 *    patch 2's 720p margin (240) only. Patched here, before main(), not into
 *    the running service: a live write there crashed it (2026-12-09), likely
 *    a thread running half-old, half-new code.
 *
 * 4. Touches in the same service. The phone takes a touch in pixels of its
 *    picture (the frame minus its margins). CInputHandler::sendTouchEvent
 *    sends the finger's surface position minus half the margins, scaling it
 *    only for an 800x480 frame on a 1280x720 surface: 1:1 otherwise. Right
 *    for a 1080p phone on the 1920x1080 surface, but a 720p phone got
 *    1920x1080 surface pixels for its 1280x480 picture, so most taps fell
 *    outside it and did nothing. The scaling becomes (frame width 1280: k =
 *    2/3, as 0xaaab/65536; otherwise k = 1)
 *
 *      x = x_surface * k        y = (y_surface - 180) * k
 *
 *    (wm 0, 180 = the 1080p margin 360/2 in surface pixels, the same rows
 *    the crop shows). A 480p phone isn't scaled (not seen yet).
 *
 * In AndroidAutoApp: writes one line to /tmp/nac-aafs.log, "pid=<pid>
 * patched|already|mismatch|nosymbol|mprotect <address> fallbacks=<same
 * words> firmware=<version|unknown>", where the first word is patch 1's
 * (64-aafs.sh checks it). In the service: "pid=<pid> crop=<same words>
 * touch=<same words> firmware=<...>" to /tmp/nac-aafs-crop.log. Then
 * takes itself out of LD_PRELOAD, so the programs either starts don't load
 * it. */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <unistd.h>

#define LOG "/tmp/nac-aafs.log"
#define CROP_LOG "/tmp/nac-aafs-crop.log"
#define SERVICE_EXE "/usr/bin/conn_AndroidAutoProjection.out"
#define NOP 0xe1a00000u

struct word {
    unsigned int off, stock, patch; /* stock == patch: only checked */
};

struct site {
    const char *symbol; /* found by dlsym; or, when 0, at the fixed address */
    unsigned int fixed;
    const struct word *words;
    unsigned int count;
};

#define SITE(symbol, fixed, words) {symbol, fixed, words, sizeof words / sizeof *words}
#define AREA_SYM "_ZN20AAutoHMIUIFwkAdaptor14getVisibleAreaEv"
#define LIST_SYM "_ZN7connsvc11androidauto2al19CAAPVideoScreenSize39getListOfAllPossibleVideoConfigurationsEv"

/* ---- firmware 42.01.72.32 ---------------------------------------------- */

static const struct word visible_area[] = {
    {0x84, 0xe3530e4b, 0xe3530e4b}, /* cmp r3, #0x4b0 (the 1200 cap) */
    {0xa0, 0x9a000005, 0xe3a03d1e}, /* mov r3, #0x780 */
    {0xa4, 0xe2437e4b, 0xe3a02000}, /* mov r2, #0 */
    {0xa8, 0xe3a0ce4b, 0xe584302c}, /* str r3, [r4, #0x2c]   width */
    {0xac, 0xe1a0300c, 0xe5842024}, /* str r2, [r4, #0x24]   x */
    {0xb0, 0xe584c02c, NOP},
    {0xb4, 0xe08220a7, NOP},
    {0xb8, 0xe5842024, NOP},
};

static const struct word fallbacks[] = {
    {0xa8, 0xe35c0003, 0xe35c0003},  /* cmp ip, #3 (the 1080p branch) */
    {0xe8, 0xe3a030f0, 0xe3a030f0},  /* mov r3, #0xf0 */
    {0xec, 0xe3a04000, 0xe58d300c},  /* mov r4, #0 -> str r3, [sp, #0xc] */
    {0xfc, 0xe58d4020, NOP},         /* str r4, [sp, #0x20] -> nop */
    {0x10c, 0xe3a020a0, 0xe3a020a0}, /* mov r2, #0xa0 */
    {0x118, 0xe58d4020, 0xe58d200c}, /* str r4, [sp, #0x20] -> str r2, [sp, #0xc] */
};

/* offsets from CGraphic::onSetVideoParams (0x762c4) */
static const struct word crop720[] = {
    {0xb4, 0xe3510002, 0xe3510002}, /* cmp r1, #2 (720p) */
    {0xbc, 0xe59f061c, 0xe59f061c}, /* ldr r0, [pc, #0x61c] (kept) */
    {0xc0, 0xe26c5c05, 0xe3a01c05}, /* rsb r5, ip, #0x500    -> mov r1, #0x500 */
    {0xc4, 0xe267ee2d, 0xe3a02f96}, /* rsb lr, r7, #0x2d0    -> mov r2, #0x258 */
    {0xc8, 0xe58dc39c, 0xe3a03000}, /* str ip, [sp, #0x39c]  -> mov r3, #0 */
    {0xcc, 0xe58d5394, 0xe3a050b4}, /* str r5, [sp, #0x394]  -> mov r5, #0xb4 */
    {0xd0, 0xe58d53a4, 0xe3a0bd1e}, /* str r5, [sp, #0x3a4]  -> mov fp, #0x780 */
    {0xd4, 0xe58d73a0, 0xe3a0cfe1}, /* str r7, [sp, #0x3a0]  -> mov ip, #0x384 */
    {0xd8, 0xe58de398, 0xe28defe5}, /* str lr, [sp, #0x398]  -> add lr, sp, #0x394 */
    {0xdc, 0xe58de3a8, 0xe88e182e}, /* str lr, [sp, #0x3a8]  -> stm lr, {r1, r2, r3, r5, fp, ip} */
    {0xe0, 0xe7960000, 0xe7960000}, /* ldr r0, [r6, r0] (kept) */
};

/* offsets from CInputHandler::sendTouchEvent (0x78638) */
static const struct word touch_y[] = {
    {0x94, 0xe594e084, 0xe594e084}, /* ldr lr, [r4, #0x84] (frame width, kept) */
    {0x98, 0xe35e0e32, 0xe5980000}, /* cmp lr, #0x320          -> ldr r0, [r8]       x */
    {0x9c, 0x0a000078, 0xe5981004}, /* beq (800x480 scaling)    -> ldr r1, [r8, #4]   y */
    {0xa0, 0xe594c08c, 0xe35e0c05}, /* ldr ip, [r4, #0x8c]      -> cmp lr, #0x500 */
    {0xa4, 0xe5982000, 0x030acaab}, /* ldr r2, [r8]             -> movweq ip, #0xaaab (2/3) */
    {0xa8, 0xe04230ac, 0x13a0c801}, /* sub r3, r2, ip, lsr #1   -> movne ip, #0x10000 (1) */
    {0xac, 0xe589303c, 0xe24110b4}, /* str r3, [sb, #0x3c]      -> sub r1, r1, #0xb4 */
    {0xb0, 0xe5942088, 0xe0000c90}, /* ldr r2, [r4, #0x88]      -> mul r0, r0, ip */
    {0xb4, 0xe3520e1e, 0xe0010c91}, /* cmp r2, #0x1e0           -> mul r1, r1, ip */
    {0xb8, 0x0a000061, 0xe1a00840}, /* beq (480p scaling)       -> asr r0, r0, #16 */
    {0xbc, 0xe5988004, 0xe1a01841}, /* ldr r8, [r8, #4]         -> asr r1, r1, #16 */
    {0xc0, 0xe594c090, 0xe589003c}, /* ldr ip, [r4, #0x90]      -> str r0, [sb, #0x3c] */
    {0xc4, 0xe04830ac, 0xe5891040}, /* sub r3, r8, ip, lsr #1   -> str r1, [sb, #0x40] */
    {0xc8, 0xe5893040, NOP},        /* str r3, [sb, #0x40] */
    {0xcc, 0xe3570000, 0xe3570000}, /* cmp r7, #0 (kept) */
};

/* ---- firmware 42.03.31.32 ----------------------------------------------
 * The same four patches, worked out again (FIRMWARE_FILES.md, version A). */

/* getVisibleArea caps at 1280 here (logging added around it); the fields
 * are the same (this = sb: +0x24 x, +0x2c width), r8/r4 carry x/width on */
static const struct word visible_area_4203[] = {
    {0x6e8, 0xe3540c05, 0xe3540c05}, /* cmp r4, #0x500 (the 1280 cap) */
    {0x6fc, 0x9a000005, 0xe3a04d1e}, /* bls               -> mov r4, #0x780 */
    {0x700, 0xe2440c05, 0xe3a08000}, /* sub r0, r4, #0x500 -> mov r8, #0 */
    {0x704, 0xe3a02c05, 0xe589402c}, /* mov r2, #0x500    -> str r4, [sb, #0x2c]   width */
    {0x708, 0xe1a04002, 0xe5898024}, /* mov r4, r2        -> str r8, [sb, #0x24]   x */
    {0x70c, 0xe589202c, NOP},
    {0x710, 0xe08880a0, NOP},
    {0x714, 0xe5898024, NOP},
    {0x71c, 0xe088e004, 0xe088e004}, /* add lr, r8, r4 (kept: the right edge) */
};

/* The list entry is built at sp+0xc here (+8 height margin = [sp, #0x14]) and
 * each entry's real DPI is computed from the margin passed in r2, so the 720p
 * and 480p entries get both their margin and r2 */
static const struct word fallbacks_4203[] = {
    {0xac, 0xe35c0003, 0xe35c0003},  /* cmp ip, #3 (the 1080p branch) */
    {0xdc, 0xe59d3014, 0xe3a030f0},  /* ldr r3, [sp, #0x14] -> mov r3, #0xf0 */
    {0xf4, 0xe58d3004, 0xe58d3014},  /* str r3, [sp, #4]    -> str r3, [sp, #0x14]  720p: 240 */
    {0x100, 0xe59d2004, 0xe3a020f0}, /* ldr r2, [sp, #4]    -> mov r2, #0xf0 */
    {0x128, 0xe59d2014, 0xe3a020a0}, /* ldr r2, [sp, #0x14] -> mov r2, #0xa0 */
    {0x130, 0xe3a010a0, 0xe3a010a0}, /* mov r1, #0xa0 (480p DPI) */
    {0x13c, 0xe58d2004, 0xe58d2014}, /* str r2, [sp, #4]    -> str r2, [sp, #0x14]  480p: 160 */
    {0x14c, 0xe59d2004, 0xe3a020a0}, /* ldr r2, [sp, #4]    -> mov r2, #0xa0 */
};

/* offsets from CGraphic::onSetVideoParams (0x76f98). The 720p branch stores
 * the rectangles in three copies (DLT context missing, log level <= 2, > 2);
 * each becomes the same 6 movs, add and stm: source right/bottom 1280, 600
 * at [sp, #0x3a4] (left/top 0, 120 are stored before), target 0, 180, 1920,
 * 900 after them */
static const struct word crop720_4203[] = {
    {0xd0, 0xe35a0002, 0xe35a0002},  /* cmp sl, #2 (720p) */
    {0xf8, 0xe267ac05, 0xe3a00c05},  /* log level <= 2: mov r0, #0x500 */
    {0xfc, 0xe58d63b0, 0xe3a01f96},  /* mov r1, #0x258 */
    {0x100, 0xe58d73ac, 0xe3a02000}, /* mov r2, #0 */
    {0x104, 0xe2666e2d, 0xe3a030b4}, /* mov r3, #0xb4 */
    {0x108, 0xe58da3a4, 0xe3a0cd1e}, /* mov ip, #0x780 */
    {0x10c, 0xe58da3b4, 0xe3a0efe1}, /* mov lr, #0x384 */
    {0x110, 0xe58d63a8, 0xe28dafe9}, /* add sl, sp, #0x3a4 */
    {0x114, 0xe58d63b8, 0xe88a500f}, /* stm sl, {r0, r1, r2, r3, ip, lr} */
    {0x118, 0xe1d400d0, 0xe1d400d0}, /* ldrsb r0, [r4] (kept) */
    {0x99c, 0xe59b4008, 0xe59b4008}, /* log level > 2, after its line: ldr r4, [fp, #8] (kept) */
    {0x9a0, 0xe2673c05, 0xe3a00c05},
    {0x9a4, 0xe58d73ac, 0xe3a01f96},
    {0x9a8, 0xe2667e2d, 0xe3a02000},
    {0x9ac, 0xe3540000, 0xe3540000}, /* cmp r4, #0 (kept; the movs leave the flags) */
    {0x9b0, 0xe58d33a4, 0xe3a030b4},
    {0x9b4, 0xe58d33b4, 0xe3a0cd1e},
    {0x9b8, 0xe58d63b0, 0xe3a0efe1},
    {0x9bc, 0xe58d73a8, 0xe28dafe9},
    {0x9c0, 0xe58d73b8, 0xe88a500f},
    {0x9c4, 0x1afffdd3, 0x1afffdd3}, /* bne (kept) */
    {0xadc, 0xe2669e2d, 0xe3a00c05}, /* no DLT context */
    {0xae0, 0xe58d73ac, 0xe3a01f96},
    {0xae4, 0xe58d63b0, 0xe3a02000},
    {0xae8, 0xe2677c05, 0xe3a030b4},
    {0xaec, 0xe58d93a8, 0xe3a0cd1e},
    {0xaf0, 0xe58d73a4, 0xe3a0efe1},
    {0xaf4, 0xe58d73b4, 0xe28dafe9},
    {0xaf8, 0xe58d93b8, 0xe88a500f},
    {0xafc, 0xeafffd88, 0xeafffd88}, /* b (kept) */
};

/* offsets from the x helper (0x78f9c) of CInputHandler::sendTouchEvent; the
 * y helper is at 0x79044 (+0xa8). They return the surface position minus half
 * the margins (scaled only for 800x480 on 1280x720) and are called for every
 * touch, so each is replaced whole (this = r0, frame width at +0x84):
 *   x = x_surface * k        y = (y_surface - 180) * k        (as 42.01.72.32) */
static const struct word touch_4203[] = {
    {0x0, 0xe59f3098, 0xe5902084},  /* x: ldr r2, [r0, #0x84] */
    {0x4, 0xe59f2098, 0xe3520c05},  /* cmp r2, #0x500 */
    {0x8, 0xe08f3003, 0x030a3aab},  /* movweq r3, #0xaaab (2/3) */
    {0xc, 0xe590c084, 0x13a03801},  /* movne r3, #0x10000 (1) */
    {0x10, 0xe92d4030, 0xe0000391}, /* mul r0, r1, r3 */
    {0x14, 0xed2d8b02, 0xe1a00840}, /* asr r0, r0, #16 */
    {0x18, 0xe24dd00c, 0xe12fff1e}, /* bx lr */
    {0xa8, 0xe59f2084, 0xe5902084}, /* y: ldr r2, [r0, #0x84] */
    {0xac, 0xe1a03000, 0xe3520c05}, /* cmp r2, #0x500 */
    {0xb0, 0xe59fc080, 0x030a3aab}, /* movweq r3, #0xaaab */
    {0xb4, 0xe08f2002, 0x13a03801}, /* movne r3, #0x10000 */
    {0xb8, 0xe92d4030, 0xe24110b4}, /* sub r1, r1, #0xb4 */
    {0xbc, 0xed2d8b02, 0xe0000391}, /* mul r0, r1, r3 */
    {0xc0, 0xe24dd00c, 0xe1a00840}, /* asr r0, r0, #16 */
    {0xc4, 0xe792400c, 0xe12fff1e}, /* bx lr */
};

/* ---- the firmwares ------------------------------------------------------- */

struct firmware {
    const char *name;
    struct site area, fallbacks; /* in AndroidAutoApp */
    struct site crop, touch;     /* in the Android Auto service */
};

static const struct firmware firmwares[] = {
    {"42.01.72.32", SITE(AREA_SYM, 0, visible_area), SITE(LIST_SYM, 0, fallbacks),
     SITE(0, 0x762c4, crop720), SITE(0, 0x78638, touch_y)},
    {"42.03.31.32/42.03.33.42", SITE(AREA_SYM, 0, visible_area_4203), SITE(LIST_SYM, 0, fallbacks_4203),
     SITE(0, 0x76f98, crop720_4203), SITE(0, 0x78f9c, touch_4203)},
};
#define FIRMWARES (sizeof firmwares / sizeof *firmwares)

/* The patch words identify a table, not necessarily a single release.
 * VERSION_ID is only used for logging, never to select a patch. */
static const char *firmware_name(const struct firmware *fw) {
    if (!fw->name[strcspn(fw->name, "/")])
        return fw->name;
    int fd = open("/etc/os-release", O_RDONLY);
    if (fd < 0)
        return fw->name;
    char os[4096];
    ssize_t n = read(fd, os, sizeof os - 1);
    close(fd);
    if (n <= 0)
        return fw->name;
    os[n] = 0;
    char *version = strstr(os, "VERSION_ID=");
    if (!version)
        return fw->name;
    version[strcspn(version, "\r\n")] = 0;
    if (strstr(version, "42.03.33.42"))
        return "42.03.33.42";
    if (strstr(version, "42.03.31.32"))
        return "42.03.31.32";
    return fw->name;
}

static int all(const unsigned char *fn, const struct site *s, int patched) {
    for (unsigned int i = 0; i < s->count; i++) {
        unsigned int w;
        memcpy(&w, fn + s->words[i].off, sizeof w);
        if (w != (patched ? s->words[i].patch : s->words[i].stock))
            return 0;
    }
    return 1;
}

/* Patches one site (found by its symbol, or at its fixed address); returns
 * what happened, and its first patched address in *at. */
static const char *patch_site(const struct site *s, void **at) {
    unsigned char *fn = s->symbol ? dlsym(RTLD_DEFAULT, s->symbol) : (unsigned char *)(unsigned long)s->fixed;
    *at = 0;
    if (!fn)
        return "nosymbol";
    unsigned int lo = s->words[0].off, hi = lo;
    for (unsigned int i = 0; i < s->count; i++) {
        if (s->words[i].off < lo)
            lo = s->words[i].off;
        if (s->words[i].off > hi)
            hi = s->words[i].off;
        if (!*at && s->words[i].stock != s->words[i].patch)
            *at = fn + s->words[i].off;
    }
    if (all(fn, s, 1))
        return "already";
    if (!all(fn, s, 0))
        return "mismatch";
    long page = sysconf(_SC_PAGESIZE);
    if (page <= 0)
        page = 4096;
    unsigned long first = (unsigned long)(fn + lo) & ~(unsigned long)(page - 1);
    unsigned long len = (unsigned long)(fn + hi + 4) - first;
    if (mprotect((void *)first, len, PROT_READ | PROT_WRITE | PROT_EXEC) != 0)
        return "mprotect";
    for (unsigned int i = 0; i < s->count; i++)
        memcpy(fn + s->words[i].off, &s->words[i].patch, sizeof(unsigned int));
    mprotect((void *)first, len, PROT_READ | PROT_EXEC);
    __builtin___clear_cache((char *)(fn + lo), (char *)(fn + hi + 4));
    return all(fn, s, 1) ? "patched" : "mismatch";
}

static void append(const char *file, const char *line, int n) {
    int fd = open(file, O_WRONLY | O_CREAT | O_APPEND, 0644);
    if (fd < 0)
        return;
    if (n > 0)
        write(fd, line, (size_t)n);
    close(fd);
}

static void report(const char *what, const void *at, const char *fallback, const char *fw) {
    char line[160];
    int n = snprintf(line, sizeof line, "pid=%d %s %p fallbacks=%s firmware=%s\n", (int)getpid(), what, at, fallback,
                     fw);
    if (n >= (int)sizeof line)
        n = sizeof line - 1;
    append(LOG, line, n);
}

static void report_crop(const char *what, const char *touch, const char *fw) {
    char line[128];
    int n = snprintf(line, sizeof line, "pid=%d crop=%s touch=%s firmware=%s\n", (int)getpid(), what, touch, fw);
    if (n >= (int)sizeof line)
        n = sizeof line - 1;
    append(CROP_LOG, line, n);
}

/* The Android Auto service, not AndroidAutoApp: /proc/self/exe is SERVICE_EXE */
static int in_service(void) {
    char exe[64];
    ssize_t n = readlink("/proc/self/exe", exe, sizeof exe - 1);
    if (n <= 0)
        return 0;
    exe[n] = 0;
    return !strcmp(exe, SERVICE_EXE);
}

/* Takes this library out of LD_PRELOAD (space- or colon-separated), keeping any other entries. */
static void leave_preload(void) {
    static const char base[] = "libnac-aafs.so";
    const char *env = getenv("LD_PRELOAD");
    if (!env)
        return;
    char kept[512];
    size_t k = 0;
    const char *p = env;
    size_t blen = strlen(base);
    while (*p) {
        size_t n = strcspn(p, " :");
        const char *name = p + n; /* the entry's file name, after its last '/' */
        while (name > p && name[-1] != '/')
            name--;
        int ours = (size_t)(p + n - name) == blen && !memcmp(name, base, blen);
        if (n && !ours && k + n + 2 < sizeof kept) {
            if (k)
                kept[k++] = ' ';
            memcpy(kept + k, p, n);
            k += n;
        }
        p += n;
        while (*p == ' ' || *p == ':')
            p++;
    }
    kept[k] = 0;
    if (k)
        setenv("LD_PRELOAD", kept, 1);
    else
        unsetenv("LD_PRELOAD");
}

static int done(const char *what) {
    return !strcmp(what, "patched") || !strcmp(what, "already");
}

/* The firmware is the one whose first patch fits (every word checked);
 * "unknown" when none does, and nothing is patched. */
__attribute__((constructor)) static void aafs_patch(void) {
    void *at = 0, *at2;
    const char *fw = "unknown";
    if (in_service()) {
        const char *crop = "mismatch", *touch = "skipped";
        for (unsigned int i = 0; i < FIRMWARES; i++) {
            crop = patch_site(&firmwares[i].crop, &at);
            if (strcmp(crop, "mismatch")) {
                fw = firmware_name(&firmwares[i]);
                if (done(crop))
                    touch = patch_site(&firmwares[i].touch, &at2);
                break;
            }
        }
        report_crop(crop, touch, fw);
    } else {
        const char *what = "mismatch", *fallback = "skipped";
        for (unsigned int i = 0; i < FIRMWARES; i++) {
            what = patch_site(&firmwares[i].area, &at);
            if (strcmp(what, "mismatch")) {
                fw = firmware_name(&firmwares[i]);
                if (done(what))
                    fallback = patch_site(&firmwares[i].fallbacks, &at2);
                break;
            }
        }
        report(what, at, fallback, fw);
    }
    leave_preload();
}
