/*
 * datetime: convert the NAC's basic UTC timestamps (as in a firmware package's
 * MediaCreationDate, "YYYYMMDDHHMMSS") to and from Unix seconds. Pure integer
 * arithmetic, no libc, so it links into nac-securetime (which carries none) and
 * into the host test.
 */
#ifndef NAC_DATETIME_H
#define NAC_DATETIME_H

/*
 * Parse the first 14 characters of s as "YYYYMMDDHHMMSS" in UTC and return the
 * Unix timestamp. Returns -1 if the first 14 characters are not all digits, the
 * fields are out of range, or the year is not 1970..2037 (the NAC stores secure
 * time as 4 bytes, a signed 32-bit time_t). Characters after the 14th are
 * ignored, so a trailing "\r", newline or comment does no harm.
 */
long dt_basic_to_epoch(const char *s);

/*
 * Format a Unix timestamp as "YYYY-MM-DD HH:MM:SSZ" (UTC) into out, which must
 * hold at least 21 bytes (20 characters and a NUL).
 */
void dt_epoch_to_iso(long epoch, char *out);

#endif
