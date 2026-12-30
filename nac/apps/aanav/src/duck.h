/* The music lowered at the start of a voice prompt (MUSIC_DUCK in etc/aanav.conf).
 *
 * With a HiFi amplifier the car has one volume. A prompt moves it from the
 * music's to the voice's, and the NAC leaves lowering the music to the phone,
 * whose quieter music arrives later: until then the music is as loud as the
 * voice (ANDROID_AUTO.md, "The volume jumps at a prompt with an external
 * amplifier"). This lowers the samples of the music itself for a set time.
 *
 * Only the calculation; the sound calls are in aanav.c. */
#ifndef AANAV_DUCK_H
#define AANAV_DUCK_H

#define DUCK_KEY "MUSIC_DUCK"
#define DUCK_MAX_MS 3000
#define DUCK_ONE 32768       /* full level */
#define DUCK_LOW 3277        /* lowered: a tenth, -20 dB */
#define DUCK_DOWN_MS 10
#define DUCK_UP_MS 300
/* A voice that starts this soon after the last one ended is the next part of the
 * same announcement: 3-17 ms in a user's log, where separate prompts were at
 * least 749 ms apart. The phone still has its music lowered then. */
#define DUCK_PART_MS 200

struct duck {
    volatile int on;         /* a prompt set the time; the music's thread clears it */
    volatile long until;     /* ms: lowered up to here, then back up */
    int ended;               /* a voice has ended, at `end` ms */
    long end;
    int gain;                /* the last sample's, only the music's thread uses it */
};

/* The setting's value in the settings file's text: 0 (off) when it is missing or
 * invalid; the last valid line counts */
int duck_conf(const char *text);

/* A prompt starts: whether the time started. Not for the next part of an
 * announcement: lowering the music again is heard as a dip. */
int duck_start(struct duck *d, long now, int ms);

/* The voice ended */
void duck_end(struct duck *d, long now);

/* Whether samples written now have to go through duck_scale */
int duck_busy(const struct duck *d);

/* frames of 16-bit samples from in to out. Nothing in d changes: the sound
 * system may take fewer of them, duck_done is told how many it took. */
void duck_scale(const struct duck *d, long now, int rate, int channels, const short *in, short *out, int frames);
void duck_done(struct duck *d, long now, int rate, int frames);

#endif
