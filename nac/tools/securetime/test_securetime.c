/* Host test of the datetime conversions (nac-securetime itself needs the NAC). */
#include <stdio.h>
#include <string.h>

#include "datetime.h"

static int failures;

static void expect_epoch(const char *s, long want)
{
    long got = dt_basic_to_epoch(s);
    if (got != want) {
        printf("FAIL: dt_basic_to_epoch(\"%s\") = %ld, expected %ld\n", s, got, want);
        failures++;
    }
}

static void expect_iso(long epoch, const char *want)
{
    char got[21];
    dt_epoch_to_iso(epoch, got);
    if (strcmp(got, want) != 0) {
        printf("FAIL: dt_epoch_to_iso(%ld) = \"%s\", expected \"%s\"\n", epoch, got, want);
        failures++;
    }
}

int main(void)
{
    /* MediaCreationDate of the 42.01.72.32 package, and its signingTime. */
    expect_epoch("20200323134659", 1584971219L);
    expect_epoch("20200324072918", 1585034958L);
    /* the 42.01.72.32 signing certificate's validity window */
    expect_epoch("20191113091558", 1573636558L);
    expect_epoch("20221113091558", 1668330958L);
    expect_epoch("19700101000000", 0L);
    expect_epoch("20371231235959", 2145916799L);
    /* trailing junk after the 14 digits is ignored */
    expect_epoch("20200323134659\r\n", 1584971219L);
    expect_epoch("20200323134659 extra", 1584971219L);

    /* rejected: short, non-digit, out-of-range fields, beyond 2037 */
    expect_epoch("2020032313465", -1L);
    expect_epoch("2020032x134659", -1L);
    expect_epoch("20201323134659", -1L);  /* month 13 */
    expect_epoch("20200300134659", -1L);  /* day 00  */
    expect_epoch("20200323256059", -1L);  /* hour 25 */
    expect_epoch("20380101000000", -1L);  /* 2038, the year signed 32-bit runs out */
    expect_epoch("21100101000000", -1L);  /* wraps to a positive number in 32 bits */
    expect_epoch("19691231235959", -1L);  /* before 1970 */

    expect_iso(1584971219L, "2020-03-23 13:46:59Z");
    expect_iso(0L, "1970-01-01 00:00:00Z");
    expect_iso(1668330958L, "2022-11-13 09:15:58Z");
    expect_iso(2145916799L, "2037-12-31 23:59:59Z");

    /* round-trip every day from 2000 to 2038 */
    for (long e = 946684800L; e < 2145916800L; e += 86400 + 3661) {
        char iso[21];
        dt_epoch_to_iso(e, iso);
        char basic[15];
        basic[0] = iso[0]; basic[1] = iso[1]; basic[2] = iso[2]; basic[3] = iso[3];
        basic[4] = iso[5]; basic[5] = iso[6];
        basic[6] = iso[8]; basic[7] = iso[9];
        basic[8] = iso[11]; basic[9] = iso[12];
        basic[10] = iso[14]; basic[11] = iso[15];
        basic[12] = iso[17]; basic[13] = iso[18];
        basic[14] = '\0';
        if (dt_basic_to_epoch(basic) != e) {
            printf("FAIL: round-trip %ld -> %s -> %ld\n", e, basic, dt_basic_to_epoch(basic));
            failures++;
            break;
        }
    }

    if (failures) {
        printf("%d securetime test(s) failed\n", failures);
        return 1;
    }
    printf("securetime tests passed\n");
    return 0;
}
