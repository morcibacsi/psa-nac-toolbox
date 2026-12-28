/* Keeps the NAC's own navigation from writing to the car's displays while
 * Android Auto guides (ANDROID_AUTO.md, "The NAC's own navigation writes over
 * ours"). NavigationApp goes on sending "no guidance" and the current street as
 * the car moves, in the same signals as ours.
 *
 * Each of its display messages goes out through a small send() in
 * libAfwNavExport.so, with one call in it to the common EventMessage::send().
 * Muted, that call is a NOP in NavigationApp's memory, in four of them: 0x169,
 * and 0x229's street, pop-up and lanes. The send() then reports an error, which
 * nothing looks at. One aligned instruction each, BL <-> NOP, a change ARM
 * allows under a running program. Nothing on the disk changes and NavigationApp
 * isn't restarted; a restart or a reboot brings its own code back.
 *
 * Only done when every word checked is what one line of the table in navmute.c
 * expects there. A build of the library with other addresses needs one line
 * more: tools/firmware_tables.py prints it from the firmware's files. */
#ifndef APPSERVER_NAVMUTE_H
#define APPSERVER_NAVMUTE_H

#define NAVMUTE_PROCESS "NavigationApp"
#define NAVMUTE_LIBRARY "/libAfwNavExport.so"
#define NAVMUTE_SITES 4

/* One build of the library: where each send() starts and the call in it (at
 * NAVMUTE_CALL), and where InfoNav2Msg::setAdvisedSpeed() starts */
struct navmute_site { unsigned start, call; };
struct navmute_lib { struct navmute_site sites[NAVMUTE_SITES]; unsigned speed; };
#define NAVMUTE_LIBS 2
extern const struct navmute_lib navmute_libs[NAVMUTE_LIBS];
#define NAVMUTE_CALL 0x28
#define NAVMUTE_NOP 0xe320f000u

/* on: mute it, or unmute it. 2 when that changed something, 1 when it was so
 * already, 0 when it can't be done (not running, another firmware): *why then
 * says so. Looks the process up each time, so calling it again finds a
 * restarted one. */
int navmute_set(int on, const char **why);

/* The speed limit in 0x1E9 (speedlimit.h). NavigationApp sends its own limit
 * again with every other change in that message; InfoNav2Msg::setAdvisedSpeed()
 * takes it in one instruction, "mov r7, r1". With value 0-255 that becomes
 * "mov r7, #value": from then on it sends ours, and the message's other parts
 * (speed cameras) as before. Negative: its own limit again. Same checks, same
 * results as navmute_set. */
#define NAVSPEED_AT 0x18                /* in setAdvisedSpeed() */
#define NAVSPEED_OWN 0xe1a07001u
#define NAVSPEED_OURS 0xe3a07000u       /* | the value */
int navspeed_set(int value, const char **why);

/* Android Auto's own text in 0x328 (ANDROID_AUTO.md, "The NAC writes over the
 * track"). ExportController, the program that sends it for every source, writes
 * "Android Auto: <app>" at each track change, over our title. Its CAN thread
 * calls the function that builds the frame with the source in r1, and sends
 * nothing when that answers below 0.
 *
 * Muted, the call goes to four instructions of ours first: for source 10
 * (Android Auto) they answer -1, for every other one they go on to that
 * function. So the radio, USB and the phone's calls aren't touched at any time.
 * They are in the unused end of the last page of the program's code, written
 * before the call is changed (BL <-> BL, as above), and stay there after it is
 * put back: the thread may be in them just then. */
#define EXPORTMUTE_PROCESS "ExportControlle"    /* comm has 15 characters */
#define EXPORTMUTE_PROGRAM "/ExportController"  /* its file */
#define EXPORTMUTE_CHECK 0x28ff0u               /* where our instructions go, from the program's start */
#define EXPORTMUTE_WORDS 4
struct exportmute_build { unsigned call, word; };  /* where the call is, and the call */
#define EXPORTMUTE_BUILDS 4
extern const struct exportmute_build exportmute_builds[EXPORTMUTE_BUILDS];

/* on: mute it, or unmute it. Same checks, same results as navmute_set. */
int exportmute_set(int on, const char **why);

/* The volume jump at a prompt with an external amplifier (ANDROID_AUTO.md,
 * "The volume jumps at a prompt").
 * ExternalAmpDelegate gives the amplifier its one volume, so a prompt moves it
 * from the music's to the voice's. It mutes, starts a 60 ms timer, and holds a
 * lower volume back until that has run out; an equal or higher one ends the mute
 * at once, after 8-33 ms, with the music still at full level.
 *
 * With ms above 0 every volume waits for the timer (a BHI becomes a B), and the
 * timer runs that long (the number in a MOV). Two aligned instructions, changed
 * in its memory as above. The place is searched for by its code, not taken from
 * a table: it has to be there exactly once. */
#define AMPHOLD_PROCESS "ExternalAmpDele"       /* comm has 15 characters */
#define AMPHOLD_PROGRAM "/ExternalAmpDelegate"  /* its file */
#define AMPHOLD_MAX 400                         /* ms */
#define AMPHOLD_BRANCH 0xb0                     /* the branch, from the timer's MOV */
#define AMPHOLD_OWN_TIMER 0xe3a0103cu           /* mov r1, #60 */
#define AMPHOLD_OWN_BRANCH 0x8a000032u          /* bhi: hold it back */
#define AMPHOLD_OUR_BRANCH 0xea000032u          /* b */

/* ms: hold the mute that long (above 255 in steps of 4), 0: its own code again.
 * Same results as navmute_set. */
int amphold_set(int ms, const char **why);

/* "mov r1, #ms" */
unsigned amphold_timer(int ms);

/* A BL or B (top: 0xeb or 0xea) at at, to to; and where one goes */
unsigned arm_branch(unsigned top, unsigned at, unsigned to);
unsigned arm_target(unsigned at, unsigned word);

/* Undoes all four, and refuses to do them from then on: the service is ending */
void navmute_end(void);

#endif
