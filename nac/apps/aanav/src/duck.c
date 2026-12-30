/* The music lowered at the start of a voice prompt: see duck.h */
#include <string.h>

#include "duck.h"

int duck_conf(const char *text)
{
    int value = 0;
    unsigned n = strlen(DUCK_KEY);

    for (const char *p = text; *p;) {
        while (*p == ' ' || *p == '\t')
            p++;
        if (!strncmp(p, DUCK_KEY, n)) {
            p += n;
            while (*p == ' ' || *p == '\t')
                p++;
            if (*p == '=') {
                int v = 0, digits = 0;
                p++;
                while (*p == ' ' || *p == '\t')
                    p++;
                for (; *p >= '0' && *p <= '9' && digits < 6; p++, digits++)
                    v = v * 10 + (*p - '0');
                if (digits && v <= DUCK_MAX_MS && (!*p || *p == ' ' || *p == '\t' || *p == '\r' || *p == '\n'))
                    value = v;
            }
        }
        while (*p && *p != '\n')
            p++;
        if (*p)
            p++;
    }
    return value;
}

int duck_start(struct duck *d, long now, int ms)
{
    if (ms <= 0 || (d->ended && now - d->end < DUCK_PART_MS))
        return 0;
    d->until = now + ms;
    d->on = 1;
    return 1;
}

void duck_end(struct duck *d, long now)
{
    d->end = now;
    d->ended = 1;
}

int duck_busy(const struct duck *d)
{
    return d->on;
}

/* The gain's change per frame: down until the time is over, then up */
static int step_of(const struct duck *d, long now, int rate)
{
    int down = now - d->until < 0;
    int frames = rate / 1000 * (down ? DUCK_DOWN_MS : DUCK_UP_MS);
    int step = frames > 0 ? (DUCK_ONE - DUCK_LOW) / frames : DUCK_ONE;
    if (step < 1)
        step = 1;
    return down ? -step : step;
}

static int next_gain(int gain, int step)
{
    gain += step;
    return gain < DUCK_LOW ? DUCK_LOW : gain > DUCK_ONE ? DUCK_ONE : gain;
}

void duck_scale(const struct duck *d, long now, int rate, int channels, const short *in, short *out, int frames)
{
    int gain = d->gain ? d->gain : DUCK_ONE, step = step_of(d, now, rate);

    for (int i = 0; i < frames; i++) {
        gain = next_gain(gain, step);
        for (int c = 0; c < channels; c++, in++)
            *out++ = (short)(*in * gain / DUCK_ONE);
    }
}

void duck_done(struct duck *d, long now, int rate, int frames)
{
    int gain = d->gain ? d->gain : DUCK_ONE, step = step_of(d, now, rate);

    for (int i = 0; i < frames; i++)
        gain = next_gain(gain, step);
    d->gain = gain;
    if (gain == DUCK_ONE && now - d->until >= 0) {
        long until = d->until;
        d->on = 0;
        if (d->until != until)  /* a prompt started in between */
            d->on = 1;
    }
}
