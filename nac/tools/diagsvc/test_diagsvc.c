/* Host unit test for the nac-diagsvc payload/marshalling helpers. */
#include "diagsvc_build.h"
#include "../../common/wire.h"

#include <stdio.h>
#include <string.h>

static int failures;
#define CHECK(cond, msg) do { if (!(cond)) { printf("FAIL: %s\n", msg); failures++; } else printf("ok: %s\n", msg); } while (0)

int main(void)
{
    unsigned char payload[300];
    for (int i = 0; i < 300; i++)
        payload[i] = (unsigned char)i;

    unsigned char ay[400];
    size_t ay_len = 0;
    CHECK(diagsvc_build_ay(3, 0x110, payload, 300, ay, sizeof ay, &ay_len) == 0, "build_ay returns 0");
    CHECK(ay_len == 306, "ay length is 306");
    CHECK(ay[0] == 0x00 && ay[1] == 0x00 && ay[2] == 0x00 && ay[3] == 0x03, "FctId big-endian 3");
    CHECK(ay[4] == 0x01 && ay[5] == 0x10, "block big-endian 0x0110");
    CHECK(ay[6] == payload[0] && ay[6 + 299] == payload[299], "payload copied after the 6-byte prefix");
    CHECK(ay[0x6a] == payload[0x64], "URL_PSA lands at ay offset 0x6a (datagroup 0x64)");
    CHECK(diagsvc_build_ay(3, 0x110, payload, 300, ay, 10, &ay_len) < 0, "build_ay rejects too-small cap");

    struct dbus_buffer body = {0};
    diagsvc_marshal_variant_ay(&body, ay, 306);
    CHECK(body.size == 4 + 4 + 306, "body size = signature(4) + u32(4) + 306");
    CHECK(body.data[0] == 0x02 && body.data[1] == 'a' && body.data[2] == 'y' && body.data[3] == 0x00,
          "variant signature 02 'a' 'y' 00");
    CHECK(body.data[4] == (306 & 0xff) && body.data[5] == ((306 >> 8) & 0xff) && body.data[6] == 0 && body.data[7] == 0,
          "ay length u32 little-endian = 306");
    CHECK(body.data[8] == ay[0] && body.data[8 + 305] == ay[305], "ay bytes follow the length");

    unsigned char wire[16];
    size_t w = 0;
    wire[w++] = 0x02; wire[w++] = 'a'; wire[w++] = 'y'; wire[w++] = 0x00; /* contained signature "ay" */
    wire[w++] = 0x04; wire[w++] = 0x00; wire[w++] = 0x00; wire[w++] = 0x00; /* u32 length 4 (already 4-aligned) */
    wire[w++] = 0x00; wire[w++] = 0x00; wire[w++] = 0x00; wire[w++] = 0x01; /* the success reply bytes */
    struct rd r = { .d = wire, .n = w, .i = 0, .bad = 0 };
    unsigned char resp[8];
    size_t rn = 0;
    CHECK(diagsvc_parse_variant_ay(&r, resp, sizeof resp, &rn) == 0, "parse variant<ay> ok");
    CHECK(rn == 4 && resp[0] == 0 && resp[1] == 0 && resp[2] == 0 && resp[3] == 1, "parsed success reply 00 00 00 01");

    if (failures) {
        printf("%d FAILURE(S)\n", failures);
        return 1;
    }
    printf("all diagsvc tests passed\n");
    return 0;
}
