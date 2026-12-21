/*
 * See datetime.h. The civil-date maths is Howard Hinnant's days_from_civil /
 * civil_from_days (public domain), which is exact for the whole proleptic
 * Gregorian range and needs no lookup tables or libc.
 */
#include "datetime.h"

static int dt_is_digit(char c)
{
    return c >= '0' && c <= '9';
}

static int dt_d2(const char *p)
{
    return (p[0] - '0') * 10 + (p[1] - '0');
}

static int dt_d4(const char *p)
{
    return (p[0] - '0') * 1000 + (p[1] - '0') * 100 + (p[2] - '0') * 10 + (p[3] - '0');
}

long dt_basic_to_epoch(const char *s)
{
    if (!s)
        return -1;
    for (int i = 0; i < 14; i++)
        if (!dt_is_digit(s[i]))
            return -1;

    int year = dt_d4(s);
    int mon = dt_d2(s + 4);
    int day = dt_d2(s + 6);
    int hour = dt_d2(s + 8);
    int min = dt_d2(s + 10);
    int sec = dt_d2(s + 12);

    /* the NAC's long is 32 bits: keep the sums below from overflowing */
    if (year < 1970 || year > 2037)
        return -1;
    if (mon < 1 || mon > 12 || day < 1 || day > 31 || hour > 23 || min > 59 || sec > 60)
        return -1;

    int y = year - (mon <= 2);
    int era = (y >= 0 ? y : y - 399) / 400;
    unsigned yoe = (unsigned)(y - era * 400);                 /* [0, 399]  */
    unsigned doy = (153U * (unsigned)(mon + (mon > 2 ? -3 : 9)) + 2) / 5 + (unsigned)(day - 1);
    unsigned doe = yoe * 365 + yoe / 4 - yoe / 100 + doy;     /* [0, 146096] */
    long days = (long)era * 146097 + (long)doe - 719468;      /* days since 1970-01-01 */

    return ((days * 24 + hour) * 60 + min) * 60 + sec;
}

static char *dt_put(char *p, long v, int width)
{
    char tmp[12];
    int n = 0;
    if (v < 0)
        v = 0;
    do {
        tmp[n++] = (char)('0' + v % 10);
        v /= 10;
    } while (v);
    while (n < width)
        tmp[n++] = '0';
    while (n)
        *p++ = tmp[--n];
    return p;
}

void dt_epoch_to_iso(long epoch, char *out)
{
    long days = epoch / 86400;
    long rem = epoch % 86400;
    if (rem < 0) {
        rem += 86400;
        days--;
    }
    int hour = (int)(rem / 3600);
    int min = (int)((rem % 3600) / 60);
    int sec = (int)(rem % 60);

    long z = days + 719468;
    long era = (z >= 0 ? z : z - 146096) / 146097;
    unsigned doe = (unsigned)(z - era * 146097);              /* [0, 146096] */
    unsigned yoe = (doe - doe / 1460 + doe / 36524 - doe / 146096) / 365;
    long year = (long)yoe + era * 400;
    unsigned doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    unsigned mp = (5 * doy + 2) / 153;
    unsigned day = doy - (153 * mp + 2) / 5 + 1;
    unsigned mon = mp + (mp < 10 ? 3 : -9);
    year += (mon <= 2);

    char *p = out;
    p = dt_put(p, year, 4);
    *p++ = '-';
    p = dt_put(p, mon, 2);
    *p++ = '-';
    p = dt_put(p, day, 2);
    *p++ = ' ';
    p = dt_put(p, hour, 2);
    *p++ = ':';
    p = dt_put(p, min, 2);
    *p++ = ':';
    p = dt_put(p, sec, 2);
    *p++ = 'Z';
    *p = '\0';
}
