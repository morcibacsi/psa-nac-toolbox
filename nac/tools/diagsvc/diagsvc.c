/*
 * nac-diagsvc: write a coding block through the NAC's own coding service, the
 * same path a telecoding tool uses, so writes the per-key persistence policy
 * refuses (URL_PSA and the rest of the secured coding catalogue) go through.
 *
 * It calls DiagsvcFunction on the system bus:
 *   dest   com.contiautomotive.diagnostic.service.plfcoding
 *   path   /com/contiautomotive/DiagService
 *   iface  com.contiautomotive.diagnostic.service
 *   member DiagsvcFunction   signature (v)  ->  reply (v)
 * The single argument is a variant wrapping a byte array ay:
 *   ay = [FctId big-endian u32][codingBlockID big-endian u16][coding payload]
 * FctId 1 = CODING_WRITE, 2 = CODING_INSTALL, 3 = CODING_PARTIAL_WRITE.
 * For the browser start page: FctId 3, block 0x110 (Calibration_Fct_INTERNET),
 * payload = the 300-byte datagroup (three 100-byte URLs, URL_PSA at 0x64).
 * A success reply is the ay 00 00 00 01.
 *
 * This only builds and sends the request; discovery of the block, the current
 * datagroup and the offset to patch is the driver's job (tools/set_url_psa.py).
 * --dry-run prints the exact ay and marshalled body and sends nothing.
 *
 * Like nac-dbusmon this speaks the wire protocol itself (common/wire.c), so it
 * links statically and needs no libdbus. It needs
 * DBUS_SYSTEM_BUS_ADDRESS=unix:path=/run/dbus/system_bus_socket (an SSH shell
 * has it; a bare script does not). Bench use only; back up /Data first and read
 * the value back afterwards. See TELECODE_DLT_CAPTURE_BRIEF.md and
 * route-a-plfcoding memory.
 *
 * Usage:
 *   nac-diagsvc --block 0x110 --data-hex <hex>      [--fctid 3] [--dry-run]
 *   nac-diagsvc --block 0x110 --data-file block.bin [--fctid 3]
 */
#include "diagsvc_build.h"
#include "../../common/wire.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#ifndef VERSION
#define VERSION "dev"
#endif

#define DEST   "com.contiautomotive.diagnostic.service.plfcoding"
#define OBJ    "/com/contiautomotive/DiagService"
#define IFACE  "com.contiautomotive.diagnostic.service"
#define MEMBER "DiagsvcFunction"

#define MAX_PAYLOAD 2048

static int hexval(int c)
{
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'a' && c <= 'f') return c - 'a' + 10;
    if (c >= 'A' && c <= 'F') return c - 'A' + 10;
    return -1;
}

static int parse_hex(const char *s, unsigned char *out, size_t cap, size_t *n)
{
    size_t count = 0;
    int hi = -1;
    for (; *s; s++) {
        if (*s == ' ' || *s == ':' || *s == '\n' || *s == '\r' || *s == '\t')
            continue;
        int v = hexval((unsigned char)*s);
        if (v < 0)
            return -1;
        if (hi < 0) {
            hi = v;
        } else {
            if (count >= cap)
                return -1;
            out[count++] = (unsigned char)((hi << 4) | v);
            hi = -1;
        }
    }
    if (hi >= 0)
        return -1;
    *n = count;
    return 0;
}

static int read_file(const char *path, unsigned char *out, size_t cap, size_t *n)
{
    FILE *f = fopen(path, "rb");
    if (!f)
        return -1;
    size_t got = fread(out, 1, cap, f);
    int more = fgetc(f) != EOF;
    fclose(f);
    if (more)
        return -1;
    *n = got;
    return 0;
}

static void print_hex(const char *name, const unsigned char *d, size_t n)
{
    fputs(name, stdout);
    for (size_t k = 0; k < n; k++)
        printf("%02x", d[k]);
    putchar('\n');
}

static void usage(void)
{
    fputs("usage: nac-diagsvc --block 0xNNN (--data-hex HEX | --data-file PATH)\n"
          "                   [--fctid N] [--dry-run]\n"
          "                   [--dest NAME] [--path OBJ] [--iface IFACE] [--member M] [-V]\n",
          stderr);
}

int main(int argc, char **argv)
{
    unsigned fctid = 3;
    long block = -1;
    const char *data_hex = NULL, *data_file = NULL;
    int dry = 0;
    const char *dest = DEST, *obj = OBJ, *iface = IFACE, *member = MEMBER;

    for (int i = 1; i < argc; i++) {
        const char *a = argv[i];
        if (!strcmp(a, "-V") || !strcmp(a, "--version")) {
            printf("nac-diagsvc %s\n", VERSION);
            return 0;
        } else if (!strcmp(a, "--dry-run")) {
            dry = 1;
        } else if (!strcmp(a, "--fctid") && i + 1 < argc) {
            fctid = (unsigned)strtoul(argv[++i], NULL, 0);
        } else if (!strcmp(a, "--block") && i + 1 < argc) {
            block = strtol(argv[++i], NULL, 0);
        } else if (!strcmp(a, "--data-hex") && i + 1 < argc) {
            data_hex = argv[++i];
        } else if (!strcmp(a, "--data-file") && i + 1 < argc) {
            data_file = argv[++i];
        } else if (!strcmp(a, "--dest") && i + 1 < argc) {
            dest = argv[++i];
        } else if (!strcmp(a, "--path") && i + 1 < argc) {
            obj = argv[++i];
        } else if (!strcmp(a, "--iface") && i + 1 < argc) {
            iface = argv[++i];
        } else if (!strcmp(a, "--member") && i + 1 < argc) {
            member = argv[++i];
        } else {
            usage();
            return 2;
        }
    }

    if (block < 0 || block > 0xffff) {
        fprintf(stderr, "nac-diagsvc: --block <0x0..0xffff> is required\n");
        return 2;
    }
    if ((data_hex && data_file) || (!data_hex && !data_file)) {
        fprintf(stderr, "nac-diagsvc: give exactly one of --data-hex / --data-file\n");
        return 2;
    }

    unsigned char payload[MAX_PAYLOAD];
    size_t payload_len = 0;
    if (data_hex) {
        if (parse_hex(data_hex, payload, sizeof payload, &payload_len) < 0) {
            fprintf(stderr, "nac-diagsvc: bad --data-hex (odd length or non-hex)\n");
            return 2;
        }
    } else if (read_file(data_file, payload, sizeof payload, &payload_len) < 0) {
        fprintf(stderr, "nac-diagsvc: can't read --data-file %s (missing or > %d bytes)\n",
                data_file, MAX_PAYLOAD);
        return 2;
    }

    unsigned char ay[MAX_PAYLOAD + 8];
    size_t ay_len = 0;
    if (diagsvc_build_ay(fctid, (unsigned)block, payload, payload_len, ay, sizeof ay, &ay_len) < 0) {
        fprintf(stderr, "nac-diagsvc: payload too large\n");
        return 2;
    }

    printf("FCTID=%u\n", fctid);
    printf("BLOCK=0x%04x\n", (unsigned)block);
    printf("PAYLOAD_LEN=%zu\n", payload_len);
    printf("AY_LEN=%zu\n", ay_len);
    print_hex("AY=", ay, ay_len);

    struct dbus_buffer body = {0};
    diagsvc_marshal_variant_ay(&body, ay, ay_len);
    if (body.bad) {
        fprintf(stderr, "nac-diagsvc: request body too large for the wire buffer\n");
        return 1;
    }
    print_hex("BODY=", body.data, body.size);

    if (dry) {
        printf("DRY_RUN=1 (nothing sent)\n");
        return 0;
    }

    struct dbus_bus bus;
    if (dbus_open(&bus) < 0) {
        fprintf(stderr, "nac-diagsvc: can't connect to the system bus "
                        "(set DBUS_SYSTEM_BUS_ADDRESS=unix:path=/run/dbus/system_bus_socket)\n");
        return 1;
    }

    struct dbus_message reply;
    char why[256];
    int rc = dbus_call_why(&bus, dest, obj, iface, member, "v", &body, &reply, why, sizeof why);
    if (rc < 0) {
        fprintf(stderr, "nac-diagsvc: DiagsvcFunction failed: %s\n", why[0] ? why : "(unknown)");
        dbus_close(&bus);
        return 1;
    }

    unsigned char resp[256];
    size_t resp_len = 0;
    struct rd b = reply.body;
    if (diagsvc_parse_variant_ay(&b, resp, sizeof resp, &resp_len) < 0) {
        printf("REPLY_SIG=%s\n", reply.signature);
        printf("RESULT=unparsed\n");
        dbus_free(&reply);
        dbus_close(&bus);
        return 1;
    }
    print_hex("REPLY=", resp, resp_len);
    int ok = resp_len == 4 && resp[0] == 0 && resp[1] == 0 && resp[2] == 0 && resp[3] == 1;
    printf("RESULT=%s\n", ok ? "ok" : "unexpected");
    dbus_free(&reply);
    dbus_close(&bus);
    return ok ? 0 : 1;
}
