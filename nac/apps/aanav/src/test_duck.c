/* duck.c: the setting, and the music's level over a prompt */
#include <stdio.h>
#include <stdlib.h>

#include "duck.h"

static int failures;
#define CHECK(c, ...) do { if (!(c)) { failures++; printf("FAIL %s:%d: ", __FILE__, __LINE__); \
                           printf(__VA_ARGS__); printf("\n"); } } while (0)

#define RATE 48000
#define PERIOD 480   /* 10 ms */
static struct duck d;
static long now = -1000;   /* the clock may be anywhere */
static short in[PERIOD * 2], out[PERIOD * 2];

/* 10 ms of music, of which the sound system takes `taken` frames; its last sample */
static int write10(int taken)
{
    int last = 10000;
    if (duck_busy(&d)) {
        duck_scale(&d, now, RATE, 2, in, out, PERIOD);
        CHECK(out[2 * taken - 2] == -out[2 * taken - 1], "both channels alike");
        last = out[2 * taken - 2];
        duck_done(&d, now, RATE, taken);
    }
    now += 10;
    return last;
}

int main(void)
{
    static const struct { const char *text; int ms; } confs[] = {
        {"", 0}, {"ENABLED=1\n", 0}, {"MUSIC_DUCK=800\n", 800}, {" MUSIC_DUCK = 800   # x\nLOG=1\n", 800},
        {"MUSIC_DUCK=800", 800}, {"MUSIC_DUCK=800\r\n", 800}, {"MUSIC_DUCK=3000\n", 3000},
        {"MUSIC_DUCK=3001\n", 0}, {"MUSIC_DUCK=-5\n", 0}, {"MUSIC_DUCK=5x\n", 0}, {"MUSIC_DUCK=\n", 0},
        {"MUSIC_DUCK=99999999999\n", 0}, {"#MUSIC_DUCK=800\n", 0}, {"XMUSIC_DUCK=800\n", 0},
        {"MUSIC_DUCKS=800\n", 0}, {"MUSIC_DUCK=800\nMUSIC_DUCK=x\n", 800}, {"MUSIC_DUCK=800\nMUSIC_DUCK=0\n", 0},
    };
    for (unsigned i = 0; i < sizeof confs / sizeof confs[0]; i++)
        CHECK(duck_conf(confs[i].text) == confs[i].ms, "\"%s\": %d", confs[i].text, duck_conf(confs[i].text));

    for (int i = 0; i < PERIOD; i++) {
        in[2 * i] = 10000;
        in[2 * i + 1] = -10000;
    }
    CHECK(!duck_busy(&d), "nothing to do before a prompt");
    duck_start(&d, now, 0);
    CHECK(!duck_busy(&d), "0 ms: off");

    duck_start(&d, now, 800);
    CHECK(duck_busy(&d), "a prompt");
    write10(PERIOD);
    int v = write10(PERIOD);
    CHECK(v == 1000, "a tenth within 20 ms: %d", v);
    for (int i = 0; i < 78; i++)
        v = write10(PERIOD);
    CHECK(v == 1000 && duck_busy(&d), "still so after 800 ms: %d", v);
    int before = v;
    v = write10(PERIOD);
    CHECK(v > before && v < 1500, "then slowly up: %d", v);
    int n = 1;
    for (; duck_busy(&d) && n < 100; n++) {
        before = v;
        v = write10(PERIOD);
        CHECK(v >= before && v - before < 500, "no jump on the way up: %d after %d", v, before);
    }
    CHECK(v == 10000 && n >= 28 && n <= 33, "full level after about 300 ms: %d after %d", v, n);

    /* another prompt, while the music is on its way up */
    duck_start(&d, now, 200);
    for (int i = 0; i < 30; i++)
        v = write10(PERIOD);
    CHECK(v > 1500 && v < 9000, "on its way up: %d", v);
    duck_start(&d, now, 200);
    write10(PERIOD);
    v = write10(PERIOD);
    CHECK(v == 1000, "down again: %d", v);

    /* the next part of an announcement leaves the music as it is, a later prompt doesn't */
    while (duck_busy(&d))
        write10(PERIOD);
    duck_end(&d, now);
    CHECK(!duck_start(&d, now + 17, 800) && !duck_busy(&d), "the next part: not lowered again");
    CHECK(duck_start(&d, now + 749, 800) && duck_busy(&d), "a prompt of its own: lowered");
    now += 749;
    write10(PERIOD);
    duck_end(&d, now);
    CHECK(!duck_start(&d, now + 5, 800), "a short first part: its time goes on");
    write10(PERIOD);
    CHECK(write10(PERIOD) == 1000, "still lowered in the second part");

    /* only what was taken counts: the rest comes again, from the same level */
    while (duck_busy(&d))
        write10(PERIOD);
    CHECK(duck_start(&d, now, 200), "long after the last part");
    duck_scale(&d, now, RATE, 2, in, out, PERIOD);
    int at100 = out[200];
    duck_done(&d, now, RATE, 100);
    duck_scale(&d, now, RATE, 2, in, out, PERIOD);
    CHECK(out[0] == at100, "goes on where it stopped: %d, %d", out[0], at100);

    /* the loudest samples, and one channel */
    short loud[2] = {-32768, 32767}, got[2];
    struct duck e = {0};
    duck_start(&e, 0, 100);
    e.gain = DUCK_LOW;
    duck_scale(&e, 0, 16000, 1, loud, got, 2);
    CHECK(got[0] == -3277 && got[1] == 3276, "the ends of the range: %d %d", got[0], got[1]);

    printf(failures ? "duck: %d FAILED\n" : "duck: ok\n", failures);
    return failures != 0;
}
